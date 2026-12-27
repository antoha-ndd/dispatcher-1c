"""Shared access settings for 1C server clusters."""
from base64 import b64decode
import json
import re
import uuid

import engine


HOST = r"(?:\[[0-9A-Fa-f:.]+\]|[\w.-]+)"
ENDPOINT = re.compile(rf"({HOST})(?::([0-9]{{1,5}}))?")
CLUSTER_PORT = 1541
AGENT_PORT = 1540
RAS_PORT = 1545
LEGACY_FIELDS = ("com_agent", "rac_host", "rac_user", "rac_password")


def endpoint(value, default_port):
    match = ENDPOINT.fullmatch(value)
    if not match or value.startswith("-"):
        raise ValueError("Укажите имя узла 1С и корректный порт.")
    host, port = match.groups()
    return host.casefold(), checked_port(int(port) if port else default_port)


def checked_port(port):
    if type(port) is not int or not 1 <= port <= 65535:
        raise ValueError("Порт должен быть числом от 1 до 65535.")
    return port


def address(connection):
    return endpoint(connection.partition("\\")[0], CLUSTER_PORT)


def target_key(connection):
    host, port = address(connection)
    return host, port, connection.partition("\\")[2].casefold()


def aliases(db):
    """Old registries can have two cards for the same cluster + infobase."""
    targets = {}
    for entry in db.execute("SELECT id,connection FROM bases WHERE kind='server'"):
        try:
            key = target_key(entry["connection"])
        except ValueError:
            continue
        targets.setdefault(key, []).append(entry["id"])
    return {i: group for group in targets.values() if len(group)>1 for i in group}


def blocked_aliases(db, *, queued=False, extra=()):
    groups = aliases(db)
    if not groups:
        return []
    statuses=["running"]
    if queued:
        statuses.append("queued")
    placeholders=",".join("?" for _ in statuses)
    owners = set(extra)
    owners.update(r[0] for r in db.execute(f"""SELECT DISTINCT base_id FROM jobs WHERE status IN ({placeholders})
                                          UNION SELECT base_id FROM designer_reservations""",statuses))
    return sorted({other for owner in owners for other in groups.get(owner, ())})


def previous_endpoint(value, default):
    if not value:
        return "", None
    try:
        return endpoint(value, default)
    except ValueError:
        return "", None


def prepare(db):
    db.execute("""CREATE TABLE IF NOT EXISTS servers_1c(
        id TEXT PRIMARY KEY, name TEXT NOT NULL, host TEXT NOT NULL, cluster_port INTEGER NOT NULL,
        agent_host TEXT NOT NULL, agent_port INTEGER NOT NULL, ras_host TEXT NOT NULL, ras_port INTEGER,
        cluster_user TEXT NOT NULL, cluster_secret BLOB NOT NULL)""")
    if "temporary" not in {row[1] for row in db.execute("PRAGMA table_info(servers_1c)")}:
        db.execute("ALTER TABLE servers_1c ADD COLUMN temporary INTEGER NOT NULL DEFAULT 0")
    if "server_id" not in {row[1] for row in db.execute("PRAGMA table_info(bases)")}:
        db.execute("ALTER TABLE bases ADD COLUMN server_id TEXT NOT NULL DEFAULT ''")


def migrate(db):
    rows = db.execute("""SELECT b.id,b.name,b.connection,p.values_json FROM bases b
        JOIN update_policies p ON p.scope='base' AND p.owner=b.id WHERE b.kind='server'""").fetchall()
    for row in rows:
        old = json.loads(row["values_json"])
        if not any(old.get(key) for key in LEGACY_FIELDS):
            continue
        host, port = previous_endpoint(row["connection"].partition("\\")[0], CLUSTER_PORT)
        if not host:
            continue
        agent_host, agent_port = previous_endpoint(old.get("com_agent"), AGENT_PORT)
        ras_host, ras_port = previous_endpoint(old.get("rac_host"), RAS_PORT)
        user = old.get("rac_user", "")
        secret = b64decode(old.get("rac_password", "")) if user else b""
        access = (host, port, agent_host if agent_host != host else "", agent_port or AGENT_PORT,
                  ras_host if ras_host != host else "", ras_port, user, secret)
        existing = db.execute("""SELECT id FROM servers_1c WHERE host=? AND cluster_port=? AND agent_host=?
            AND agent_port=? AND ras_host=? AND ras_port IS ? AND cluster_user=? AND cluster_secret=?""", access).fetchone()
        if existing:
            profile_id = existing["id"]
        else:
            profile_id = uuid.uuid4().hex
            db.execute("INSERT INTO servers_1c VALUES(?,?,?,?,?,?,?,?,?,?,0)",
                       (profile_id, f"{host}:{port} · {row['name']}", *access))
        db.execute("UPDATE bases SET server_id=? WHERE id=?", (profile_id, row["id"]))


