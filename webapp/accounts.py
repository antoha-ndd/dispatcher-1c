"""Panel identities. Local and imported accounts have independent namespaces."""
from collections import deque
from hashlib import pbkdf2_hmac
from http.cookies import SimpleCookie, CookieError
import hmac
import json
import re
import secrets
import threading
import time
import unicodedata

from websockets.exceptions import ConnectionClosed

ITERATIONS = 600_000
SESSION_LIFE = 12 * 3600
MAX_USERS = 250
ADMIN = "admin"
RIGHTS = {
    "read": "Просмотр баз и журнала",
    "bases": "Карточки баз и группы",
    "jobs": "Запуск и остановка операций 1С",
    "backups": "Копии, загрузка файлов и восстановление",
    "schedules": "Изменение расписаний",
    "cluster": "Администрирование 1С и кластеров",
    "settings": "Настройки, публикации и платформа",
    "windows": "Сервер Windows, файлы и терминал",
    "mcp": "Управление токенами MCP",
    "remote": "Работа с управляемыми серверами",
    "links": "Настройка связей и выдача управления",
    "updates": "Обновление Диспетчера",
}
ROLES = {
    ADMIN: ("Администратор", list(RIGHTS)),
    "operator": ("Оператор", ["read","jobs","backups","schedules","remote"]),
    "viewer": ("Наблюдатель", ["read"]),
}


class Denied(ValueError):
    pass


def prepare(db):
    db.execute("""CREATE TABLE IF NOT EXISTS panel_roles(
        id TEXT PRIMARY KEY, name TEXT NOT NULL, rights TEXT NOT NULL)""")
    db.executemany("INSERT OR IGNORE INTO panel_roles VALUES(?,?,?)",
                   [(key,name,json.dumps(rights)) for key,(name,rights) in ROLES.items()])
    db.execute("""CREATE TABLE IF NOT EXISTS panel_users(
        id TEXT PRIMARY KEY, login TEXT NOT NULL, normalized TEXT UNIQUE NOT NULL,
        verifier TEXT NOT NULL, role TEXT NOT NULL REFERENCES panel_roles(id),
        enabled INTEGER NOT NULL, revision TEXT NOT NULL)""")
    db.execute("""CREATE TABLE IF NOT EXISTS peer_users(
        peer TEXT NOT NULL, grant_id TEXT NOT NULL, id TEXT NOT NULL, login TEXT NOT NULL,
        normalized TEXT NOT NULL, role_name TEXT NOT NULL, rights TEXT NOT NULL,
        revision TEXT NOT NULL, PRIMARY KEY(peer,id), UNIQUE(peer,normalized))""")
    db.execute("""CREATE TABLE IF NOT EXISTS panel_events(
        id INTEGER PRIMARY KEY, created INTEGER, actor TEXT, action TEXT, target TEXT)""")


def clean(value):
    if not isinstance(value,str):
        raise ValueError("Укажите имя.")
    name = unicodedata.normalize("NFKC", value).strip()
    if not re.fullmatch(r"[\w.@() -]{1,60}", name):
        raise ValueError("Имя должно содержать от 1 до 60 букв, цифр, пробелов или знаков . @ ( ) _ -")
    return name


def password_hash(password):
    if not isinstance(password,str) or not password:
        raise ValueError("Введите пароль.")
    salt = secrets.token_bytes(16)
    digest = pbkdf2_hmac("sha256",password.encode(),salt,ITERATIONS)
    return "$".join((str(ITERATIONS),salt.hex(),digest.hex()))


def matches(password, verifier):
    if not isinstance(password,str) or not password:
        return False
    count, salt, digest = verifier.split("$")
    candidate = pbkdf2_hmac("sha256",password.encode(),bytes.fromhex(salt),int(count))
    return hmac.compare_digest(candidate.hex(),digest)


def identifier():
    return secrets.token_hex(16)


def event(db, actor, action, target=""):
    db.execute("INSERT INTO panel_events(created,actor,action,target) VALUES(?,?,?,?)",
               (int(time.time()),actor,action,target))
    db.execute("DELETE FROM panel_events WHERE id <= (SELECT max(id)-5000 FROM panel_events)")


