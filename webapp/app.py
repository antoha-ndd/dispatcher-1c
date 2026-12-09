"""Web console for local 1C maintenance. Requires Python 3.12+ on Windows."""
import argparse
from contextlib import contextmanager
from datetime import date, datetime, timezone
import hashlib
import hmac
import json
import os
from pathlib import Path
import re
import secrets
import shutil
import socket
import sqlite3
import sys
from subprocess import TimeoutExpired
import tempfile
import threading
import time
import uuid
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlsplit

import com_bridge
import engine
import job_reports
import mcp_designer
import mcp_server
import releases
import registry
import server_profiles
import sql_profiles
import startup
import native_backups
import legacy
import maintenance
import platform_ops
import update_policy
from version import VERSION


STATIC = Path(__file__).parent / "static"
ACTIONS = [
    ("update_latest", "Обновить"),
    ("check", "Проверка настроек базы"), ("find", "Поиск локальных обновлений"),
    ("backup", "Резервная копия базы"), ("backup_zip", "Архив базы в ZIP"),
    ("export_cf", "Выгрузка конфигурации в CF"), ("update", "Обновление из CFU или CF"),
    ("restore", "Восстановление из DT"),
    ("inspect", "Версия конфигурации и расширения"),
    ("sql_backup", "Резервная копия средствами СУБД"),
    ("vss_backup", "Снимок файловой базы через VSS"),
    ("auto_update", "Применить подходящий релиз из каталога"),
    ("update_chain", "Обновить по цепочке доступных релизов"),
    ("plan_update", "Показать маршрут обновления"),
    ("download_updates", "Скачать обновления конфигурации из ИТС"),
    ("download_test", "Зарегистрировать ознакомительные поставки"),
    ("update_repository", "Обновить из хранилища конфигурации"),
    ("update_rib", "Применить изменение конфигурации узла РИБ"),
    ("load_cf", "Загрузить полный CF с заменой конфигурации"),
    ("commit_config", "Применить подготовленную конфигурацию БД"),
    ("verify_db", "Проверить целостность базы"),
    ("maintain_patches", "Обслужить исправления EF"),
    ("refresh_extensions", "Обновить расширения из карточки"),
    ("apply_patch", "Установить исправление EF из CFE"),
    ("revoke_patch", "Удалить выбранное исправление EF"),
    ("legacy_zip","Архив файловой базы 7.7 в ZIP"),
]
LABELS = dict(ACTIONS)
LABELS["import_backup"] = "Подключение внешней копии DT"
LABELS["launch"] = "Открытие базы в клиенте"
PATCH_ACTIONS = ("apply_patch","revoke_patch")
BATCH_ACTIONS = ("update_latest","check","inspect","find","backup","backup_zip","export_cf","auto_update","update_chain",
                 "plan_update","verify_db","download_updates","download_test","maintain_patches","refresh_extensions")
RETENTION = ("retain_count","retain_weeks","retain_months","retain_quarters","retain_years")
UPDATE_ACTIONS = ("update_latest","update","auto_update","update_chain","update_repository","update_rib","load_cf","commit_config")
MUTATIONS = ("restore",*UPDATE_ACTIONS,*PATCH_ACTIONS,"maintain_patches","refresh_extensions")
NO_SCHEDULE = ("restore","load_cf","commit_config","update_repository","update_rib",*PATCH_ACTIONS)
RECOVERY_FILES = ("session-recovery.json", "maxdop-recovery.json", "extension-recovery.json")
CONFIGURATION_REFRESH_INTERVAL = 3600
CHECK_TIMEOUT = 120


def now():
    return datetime.now().astimezone().isoformat(timespec="seconds")


def uid():
    return uuid.uuid4().hex


def clean(value, maximum=2048):
    if not isinstance(value, str) or len(value) > maximum or any(ord(c) < 32 for c in value):
        raise ValueError("Недопустимое значение поля.")
    return value.strip()


def allrows(cursor):
    return [dict(row) for row in cursor]


def browse_paths(data):
    value=clean(data.get("path",""))
    kind=data.get("kind","folder")
    if kind not in ("folder","file"):
        raise ValueError("Неизвестный тип пути.")
    if not value:
        roots=os.listdrives() if hasattr(os,"listdrives") else [Path.cwd().anchor]
        return dict(path="",parent="",entries=[dict(name=root,path=root,directory=True) for root in roots])
    directory=Path(value)
    if (not directory.is_absolute() or value.startswith(("\\\\?\\","\\\\.\\"))
        or ":" in str(directory.relative_to(directory.anchor))):
        raise ValueError("Укажите полный путь к каталогу.")
    if directory.is_file():
        directory=directory.parent
    if not directory.is_dir():
        raise ValueError("Каталог не найден или недоступен.")
    entries=[]
    with os.scandir(directory) as children:
        for item in children:
            is_dir=item.is_dir()
            if is_dir or (kind=="file" and item.is_file()):
                entries.append(dict(name=item.name,path=item.path,directory=is_dir))
    entries.sort(key=lambda item:(not item["directory"],item["name"].casefold()))
    return dict(path=str(directory),parent=str(directory.parent) if directory.parent!=directory else "",entries=entries)


def update_ceiling(base,policy):
    permanent=base["max_version"]
    temporary=policy["max_version"]
    return temporary if temporary and (not permanent or engine.within_limit(temporary,permanent)) else permanent