def listed(db):
    return [dict(row) for row in db.execute("""SELECT id,name,host,cluster_port,agent_host,agent_port,
        ras_host,ras_port,temporary,cluster_user,length(cluster_secret)>0 has_password
        FROM servers_1c ORDER BY name COLLATE NOCASE, id""")]


def find(db, profile_id):
    row = db.execute("SELECT * FROM servers_1c WHERE id=?", (profile_id,)).fetchone()
    if row is None:
        raise ValueError("Сервер 1С не найден.")
    return row


def bind(db, connection, profile_id):
    target = address(connection)
    if profile_id:
        profile = find(db, profile_id)
        if target != (profile["host"], profile["cluster_port"]):
            raise ValueError("Адрес и порт в подключении базы должны совпадать с выбранным сервером 1С.")
    return profile_id


def access(db, base):
    host, port = address(base["connection"])
    profile_id = base["server_id"]
    if profile_id:
        profile = find(db, profile_id)
    else:
        profiles = db.execute("SELECT * FROM servers_1c WHERE host=? AND cluster_port=?", (host, port)).fetchall()
        if len(profiles) > 1:
            raise ValueError("Для этого адреса есть несколько серверов 1С. Выберите сервер в карточке базы.")
        profile = profiles[0] if profiles else None
    if profile is None:
        return dict(agent=f"{host}:{AGENT_PORT}", ras="", port=port, user="", password="")
    return profile_access(profile)


def profile_access(profile):
    host = profile["host"]
    agent = f"{profile['agent_host'] or host}:{profile['agent_port']}"
    ras = f"{profile['ras_host'] or host}:{profile['ras_port']}" if profile["ras_port"] else ""
    temporary = bool(dict(profile).get("temporary"))
    secret = profile["cluster_secret"]
    return dict(agent=agent, ras=agent if temporary else ras, temporary=temporary, port=profile["cluster_port"], user=profile["cluster_user"],
                password=engine.protect(secret, decrypt=True).decode() if secret else "")


def text(data,key,limit):
    value=data.get(key,"")
    if not isinstance(value,str) or len(value)>limit or any(ord(char)<32 for char in value):
        raise ValueError("Проверьте параметры сервера 1С.")
    return value.strip()


def connection_settings(data,old=None):
    def node(key):
        value = text(data,key,253).casefold()
        if value and (not re.fullmatch(HOST, value) or value.startswith("-")):
            raise ValueError("Укажите имя узла отдельно от порта.")
        return value

    host,user=node("host"),text(data,"cluster_user",256)
    if not host:
        raise ValueError("Укажите узел кластера 1С.")
    cluster_port = checked_port(data.get("cluster_port", CLUSTER_PORT))
    agent_port = checked_port(data.get("agent_port", AGENT_PORT))
    temporary = data.get("temporary", bool(old and dict(old).get("temporary")))
    if type(temporary) is not bool:
        raise ValueError("Укажите режим подключения к RAS.")
    ras_port = None if temporary else data.get("ras_port")
    if ras_port is not None:
        ras_port = checked_port(ras_port)
    agent_host = node("agent_host")
    ras_host = node("ras_host") if ras_port is not None else ""
    password = data.get("cluster_password", "")
    if not isinstance(password, str) or len(password) > 512 or "\0" in password or (password and not user):
        raise ValueError("Проверьте имя администратора и пароль.")
    profile=dict(host=host,cluster_port=cluster_port,agent_host=agent_host,agent_port=agent_port,
                 ras_host=ras_host,ras_port=ras_port,cluster_user=user,temporary=temporary)
    secret=b""
    if password:
        secret = engine.protect(password.encode())
    elif old and not data.get("clear_password") and all(old[key]==value for key,value in profile.items()):
        secret = old["cluster_secret"]
    return dict(profile,cluster_secret=secret)


def save(db, data, old=None):
    name=text(data,"name",200)
    if not name:
        raise ValueError("Укажите название сервера 1С.")
    profile=connection_settings(data,old)
    profile_id = old["id"] if old else uuid.uuid4().hex
    db.execute("""INSERT INTO servers_1c VALUES(:id,:name,:host,:cluster_port,:agent_host,:agent_port,
        :ras_host,:ras_port,:cluster_user,:cluster_secret,:temporary) ON CONFLICT(id) DO UPDATE SET
        name=excluded.name,host=excluded.host,cluster_port=excluded.cluster_port,
        agent_host=excluded.agent_host,agent_port=excluded.agent_port,
        ras_host=excluded.ras_host,ras_port=excluded.ras_port,temporary=excluded.temporary,
        cluster_user=excluded.cluster_user,cluster_secret=excluded.cluster_secret""",
        dict(profile,id=profile_id,name=name))
    return profile_id