def local_user(db, key):
    row = db.execute("""SELECT u.id,u.login,u.role,u.revision,r.name role_name,r.rights
        FROM panel_users u JOIN panel_roles r ON r.id=u.role WHERE u.id=? AND u.enabled""", (key,)).fetchone()
    if row:
        return dict(dict(row), rights=json.loads(row["rights"]), peer="", admin=row["role"]==ADMIN)


def account_list(db):
    return dict(users=[dict(r) for r in db.execute(
                    "SELECT id,login,role,enabled FROM panel_users ORDER BY normalized")],
                roles=[dict(dict(r),rights=json.loads(r["rights"])) for r in db.execute(
                    "SELECT * FROM panel_roles ORDER BY name")],
                rights=RIGHTS,
                imported=[dict(dict(r),rights=json.loads(r["rights"])) for r in db.execute(
                    "SELECT peer,id,login,role_name,rights FROM peer_users ORDER BY peer,normalized")],
                events=[dict(r) for r in db.execute(
                    "SELECT created,actor,action,target FROM panel_events ORDER BY id DESC LIMIT 50")])


def change(db, actor, action, data):
    key = data.get("id","")
    if not isinstance(key,str):
        raise ValueError("Некорректная запись.")
    if action in ("role","delete-role"):
        if key in ROLES:
            raise ValueError("Встроенную роль нельзя изменить.")
        if key and not db.execute("SELECT 1 FROM panel_roles WHERE id=?",(key,)).fetchone():
            raise ValueError("Роль не найдена.")
        if action=="delete-role":
            if db.execute("SELECT 1 FROM panel_users WHERE role=?",(key,)).fetchone():
                raise ValueError("Сначала назначьте пользователям другую роль.")
            db.execute("DELETE FROM panel_roles WHERE id=?",(key,))
            event(db,actor["login"],"Удалена роль",key)
            return
        name = clean(data.get("name"))
        rights = data.get("rights")
        if not isinstance(rights,list) or any(not isinstance(r,str) or r not in RIGHTS for r in rights):
            raise ValueError("Проверьте права роли.")
        if any(r["name"].casefold()==name.casefold() for r in db.execute(
                "SELECT name FROM panel_roles WHERE id<>?",(key,))):
            raise ValueError("Роль с таким именем уже есть.")
        db.execute("""INSERT INTO panel_roles VALUES(?,?,?) ON CONFLICT(id)
            DO UPDATE SET name=excluded.name,rights=excluded.rights""",
                   (key or identifier(),name,json.dumps(sorted(set(rights)|{"read"}))))
        db.execute("UPDATE panel_users SET revision=? WHERE role=?",(identifier(),key))
        event(db,actor["login"],"Сохранена роль",name)
        return
    if action=="password":
        key=actor["id"]
    row=db.execute("SELECT * FROM panel_users WHERE id=?",(key,)).fetchone()
    if key and not row:
        raise ValueError("Пользователь не найден.")
    if action=="password":
        if not matches(data.get("current"),row["verifier"]):
            raise Denied("Действующий пароль неверен.")
        db.execute("UPDATE panel_users SET verifier=?,revision=? WHERE id=?",
                   (password_hash(data.get("password")),identifier(),key))
        event(db,actor["login"],"Изменён пароль",row["login"])
        return
    if action=="delete" and row:
        if key==actor["id"]:
            raise ValueError("Нельзя удалить собственную учётную запись.")
        db.execute("DELETE FROM panel_users WHERE id=?",(key,))
        event(db,actor["login"],"Удалён пользователь",row["login"])
    elif action=="user":
        name=clean(data.get("login"))
        role=data.get("role")
        if not isinstance(role,str) or not db.execute("SELECT 1 FROM panel_roles WHERE id=?",(role,)).fetchone():
            raise ValueError("Выберите роль.")
        enabled=data.get("enabled",True) is True
        if key==actor["id"] and (not enabled or role!=ADMIN):
            raise ValueError("Нельзя отключить свою запись или снять с себя права администратора.")
        if db.execute("SELECT 1 FROM panel_users WHERE normalized=? AND id<>?",(name.casefold(),key)).fetchone():
            raise ValueError("Локальный пользователь с таким именем уже есть.")
        if not key and db.execute("SELECT count(*) FROM panel_users").fetchone()[0]>=MAX_USERS:
            raise ValueError("Достигнут предел числа пользователей.")
        verifier = row["verifier"] if row and not data.get("password") else password_hash(data.get("password"))
        db.execute("""INSERT INTO panel_users VALUES(?,?,?,?,?,?,?) ON CONFLICT(id) DO UPDATE SET
            login=excluded.login,normalized=excluded.normalized,verifier=excluded.verifier,
            role=excluded.role,enabled=excluded.enabled,revision=excluded.revision""",
                   (key or identifier(),name,name.casefold(),verifier,role,enabled,identifier()))
        event(db,actor["login"],"Изменён пользователь" if row else "Создан пользователь",name)
    else:
        raise ValueError("Неизвестная операция.")
    if not db.execute("SELECT 1 FROM panel_users WHERE enabled=1 AND role=?",(ADMIN,)).fetchone():
        raise ValueError("Нужен хотя бы один локальный администратор.")