def periods(day):
    month=day.year*12+day.month-1
    return ((day.toordinal()-1)//7,month,month//3,day.year)


def require(db, table, row_id):
    row = db.execute(f"SELECT * FROM {table} WHERE id=?", (clean(row_id, 64),)).fetchone()
    if row is None:
        raise ValueError("Запись больше не доступна. Обновите список.")
    return row


class Desk:
    def __init__(self, root):
        self.root = root.resolve()
        self.root.mkdir(parents=True, exist_ok=True)
        self.database = self.root / "desk.sqlite3"
        self.token = secrets.token_urlsafe(32)
        self.platforms = engine.platforms()
        self.default = engine.default_platform(self.platforms)
        self.wake = threading.Event()
        self.stopping = threading.Event()
        self.report_lock = threading.Lock()
        self.expiry_lock = threading.Lock()
        with self.db() as db:
            db.executescript("""
                CREATE TABLE IF NOT EXISTS bases(id TEXT PRIMARY KEY, name TEXT NOT NULL, kind TEXT,
                    connection TEXT COLLATE NOCASE UNIQUE, platform TEXT, user TEXT, secret BLOB);
                CREATE TABLE IF NOT EXISTS packages(id TEXT PRIMARY KEY, path TEXT COLLATE NOCASE UNIQUE, metadata TEXT);
                CREATE TABLE IF NOT EXISTS jobs(id TEXT PRIMARY KEY,base_id TEXT,base_name TEXT,action TEXT,
                    status TEXT,created TEXT,finished TEXT,message TEXT,args TEXT);
                CREATE TABLE IF NOT EXISTS artifacts(id TEXT PRIMARY KEY,job_id TEXT,base_id TEXT,name TEXT,path TEXT,kind TEXT);
                CREATE TABLE IF NOT EXISTS schedules(id TEXT PRIMARY KEY,base_id TEXT,action TEXT,time TEXT,
                    package_id TEXT, fingerprint TEXT,last_day TEXT,enabled INTEGER);
                CREATE TABLE IF NOT EXISTS settings(key TEXT PRIMARY KEY,value TEXT);
                CREATE TABLE IF NOT EXISTS deliveries(job_id TEXT PRIMARY KEY,path TEXT,destination TEXT,
                    status TEXT,attempts INTEGER,due REAL,created REAL,message TEXT);
                CREATE TABLE IF NOT EXISTS group_schedules(id TEXT PRIMARY KEY, name TEXT NOT NULL, plan TEXT NOT NULL,
                    enabled INTEGER DEFAULT 1, last_day TEXT DEFAULT '');
                CREATE TABLE IF NOT EXISTS patch_ids(base_id TEXT,name TEXT COLLATE NOCASE,ueid TEXT,PRIMARY KEY(base_id,name));
                CREATE TABLE IF NOT EXISTS pending_config(base_id TEXT PRIMARY KEY, applied TEXT NOT NULL, job_id TEXT NOT NULL);
                CREATE TABLE IF NOT EXISTS base_configurations(base_id TEXT PRIMARY KEY,
                    name TEXT NOT NULL DEFAULT '', version TEXT NOT NULL DEFAULT '', checked_at REAL NOT NULL);
                CREATE INDEX IF NOT EXISTS job_queue ON jobs(status,created);
                CREATE INDEX IF NOT EXISTS job_by_base ON jobs(base_id);
            """)
            db.execute("INSERT OR IGNORE INTO settings VALUES ('delivery','')")
            mcp_designer.prepare(db)
            update_policy.prepare(db)
            server_profiles.prepare(db)
            server_profiles.migrate(db)
            update_policy.remove_retired(db)
            db.execute("UPDATE group_schedules SET plan=json_remove(plan,'$.advance') WHERE json_type(plan,'$.advance') IS NOT NULL")
            db.executemany("INSERT OR IGNORE INTO settings VALUES (?,'0')",[(key,) for key in RETENTION])
            db.execute("CREATE TABLE IF NOT EXISTS expired_files(path TEXT PRIMARY KEY, job_id TEXT)")
            if "origin" not in {r[1] for r in db.execute("PRAGMA table_info(packages)")}:
                db.execute("ALTER TABLE packages ADD COLUMN origin TEXT DEFAULT 'manual'")
                setting=db.execute("SELECT value FROM settings WHERE key='release_source'").fetchone()
                old_source=Path(setting[0] if setting else engine.template_root())
                for item in list(db.execute("SELECT id,path FROM packages")):
                    if Path(item["path"]).is_relative_to(old_source):
                        db.execute("UPDATE packages SET origin='scan' WHERE id=?",(item["id"],))
            if "available" not in {r[1] for r in db.execute("PRAGMA table_info(packages)")}:
                db.execute("ALTER TABLE packages ADD COLUMN available INTEGER NOT NULL DEFAULT 1")
            columns={r[1] for r in db.execute("PRAGMA table_info(bases)")}
            if "run_bsp" not in columns:
                db.execute("ALTER TABLE bases ADD COLUMN run_bsp INTEGER NOT NULL DEFAULT 0")
            if "update_group" not in columns:
                db.execute("ALTER TABLE bases ADD COLUMN update_group TEXT NOT NULL DEFAULT ''")
            for name in ("max_version","pause_until","after_update_backup"):
                if name not in columns:
                    db.execute(f"ALTER TABLE bases ADD COLUMN {name} "+("INTEGER DEFAULT 0" if name=="after_update_backup" else "TEXT DEFAULT ''"))
            for name in ("sql_kind","sql_host","sql_database","sql_user","sql_share","sql_secret"):
                if name not in columns:
                    db.execute(f"ALTER TABLE bases ADD COLUMN {name} "+("BLOB" if name=="sql_secret" else "TEXT DEFAULT ''"))
            sql_profiles.prepare(db)
            registry.prepare(db)
            db.execute("INSERT OR IGNORE INTO settings VALUES ('release_source',?)", (engine.template_root(),))
            interrupted=[r[0] for r in db.execute("SELECT id FROM jobs WHERE status='running'")]
            db.execute("UPDATE jobs SET status='interrupted',finished=?,message=? WHERE status='running'",
                       (now(), "Сервер остановился во время работы. Проверьте состояние базы и завершение процесса 1С."))
            db.execute("UPDATE deliveries SET status='pending' WHERE status='sending'")
            if not db.execute("SELECT 1 FROM settings WHERE key='initial_catalog'").fetchone():
                for package in engine.discover(Path(engine.template_root())):
                    self.save_package(db,package,"scan")
                db.execute("INSERT INTO settings VALUES ('initial_catalog','1')")
        self.designer=mcp_designer.DesignerTools(self)
        self.finish_expiry()
        for job_id in interrupted:
            self.write_report(job_id)

    @contextmanager
    def db(self):
        db = sqlite3.connect(self.database, timeout=30)
        db.row_factory = sqlite3.Row
        try:
            with db:
                yield db
        finally:
            db.close()

    def state(self):
        with self.db() as db:
            settings = dict(db.execute("SELECT key,value FROM settings WHERE key IN ('delivery','release_source')"))
            settings.update({key:int(value) for key,value in db.execute("SELECT key,value FROM settings WHERE key LIKE 'retain_%'") if key in RETENTION})
            packages = [dict(id=r["id"], **json.loads(r["metadata"])) for r in
                        db.execute("SELECT * FROM packages WHERE available=1 ORDER BY path COLLATE NOCASE")]
            return dict(
                **settings, token=self.token, platform=self.default, platforms=self.platforms,
                backend="Платформа 1С:Предприятие", packages=packages,
                bases=allrows(db.execute("""SELECT b.id,b.name,kind,connection,platform,user,run_bsp,sql_database,sql_profile_id,backup_method,
                                  max_version,pause_until,after_update_backup,update_group,server_id,p.job_id pending_config,
                                  r.group_id registry_group,
                                  COALESCE(c.name,'') config_name,COALESCE(c.version,'') config_version,
                                  recent.id last_job,recent.status last_status,recent.action last_action,copy.finished last_backup,
                                  transfer.status last_backup_delivery
                                  FROM bases b LEFT JOIN pending_config p ON p.base_id=b.id
                                  JOIN registry_bases r ON r.base_id=b.id
                                  LEFT JOIN registry_groups g ON g.id=r.group_id
                                  LEFT JOIN base_configurations c ON c.base_id=b.id
                                  LEFT JOIN jobs recent ON recent.id=(SELECT j.id FROM jobs j WHERE j.base_id=b.id
                                    ORDER BY j.rowid DESC LIMIT 1)
                                  LEFT JOIN jobs copy ON copy.id=(SELECT j.id FROM jobs j WHERE j.base_id=b.id AND j.status='success'
                                    AND j.action IN ('backup','backup_zip','sql_backup','vss_backup','legacy_zip')
                                    AND EXISTS (SELECT 1 FROM artifacts a WHERE a.job_id=j.id) ORDER BY j.finished DESC LIMIT 1)
                                  LEFT JOIN deliveries transfer ON transfer.job_id=copy.id
                                  ORDER BY g.position IS NULL,g.position,r.position,b.id""")),
                registry_groups=registry.groups(db),
                jobs=allrows(db.execute("SELECT id,base_id,base_name,action,status,created,finished,message FROM jobs ORDER BY rowid DESC LIMIT 300")),
                jobs_total=db.execute("SELECT COUNT(*) FROM jobs").fetchone()[0],
                schedules=allrows(db.execute("SELECT s.*,b.name base_name FROM schedules s JOIN bases b ON b.id=s.base_id ORDER BY time")),
                group_schedules=[{**dict(row),**json.loads(row["plan"])} for row in db.execute("SELECT * FROM group_schedules ORDER BY name")],
                servers=server_profiles.listed(db),
                sql_profiles=sql_profiles.listed(db),backup_defaults=sql_profiles.defaults(db),
                backups=allrows(db.execute("""SELECT a.id,a.base_id,a.kind,j.created || ' · ' || a.name AS name
                    FROM artifacts a JOIN jobs j ON j.id=a.job_id WHERE a.kind IN ('dt','pgdump','bak') ORDER BY a.rowid DESC""")),
                actions=[dict(id=k,label=v,package=k in ("update","load_cf",*PATCH_ACTIONS),batch=k in BATCH_ACTIONS,
                              mutation=k in MUTATIONS, advanced=k in UPDATE_ACTIONS or k=="plan_update",
                              schedulable=k not in NO_SCHEDULE) for k,v in ACTIONS],
                update_schema=update_policy.SCHEMA,update_defaults=update_policy.effective(db),
                update_policies={f"{r['scope']}:{r['owner']}":update_policy.settings(db,r["scope"],r["owner"])
                                 for r in db.execute("SELECT scope,owner FROM update_policies")},
                autostart=startup.enabled(),
                cloud_problem=bool(db.execute("""SELECT 1 FROM deliveries WHERE status<>'delivered'
                    AND (status='error' OR created<?) LIMIT 1""",(time.time()-48*3600,)).fetchone()),
            )

    def history(self,before=None, *, base_id=None):
        if base_id is not None and not re.fullmatch(r"[a-f0-9]{32}",base_id):
            raise ValueError("Некорректный идентификатор базы.")
        with self.db() as db:
            where=" WHERE base_id=?" if base_id is not None else ""
            params=(base_id,) if base_id is not None else ()
            total=None
            if before is None:
                total=db.execute("SELECT COUNT(*) FROM jobs"+where,params).fetchone()[0]
            else:
                cursor_filter=(" AND base_id=?" if base_id is not None else "")
                row=db.execute("SELECT rowid FROM jobs WHERE id=?"+cursor_filter,(before,*params)).fetchone()
                if row is None:
                    raise ValueError("Исходная запись журнала не найдена.")
                where+=(" AND " if where else " WHERE ")+"rowid<?"
                params+= (row[0],)
            jobs=allrows(db.execute("""SELECT id,base_id,base_name,action,status,created,finished,message FROM jobs"""
                                    +where+" ORDER BY rowid DESC LIMIT 301",params))
        result={"jobs":jobs[:300],"more":len(jobs)>300}
        if total is not None:
            result["total"]=total
        return result

    def save_base(self, db, data, editing=False):
        name, kind, conn = [clean(data.get(key,"")) for key in ("name","kind","connection")]
        if not name or kind not in ("file","server","legacy","web") or not conn:
            raise ValueError("Заполните имя, тип и расположение базы.")
        if kind in ("file","legacy"):
            path = Path(conn)
            if not path.is_absolute():
                raise ValueError("Путь к файловой базе должен быть абсолютным.")
            conn = str(path.resolve())
        elif kind=="web":
            address=urlsplit(conn)
            if address.scheme not in ("http","https") or not address.hostname or address.username or address.password or "\\" in conn:
                raise ValueError("Введите HTTP- или HTTPS-адрес веб-публикации 1С без учётных данных.")
        elif not re.fullmatch(rf"{server_profiles.HOST}(?::[0-9]{{1,5}})?\\[\w .-]+",conn):
            raise ValueError("Для серверной базы укажите сервер и имя базы через обратную косую черту.")
        platform, user = clean(data.get("platform","")), clean(data.get("user",""),256)
        if platform and platform not in self.platforms:
            raise ValueError("Выберите установленную версию платформы.")
        password = data.get("password","")
        if not isinstance(password,str) or len(password)>512 or "\0" in password:
            raise ValueError("Некорректный пароль.")
        row_id = clean(data["id"],64) if editing else uid()
        old = require(db,"bases",row_id) if editing else None
        server_id = clean(data.get("server_id",old["server_id"] if old else ""),64) if kind=="server" else ""
        if kind=="server":
            server_profiles.bind(db,conn,server_id)
        if editing:
            changing_target=kind!=old["kind"] or conn.casefold()!=old["connection"].casefold()
            self.check_editable(db,row_id,changing_target=changing_target)
            if changing_target:
                db.execute("DELETE FROM base_configurations WHERE base_id=?",(row_id,))
            elif platform!=old["platform"] or user!=old["user"] or password:
                db.execute("UPDATE base_configurations SET checked_at=0 WHERE base_id=?",(row_id,))
        existing = db.execute("SELECT id FROM bases WHERE connection=? AND id<>?",(conn,row_id)).fetchone()
        if existing:
            raise ValueError("Эта база уже есть в списке.")
        same_login = old and user==old["user"] and conn.casefold()==old["connection"].casefold()
        secret = engine.protect(password.encode()) if password else (old["secret"] if same_login else b"")
        if not user and password:
            raise ValueError("Введите имя пользователя для этого пароля.")
        db.execute("""INSERT INTO bases(id,name,kind,connection,platform,user,secret,server_id) VALUES (?,?,?,?,?,?,?,?) ON CONFLICT(id) DO UPDATE SET
                   name=excluded.name,kind=excluded.kind,connection=excluded.connection,platform=excluded.platform,
                   user=excluded.user,secret=excluded.secret,server_id=excluded.server_id""",(row_id,name,kind,conn,platform,user,secret,server_id))
        backup_method,sql_profile_id=sql_profiles.inputs(db,data,old) if kind=="server" else ("","")
        database=clean(data.get("sql_database",old["sql_database"] if old else "") or "",256) if kind=="server" else ""
        if database.startswith("-"):
            raise ValueError("Проверьте имя базы в СУБД.")
        db.execute("UPDATE bases SET backup_method=?,sql_profile_id=?,sql_database=? WHERE id=?",
                   (backup_method,sql_profile_id,database,row_id))
        if isinstance(data.get("run_bsp"),bool):
            db.execute("UPDATE bases SET run_bsp=? WHERE id=?",(int(data["run_bsp"]),row_id))
        maximum=clean(data.get("max_version",old["max_version"] if old else ""),32)
        until=clean(data.get("pause_until",old["pause_until"] if old else ""),10)
        if maximum and not re.fullmatch(r"\d{1,5}(?:\.\d{1,5}){1,3}",maximum):
            raise ValueError("Предел обновления должен быть номером версии, например 3.0.192.10.")
        if until:
            try:
                if date.fromisoformat(until).isoformat()!=until:
                    raise ValueError()
            except ValueError:
                raise ValueError("Дата приостановки должна иметь формат ГГГГ-ММ-ДД.") from None
        after=data.get("after_update_backup",bool(old["after_update_backup"]) if old else False)
        if type(after) is not bool:
            raise ValueError("Укажите признак создания копии после обновления.")
        db.execute("UPDATE bases SET max_version=?,pause_until=?,after_update_backup=? WHERE id=?",(maximum,until,after,row_id))
        group=clean(data.get("update_group",old["update_group"] if old else ""),128)
        db.execute("UPDATE bases SET update_group=? WHERE id=?",(group,row_id))
        if "update_policy" in data:
            update_policy.save(db,"base",row_id,data["update_policy"])
        if not old or "registry_group" in data:
            registry.assign(db,[row_id],clean(data.get("registry_group",""),64))
        return row_id

    def save_server(self,db,url,data):
        adding = url=="/api/servers"
        removing = url=="/api/servers/remove"
        old = None if adding else server_profiles.find(db,clean(data.get("id",""),64))
        existing_target = (old["host"],old["cluster_port"]) if old else None
        new_target = None
        if not removing:
            profile_id = server_profiles.save(db,data,old)
            new = server_profiles.find(db,profile_id)
            new_target = (new["host"],new["cluster_port"])
        for base in db.execute("SELECT id,name,connection,server_id FROM bases WHERE kind='server'"):
            if old and base["server_id"]==old["id"] and existing_target!=new_target:
                raise ValueError(f"Сначала выберите другое подключение к серверу в карточке базы «{base['name']}».")
            if server_profiles.address(base["connection"]) in (existing_target,new_target):
                self.check_editable(db,base["id"],changing_target=False)
        if removing:
            db.execute("DELETE FROM servers_1c WHERE id=?",(old["id"],))
            return {"ok":True}
        return {"id":profile_id}

    def set_backup_policy(self,db,data):
        old=sql_profiles.defaults(db)
        if "sql_profile_id" in data:
            raise ValueError("Подключение к СУБД указывается в карточке базы.")
        method=data.get("backup_method",old["backup_method"])
        if method not in ("dt","sql"):
            raise ValueError("Выберите способ резервирования.")
        if method!=old["backup_method"]:
            for base in db.execute("SELECT id FROM bases WHERE kind='server' AND backup_method=''"):
                self.check_editable(db,base["id"],changing_target=False)
            db.execute("UPDATE settings SET value=? WHERE key='backup_method'",(method,))
        return {"ok":True}

    def manage_sql_profile(self,db,url,data):
        if url=="/api/sql-profiles":
            return {"id":sql_profiles.save(db,data)}
        profile_id=clean(data.get("id",""),64)
        old=sql_profiles.find(db,profile_id)
        linked=db.execute("SELECT id FROM bases WHERE kind='server' AND sql_profile_id=?",(profile_id,)).fetchall()
        if url.endswith("/remove"):
            if linked:
                raise ValueError("Сначала выберите другое подключение к СУБД в карточке базы.")
            db.execute("DELETE FROM sql_profiles WHERE id=?",(profile_id,))
            return {"ok":True}
        for base in linked:
            self.check_editable(db,base["id"],changing_target=False)
        return {"id":sql_profiles.save(db,data,old)}

    @staticmethod
    def check_editable(db,base_id,changing_target=True):
        if db.execute("SELECT 1 FROM designer_reservations WHERE base_id=?",(base_id,)).fetchone():
            raise ValueError("Для этой базы открыт агент или выполняется команда Конфигуратора.")
        if db.execute("SELECT 1 FROM jobs WHERE base_id=? AND status IN ('queued','running','interrupted')",(base_id,)).fetchone():
            raise ValueError("Сначала завершите задания этой базы или проверьте прерванную операцию.")
        if changing_target and db.execute("SELECT 1 FROM schedules WHERE base_id=?",(base_id,)).fetchone():
            raise ValueError("Сначала снимите расписание этой базы.")
        if changing_target and any(base_id in json.loads(row[0])["base_ids"] for row in db.execute("SELECT plan FROM group_schedules")):
            raise ValueError("Сначала исключите базу из группового расписания.")
        if changing_target and db.execute("SELECT 1 FROM pending_config WHERE base_id=?",(base_id,)).fetchone():
            raise ValueError("Сначала примените подготовленную конфигурацию БД или восстановите резервную копию.")

    def save_package(self, db, meta, origin="manual"):
        db.execute("""INSERT INTO packages(id,path,metadata,origin) VALUES(?,?,?,?) ON CONFLICT(path)
                   DO UPDATE SET metadata=excluded.metadata, available=1, origin=CASE WHEN excluded.origin='scan'
                   THEN packages.origin ELSE excluded.origin END""",(uid(),meta["path"],json.dumps(meta,ensure_ascii=False),origin))

    def import_backup(self,data):
        created=now()
        source=Path(clean(data.get("path","")))
        if not source.is_absolute() or source.suffix.lower()!=".dt" or not source.is_file():
            raise ValueError("Укажите полный путь к существующему файлу DT.")
        with self.db() as db:
            base=require(db,"bases",data.get("base_id",""))
            if base["kind"] not in ("file","server"):
                raise ValueError("Для копии DT выберите файловую или серверную базу версии 8.")
            base_id=base["id"]
        job_id,artifact_id=uid(),uid()
        folder=self.root/"jobs"/job_id
        folder.mkdir(parents=True)
        target=folder/"imported.dt"
        try:
            self.report_start(folder,dict(base),None,{"trigger":"import"})
            with job_reports.step(folder,"Копирование и проверка заголовка DT"), source.open("rb") as src,target.open("xb") as dst:
                head=src.read(16)
                if not head.startswith(b"1CIBDmp") or len(head)<16:
                    raise ValueError("Файл не содержит заголовка выгрузки информационной базы 1С.")
                dst.write(head)
                shutil.copyfileobj(src,dst,length=1024*1024)
            with job_reports.step(folder,"Расчёт контрольной суммы сохранённой DT"):
                fingerprint=engine.sha(target)
            job_reports.event(folder,"facts",input_file=source.name,input_sha256=fingerprint)
            self.log(folder,f"Подключена копия {source.name} · {target.stat().st_size} байт · SHA-256 {fingerprint}")
            job_reports.event(folder,"finish")
            with self.db() as db:
                db.execute("BEGIN IMMEDIATE")
                base=require(db,"bases",base_id)
                db.execute("INSERT INTO jobs VALUES(?,?,?,?,?,?,?,?,?)",(job_id,base_id,base["name"],"import_backup",
                           "success",created,now(),"Внешняя копия DT сохранена в каталоге диспетчера.","{}"))
                db.execute("INSERT INTO artifacts VALUES(?,?,?,?,?,?)",(artifact_id,job_id,base_id,source.name,str(target),"dt"))
        except Exception:
            shutil.rmtree(folder)
            raise
        self.write_report(job_id)
        return {"id":artifact_id}

    def selection(self,db,data):
        action = clean(data.get("action",""),32)
        if action not in dict(ACTIONS):
            raise ValueError("Неизвестная операция.")
        base = require(db,"bases",data.get("base_id",""))
        if base["kind"]=="web" or (action=="legacy_zip")!=(base["kind"]=="legacy"):
            raise ValueError("Эта операция недоступна для данного типа базы.")
        if action=="vss_backup" and base["kind"]!="file":
            raise ValueError("Для VSS выберите файловую базу.")
        if action in ("backup","sql_backup"):
            method,profile=sql_profiles.effective(db,base)
            if (action=="sql_backup" or method=="sql") and profile is None:
                raise ValueError(f"Выберите подключение к СУБД в карточке базы «{base['name']}».")
        args = {}
        if action in MUTATIONS and data.get("confirm") is not True:
            raise ValueError("Подтвердите изменение выбранной базы.")
        if action=="revoke_patch" and data.get("extension"):
            extension=clean(data["extension"],128)
            if not re.fullmatch(r"EF_[A-Za-z0-9_]+",extension,re.I):
                raise ValueError("Укажите полное имя исправления EF_…")
            args=dict(extension=extension)
        elif action in ("update","load_cf",*PATCH_ACTIONS):
            package = require(db,"packages",data.get("package_id",""))
            path = Path(package["path"])
            meta = engine.package_info(path)
            if (action in PATCH_ACTIONS) != (meta["kind"]=="CFE"):
                raise ValueError("Тип файла не соответствует выбранной операции.")
            if action=="load_cf" and meta["kind"]!="CF":
                raise ValueError("Для полной загрузки укажите файл CF.")
            if action in PATCH_ACTIONS and not re.fullmatch(r"EF_[A-Za-z0-9_]+",path.stem,re.I):
                raise ValueError("Выберите исправление с именем EF_*.cfe.")
            args = dict(package_id=package["id"], path=str(path), fingerprint=engine.sha(path))
        elif action=="restore":
            entry = require(db,"artifacts",data.get("artifact_id",""))
            if entry["kind"]!="dt" or entry["base_id"]!=base["id"]:
                raise ValueError("Выберите выгрузку DT этой базы.")
            args = dict(artifact_id=entry["id"],path=entry["path"],fingerprint=engine.sha(Path(entry["path"])))
        if action in ("update","commit_config") and data.get("prebackup_id"):
            entry=require(db,"artifacts",data["prebackup_id"])
            if entry["kind"]!="dt" or entry["base_id"]!=base["id"]:
                raise ValueError("Выберите резервную копию DT той же базы.")
            args["prebackup_id"]=entry["id"]
            args["prebackup_fingerprint"]=engine.sha(Path(entry["path"]))
        if "override" in data:
            if action not in (*UPDATE_ACTIONS,"plan_update"):
                raise ValueError("Разовые параметры доступны при обновлении или расчёте маршрута.")
            args["override"]=update_policy.validate(data["override"],"run")
        if action=="plan_update" and data.get("prepare") is True:
            args["prepare"]=True
        if action=="update_latest" and data.get("preview_id"):
            preview=require(db,"jobs",data["preview_id"])
            if (preview["base_id"]!=base["id"] or preview["action"]!="plan_update"
                or not json.loads(preview["args"]).get("prepare") or preview["status"] not in ("success","warning")):
                raise ValueError("Сначала подготовьте план обновления этой базы.")
            if "override" in args:
                raise ValueError("Чтобы изменить условия, подготовьте новый план.")
            args.update(preview_id=preview["id"],override=json.loads(preview["args"]).get("override",{}))
        return base,action,args

    def enqueue(self,db,base,action,args):
        if db.execute("SELECT 1 FROM jobs WHERE base_id=? AND status='interrupted'",(base["id"],)).fetchone():
            raise ValueError("Сначала проверьте прерванное задание этой базы.")
        row_id=uid()
        db.execute("INSERT INTO jobs VALUES(?,?,?,?,?,?,?,?,?)",(row_id,base["id"],base["name"],action,
                   "queued",job_reports.timestamp(),None,"В очереди",json.dumps(args)))
        return row_id

    def post(self, url, data):
        if url in ("/api/servers/check","/api/sql-profiles/check"):
            cluster=url=="/api/servers/check"
            profiles=server_profiles if cluster else sql_profiles
            profile_id=clean(data.get("id",""),64)
            with self.db() as db:
                profile=profiles.find(db,profile_id) if profile_id or "settings" not in data else None
            if "settings" in data:
                if not isinstance(data["settings"],dict):
                    raise ValueError("Укажите параметры подключения.")
                profile=profiles.connection_settings(data["settings"],profile)
            if cluster:
                return {"checks": maintenance.check_cluster_connection(self.default,server_profiles.profile_access(profile))}
            return {"checks": [native_backups.check_connection(sql_profiles.apply({},profile))]}
        if url=="/api/paths":
            return browse_paths(data)
        if url=="/api/backups/import":
            return self.import_backup(data)
        if url=="/api/releases/check":
            return releases.check(data)
        if url=="/api/releases/download":
            rows=releases.download(data,self.root/"downloads")
            with self.db() as db:
                for row in rows:
                    self.save_package(db,row,"download")
            return {"count":len(rows)}
        if url=="/api/platform/catalog":
            return platform_ops.catalog(data)
        if url=="/api/platform/download":
            if not data.get("login"):
                with self.db() as db:
                    saved=update_policy.effective(db,secrets=True)
                data={**data,"login":saved["its_login"],"password":saved["its_password"]}
            return platform_ops.stage(data,self.root/"platform")
        if url=="/api/platform/install":
            if data.get("confirm") is not True:
                raise ValueError("Подтвердите запуск установщика 1С.")
            platform_ops.open_installer(self.root/"platform",clean(data.get("id",""),32))
            return {"ok":True}
        if url=="/api/jobs/review":
            with self.db() as db:
                row=require(db,"jobs",data.get("id",""))
                if row["status"]!="interrupted":
                    raise ValueError("Задание не ожидает проверки.")
                base=dict(require(db,"bases",row["base_id"]))
            folder=self.root/"jobs"/row["id"]
            maxdop=folder/"maxdop-recovery.json"
            ras=folder/"session-recovery.json"
            if maxdop.is_file():
                with self.db() as db:
                    base=sql_profiles.apply(base,sql_profiles.effective(db,base)[1])
                maintenance.restore_maxdop(base,maxdop)
            if ras.is_file():
                with self.db() as db:
                    access=server_profiles.access(db,base)
                maintenance.restore_sessions(base,base["platform"] or self.default,access,ras)
            extensions=folder/"extension-recovery.json"
            if extensions.is_file():
                maintenance.restore_extensions(base,base["platform"] or self.default,extensions)
            folder.mkdir(parents=True,exist_ok=True)
            self.read_job_configuration(row,folder)
        if url in ("/api/discover","/api/packages/download","/api/packages"):
            with self.db() as db:
                source=db.execute("SELECT value FROM settings WHERE key='release_source'").fetchone()[0]
                defaults=update_policy.effective(db)
            if url=="/api/discover":
                roots=maintenance.roots(source,defaults,False)
                if not any(root.is_dir() for root in roots):
                    raise ValueError("Каталог шаблонов недоступен. Проверьте настройки.")
                rows=[]
                seen=set()
                for root in roots:
                    for row in engine.discover(root):
                        key=row["path"].casefold()
                        if key not in seen:
                            seen.add(key)
                            rows.append(row)
            elif url=="/api/packages/download":
                rows=[engine.download(clean(data.get("url","")),self.root/"downloads"/uid())]
            else:
                rows=[engine.package_info(Path(clean(data.get("path",""))))]
            with self.db() as db:
                if url=="/api/discover":
                    db.execute("UPDATE packages SET available=0 WHERE origin='scan'")
                for row in rows:
                    self.save_package(db,row,"scan" if url=="/api/discover" else "manual")
                if url=="/api/packages":
                    package=db.execute("SELECT id FROM packages WHERE path=?",(rows[0]["path"],)).fetchone()
                    return {"count":1,"id":package["id"]}
            return {"count":len(rows)}
        if url in ("/api/jobs","/api/schedules","/api/backups/restore-new"):
            # Reading a multi-gigabyte DT or CFU must not hold SQLite's writer lock.
            with self.db() as db:
                base,action,args=self.selection(db,{**data,"action":"restore"} if url.endswith("/restore-new") else data)
        with self.db() as db:
            db.execute("BEGIN IMMEDIATE")
            if url=="/api/backups/restore-new":
                require(db,"artifacts",args["artifact_id"])
                if dict(base)!=dict(require(db,"bases",base["id"])):
                    raise ValueError("Карточка исходной базы изменилась. Выберите копию заново.")
                target=Path(clean(data.get("connection","")))
                if not target.is_absolute() or target.exists() or not target.parent.is_dir():
                    raise ValueError("Укажите новую папку внутри существующего каталога.")
                new_base=self.save_base(db,dict(name=data.get("name",""),kind="file",connection=str(target),
                                               platform=base["platform"],user=base["user"]))
                db.execute("UPDATE bases SET secret=? WHERE id=?",(base["secret"],new_base))
                return {"id":self.enqueue(db,require(db,"bases",new_base),action,
                                          dict(args,new_target=True,source_base_id=base["id"],trigger="manual"))}
            if url in ("/api/bases","/api/bases/edit"):
                return {"id":self.save_base(db,data,url.endswith("edit"))}
            if url in ("/api/registry/groups","/api/registry/groups/edit"):
                group_id=clean(data.get("id",""),64) if url.endswith("/edit") else ""
                if url.endswith("/edit"):
                    registry.require_group(db,group_id)
                return {"id":registry.save_group(db,clean(data.get("name",""),128),group_id)}
            if url=="/api/registry/groups/remove":
                registry.remove_group(db,clean(data.get("id",""),64))
                return {"ok":True}
            if url=="/api/registry/groups/collapse":
                registry.collapse_group(db,clean(data.get("id",""),64),data.get("collapsed"))
                return {"ok":True}
            if url=="/api/registry/assign":
                registry.assign(db,data.get("base_ids"),clean(data.get("group_id",""),64))
                return {"ok":True}
            if url=="/api/registry/move":
                registry.move(db,data.get("kind"),clean(data.get("id",""),64),data.get("direction"))
                return {"ok":True}
            if url=="/api/registry/sort":
                registry.sort(db,data.get("direction"))
                return {"ok":True}
            if url in ("/api/servers","/api/servers/edit","/api/servers/remove"):
                return self.save_server(db,url,data)
            if url=="/api/backup-policy":
                return self.set_backup_policy(db,data)
            if url in ("/api/sql-profiles","/api/sql-profiles/edit","/api/sql-profiles/remove"):
                return self.manage_sql_profile(db,url,data)
            if url=="/api/update/policy":
                scope=clean(data.get("scope",""),16)
                owner=clean(data.get("owner",""),128)
                if scope=="base":
                    require(db,"bases",owner)
                    self.check_editable(db,owner,changing_target=False)
                elif not ((scope=="global" and not owner) or (scope=="group" and owner)):
                    raise ValueError("Выберите программу, группу или базу для настроек.")
                update_policy.save(db,scope,owner,data.get("values"))
                return {"ok":True}
            if url in ("/api/group-schedules","/api/group-schedules/edit"):
                old=require(db,"group_schedules",data.get("id","")) if url.endswith("/edit") else None
                return {"id":self.save_group_schedule(db,data,old)}
            if url in ("/api/group-schedules/toggle","/api/schedules/toggle"):
                table="group_schedules" if url.startswith("/api/group-") else "schedules"
                row=require(db,table,data.get("id",""))
                enabled=data.get("enabled")
                if type(enabled) is not bool:
                    raise ValueError("Укажите состояние расписания.")
                if bool(row["enabled"])==enabled:
                    return {"ok":True}
                if table=="group_schedules":
                    plan=json.loads(row["plan"])
                    if plan.get("windows"):
                        startup.windows_schedule(row["id"],plan,enabled)
                    clock=plan["time"]
                else:
                    clock=row["time"]
                current=datetime.now()
                last=max(row["last_day"] or "",current.date().isoformat()) if clock<=current.strftime("%H:%M") else row["last_day"]
                db.execute(f"UPDATE {table} SET enabled=?,last_day=? WHERE id=?",(int(enabled),last,row["id"]))
                return {"ok":True}
            if url=="/api/group-schedules/remove":
                row=require(db,"group_schedules",data.get("id",""))
                if row["enabled"] and json.loads(row["plan"]).get("windows"):
                    startup.windows_schedule(row["id"],{},False)
                db.execute("DELETE FROM group_schedules WHERE id=?",(row["id"],))
                return {"ok":True}
            if url=="/api/jobs/requeue":
                item=require(db,"jobs",data.get("id",""))
                if item["status"] not in ("error","warning") or item["action"] not in BATCH_ACTIONS:
                    raise ValueError("Для этого задания задайте параметры повторного запуска вручную.")
                base,action,_=self.selection(db,{**data,"action":item["action"],"base_id":item["base_id"]})
                args=json.loads(item["args"])
                return {"id":self.enqueue(db,base,action,dict(args,trigger="retry",retry_of=item["id"]))}
            if url=="/api/jobs/batch":
                ids=data.get("base_ids")
                if not isinstance(ids,list) or not 1<=len(ids)<=500 or any(not isinstance(i,str) for i in ids) or len(set(ids))!=len(ids):
                    raise ValueError("Выберите от одной до 500 различных баз.")
                if data.get("action") not in BATCH_ACTIONS:
                    raise ValueError("Эта операция недоступна для группового запуска.")
                previews=data.get("preview_ids",{})
                if not isinstance(previews,dict) or (previews and (
                    set(previews)!=set(ids) or data["action"]!="update_latest" or
                    any(not isinstance(value,str) or not value for value in previews.values()))):
                    raise ValueError("Подготовьте план для каждой выбранной базы.")
                jobs=[]
                for base_id in ids:
                    selection={**data,"base_id":base_id}
                    if previews:
                        selection["preview_id"]=previews[base_id]
                    base,action,args=self.selection(db,selection)
                    jobs.append(self.enqueue(db,base,action,dict(args,trigger="batch")))
                self.wake.set()
                return {"ids":jobs,"message":f"Заданий поставлено в очередь: {len(jobs)}."}
            if url=="/api/bases/import-json":
                items=data.get("items")
                if not isinstance(items,list) or not 1<=len(items)<=500:
                    raise ValueError("Ожидается список от 1 до 500 карточек баз.")
                for item in items:
                    if not isinstance(item,dict):
                        raise ValueError("Некорректная запись в файле импорта.")
                    self.save_base(db,item)
                return {"count":len(items)}
            if url=="/api/bases/remove":
                base=require(db,"bases",data.get("id",""))
                self.check_editable(db,base["id"])
                db.execute("DELETE FROM base_configurations WHERE base_id=?",(base["id"],))
                db.execute("DELETE FROM registry_bases WHERE base_id=?",(base["id"],))
                db.execute("DELETE FROM bases WHERE id=?",(base["id"],))
            elif url=="/api/bases/import":
                n=0
                for name,kind,conn in engine.start_list():
                    if db.execute("SELECT 1 FROM bases WHERE connection=?",(conn,)).fetchone():
                        continue
                    try:
                        self.save_base(db,dict(name=name,kind=kind,connection=conn))
                    except ValueError:
                        continue
                    n+=1
                return {"count":n}
            elif url in ("/api/jobs","/api/schedules"):
                if dict(base)!=dict(require(db,"bases",base["id"])):
                    raise ValueError("Карточка базы изменилась во время проверки файла. Обновите страницу.")
                if "artifact_id" in args:
                    require(db,"artifacts",args["artifact_id"])
                if "prebackup_id" in args:
                    require(db,"artifacts",args["prebackup_id"])
                if "package_id" in args:
                    require(db,"packages",args["package_id"])
                if url=="/api/jobs":
                    job_id=self.enqueue(db,base,action,dict(args,trigger="manual"))
                    self.wake.set()
                    return {"id":job_id}
                clock=clean(data.get("time",""),5)
                if (action in NO_SCHEDULE or any(key in args for key in ("prepare","preview_id","prebackup_id"))
                    or args.get("override") or not re.fullmatch(r"(?:[01]\d|2[0-3]):[0-5]\d",clock)):
                    raise ValueError("Выберите разрешённую операцию и время в формате ЧЧ:ММ.")
                current=datetime.now()
                last=current.date().isoformat() if clock<=current.strftime("%H:%M") else ""
                db.execute("INSERT INTO schedules VALUES(?,?,?,?,?,?,?,1)",(uid(),base["id"],action,clock,
                           args.get("package_id"),args.get("fingerprint"),last))
            elif url=="/api/schedules/remove":
                item=require(db,"schedules",data.get("id",""))
                db.execute("DELETE FROM schedules WHERE id=?",(item["id"],))
            elif url=="/api/settings":
                for key in RETENTION:
                    if key not in data:
                        continue
                    count=data[key]
                    if type(count) is not int or not 0<=count<=999:
                        raise ValueError("Количество копий должно быть целым числом от 0 до 999.")
                    db.execute("UPDATE settings SET value=? WHERE key=?",(str(count),key))
                src=clean(data.get("release_source","")) or engine.template_root()
                delivery=clean(data.get("delivery",""))
                if not Path(src).is_absolute() or (delivery and not delivery.startswith("rclone:") and not Path(delivery).is_absolute()):
                    raise ValueError("Используйте абсолютный путь к каталогу или назначение rclone.")
                previous=db.execute("SELECT value FROM settings WHERE key='release_source'").fetchone()[0]
                if Path(previous)!=Path(src):
                    db.execute("UPDATE packages SET available=0 WHERE origin='scan'")
                db.executemany("UPDATE settings SET value=? WHERE key=?",[(src,"release_source"),(delivery,"delivery")])
                if isinstance(data.get("autostart"),bool) and (data["autostart"] or startup.enabled() is not None):
                    startup.set_enabled(data["autostart"])
            elif url=="/api/delivery/retry":
                changed=db.execute("UPDATE deliveries SET due=0,status='pending' WHERE job_id=? AND status='error'",
                                   (clean(data.get("id",""),64),)).rowcount
                if not changed:
                    raise ValueError("Для этого задания нет неудачной доставки.")
            elif url=="/api/jobs/review":
                item=require(db,"jobs",data.get("id",""))
                if item["status"]!="interrupted":
                    raise ValueError("Задание не ожидает проверки.")
                db.execute("UPDATE jobs SET status='reviewed',message=? WHERE id=?",
                           ("Состояние базы проверено пользователем. Автоматического повтора не было.",item["id"]))
            else:
                raise ValueError("Неизвестная операция.")
        if url=="/api/jobs/review":
            self.write_report(item["id"])
        return {"ok":True}

    def remember_configuration(self,base_id,metadata,folder=None):
        with self.db() as db:
            db.execute("""INSERT INTO base_configurations(base_id,name,version,checked_at) VALUES (?,?,?,?)
                          ON CONFLICT(base_id) DO UPDATE SET name=excluded.name,version=excluded.version,checked_at=excluded.checked_at""",
                       (base_id,metadata["Name"],metadata["Version"],time.time()))
        if folder is not None:
            job_reports.event(folder,"facts",configuration=metadata["Name"],applied_version=metadata["Version"],
                              supplier=metadata["Vendor"])

    def read_job_configuration(self,job,folder,*,since=None,verify=False,timeout=15):
        with self.db() as db:
            base=dict(require(db,"bases",job["base_id"]))
            cached=db.execute("SELECT checked_at FROM base_configurations WHERE base_id=?",(base["id"],)).fetchone()
        if base["kind"] not in ("file","server") or (since is not None and cached and cached["checked_at"]>=since):
            return None
        platform=base["platform"] or self.default
        try:
            if not platform or not Path(platform).is_file():
                raise ValueError("Платформа 1С не найдена.")
            if base["kind"]=="file" and not (Path(base["connection"])/"1Cv8.1CD").is_file():
                raise ValueError("Файл 1Cv8.1CD не найден.")
            metadata=engine.applied_configuration(base,platform,folder,"verify-transition" if verify else "read-applied",
                                                  timeout=None if verify else timeout)
        except (OSError,ValueError,TimeoutExpired) as exc:
            if verify:
                raise
            self.log(folder,f"Не удалось прочитать конфигурацию БД и версию: {exc}")
            job_reports.event(folder,"facts",configuration_error=str(exc))
            return None
        self.remember_configuration(base["id"],metadata,folder)
        return metadata

    def forget_configuration(self,base_id):
        with self.db() as db:
            db.execute("DELETE FROM base_configurations WHERE base_id=?",(base_id,))

    def refresh_configuration(self):
        checked_at=time.time()
        with self.db() as db:
            db.execute("BEGIN IMMEDIATE")
            base=db.execute("""SELECT b.* FROM bases b LEFT JOIN base_configurations c ON c.base_id=b.id
                               WHERE b.kind IN ('file','server')
                                 AND (b.platform<>'' OR ?<>'')
                                 AND COALESCE(c.checked_at,0)<?
                                 AND NOT EXISTS (SELECT 1 FROM jobs j WHERE j.base_id=b.id AND j.status='interrupted')
                                 AND NOT EXISTS (SELECT 1 FROM designer_reservations d WHERE d.base_id=b.id)
                               ORDER BY COALESCE(c.checked_at,0),b.rowid LIMIT 1""",
                            (self.default or "",checked_at-CONFIGURATION_REFRESH_INTERVAL)).fetchone()
            if base is None:
                return False
            db.execute("INSERT INTO designer_reservations VALUES (?)",(base["id"],))
            db.execute("""INSERT INTO base_configurations(base_id,checked_at) VALUES (?,?)
                          ON CONFLICT(base_id) DO UPDATE SET checked_at=excluded.checked_at""",(base["id"],checked_at))
        try:
            if base["kind"]=="file" and not (Path(base["connection"])/"1Cv8.1CD").is_file():
                return True
            with tempfile.TemporaryDirectory(prefix="dispatcher-config-",dir=self.root) as temp:
                metadata=engine.applied_configuration(dict(base),base["platform"] or self.default,Path(temp),"configuration",timeout=15)
            with self.db() as db:
                db.execute("UPDATE base_configurations SET name=?,version=? WHERE base_id=? AND checked_at=?",
                           (metadata["Name"],metadata["Version"],base["id"],checked_at))
        except (OSError,ValueError,TimeoutExpired):
            return True
        finally:
            self.designer.release(base["id"])
        return True

    def record(self,job,path,kind):
        with self.db() as db:
            db.execute("INSERT INTO artifacts VALUES(?,?,?,?,?,?)",
                       (uid(),job["id"],job["base_id"],path.name,str(path),kind))
        try:
            size=f" · {path.stat().st_size:,} байт".replace(","," ")
        except OSError:
            size=""
        self.log(self.root/"jobs"/job["id"],f"Сохранён файл {path.name} · {kind.upper()}{size}")

    def log(self,folder,text):
        job_reports.log(folder,text)

    def report_start(self,folder,base,platform,args):
        location=base["connection"]
        if base["kind"]=="web":
            address=urlsplit(location)
            location=f"{address.scheme}://{address.netloc}"
        job_reports.event(folder,"start",base_kind=base["kind"],location=location,
                          platform=platform,trigger=args.get("trigger"),schedule=args.get("schedule_name"))
        facts={label:args[key] for key,label in (("fingerprint","input_sha256"),("prebackup_fingerprint","prebackup_sha256"),
                                                ("extension","extension"),("source_version","source_version"))
               if key in args}
        if "path" in args:
            facts["input_file"]=Path(args["path"]).name
        if facts:
            job_reports.event(folder,"facts",**facts)

    def available_packages(self,roots, *, scoped=False, allow_test=False, include_downloads=False, allow_empty=False):
        unique={}
        for root in roots:
            for package in engine.discover(root):
                unique[package["path"].casefold()]=package
        rows=list(unique.values())
        with self.db() as db:
            testing={r["path"].casefold() for r in db.execute("SELECT path FROM packages WHERE origin='test'")}
            if not allow_test:
                rows=[r for r in rows if r["path"].casefold() not in testing]
            for row in rows:
                self.save_package(db,row,"scan")
            known={r["path"].casefold() for r in rows}
            paths=[r["path"] for r in db.execute("SELECT path,origin FROM packages WHERE origin<>'scan'") if
                   (allow_test or r["origin"]!="test") and
                   (not scoped or (include_downloads and r["origin"]=="download") or
                    any(Path(r["path"]).is_relative_to(root) for root in roots))]
        for path in paths:
            if path.casefold() not in known:
                try:
                    rows.append(engine.package_info(Path(path)))
                except (ValueError,OSError):
                    continue
        if not allow_empty and not rows and not any(root.is_dir() for root in roots):
            raise ValueError("Каталог шаблонов недоступен и в диспетчере нет доступных пакетов.")
        return rows

    def run_chain(self,job,base,folder,route,meta,policy,override):
        steps=0
        for index,selected in enumerate(route):
            if policy["deadline"] and datetime.now()>=datetime.fromisoformat(policy["deadline"]):
                return "warning",f"Достигнуто время остановки. Подтверждено переходов: {steps}."
            target=selected["version"]
            stamp=engine.sha(Path(selected["path"]))
            if selected.get("approved_sha") and stamp!=selected["approved_sha"]:
                raise ValueError("Файл подтверждённого плана изменился. Подготовьте новый план.")
            with self.db() as db:
                package=db.execute("SELECT id FROM packages WHERE path=?",(selected["path"],)).fetchone()
                if package is None:
                    raise ValueError("Пакет из плана больше не зарегистрирован.")
                args=dict(path=selected["path"],package_id=package[0],fingerprint=stamp,parent_id=job["id"],override=override,
                          trigger="chain",source_version=meta["Version"],target_version=target,
                          last_step=index==len(route)-1)
                if selected.get("approved_sha"):
                    effective={**policy,**override}
                    args["approved_context"]=self.plan_context(base,base["platform"] or self.default,meta,effective,
                                                               update_ceiling(base,effective))
                child_id=self.enqueue(db,base,"update",args)
                db.execute("UPDATE jobs SET status='running',message='Выполняется шаг цепочки' WHERE id=?",(child_id,))
                child=dict(require(db,"jobs",child_id))
            self.log(folder,f"Переход {meta['Version']} → {target} · задание {child_id}")
            status,message,verified=self.run_job(child,target_version=target)
            if status!="success":
                return status,f"Подтверждено переходов: {steps}. Цепочка остановлена на {target}. {message}"
            meta=verified
            steps+=1
        return "success",f"Подтверждено переходов: {steps}. Версия конфигурации {meta['Version']}."

    def latest_route(self,folder,rows,meta,platform,policy,maximum):
        target=""
        reason=""
        lookup_failed=False
        if policy["search_online"]:
            try:
                with job_reports.step(folder,"Поиск актуального релиза",method="Каталог 1С:ИТС") as step:
                    update=releases.latest(releases.configuration_profile(meta,platform,policy))
                    offered=update.get("configurationVersion") or ""
                    if offered and (not isinstance(offered,str) or not engine.within_limit(offered,offered)):
                        raise ValueError("Каталог вернул некорректный номер релиза.")
                    target=offered
                    step["output"]=target or "Каталог не предложил релиз."
            except releases.CATALOG_ERRORS as exc:
                reason=f"Поиск в ИТС недоступен. Используются локальные пакеты. {exc}"
                lookup_failed=True
            if not reason and not target:
                reason="ИТС не предложил релиз. Используются локальные пакеты."
        else:
            reason="Поиск в ИТС отключён. Используются локальные пакеты."

        current=meta["Version"]
        limit=maximum
        if target:
            job_reports.event(folder,"facts",its_target=target)
            if engine.within_limit(target,current):
                return [],target,"",False
            if not limit or engine.within_limit(target,limit):
                limit=target
        local=self.eligible_releases(rows,meta,platform,folder,policy,limit)
        options=dict(sequential=policy["route"]=="sequential",cf_route=policy["cf_route"],enforce_platform=False,
                     package_priority=policy["package_priority"])
        route=engine.release_chain(local,meta,platform,**options)
        reached=route[-1]["version"] if route else current
        if target and not engine.within_limit(limit,reached):
            download_errors=[]
            try:
                with job_reports.step(folder,"Загрузка отсутствующих пакетов",method="Каталог 1С:ИТС") as step:
                    download_dir=Path(policy["download_dir"]) if policy["download_dir"] else self.root/"downloads"
                    downloaded=releases.download_release(update,policy["its_login"],policy["its_password"],download_dir,
                        local=local,covered={row["version"] for row in route},maximum=limit,on_error=download_errors.append)
                    if download_errors:
                        step.update(status="warning",output="\n".join(download_errors))
                        reason="Не удалось получить все пакеты ИТС. Используются доступные файлы обновлений."
            except releases.CATALOG_ERRORS as exc:
                reason=f"Загрузка из ИТС недоступна. Используются локальные пакеты. {exc}"
            else:
                with self.db() as db:
                    for row in downloaded:
                        self.save_package(db,row,"download")
                        self.log(folder,f"Скачан {row['kind']} {row['version']} · {row['path']}")
                job_reports.event(folder,"facts",registered_count=len(downloaded))
                if downloaded:
                    allowed=self.eligible_releases([*local,*downloaded],meta,platform,folder,policy,limit)
                    route=engine.release_chain(allowed,meta,platform,new_paths={row["path"] for row in downloaded},**options)
        if policy["max_steps"]:
            route=route[:policy["max_steps"]]
        return route,target,reason,lookup_failed

    def finish_latest(self,job,base,folder,route,meta,policy,override,target,reason,lookup_failed):
        current=meta["Version"]
        if target and engine.within_limit(target,current):
            return "success",f"Установлена версия {current}. Релиз по данным ИТС — {target}."
        if reason:
            self.log(folder,reason)
            override={**override,"patch_online":False}
        planned=route[-1]["version"] if route else current
        job_reports.event(folder,"facts",route=" → ".join([current,*(row["version"] for row in route)]))
        result=""
        if target and planned!=target:
            result=f"Целевой релиз ИТС {target} за этот запуск недостижим. "
        if route:
            status,message=self.run_chain(job,base,folder,route,meta,policy,override)
            if status=="success" and result:
                status="warning"
        else:
            status="warning" if result or lookup_failed else "success"
            message=f"Нет допустимых переходов. Установлена версия {current}."
        return status," ".join(part for part in (result.strip(),message,reason) if part)

    def run_latest(self,job,base,platform,folder,rows,meta,policy,override,maximum):
        route,target,reason,lookup_failed=self.latest_route(folder,rows,meta,platform,policy,maximum)
        return self.finish_latest(job,base,folder,route,meta,policy,override,target,reason,lookup_failed)

    @staticmethod
    def plan_context(base,platform,meta,policy,maximum):
        settings={key:policy[key] for key,field in update_policy.DEFINITIONS.items()
                  if field["kind"]!="secret" and key in policy}
        if "server_1c" in policy:
            settings["server_1c"]={key:value for key,value in policy["server_1c"].items() if key!="password"}
        context=(base["kind"],base["connection"],base["user"],base["run_bsp"],base["after_update_backup"],
                 platform,meta,maximum,settings)
        return hashlib.sha256(json.dumps(context,sort_keys=True).encode()).hexdigest()

    def prepare_latest(self,folder,rows,base,platform,meta,policy,maximum):
        route,target,reason,lookup_failed=self.latest_route(folder,rows,meta,platform,policy,maximum)
        steps=[dict(version=row["version"],path=row["path"],approved_sha=engine.sha(Path(row["path"])),
                    platform=maintenance.required_platform(row,policy)) for row in route]
        summary=dict(current=meta["Version"],target=target,route=[step["version"] for step in steps],
                     source=reason or "Целевой релиз по данным 1С:ИТС.",
                     platform=Path(platform).parent.parent.name,
                     requirements=list(dict.fromkeys(step["platform"] for step in steps if step["platform"])),
                     bsp=policy["bsp_mode"] not in ("none","inherit") or (policy["bsp_mode"]=="inherit" and bool(base["run_bsp"])))
        plan=dict(context=self.plan_context(base,platform,meta,policy,maximum),steps=steps,target=target,
                  reason=reason,lookup_failed=lookup_failed)
        (folder/"update-plan.json").write_text(json.dumps(plan,ensure_ascii=False),encoding="utf-8")
        job_reports.event(folder,"facts",update_preview=summary)
        if steps:
            return "success","План готов. Изменения в базу не вносились."
        status="warning" if lookup_failed or target and not engine.within_limit(target,meta["Version"]) else "success"
        return status,"Нет доступных переходов для текущей версии."

    def apply_prepared(self,job,base,folder,platform,meta,policy,override,maximum,preview_id):
        try:
            plan=json.loads((self.root/"jobs"/preview_id/"update-plan.json").read_text(encoding="utf-8"))
        except (OSError,ValueError) as exc:
            raise ValueError("План недоступен. Подготовьте новый план обновления.") from exc
        if plan["context"]!=self.plan_context(base,platform,meta,policy,maximum):
            raise ValueError("Версия базы или настройки изменились. Подготовьте новый план обновления.")
        for step in plan["steps"]:
            path=Path(step["path"])
            if not path.is_file() or engine.sha(path)!=step["approved_sha"]:
                raise ValueError("Файл подтверждённого плана изменился. Подготовьте новый план.")
            package=engine.package_info(path)
            if package["version"]!=step["version"] or maintenance.required_platform(package,policy)!=step["platform"]:
                raise ValueError("Сведения о поставке изменились. Подготовьте новый план.")
        if not plan["steps"]:
            raise ValueError("В подтверждённом плане нет переходов.")
        return self.finish_latest(job,base,folder,plan["steps"],meta,policy,override,plan["target"],
                                  plan["reason"],plan["lookup_failed"])

    def eligible_releases(self,rows,meta,platform,folder,policy,maximum):
        log=lambda message:self.log(folder,message)
        catalog_count=len(rows)
        rows=[row for row in rows if row["product"].casefold()==meta["Name"].casefold()
              and (not row["vendor"] or row["vendor"].casefold()==meta["Vendor"].casefold())]
        job_reports.event(folder,"facts",configuration=meta["Name"],applied_version=meta["Version"],
                          supplier=meta["Vendor"],catalog_count=catalog_count,product_count=len(rows),max_version=maximum)
        allowed=[]
        for candidate in rows:
            if maximum and not engine.within_limit(candidate["version"],maximum):
                continue
            try:
                maintenance.check_platform(candidate,policy,platform,log)
            except ValueError as exc:
                log(f"Пропущен {candidate['name']}: {exc}")
                continue
            allowed.append(candidate)
        allowed=maintenance.unique_packages(allowed)
        job_reports.event(folder,"facts",eligible_count=len(allowed))
        return allowed

    def execute(self,job):
        folder=self.root/"jobs"/job["id"]
        folder.mkdir(parents=True,exist_ok=True)
        with self.db() as db:
            base=dict(require(db,"bases",job["base_id"]))
            args=json.loads(job["args"])
            platform=(base["platform"] or self.default) if base["kind"] in ("file","server") else ""
            self.report_start(folder,base,platform,args)
            settings=dict(db.execute("SELECT key,value FROM settings"))
            override=args.get("override",{})
            policy=update_policy.effective(db,base,override,secrets=True)
            backup_method,sql_profile=sql_profiles.effective(db,base)
            native_backup=job["action"]=="sql_backup" or (job["action"]=="backup" and backup_method=="sql")
            base=sql_profiles.apply(base,sql_profile)
            if (base["kind"]=="server" and policy["session_mode"]!="platform"
                and (job["action"] in MUTATIONS or job["action"]=="auto_update" or args.get("prepare"))):
                policy["server_1c"]=server_profiles.access(db,base)
            if native_backup and sql_profile is not None and not base["sql_database"]:
                backup_access=server_profiles.access(db,base)
            else:
                backup_access=None
            scoped=("source_dirs" in update_policy.settings(db,"base",base["id"]) or
                    "source_dirs" in update_policy.settings(db,"group",base["update_group"]))
            pending=db.execute("SELECT applied,job_id FROM pending_config WHERE base_id=?",(base["id"],)).fetchone()
        action=job["action"]
        maximum=update_ceiling(base,policy)
        self.log(folder,f"{LABELS[action]} · {base['name']}")
        if action=="launch":
            return "error","Операция открытия базы больше недоступна."
        if args.get("path"):
            self.log(folder,f"Входной файл {Path(args['path']).name} · ожидаемый SHA-256 {args['fingerprint']}")
        if pending and action in (*UPDATE_ACTIONS,"find","plan_update","inspect") and action!="commit_config":
            if not engine.pending_changes(base,platform,folder,"review-current-state"):
                with self.db() as db:
                    db.execute("DELETE FROM pending_config WHERE base_id=?",(base["id"],))
                pending=None
                self.log(folder,"Платформа подтвердила, что подготовленные изменения уже применены к БД.")
        if pending and action in (*UPDATE_ACTIONS,"maintain_patches","refresh_extensions","apply_patch") and action!="commit_config":
            raise ValueError("Сначала примените подготовленную конфигурацию БД или восстановите резервную копию.")
        if action=="legacy_zip":
            with job_reports.step(folder,"Архивирование и проверка копии базы 7.7",method="ZIP"):
                dump=legacy.archive(Path(base["connection"]),folder)
            self.record(job,dump,"zip")
            if settings["delivery"]:
                self.queue_delivery(job,dump,settings["delivery"])
            return "success","Создан и проверен архив файловой базы 7.7."
        if action in (*UPDATE_ACTIONS,"apply_patch","maintain_patches","refresh_extensions") or args.get("prepare"):
            if policy["paused"] or (policy["paused_to"] and datetime.now()<datetime.fromisoformat(policy["paused_to"])):
                return "warning","Обновление приостановлено в настройках базы."
            if base["pause_until"] and base["pause_until"]>=date.today().isoformat():
                return "warning","Обновление приостановлено в карточке базы по "+base["pause_until"]+" включительно."
        if native_backup or action=="vss_backup":
            if native_backup and sql_profile is None:
                raise ValueError("Выберите подключение к СУБД в карточке базы.")
            if backup_access is not None:
                with job_reports.step(folder,"Определение имени базы в СУБД"):
                    base["sql_database"]=maintenance.registered_database(base,platform,backup_access)
            method={"mssql":"Microsoft SQL Server","postgres":"PostgreSQL"}.get(base["sql_kind"],"СУБД") if native_backup else "VSS"
            with job_reports.step(folder,"Создание и проверка резервной копии",method=method):
                dump=(native_backups.database_backup if native_backup else native_backups.shadow_backup)(base,folder)
            self.record(job,dump,dump.suffix[1:])
            if settings["delivery"]:
                self.queue_delivery(job,dump,settings["delivery"])
            return "success","Создан и проверен "+dump.name
        if action in ("download_updates","download_test"):
            return self.download_releases(action,base,platform,folder,policy)
        if action=="update_latest" and args.get("preview_id"):
            meta=engine.applied_configuration(base,platform,folder,"current-configuration")
            return self.apply_prepared(job,base,folder,platform,meta,policy,override,maximum,args["preview_id"])
        if action in ("find","auto_update","update_chain","plan_update","update_latest"):
            roots=maintenance.roots(settings["release_source"],policy,scoped)
            if policy["allow_test"] and policy["test_source_dir"]:
                roots.append(Path(policy["test_source_dir"]))
            with job_reports.step(folder,"Чтение каталогов обновлений") as step:
                step["output"]="\n".join(map(str,roots))
                rows=self.available_packages(roots,scoped=scoped,allow_test=policy["allow_test"],
                                             include_downloads=action=="update_latest" or args.get("prepare"),
                                             allow_empty=action=="update_latest" or args.get("prepare"))
            if not policy["allow_test"] and policy["test_source_dir"]:
                test_root=Path(policy["test_source_dir"]).resolve()
                rows=[row for row in rows if not Path(row["path"]).is_relative_to(test_root)]
            meta=json.loads(pending["applied"]) if pending else engine.applied_configuration(base,platform,folder,"current-configuration")
            self.remember_configuration(base["id"],meta,folder)
            if pending:
                self.log(folder,"Маршрут рассчитан от последней применённой конфигурации БД. Сначала завершите подготовленный переход.")
            self.log(folder,f"Конфигурация: {meta['Name']} {meta['Version']} ({meta['Vendor']})")
            if args.get("prepare"):
                if pending:
                    raise ValueError("Сначала примените подготовленную конфигурацию БД или восстановите резервную копию.")
                return self.prepare_latest(folder,rows,base,platform,meta,policy,maximum)
            if action=="update_latest":
                return self.run_latest(job,base,platform,folder,rows,meta,policy,override,maximum)
            allowed=self.eligible_releases(rows,meta,platform,folder,policy,maximum)
            features=dict(cf_route=policy["cf_route"],enforce_platform=False,package_priority=policy["package_priority"])
            if action in ("update_chain","plan_update"):
                route=engine.release_chain(allowed,meta,platform,sequential=policy["route"]=="sequential",**features)
                if policy["max_steps"]:
                    route=route[:policy["max_steps"]]
                job_reports.event(folder,"facts",route=" → ".join([meta["Version"],*(r["version"] for r in route)]))
                if action=="plan_update":
                    for candidate in route:
                        log(candidate["version"]+" · "+candidate["path"])
                    return "success","Маршрут: "+" → ".join([meta["Version"],*(r["version"] for r in route)])
                return self.run_chain(job,base,folder,route,meta,policy,override)
            options=engine.compatible(allowed,meta,platform,**features)
            job_reports.event(folder,"facts",compatible_count=len(options))
            for candidate in options:
                self.log(folder,f"Допустимый переход на {candidate['version']} · {candidate['path']}")
            if not options:
                return "success","В каталоге нет более нового CFU с подтверждённым переходом для этой версии."
            if action=="find":
                return "success",f"Подходящих пакетов: {len(options)}. Доступен переход на {options[0]['version']}."
            preferred=options[0]
            if sum(option["version"]==preferred["version"] and option["kind"]==preferred["kind"] for option in options)>1:
                raise ValueError("Найдено несколько файлов одного релиза. Выберите пакет вручную.")
            action="update"
            args.update(path=preferred["path"],fingerprint=engine.sha(Path(preferred["path"])))
            job_reports.event(folder,"facts",input_sha256=args["fingerprint"],source_version=meta["Version"])
            self.log(folder,f"Выбран релиз {preferred['version']}")
        if not platform or not Path(platform).is_file():
            raise ValueError("Платформа 1С не найдена.")
        self.log(folder,"Платформа "+platform)
        if action=="check":
            if base["kind"]=="file" and not (Path(base["connection"])/"1Cv8.1CD").is_file():
                raise ValueError("Файл 1Cv8.1CD в каталоге базы не найден.")
            if engine.try_com(base,platform,folder,"check-connection","ping",timeout=CHECK_TIMEOUT) is True:
                return "success","COM подключился к базе с сохранёнными параметрами."
            engine.designer(base,platform,["/DumpDBCfgList","-AllExtensions"],folder,"check-connection")
            return "success","Конфигуратор подключился к базе с сохранёнными параметрами."
        if action=="inspect":
            meta=engine.try_com(base,platform,folder,"inspect-applied","metadata",include_pending=True)
            if meta is None:
                main=engine.configuration_from_files(base,platform,folder,"inspect")
                meta=json.loads(pending["applied"]) if pending else engine.applied_configuration(base,platform,folder,"inspect-applied")
                changed=bool(pending) or meta!=main
            else:
                main=None
                changed=meta.pop("Changed")
            self.remember_configuration(base["id"],meta,folder)
            warnings=[]
            if changed:
                try:
                    main=main or engine.configuration_from_files(base,platform,folder,"inspect-main")
                    job_reports.event(folder,"facts",main_version=main["Version"])
                    self.log(folder,f"Версия основной конфигурации {main['Version']} ожидает применения к БД.")
                except ValueError as exc:
                    warnings.append("Основная конфигурация ожидает применения, её версию прочитать не удалось.")
                    self.log(folder,str(exc))
            try:
                names,extensions=maintenance.extension_inventory(base,platform,folder)
                job_reports.event(folder,"facts",extensions_count=len(names))
                self.log(folder,extensions or "Платформа не перечислила расширений.")
            except ValueError as exc:
                warnings.append("Не удалось прочитать список расширений.")
                self.log(folder,str(exc))
            message=f"{meta['Name']} · {meta['Version']} · {meta['Vendor']}"
            return ("warning",message+". "+" ".join(warnings)) if warnings else ("success",message)
        if action=="verify_db":
            maintenance.check_database(base,platform,folder,"refs","verify-database")
            return "success","Штатная проверка логической и ссылочной целостности завершилась."
        tag="before-change" if action in MUTATIONS else "backup"
        if action in MUTATIONS and "path" in args:
            with job_reports.step(folder,"Проверка контрольной суммы входного файла",method="SHA-256"):
                if engine.sha(Path(args["path"]))!=args["fingerprint"]:
                    raise ValueError("Содержимое выбранного файла изменилось. Создайте новое задание.")
        can_bsp=True
        if action in ("update","load_cf"):
            package=engine.package_info(Path(args["path"]))
            job_reports.event(folder,"facts",package=package["name"],package_kind=package["kind"],
                              target_version=package["version"],max_version=maximum)
            if maximum and not engine.within_limit(package["version"],maximum):
                raise ValueError("Версия пакета неизвестна или выше установленного предела.")
            can_bsp=maintenance.check_platform(package,policy,platform,lambda message:self.log(folder,message))
        if action=="restore" and args.get("new_target") and Path(base["connection"]).exists():
            raise ValueError("Папка для новой базы уже существует. Выберите другой путь.")
        if action=="restore" and base["kind"]=="file" and not Path(base["connection"]).exists():
            with engine.staged_input(Path(args["path"]),args["fingerprint"],folder) as source:
                self.forget_configuration(base["id"])
                engine.restore_new(base,platform,source,folder)
            return "success","Новая файловая база создана и восстановлена из DT."
        if args.get("approved_context"):
            applied=engine.applied_configuration(base,platform,folder,"before-version")
            if args["approved_context"]!=self.plan_context(base,platform,applied,policy,maximum):
                raise ValueError("Версия базы или настройки изменились. Подготовьте новый план обновления.")
        if action=="update" and Path(args["path"]).suffix.lower()==".cfu":
            if package["from_versions"]:
                meta=applied if args.get("approved_context") else engine.applied_configuration(base,platform,folder,"before-version")
                job_reports.event(folder,"facts",source_version=meta["Version"],configuration=meta["Name"],supplier=meta["Vendor"])
                if meta["Version"] not in package["from_versions"]:
                    raise ValueError(f"Версия базы {meta['Version']} отсутствует в списке переходов поставки.")
                if package["product"] and meta["Name"].casefold()!=package["product"].casefold():
                    raise ValueError("Конфигурация базы отличается от указанной в манифесте поставки.")
        if action in ("update","load_cf","update_repository","update_rib","commit_config"):
            return self.apply_release(job,base,platform,folder,policy,action,args,settings["delivery"],can_bsp)
        self.log(folder,"Начата выгрузка "+("конфигурации" if action=="export_cf" else "базы"))
        dump=engine.make_dump(base,platform,folder,tag, "cf" if action=="export_cf" else "dt")
        self.record(job,dump,dump.suffix[1:])
        deliverable=dump
        if action=="backup_zip":
            with job_reports.step(folder,"Сжатие выгрузки и проверка архива",method="ZIP"):
                deliverable=engine.compress_dump(dump)
            self.record(job,deliverable,"zip")
        if settings["delivery"]:
            self.queue_delivery(job,deliverable,settings["delivery"])
            self.log(folder,"Копия поставлена в очередь доставки.")
        if action in ("maintain_patches","refresh_extensions"):
            if action=="maintain_patches":
                self.maintain_patches(base,platform,folder,policy)
            else:
                self.refresh_extensions(base,platform,folder,policy)
            summary="Настроенные действия выполнены."
        elif action=="restore":
            self.log(folder,"Восстановление из выбранной выгрузки")
            with engine.staged_input(Path(args["path"]),args["fingerprint"],folder) as source:
                self.forget_configuration(base["id"])
                engine.designer(base,platform,["/RestoreIB",source],folder,"restore")
            with self.db() as db:
                db.execute("DELETE FROM pending_config WHERE base_id=?",(base["id"],))
            summary="База восстановлена из DT."
        elif action in PATCH_ACTIONS:
            extension=args.get("extension") or Path(args["path"]).stem
            if not re.fullmatch(r"EF_[A-Za-z0-9_]+",extension,re.I):
                raise ValueError("Неизвестное имя исправления.")
            if action=="apply_patch":
                maintenance.extension_update(base,platform,folder,Path(args["path"]),extension,"apply-extension",
                                             fingerprint=args["fingerprint"])
                summary=f"Установлено исправление {extension}."
            else:
                maintenance.extension_remove(base,platform,folder,extension,"remove-extension")
                summary=f"Удалено исправление {extension}."
        else:
            summary=f"Создан {deliverable.name}."
        return "success",summary

    def download_releases(self,action,base,platform,folder,policy):
        if action=="download_test":
            directory=Path(policy["test_source_dir"])
            if not policy["test_source_dir"] or not directory.is_dir():
                raise ValueError("Укажите отдельную папку ознакомительных поставок.")
            rows=[r for r in engine.discover(directory) if r["kind"] in ("CF","CFU")]
            if policy["test_min_version"]:
                rows=[r for r in rows if r["version"] and engine.within_limit(policy["test_min_version"],r["version"])]
            for row in rows:
                row["channel"]="test"
            origin="test"
        else:
            if not policy["search_online"]:
                raise ValueError("Поиск на сайте 1С отключён.")
            data=engine.applied_configuration(base,platform,folder,"download-version")
            self.remember_configuration(base["id"],data,folder)
            profile=dict(**releases.configuration_profile(data,platform,policy),login=policy["its_login"],password=policy["its_password"])
            with job_reports.step(folder,"Поиск и загрузка поставок",method="Каталог 1С:ИТС"):
                rows=releases.download(profile,Path(policy["download_dir"]) if policy["download_dir"] else self.root/"downloads")
            origin="download"
        with self.db() as db:
            for row in rows:
                self.save_package(db,row,origin)
                self.log(folder,f"{row['kind']} · {row['version']} · {row['path']}")
        job_reports.event(folder,"facts",registered_count=len(rows))
        return "success",f"Поставок зарегистрировано: {len(rows)}."

    def maintain_patches(self,base,platform,folder,policy):
        if not (policy["patch_revoke"] or policy["patch_apply"] or policy["patch_online"]):
            raise ValueError("Включите обслуживание EF и укажите источник в настройках обновления.")
        data=engine.applied_configuration(base,platform,folder,"patch-version")
        self.remember_configuration(base["id"],data,folder)
        if policy["patch_revoke"] or policy["patch_apply"]:
            if not policy["patch_dir"]:
                raise ValueError("Укажите папку исправлений EF.")
            maintenance.local_patches(base,platform,folder,policy,data["Name"],data["Version"],
                                      lambda msg:self.log(folder,msg))
        if policy["patch_online"]:
            self.online_patches(base,platform,folder,policy,data)

    def online_patches(self,base,platform,folder,policy,data):
        names={name.casefold():name for name in maintenance.extensions(base,platform,folder)}
        product,version=releases.catalog_product(data["Name"]),data["Version"]
        releases.profile(dict(product=product,version=version,platform=Path(platform).parent.parent.name))
        with self.db() as db:
            known=[r["ueid"] for r in db.execute("SELECT name,ueid FROM patch_ids WHERE base_id=?",(base["id"],))
                   if r["name"].casefold() in names]
        items=releases.patch_info(product,version,known)
        needed=[]
        for item in items:
            name=item.get("name","")
            if not re.fullmatch(r"EF_[A-Za-z0-9_]+",name,re.I):
                continue
            known_name=names.get(name.casefold())
            if item.get("status")=="revocation" and known_name:
                maintenance.extension_remove(base,platform,folder,known_name,"online-revoke-"+known_name)
                self.log(folder,"Снят отозванный патч "+known_name)
            elif item.get("status")=="publish" and not known_name and any(
                row.get("programName")==product and row.get("versionNumber")==version for row in (item.get("applyToVersion") or [])
            ):
                needed.append(item)
        for name,path in releases.download_patches(needed,policy["its_login"],policy["its_password"],folder):
            maintenance.extension_update(base,platform,folder,path,name,"online-"+name)
            match=next(i for i in needed if i["name"]==name)
            with self.db() as db:
                db.execute("INSERT OR REPLACE INTO patch_ids VALUES (?,?,?)",(base["id"],name,match["ueid"]))
            self.log(folder,"Установлен патч 1С "+name)

    def save_group_schedule(self,db,data,old=None):
        name=clean(data.get("name",""),150)
        clock=clean(data.get("time",""),5)
        bases,actions,days=(data.get(key) for key in ("base_ids","actions","days"))
        repeats=data.get("retries",0)
        if not name or not re.fullmatch(r"(?:[01]\d|2[0-3]):[0-5]\d",clock):
            raise ValueError("Укажите название и время группового расписания.")
        if type(repeats) is not int or not 0<=repeats<=3:
            raise ValueError("Укажите число повторов от 0 до 3.")
        if not isinstance(bases,list) or not 1<=len(bases)<=500 or any(not isinstance(i,str) for i in bases):
            raise ValueError("Выберите от одной до 500 баз.")
        if not isinstance(days,list) or not days or any(type(day) is not int or not 0<=day<=6 for day in days):
            raise ValueError("Выберите дни недели.")
        if not isinstance(actions,list) or not actions or any(action not in BATCH_ACTIONS for action in actions):
            raise ValueError("Выберите доступные групповые операции.")
        for base_id in set(bases):
            for action in set(actions):
                self.selection(db,{**data,"action":action,"base_id":base_id})
        plan=dict(base_ids=list(dict.fromkeys(bases)),actions=list(dict.fromkeys(actions)),days=sorted(set(days)),
                  time=clock,retries=repeats)
        item=old["id"] if old else uid()
        enabled=bool(old["enabled"]) if old else True
        previous=json.loads(old["plan"]) if old else {}
        if data.get("windows") is True:
            if self.root!=(Path(os.environ["LOCALAPPDATA"])/"Dispatcher1C").resolve():
                raise ValueError("Планировщик Windows доступен для рабочего профиля диспетчера.")
            if data.get("confirm_windows") is not True:
                raise ValueError("Подтвердите создание задания в Планировщике Windows.")
            plan["windows"]=True
            if enabled:
                startup.windows_schedule(item,plan,True)
        elif enabled and previous.get("windows"):
            startup.windows_schedule(item,{},False)
        current=datetime.now()
        last=current.date().isoformat() if clock<=current.strftime("%H:%M") else ""
        if old:
            db.execute("UPDATE group_schedules SET name=?,plan=?,last_day=? WHERE id=?",
                       (name,json.dumps(plan),max(last,old["last_day"] or ""),item))
        else:
            db.execute("""INSERT INTO group_schedules(id,name,plan,last_day) VALUES (?,?,?,?)""",
                       (item,name,json.dumps(plan),last))
        return item

    def queue_group_schedules(self,db,current):
        today=current.date().isoformat()
        for row in list(db.execute("SELECT * FROM group_schedules WHERE enabled")):
            plan=json.loads(row["plan"])
            clock=plan["time"]
            if current.weekday() not in plan["days"] or row["last_day"]==today or current.strftime("%H:%M")<clock:
                continue
            for base_id in plan["base_ids"]:
                base=require(db,"bases",base_id)
                if db.execute("SELECT 1 FROM jobs WHERE base_id=? AND status='interrupted'",(base_id,)).fetchone():
                    continue
                for action in plan["actions"]:
                    safe_retries=plan["retries"] if action in ("find","plan_update","inspect","check","verify_db","download_updates","download_test","backup","backup_zip","export_cf") else 0
                    self.enqueue(db,base,action,dict(group_schedule=row["id"],retries=safe_retries,
                                                    trigger="group_schedule",schedule_name=row["name"]))
            db.execute("UPDATE group_schedules SET last_day=? WHERE id=?",(today,row["id"]))

    def refresh_extensions(self,base,platform,folder,policy):
        for index,line in enumerate(policy["extension_files"],1):
            name,delimiter,path=line.partition("=")
            source=Path(path.strip())
            if not delimiter or not source.is_absolute():
                raise ValueError("Формат источника расширения: Имя=C:\\Папка\\Файл.cfe.")
            maintenance.extension_update(base,platform,folder,source,name.strip(),f"application-extension-{index}")
            self.log(folder,"Применено расширение "+name.strip())

    def extra_copy(self,job,base,platform,folder,policy,phase):
        mode=policy["backup_copy"]
        if not mode.endswith("_"+phase):
            return
        formats={"cf":["cf"],"dt":["dt"],"both":["cf","dt"]}[mode.split("_")[0]]
        for kind in formats:
            path=engine.make_dump(base,platform,folder,"after-"+phase,kind)
            self.record(job,path,kind)
            if policy["backup_dir"]:
                engine.deliver(path,policy["backup_dir"],job["id"])

    def finalize_update(self,job,base,platform,folder,policy):
        if policy["patch_apply"] or policy["patch_revoke"] or policy["patch_online"]:
            self.maintain_patches(base,platform,folder,policy)
        if policy["extension_files"]:
            self.refresh_extensions(base,platform,folder,policy)
        self.extra_copy(job,base,platform,folder,policy,"final")

    def repository_apply(self,job,base,platform,folder,policy):
        target=policy["repo_path"]
        if not target:
            raise ValueError("Укажите адрес хранилища конфигурации в карточке базы.")
        revisions=policy["repo_revisions"]
        if revisions and not re.fullmatch(r"[1-9]\d*(?:\s*,\s*[1-9]\d*){0,99}",revisions):
            raise ValueError("Ревизии хранилища задаются номерами через запятую.")
        numbers=[int(value) for value in revisions.split(",")] if revisions else [-1]
        if numbers!=sorted(set(numbers)):
            raise ValueError("Укажите уникальные номера ревизий в возрастающем порядке.")
        params=["/ConfigurationRepositoryF",target]
        if policy["repo_user"]:
            params.extend(["/ConfigurationRepositoryN",policy["repo_user"]])
        if policy["repo_password"]:
            params.extend(["/ConfigurationRepositoryP",policy["repo_password"]])
        history=folder/"repository-history.txt"
        engine.designer(base,platform,[*params,"/ConfigurationRepositoryReport",history,"-ReportFormat","txt"],folder,"repository-report")
        for index,rev in enumerate(numbers,1):
            if policy["max_steps"] and index>policy["max_steps"]:
                break
            if policy["deadline"] and datetime.now()>=datetime.fromisoformat(policy["deadline"]):
                raise ValueError("Достигнуто время остановки перед следующей ревизией.")
            if index>1:
                dt=engine.make_dump(base,platform,folder,f"before-revision-{index}")
                self.record(job,dt,"dt")
            cf=folder/f"repository-{index}.cf"
            engine.designer(base,platform,[*params,"/ConfigurationRepositoryDumpCfg",cf,"-v",str(rev)],folder,f"repository-dump-{index}")
            engine.designer(base,platform,["/LoadCfg",cf,*maintenance.update_db_options(policy)],folder,f"repository-apply-{index}")
            self.log(folder,"Применена ревизия "+("последняя" if rev==-1 else str(rev)))

    def apply_release(self,job,base,platform,folder,policy,action,args,delivery,can_bsp):
        labels={key:next(item["label"] for item in update_policy.DEFINITIONS[key]["choices"] if item["value"]==policy[key])
                for key in ("session_mode","check_before","check_after")}
        mode=("С проверкой различий перед применением" if policy["modified"]=="review" and action=="update" else
              "Разрешено динамическое обновление" if policy["dynamic"] else "Обычное обновление")
        job_reports.event(folder,"facts",update_mode=mode,session_policy=labels["session_mode"],
                          integrity_before=labels["check_before"],integrity_after=labels["check_after"],
                          rollback_policy="Включён" if policy["rollback"] else "Выключен")
        if policy["deadline"] and datetime.now()>=datetime.fromisoformat(policy["deadline"]):
            return "warning","Пропущен запуск после установленного времени остановки."
        log=lambda message:self.log(folder,message)
        with (maintenance.publication(base,folder,policy),
              maintenance.session_guard(base,platform,policy,folder,log) as active,
              maintenance.maxdop_guard(base,policy,folder,log)):
            if action in ("update","load_cf","update_repository") and engine.pending_changes(active,platform,folder,"check-config-state"):
                raise ValueError("Основная конфигурация отличается от конфигурации БД. Сначала примените её отдельным заданием.")
            if args.get("prebackup_id"):
                if not policy["dynamic"]:
                    raise ValueError("Ранее созданная копия применяется только для динамического режима.")
                with self.db() as db:
                    source=Path(require(db,"artifacts",args["prebackup_id"])["path"])
                if engine.sha(source)!=args["prebackup_fingerprint"]:
                    raise ValueError("Выбранная копия DT изменилась.")
                dump=folder/"before-change.dt"
                shutil.copyfile(source,dump)
                if engine.sha(dump)!=args["prebackup_fingerprint"]:
                    raise ValueError("Не совпала контрольная сумма копии перед обновлением.")
                log("Использована ранее выбранная DT. Откат вернёт данные на момент создания этой копии.")
            else:
                dump=engine.make_dump(active,platform,folder,"before-change")
            self.record(job,dump,"dt")
            if delivery:
                self.queue_delivery(job,dump,delivery)
            maintenance.check_database(active,platform,folder,policy["check_before"],"before-integrity")
            self.forget_configuration(base["id"])
            try:
                if policy["patch_preclear"] and action in ("update","load_cf"):
                    for extension in sorted(maintenance.extensions(active,platform,folder)):
                        maintenance.extension_remove(active,platform,folder,extension,"before-delete-"+extension)
                if action=="update_repository":
                    self.repository_apply(job,active,platform,folder,policy)
                elif action=="update_rib":
                    if not engine.call_application_procedure(active,platform,folder,"rib-exchange",policy["rib_com_method"]):
                        if not policy["rib_exchange"]:
                            raise ValueError("Укажите доступную COM-процедуру или сценарий получения обмена для узла РИБ.")
                        maintenance.script(policy["rib_exchange"],folder,"rib-exchange",active)
                    engine.designer(active,platform,maintenance.update_db_options(policy),folder,"rib-update")
                elif action=="commit_config":
                    engine.designer(active,platform,maintenance.update_db_options(policy),folder,"commit-config")
                    with self.db() as db:
                        db.execute("DELETE FROM pending_config WHERE base_id=?",(base["id"],))
                else:
                    options=["/LoadCfg" if action=="load_cf" else "/UpdateCfg"]
                    with engine.staged_input(Path(args["path"]),args["fingerprint"],folder) as source:
                        options.append(source)
                        review=policy["modified"]=="review" and action=="update"
                        if not review:
                            options.extend(maintenance.update_db_options(policy))
                        else:
                            prior=engine.applied_configuration(active,platform,folder,"before-review")
                            self.remember_configuration(base["id"],prior,folder)
                            with self.db() as db:
                                db.execute("INSERT OR REPLACE INTO pending_config VALUES(?,?,?)",
                                           (base["id"],json.dumps(prior,ensure_ascii=False),job["id"]))
                        engine.designer(active,platform,options,folder,"update")
                        if review:
                            comparison=folder/"configuration-differences.txt"
                            engine.designer(active,platform,["/CompareCfg","-FirstConfigurationType","MainConfiguration",
                                "-SecondConfigurationType","DBConfiguration","-ReportFormat","txt",
                                "-ReportFile",comparison],folder,"review-config")
                            if comparison.is_file():
                                self.record(job,comparison,"txt")
                            return "interrupted","Основная конфигурация изменена. Проверьте конфликты и подтвердите проверку, затем примените конфигурацию БД отдельным заданием."
                mode=policy["bsp_mode"]
                if mode=="inherit":
                    mode="client" if base["run_bsp"] else "none"
                if can_bsp and (policy["bsp_com_method"] or mode!="none"):
                    async_guard=mode in ("client_nowait","client_min") and (policy["extension_suspend"]
                        or policy["extension_com_names"] or policy["session_mode"] in ("cluster","terminate"))
                    if async_guard and not policy["bsp_com_method"]:
                        raise ValueError("Для удержания блокировки и временного отключения расширений дождитесь завершения клиента БСП.")
                    with maintenance.application_extensions(active,platform,folder,policy):
                        if engine.call_application_procedure(active,platform,folder,"bsp-update",policy["bsp_com_method"]):
                            log("Прикладная процедура БСП завершилась через COM.")
                        elif mode=="none":
                            raise ValueError("Прикладная процедура БСП недоступна через COM. Выберите запуск обработчиков в клиенте 1С.")
                        elif async_guard:
                            raise ValueError("Для удержания блокировки и временного отключения расширений дождитесь завершения клиента БСП.")
                        else:
                            if mode=="client":
                                engine.bsp_session(active,platform,folder)
                            else:
                                engine.bsp_session(active,platform,folder,mode,policy["bsp_wait"])
                            if mode in ("client_nowait","client_min") and args.get("parent_id"):
                                return "warning","Клиент запущен. Перед следующим релизом проверьте завершение обработчиков."
                maintenance.check_database(active,platform,folder,policy["check_after"],"after-integrity")
                if base["after_update_backup"]:
                    after=engine.make_dump(active,platform,folder,"after-update")
                    self.record(job,after,"dt")
                self.extra_copy(job,active,platform,folder,policy,"step")
                if not args.get("parent_id") or args.get("last_step"):
                    self.finalize_update(job,active,platform,folder,policy)
            except com_bridge.OutcomeUnknown:
                raise
            except Exception as exc:
                if not policy["rollback"]:
                    raise
                try:
                    engine.designer(active,platform,["/RestoreIB",dump],folder,"auto-rollback")
                    with self.db() as db:
                        db.execute("DELETE FROM pending_config WHERE base_id=?",(base["id"],))
                except Exception as rollback_error:
                    job_reports.event(folder,"facts",rollback="Не удалось подтвердить восстановление DT.")
                    return "interrupted",f"Ошибка обновления: {exc}. Ошибка отката: {rollback_error}. Проверьте базу и предоперационную копию."
                job_reports.event(folder,"facts",rollback="Предоперационная DT восстановлена.")
                return "error",f"Ошибка обновления: {exc}. Восстановление предоперационной DT выполнено."
        return "success","Конфигурация БД обновлена. Этапы операции записаны в отчёте."

    def queue_delivery(self,job,path,destination):
        with self.db() as db:
            db.execute("INSERT INTO deliveries VALUES(?,?,?,'pending',0,0,?,'В очереди')",
                       (job["id"],str(path),destination,time.time()))

    def owned_backup_path(self,path,job_id):
        if not re.fullmatch(r"[a-f0-9]{32}",job_id):
            return False
        expected=self.root/"jobs"/job_id
        return (path.name in ("backup.dt","backup.zip") and path.parent==expected
                and path.resolve()==path and expected.resolve()==expected)

    def prune_backups(self,trigger):
        with self.db() as db:
            db.execute("BEGIN IMMEDIATE")
            limits=dict(db.execute("SELECT key,value FROM settings WHERE key LIKE 'retain_%'"))
            count=int(limits["retain_count"])
            if not count:
                return
            completed=db.execute("""SELECT j.base_id FROM jobs j LEFT JOIN deliveries d ON d.job_id=j.id
                      WHERE j.id=? AND j.action IN ('backup','backup_zip') AND j.status='success'
                      AND (d.job_id IS NULL OR d.status='delivered')""",(trigger,)).fetchone()
            if not completed:
                return
            base_id=completed["base_id"]
            protected={json.loads(r[0]).get(key) for r in db.execute(
                       "SELECT args FROM jobs WHERE status IN ('queued','running','interrupted')")
                       for key in ("artifact_id","prebackup_id")}
            retained=0
            kept_periods=set()
            today=periods(date.today())
            for job in list(db.execute("""SELECT j.id,j.created FROM jobs j LEFT JOIN deliveries d ON d.job_id=j.id
                              WHERE j.base_id=? AND j.action IN ('backup','backup_zip') AND j.status='success'
                              AND (d.job_id IS NULL OR d.status='delivered') ORDER BY j.rowid DESC""",(base_id,))):
                files=list(db.execute("SELECT id,path,kind FROM artifacts WHERE job_id=?",(job["id"],)))
                if not files or not all(self.owned_backup_path(Path(f["path"]),job["id"]) for f in files):
                    continue
                if not any(f["kind"] in ("dt","bak","pgdump") and Path(f["path"]).is_file()
                           and Path(f["path"]).stat().st_size>0 for f in files):
                    continue
                retained+=1
                by_period=False
                for i,period in enumerate(periods(datetime.fromisoformat(job["created"]).date())):
                    key=RETENTION[i+1]
                    if 0<=today[i]-period<int(limits[key]) and (key,period) not in kept_periods:
                        by_period=True
                        kept_periods.add((key,period))
                if retained<=count or by_period or any(f["id"] in protected for f in files):
                    continue
                db.executemany("INSERT OR IGNORE INTO expired_files VALUES(?,?)",[(f["path"],job["id"]) for f in files])
                db.execute("DELETE FROM artifacts WHERE job_id=?",(job["id"],))
        self.finish_expiry()

    def finish_expiry(self):
        with self.expiry_lock:
            with self.db() as db:
                files=list(db.execute("SELECT path,job_id FROM expired_files"))
            removed=set()
            for item in files:
                path=Path(item["path"])
                if not self.owned_backup_path(path,item["job_id"]):
                    continue
                try:
                    path.unlink(missing_ok=True)
                except OSError:
                    continue
                with self.db() as db:
                    db.execute("DELETE FROM expired_files WHERE path=?",(str(path),))
                removed.add(item["job_id"])
            for job_id in removed:
                folder=self.root/"jobs"/job_id
                if folder.is_dir():
                    self.log(folder,"Локальная копия удалена согласно настроенной глубине хранения.")
                    self.write_report(job_id)

    def deliver_one(self):
        with self.db() as db:
            db.execute("BEGIN IMMEDIATE")
            if self.stopping.is_set():
                return False
            row=db.execute("""SELECT * FROM deliveries WHERE status IN ('pending','error') AND due<=?
                              ORDER BY due,created LIMIT 1""",(time.time(),)).fetchone()
            if not row:
                return False
            db.execute("UPDATE deliveries SET status='sending',attempts=attempts+1 WHERE job_id=?",(row["job_id"],))
        folder=self.root/"jobs"/row["job_id"]
        method="rclone" if row["destination"].startswith("rclone:") else "Копирование файла"
        with job_reports.step(folder,"Доставка второй копии",method=method,code="delivery",attempt=row["attempts"]+1) as step:
            try:
                message="Доставлено: "+engine.deliver(Path(row["path"]),row["destination"],row["job_id"])
                status="delivered"
            except Exception as exc:
                message=f"Ошибка доставки: {exc}"
                status="error"
                step.update(status=status,error_type=type(exc).__name__)
            step.update(status=status,output=message)
        with self.db() as db:
            delay=min(3600,60*2**min(6,row["attempts"]))
            db.execute("UPDATE deliveries SET status=?,message=?,due=? WHERE job_id=?",
                       (status,message,time.time()+delay,row["job_id"]))
        self.write_report(row["job_id"])
        if status=="delivered":
            self.prune_backups(row["job_id"])
        return True

    def delivery_worker(self):
        while not self.stopping.is_set():
            try:
                if self.deliver_one():
                    continue
            except Exception as exc:
                print("Ошибка очереди доставки:",exc,flush=True)
            self.stopping.wait(2)

    def run_job(self,job,*,target_version=""):
        started=time.time()
        folder=self.root/"jobs"/job["id"]
        metadata=None
        try:
            status,message=self.execute(job)
        except com_bridge.OutcomeUnknown as exc:
            status,message="interrupted",str(exc)
        except Exception as exc:
            status,message="error",str(exc)
        if any((folder/name).is_file() for name in RECOVERY_FILES):
            status,message="interrupted",message+" Требуется восстановить состояние обслуживания базы."
        if status!="interrupted" and folder.is_dir():
            verify=bool(target_version and status=="success")
            action=job["action"]
            check=action=="check" and status=="success"
            since=started if action not in MUTATIONS or action in ("update_latest","update_chain") else None
            try:
                if check:
                    metadata=self.read_job_configuration(job,folder,timeout=CHECK_TIMEOUT)
                else:
                    metadata=self.read_job_configuration(job,folder,since=since,verify=verify)
                if verify:
                    version=metadata["Version"]
                    job_reports.event(folder,"facts",verified_version=version)
                    self.log(folder,f"Контроль версии БД · ожидается {target_version} · прочитана {version}")
                    if version!=target_version:
                        status,message="warning",f"Платформа завершила операцию. Ожидалась версия {target_version}, прочитана {version}."
            except com_bridge.OutcomeUnknown as exc:
                status,message="interrupted",str(exc)
            except Exception as exc:
                if verify:
                    status,message="error",str(exc)
                else:
                    self.log(folder,f"Не удалось сохранить конфигурацию БД и версию: {exc}")
            if check and status=="success" and metadata is None:
                status="warning"
                message+=" Не удалось прочитать конфигурацию базы и её версию."
        self.finish_job(job,status,message)
        return status,message,metadata

    def tick(self):
        current=datetime.now()
        day=current.date().isoformat()
        with self.db() as db:
            db.execute("BEGIN IMMEDIATE")
            if self.stopping.is_set():
                return False
            self.queue_group_schedules(db,current)
            for sched in list(db.execute("SELECT * FROM schedules WHERE enabled AND last_day<>? AND time<=?",
                                         (day,current.strftime("%H:%M")))):
                base=require(db,"bases",sched["base_id"])
                blocked=db.execute("SELECT 1 FROM jobs WHERE base_id=? AND status='interrupted'",(base["id"],)).fetchone()
                if blocked:
                    continue
                args={}
                if sched["package_id"]:
                    pkg=require(db,"packages",sched["package_id"])
                    args=dict(path=pkg["path"],package_id=pkg["id"],fingerprint=sched["fingerprint"])
                self.enqueue(db,base,sched["action"],dict(args,trigger="schedule",schedule_name=sched["time"]))
                db.execute("UPDATE schedules SET last_day=? WHERE id=?",(day,sched["id"]))
            row=db.execute("""SELECT * FROM jobs j WHERE status='queued'
                    AND COALESCE(json_extract(args,'$.retry_at'),'')<=? AND NOT EXISTS
                    (SELECT 1 FROM jobs b WHERE b.base_id=j.base_id AND b.status='interrupted')
                    AND NOT EXISTS (SELECT 1 FROM designer_reservations d WHERE d.base_id=j.base_id)
                    ORDER BY rowid LIMIT 1""",(current.isoformat(timespec="seconds"),)).fetchone()
            if not row:
                return False
            job=dict(row)
            db.execute("UPDATE jobs SET status='running',message='Выполняется' WHERE id=?",(job["id"],))
        status,_,_=self.run_job(job)
        if status=="error":
            params=json.loads(job["args"])
            if params.get("retries",0):
                from datetime import timedelta
                with self.db() as db:
                    base=require(db,"bases",job["base_id"])
                    retry=self.enqueue(db,base,job["action"],dict(params,retries=params["retries"]-1,trigger="retry",
                          retry_of=job["id"],retry_at=(current+timedelta(minutes=5)).isoformat(timespec="seconds")))
                self.log(self.root/"jobs"/job["id"],"Повтор поставлен на паузу на пять минут: "+retry)
                self.write_report(job["id"])
        if job["action"] in ("backup","backup_zip") and status=="success":
            self.prune_backups(job["id"])
        return True

    def finish_job(self,job,status,msg):
        folder=self.root/"jobs"/job["id"]
        if folder.is_dir():
            job_reports.event(folder,"finish")
        with self.db() as db:
            db.execute("UPDATE jobs SET status=?,message=?,finished=? WHERE id=?",(status,msg,now(),job["id"]))
        if folder.is_dir():
            level={"success":"ГОТОВО","warning":"ВНИМАНИЕ","error":"ОШИБКА","interrupted":"ПРЕРВАНО"}
            job_reports.log(folder,msg,level=level.get(status,"ИНФО"))
        self.write_report(job["id"])

    def worker(self):
        while not self.stopping.is_set():
            try:
                self.designer.reap()
                if self.tick() or (not self.stopping.is_set() and self.refresh_configuration()):
                    continue
            except Exception as exc:
                print("Ошибка очереди:",exc,flush=True)
            self.wake.wait(2)
            self.wake.clear()

    def detail(self,job_id,*,include_log=True):
        with self.db() as db:
            job=dict(require(db,"jobs",job_id))
            job["label"]=LABELS.get(job["action"],job["action"])
            params=json.loads(job.pop("args"))
            job.update({k:params[k] for k in ("package_id","artifact_id","extension","parent_id","prebackup_id",
                       "group_schedule","retry_of","source_base_id") if k in params})
            artifact_rows=allrows(db.execute("SELECT id,name,kind,path FROM artifacts WHERE job_id=? ORDER BY rowid",(job_id,)))
            delivery_rows=allrows(db.execute("SELECT status,message,attempts,path,destination,created,due FROM deliveries WHERE job_id=?",(job_id,)))
            children=allrows(db.execute("""SELECT id,action,status,created,finished,message,
                       json_extract(args,'$.source_version') source_version,json_extract(args,'$.target_version') target_version
                       FROM jobs
                       WHERE json_extract(args,'$.parent_id')=? ORDER BY rowid""",(job_id,)))
        files=[]
        for item in artifact_rows:
            path=Path(item.pop("path"))
            try:
                size=path.stat().st_size
            except OSError:
                size=None
            files.append(dict(**item,url="/api/artifacts/"+item["id"],size_bytes=size,available=size is not None))
        deliveries=[]
        for item in delivery_rows:
            filename=Path(item.pop("path")).name
            enqueued=item.pop("created")
            created=(datetime.fromtimestamp(enqueued,timezone.utc).astimezone().isoformat(timespec="seconds")
                     if enqueued else None)
            due=item.pop("due")
            retry_at=(datetime.fromtimestamp(due,timezone.utc).astimezone().isoformat(timespec="seconds")
                      if due and item["status"] in ("pending","error") else None)
            deliveries.append(dict(**item,file=filename,created=created,retry_at=retry_at))
        for child in children:
            child["label"]=LABELS.get(child["action"],child["action"])
        folder=self.root/"jobs"/job_id
        delivery_attempt=next((item["attempts"] for item in deliveries if item["status"]=="sending"),None)
        progress=job_reports.progress(folder,job,delivery_attempt)
        trigger=params.get("trigger")
        if not trigger:
            if params.get("parent_id"):
                trigger="chain"
            elif params.get("retry_of"):
                trigger="retry"
            elif params.get("group_schedule"):
                trigger="group_schedule"
            elif job["action"]=="import_backup":
                trigger="import"
        progress["context"].setdefault("trigger",trigger)
        progress["context"].setdefault("schedule",params.get("schedule_name"))
        if "path" in params:
            progress["facts"].setdefault("input_file",Path(params["path"]).name)
            progress["facts"].setdefault("input_sha256",params.get("fingerprint"))
        log=job_reports.read_log(folder) if include_log else ""
        return dict(job=job,log=log,artifacts=files,deliveries=deliveries,children=children,**progress)

    def write_report(self,job_id):
        with self.report_lock:
            folder=self.root/"jobs"/job_id
            folder.mkdir(parents=True,exist_ok=True)
            report=self.detail(job_id)
            temp=folder/"report.partial"
            temp.write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding="utf-8")
            temp.replace(folder/"report.json")


class LocalServer(ThreadingHTTPServer):
    allow_reuse_address=False
    daemon_threads=False

    def server_bind(self):
        self.socket.setsockopt(socket.SOL_SOCKET,socket.SO_EXCLUSIVEADDRUSE,1)
        super().server_bind()


class Handler(BaseHTTPRequestHandler):
    server_version="Dispatcher1C"
    timeout=60

    def log_request(self,code="-",size="-"):
        quiet=self.path in ("/api/state","/api/health") or self.path.endswith("/log")
        if not quiet or code!=200:
            super().log_request(code,size)

    def check_host(self):
        if self.headers.get("Host") not in self.server.hosts:
            self.send_error(403)
            return False
        return True

    def headers_for(self,status,mime,size=None):
        self.send_response(status)
        self.send_header("Content-Type",mime)
        if size is not None:
            self.send_header("Content-Length",str(size))
        self.send_header("Cache-Control","no-store")
        self.send_header("X-Content-Type-Options","nosniff")
        self.send_header("Referrer-Policy","same-origin")
        self.send_header("Content-Security-Policy","default-src 'self'; style-src 'self' 'unsafe-inline'; img-src 'self' data:; frame-ancestors 'none'; form-action 'self'; base-uri 'none'")

    def answer(self,obj,status=200):
        data=json.dumps(obj,ensure_ascii=False).encode()
        self.headers_for(status,"application/json; charset=utf-8",len(data))
        self.end_headers()
        self.wfile.write(data)

    def live_log(self,desk,job_id):
        with desk.db() as db:
            require(db,"jobs",job_id)
        cursor=self.headers.get("Last-Event-ID","")
        offset=int(cursor) if re.fullmatch(r"[0-9]{1,18}",cursor) else 0
        folder=desk.root/"jobs"/job_id
        self.close_connection=True
        self.headers_for(200,"text/event-stream; charset=utf-8")
        self.send_header("Connection","close")
        self.end_headers()
        self.wfile.write(b"retry: 1000\n\n")
        heartbeat=time.monotonic()+3
        while not desk.stopping.is_set():
            offset,text,reset=job_reports.log_chunk(folder,offset)
            if text or reset:
                data=json.dumps(dict(text=text,reset=reset),ensure_ascii=False)
                self.wfile.write(f"id: {offset}\ndata: {data}\n\n".encode("utf-8"))
                heartbeat=time.monotonic()+3
            else:
                if time.monotonic()>=heartbeat:
                    self.wfile.write(b": heartbeat\n\n")
                    heartbeat=time.monotonic()+3
                job_reports.wait_for_log(.2)

    def do_GET(self):
        if not self.check_host():
            return
        address=urlsplit(self.path)
        url=address.path
        if url==mcp_server.PATH:
            return mcp_server.handle(self)
        desk=self.server.desk
        try:
            if url=="/api/health":
                return self.answer({"application":"dispatcher-1c","version":VERSION})
            if url=="/api/state":
                return self.answer(desk.state())
            history=re.fullmatch(r"/api/history(?:/before/([a-f0-9]{32}))?",url)
            if history:
                base_id=parse_qs(address.query,keep_blank_values=True).get("base_id",[None])[0]
                return self.answer(desk.history(history[1],base_id=base_id))
            stream=re.fullmatch(r"/api/jobs/([a-f0-9]{32})/log",url)
            if stream:
                return self.live_log(desk,stream[1])
            rep=re.fullmatch(r"/api/jobs/([a-f0-9]{32})/report\.(html|json)",url)
            if rep:
                report=desk.detail(rep[1])
                if rep[2]=="json":
                    return self.answer(report)
                body=job_reports.document(report).encode()
                self.headers_for(200,"text/html; charset=utf-8",len(body))
                self.end_headers()
                self.wfile.write(body)
                return
            if re.fullmatch(r"/api/jobs/[a-f0-9]{32}",url):
                journal=address.query=="view=journal"
                status=address.query=="view=status"
                report=desk.detail(url.rsplit("/",1)[1],include_log=not (journal or status))
                if status:
                    return self.answer(dict(job=report["job"],facts=report["facts"]))
                if journal:
                    return self.answer(dict(job=report["job"],deliveries=report["deliveries"],
                                            content=job_reports.content(report,journal=True)))
                return self.answer(report)
            if re.fullmatch(r"/api/artifacts/[a-f0-9]{32}",url):
                with desk.db() as db:
                    row=require(db,"artifacts",url.rsplit("/",1)[1])
                    file=Path(row["path"])
                with file.open("rb") as stream:
                    self.headers_for(200,"application/octet-stream",os.fstat(stream.fileno()).st_size)
                    self.send_header("Content-Disposition",f'attachment; filename="{file.name}"')
                    self.end_headers()
                    import shutil
                    shutil.copyfileobj(stream,self.wfile)
                return
            files={"/":("index.html","text/html"),"/static/app.js":("app.js","text/javascript"),"/static/style.css":("style.css","text/css")}
            files.update({"/app.js":files["/static/app.js"],"/style.css":files["/static/style.css"]})
            files.update({"/update-settings.js":("update-settings.js","text/javascript"),
                          "/update-settings.css":("update-settings.css","text/css")})
            if url not in files:
                return self.answer({"error":"Не найдено."},404)
            name,mime=files[url]
            body=(STATIC/name).read_bytes()
            self.headers_for(200,mime+"; charset=utf-8",len(body))
            self.end_headers()
            self.wfile.write(body)
        except (ValueError,FileNotFoundError) as exc:
            self.answer({"error":str(exc)},404)
        except (ConnectionAbortedError,ConnectionResetError,BrokenPipeError):
            pass

    def do_POST(self):
        if not self.check_host():
            return
        if urlsplit(self.path).path==mcp_server.PATH:
            return mcp_server.handle(self)
        desk=self.server.desk
        if not hmac.compare_digest(self.headers.get("X-CSRF","").encode("utf-8"),desk.token.encode("ascii")):
            return self.answer({"error":"Обновите страницу для подтверждения запроса."},403)
        if self.headers.get_content_type()!="application/json":
            return self.answer({"error":"Ожидается JSON."},415)
        try:
            size=int(self.headers.get("Content-Length","0"))
            if size<0 or size>65536:
                return self.answer({"error":"Запрос слишком велик."},413)
            data=json.loads(self.rfile.read(size))
            if not isinstance(data,dict):
                raise ValueError("Ожидается объект JSON.")
            path=urlsplit(self.path).path
            with self.server.request_lock:
                if desk.stopping.is_set():
                    return self.answer({"error":"Диспетчер завершает работу."},503)
                if path=="/api/stop":
                    if data.get("confirm") is not True:
                        raise ValueError("Подтвердите остановку диспетчера.")
                    with desk.db() as db:
                        db.execute("BEGIN IMMEDIATE")
                        if self.server.active_posts or db.execute("SELECT 1 FROM jobs WHERE status IN ('queued','running') LIMIT 1").fetchone() or db.execute("SELECT 1 FROM deliveries WHERE status='sending' LIMIT 1").fetchone():
                            raise ValueError("Сейчас выполняется запрос или есть активные задания. Дождитесь завершения.")
                        desk.stopping.set()
                        desk.wake.set()
                    threading.Thread(target=self.server.shutdown,daemon=True).start()
                    return self.answer({"ok":True})
                self.server.active_posts+=1
            try:
                self.answer(desk.post(path,data))
            finally:
                with self.server.request_lock:
                    self.server.active_posts-=1
        except (ValueError,KeyError,OSError,sqlite3.Error,engine.zipfile.BadZipFile) as exc:
            self.answer({"error":str(exc)},400)

    def do_DELETE(self):
        if not self.check_host():
            return
        if urlsplit(self.path).path==mcp_server.PATH:
            return mcp_server.handle(self)
        self.send_error(501)