def peer_user(db, peer, grant, key, revision):
    row = db.execute("""SELECT id,login,role_name,rights,revision,peer,grant_id FROM peer_users
        WHERE peer=? AND grant_id=? AND id=? AND revision=?""",(peer,grant,key,revision)).fetchone()
    if row:
        return dict(dict(row),admin=False,role="imported",rights=json.loads(row["rights"]))


def allowed(actor, method, path):
    if not actor:
        return False
    if path == "/api/debug":
        return actor["admin"] and not actor["peer"]
    if path.startswith("/api/auth/"):
        return not actor["peer"] and (path=="/api/auth/password" or actor["admin"])
    if path.startswith("/api/users"):
        return actor["admin"]
    if path=="/api/nodes":
        return True
    if path.startswith("/api/nodes/"):
        if path in ("/api/nodes/auto-update","/api/nodes/retry-update") and "updates" not in actor["rights"]:
            return False
        return not actor["peer"] and "links" in actor["rights"]
    if path.startswith("/nodes/"):
        return not actor["peer"] and "remote" in actor["rights"]
    if path in ("/api/cluster/windows","/api/cluster/watch/windows"):
        return {"windows","cluster"}.issubset(actor["rights"])
    if path=="/api/backups/ibcmd":
        return {"backups","jobs","cluster"}.issubset(actor["rights"])
    if path=="/api/backups/check":
        return {"jobs","backups"}.issubset(actor["rights"])
    if path.startswith("/api/server/"):
        right="windows"
    elif path.startswith("/api/mcp"):
        right="mcp"
    elif path.startswith("/api/application/service") or path=="/api/stop":
        return actor["admin"]
    elif path.startswith("/api/application/"):
        right="updates"
    elif path.startswith(("/api/artifacts/","/api/backups","/api/remote-archives","/api/delivery/")):
        right="backups"
    elif path.startswith(("/api/cluster","/api/base-admin")):
        right="cluster"
    elif path.startswith(("/api/schedules","/api/group-schedules")):
        right="schedules"
    elif path.startswith(("/api/registry/","/api/bases")):
        right="bases"
    elif path.startswith("/api/jobs") and method=="POST":
        right="jobs"
    elif path.startswith("/client/"):
        right="jobs"
    elif path.startswith(("/api/jobs/","/api/history")) or path=="/api/state":
        right="read"
    elif path.startswith("/api/"):
        right="settings"
    else:
        return False
    return right in actor["rights"]


BACKUP_ACTIONS = {"backup","backup_zip","sql_backup","vss_backup","legacy_zip","restore","restore_new",
                  "send_archives","import_backup","download_archive","export_cf"}