def main():
    parser=argparse.ArgumentParser()
    parser.add_argument("--port",type=int,default=8791)
    parser.add_argument("--data",type=Path,default=Path(os.environ["LOCALAPPDATA"])/"Dispatcher1C")
    args=parser.parse_args()
    if not 1<=args.port<=65535:
        parser.error("Неверный порт")
    # One worker per data directory, including across alternate ports.
    import msvcrt
    args.data.mkdir(parents=True,exist_ok=True)
    if sys.stdout is None or sys.stderr is None:
        log = (args.data/"server.log").open("a",encoding="utf-8",buffering=1)
        if sys.stdout is None:
            sys.stdout = log
        if sys.stderr is None:
            sys.stderr = log
    with (args.data/"server.lock").open("a+b") as lock:
        lock.seek(0)
        try:
            msvcrt.locking(lock.fileno(),msvcrt.LK_NBLCK,1)
        except OSError:
            parser.exit(1,"Этот каталог данных уже обслуживает другой процесс.\n")
        with LocalServer(("127.0.0.1",args.port),Handler) as server:
            server.desk=Desk(args.data)
            server.hosts={f"127.0.0.1:{args.port}",f"localhost:{args.port}"}
            server.active_posts=0
            server.request_lock=threading.Lock()
            workers=[threading.Thread(target=fn,daemon=True) for fn in (server.desk.worker,server.desk.delivery_worker)]
            for worker in workers:
                worker.start()
            print(f"http://127.0.0.1:{args.port}",flush=True)
            try:
                server.serve_forever()
            finally:
                server.desk.stopping.set()
                server.desk.wake.set()
                server.desk.designer.reap(shutdown=True)
                for worker in workers:
                    worker.join()


if __name__=="__main__":
    main()