def require_operation(desk,actor,path,data):
    if path in ("/api/jobs","/api/jobs/batch","/api/schedules"):
        actions=[data.get("action")]
    elif path in ("/api/group-schedules","/api/group-schedules/edit"):
        actions=data.get("actions")
    elif path in ("/api/jobs/requeue","/api/group-schedules/toggle","/api/schedules/toggle"):
        if path.endswith("/toggle") and data.get("enabled") is not True:
            return
        group=path.startswith("/api/group-")
        table="group_schedules" if group else "schedules" if path.endswith("/toggle") else "jobs"
        with desk.db() as db:
            row=db.execute(f"SELECT * FROM {table} WHERE id=?",(str(data.get("id","")),)).fetchone()
        if not row:
            raise ValueError("Запись не найдена.")
        actions=json.loads(row["plan"])["actions"] if group else [row["action"]]
    else:
        return
    if not isinstance(actions,list):
        raise ValueError("Укажите операции.")
    if "jobs" not in actor["rights"]:
        raise Denied("Нет права запускать операции 1С.")
    from publications import ACTIONS
    for action in actions:
        if not isinstance(action,str):
            raise ValueError("Укажите операцию.")
        if action.strip() in BACKUP_ACTIONS and "backups" not in actor["rights"]:
            raise Denied("Нет права на работу с резервными копиями.")
        if action.strip() in dict(ACTIONS) and "settings" not in actor["rights"]:
            raise Denied("Нет права на работу с публикациями.")


def cookie_name(server):
    return "dispatcher_"+str(server.server_port)


def cookie_token(handler):
    cookies=SimpleCookie()
    try:
        cookies.load(handler.headers.get("Cookie",""))
        item=cookies.get(cookie_name(handler.server))
        return item.value if item else ""
    except CookieError:
        return ""


class Accounts:
    def __init__(self,desk):
        self.desk = desk
        self.lock = threading.RLock()
        self.sessions = {}
        self.attempts = deque()
        self.pending = {}
        self.slots = threading.BoundedSemaphore(4)

    def ready(self):
        with self.desk.db() as db:
            return bool(db.execute("SELECT 1 FROM panel_users LIMIT 1").fetchone())

    def setup(self,login,password):
        name=clean(login)
        verifier=password_hash(password)
        key=identifier()
        with self.desk.db() as db:
            db.execute("BEGIN IMMEDIATE")
            if db.execute("SELECT 1 FROM panel_users LIMIT 1").fetchone():
                raise Denied("Администратор уже создан. Войдите в Диспетчер.")
            db.execute("INSERT INTO panel_users VALUES(?,?,?,?,?,1,?)",
                       (key,name,name.casefold(),verifier,ADMIN,identifier()))
            event(db,name,"Первый запуск")
            actor=local_user(db,key)
        self.publish()
        return actor

    def authenticate(self,login,password,remote=False):
        name=clean(login).casefold()
        now=time.monotonic()
        with self.lock:
            while self.attempts and self.attempts[0][0]<now-60:
                self.attempts.popleft()
            if len(self.attempts)>=60 or sum(n==name for _,n in self.attempts)>=8 or not self.slots.acquire(False):
                raise Denied("Слишком много попыток. Повторите вход через минуту.")
            attempt=(now,name)
            self.attempts.append(attempt)
        try:
            with self.desk.db() as db:
                row=db.execute("SELECT id,verifier FROM panel_users WHERE normalized=? AND enabled",(name,)).fetchone()
                actor=local_user(db,row["id"]) if row else None
                verifier=row["verifier"] if row else str(ITERATIONS)+"$"+"00"*16+"$"+"00"*32
                if not matches(password,verifier) or not actor or remote and "remote" not in actor["rights"]:
                    event(db,name,"Вход отклонён")
                    actor=None
            if not actor:
                raise Denied("Неверный логин или пароль, либо доступ отключён.")
            with self.lock:
                if attempt in self.attempts:
                    self.attempts.remove(attempt)
            return actor
        finally:
            self.slots.release()

    def create_session(self,actor):
        token=secrets.token_urlsafe(32)
        with self.lock:
            now=time.monotonic()
            self.sessions={k:v for k,v in self.sessions.items() if v[0]>now}
            if len(self.sessions)>=512:
                self.sessions.pop(next(iter(self.sessions)))
            self.sessions[token]=(now+SESSION_LIFE,actor)
        with self.desk.db() as db:
            event(db,actor["login"],"Вход",actor["peer"][:8])
        return token

    def resolve(self,token):
        with self.lock:
            item=self.sessions.get(token)
        if not item:
            return None
        expiry,actor=item
        peer=actor["peer"]
        current=None
        if expiry>time.monotonic():
            with self.desk.db() as db:
                if not peer:
                    current=local_user(db,actor["id"])
                elif self.active(peer,actor["grant_id"]):
                    current=peer_user(db,peer,actor["grant_id"],actor["id"],actor["revision"])
        if current and current["revision"]==actor["revision"]:
            return current
        self.logout(token)
        return None

    def logout(self,token):
        with self.lock:
            self.sessions.pop(token,None)

    def active(self,peer,grant):
        nodes=self.desk.nodes
        return bool(grant and peer in nodes.connected and nodes.peers.get(peer,{}).get("grant")==grant)

    def drop_peer(self,peer):
        # Profiles belong to a live channel, including during transient outages.
        with self.desk.db() as db:
            db.execute("DELETE FROM peer_users WHERE peer=?",(peer,))
        with self.lock:
            self.sessions={k:v for k,v in self.sessions.items() if v[1]["peer"]!=peer}
            for item in self.pending.values():
                if item["peer"]==peer:
                    item["done"].set()

    def sources(self):
        nodes=self.desk.nodes
        with nodes.lock:
            return [dict(id=key,name=p["name"]) for key,p in nodes.peers.items() if self.active(key,p["grant"])]

    def directory(self):
        with self.desk.db() as db:
            users=[local_user(db,r[0]) for r in db.execute("SELECT id FROM panel_users WHERE enabled")]
        return [{k:u[k] for k in ("id","login","revision","role_name","rights")}
                for u in users if "remote" in u["rights"]]

    def publish(self):
        nodes=self.desk.nodes
        with nodes.lock:
            controllers=list(nodes.controllers.values())
        for controller in controllers:
            controller.publish()

    def accept_directory(self,peer,grant,rows,active):
        if not isinstance(rows,list) or len(rows)>MAX_USERS:
            raise ValueError()
        records=[]
        for row in rows:
            if not isinstance(row,dict) or not isinstance(row["rights"],list):
                raise ValueError()
            if not all(isinstance(row[k],str) and re.fullmatch("[0-9a-f]{32}",row[k]) for k in ("id","revision")):
                raise ValueError()
            name=clean(row["login"])
            rights=[r for r in RIGHTS if r in row["rights"] and r not in ("remote","links")]
            records.append((peer,grant,row["id"],name,name.casefold(),clean(row["role_name"]),
                            json.dumps(rights),row["revision"]))
        with self.desk.db() as db:
            db.execute("BEGIN IMMEDIATE")
            if not active():
                return
            previous=set(db.execute("SELECT id, revision FROM peer_users WHERE peer=?",(peer,)).fetchall())
            db.execute("DELETE FROM peer_users WHERE peer=?",(peer,))
            db.executemany("INSERT INTO peer_users VALUES(?,?,?,?,?,?,?,?)",records)
        current={(r[2],r[7]) for r in records}
        self.invalidate(peer,{tuple(r) for r in previous}-current)

    def invalidate(self,peer,removed):
        if not removed:
            return
        with self.lock:
            for token,(_,user) in list(self.sessions.items()):
                if user["peer"]==peer and (user["id"],user["revision"]) in removed:
                    self.sessions.pop(token)
        for key,revision in removed:
            self.desk.server_panel.close_peer(":".join([peer or "local",key,revision]))

    def remote_login(self,peer,login,password):
        # The controller checks the password online. Neither a password nor
        # a reusable credential is written to the managed machine.
        from node_rpc import frame
        nodes=self.desk.nodes
        with nodes.lock:
            grant=nodes.peers.get(peer,{}).get("grant")
            if not self.active(peer,grant):
                raise Denied("Управляющий диспетчер недоступен.")
            ws=nodes.connected[peer]
        rid=identifier()
        item=dict(peer=peer,ws=ws,done=threading.Event())
        with self.lock:
            if len(self.pending)>=8:
                raise Denied("Повторите вход позже.")
            self.pending[rid]=item
        try:
            # Keep the existing wire format for older peers. Large credentials
            # travel in the payload to stay within the frame header limit.
            if len(json.dumps(password))>30000:
                ws.send(frame("login",rid,password.encode(),login=clean(login)))
            else:
                ws.send(frame("login",rid,login=clean(login),password=password))
            item["done"].wait(12)
        except (ConnectionClosed,OSError) as exc:
            raise Denied("Управляющий диспетчер недоступен.") from exc
        finally:
            with self.lock:
                self.pending.pop(rid,None)
        if item.get("id") and self.active(peer,grant) and nodes.connected.get(peer) is ws:
            with self.desk.db() as db:
                actor=peer_user(db,peer,grant,item["id"],item["revision"])
                if actor and actor["login"].casefold()==clean(login).casefold():
                    return actor
        raise Denied("Вход не подтверждён управляющим диспетчером.")

    def login_reply(self,ws,meta):
        with self.lock:
            item=self.pending.get(meta["id"])
            if item and item["ws"] is ws:
                item.update(id=meta.get("user"),revision=meta.get("revision"))
                item["done"].set()

    def admin(self,actor,action,data):
        if not actor or actor["peer"] or (not actor["admin"] and action!="password"):
            raise Denied("Управление пользователями доступно только локальному администратору.")
        with self.desk.db() as db:
            db.execute("BEGIN IMMEDIATE")
            current=local_user(db,actor["id"])
            if not current or current["revision"]!=actor["revision"]:
                raise Denied("Учётная запись изменилась.")
            previous={tuple(r) for r in db.execute("SELECT id,revision FROM panel_users WHERE enabled")}
            change(db,actor,action,data)
            current_users={tuple(r) for r in db.execute("SELECT id,revision FROM panel_users WHERE enabled")}
        self.invalidate("",previous-current_users)
        self.publish()
        return dict(ok=True)

    def http(self,handler,action):
        if getattr(handler,"node_id",None):
            return handler.answer({"error":"Требуется локальная панель."},403)
        if handler.command=="GET" and not action:
            actor=self.resolve(cookie_token(handler))
            return handler.answer(dict(setup=not self.ready(),user=actor,sources=self.sources()))
        try:
            if handler.command!="POST" or action not in ("setup","login","logout"):
                raise Denied("Недоступная операция.")
            headers=handler.headers
            if (headers.get_content_type()!="application/json" or headers.get("Transfer-Encoding")
                    or len(headers.get_all("Content-Length",[]))!=1
                    or headers.get_all("Origin",[]) not in ([],["http://"+headers["Host"]])
                    or headers.get("Sec-Fetch-Site") not in (None,"same-origin","none")):
                raise Denied("Откройте локальную панель.")
            length=int(headers["Content-Length"])
            if not 0<length<=65536:
                raise ValueError("Недопустимый размер запроса.")
            data=json.loads(handler.rfile.read(length))
            if not isinstance(data,dict):
                raise ValueError("Ожидается объект JSON.")
            login,password=data.get("login"),data.get("password")
            source=data.get("peer","")
            if action=="logout":
                actor=None
            elif action=="setup":
                actor=self.setup(login,password)
            elif source:
                if not self.ready() or not isinstance(source,str) or not isinstance(password,str) or not password:
                    raise Denied("Вход недоступен.")
                actor=self.remote_login(source,login,password)
            else:
                actor=self.authenticate(login,password)
            self.logout(cookie_token(handler))
            token=self.create_session(actor) if actor else ""
            body=json.dumps(dict(ok=True,user=actor)).encode()
            handler.headers_for(200,"application/json",len(body))
            handler.send_header("Set-Cookie",f"{cookie_name(handler.server)}={token}; Path=/; HttpOnly; "
                                f"SameSite=Strict; Max-Age={SESSION_LIFE if token else 0}")
            handler.end_headers()
            handler.wfile.write(body)
        except Denied as exc:
            handler.answer({"error":str(exc)},403)
        except (ValueError,TypeError,KeyError,RecursionError):
            handler.answer({"error":"Проверьте логин и пароль."},400)
