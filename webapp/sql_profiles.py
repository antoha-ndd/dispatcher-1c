"""Shared database connections and inherited backup policy."""
import uuid

import engine
from native_backups import postgres_address


def prepare(db):
    db.execute("""CREATE TABLE IF NOT EXISTS sql_profiles(
        id TEXT PRIMARY KEY, name TEXT NOT NULL, kind TEXT NOT NULL,
        host TEXT NOT NULL, username TEXT NOT NULL, secret BLOB NOT NULL, share TEXT NOT NULL)""")
    if "trust_server_certificate" not in {row[1] for row in db.execute("PRAGMA table_info(sql_profiles)")}:
        db.execute("ALTER TABLE sql_profiles ADD COLUMN trust_server_certificate INTEGER NOT NULL DEFAULT 0")
    columns = {row[1] for row in db.execute("PRAGMA table_info(bases)")}
    for name in ("sql_profile_id", "backup_method"):
        if name not in columns:
            db.execute(f"ALTER TABLE bases ADD COLUMN {name} TEXT NOT NULL DEFAULT ''")
    db.execute("INSERT OR IGNORE INTO settings VALUES ('backup_method','dt')")
    db.execute("DELETE FROM settings WHERE key='sql_profile_id'")
    previous = db.execute("""SELECT id,name,sql_kind,sql_host,sql_user,sql_secret,sql_share
        FROM bases WHERE kind='server' AND sql_profile_id='' AND sql_kind IN ('postgres','mssql')""").fetchall()
    for row in previous:
        values = (row["sql_kind"],row["sql_host"],row["sql_user"],row["sql_secret"] or b"",row["sql_share"])
        match = db.execute("""SELECT id FROM sql_profiles
            WHERE kind=? AND host=? AND username=? AND secret=? AND share=? AND trust_server_certificate=0""", values).fetchone()
        profile_id = match["id"] if match else uuid.uuid4().hex
        if not match:
            db.execute("INSERT INTO sql_profiles(id,name,kind,host,username,secret,share) VALUES(?,?,?,?,?,?,?)",
                       (profile_id,row["name"],*values))
        db.execute("""UPDATE bases SET sql_profile_id=?,sql_kind='',sql_host='',sql_user='',sql_secret=NULL,sql_share=''
            WHERE id=?""", (profile_id,row["id"]))


def defaults(db):
    return dict(db.execute("SELECT key,value FROM settings WHERE key='backup_method'"))


def listed(db):
    return [dict(row) for row in db.execute("""SELECT id,name,kind,host,username,share,trust_server_certificate,
        length(secret)>0 has_password
        FROM sql_profiles ORDER BY name COLLATE NOCASE,id""")]


def find(db, profile_id):
    row = db.execute("SELECT * FROM sql_profiles WHERE id=?",(profile_id,)).fetchone()
    if row is None:
        raise ValueError("Выберите сохранённое подключение к СУБД.")
    return row


def inputs(db, data, old):
    method = data.get("backup_method",old["backup_method"] if old else "")
    profile_id = data.get("sql_profile_id",old["sql_profile_id"] if old else "")
    if method not in ("","dt","sql"):
        raise ValueError("Выберите способ резервирования.")
    if not isinstance(profile_id,str) or len(profile_id)>64:
        raise ValueError("Выберите подключение к СУБД.")
    if profile_id:
        find(db,profile_id)
    if method=="sql" and not profile_id:
        raise ValueError("Для резервирования средствами СУБД выберите подключение в карточке базы.")
    return method,profile_id


def effective(db, base):
    if base["kind"]!="server":
        return "dt",None
    global_policy = defaults(db)
    profile_id = base["sql_profile_id"]
    profile = find(db,profile_id) if profile_id else None
    return base["backup_method"] or global_policy["backup_method"],profile


def apply(base, profile):
    if profile is None:
        return base
    return dict(base,sql_kind=profile["kind"],sql_host=profile["host"],sql_user=profile["username"],
                sql_secret=profile["secret"],sql_share=profile["share"],
                sql_trust_server_certificate=profile["trust_server_certificate"])


def field(data,name,limit):
    value=data.get(name,"")
    if not isinstance(value,str) or len(value)>limit or any(ord(char)<32 for char in value):
        raise ValueError("Проверьте параметры подключения к СУБД.")
    return value.strip()


def connection_settings(data,old=None):
    kind,host=field(data,"kind",16),field(data,"host",255)
    user=field(data,"username",256)
    if kind not in ("postgres","mssql") or not host or host.startswith("-"):
        raise ValueError("Укажите тип и адрес СУБД.")
    if kind=="postgres":
        postgres_address(host)
    saved_trust=bool(old and host==old["host"] and old["kind"]=="mssql" and old["trust_server_certificate"])
    trust=data.get("trust_server_certificate",saved_trust)
    if type(trust) is not bool:
        raise ValueError("Укажите признак доверия сертификату SQL Server.")
    password = data.get("password","")
    if not isinstance(password,str) or len(password)>512 or "\0" in password or (password and not user):
        raise ValueError("Проверьте имя пользователя и пароль СУБД.")
    secret = b""
    if password:
        secret = engine.protect(password.encode())
    elif old and (host,kind,user)==(old["host"],old["kind"],old["username"]) and not data.get("clear_password"):
        secret = old["secret"]
    return dict(kind=kind,host=host,username=user,secret=secret,share="",
                trust_server_certificate=int(kind=="mssql" and trust))


def save(db, data, old=None):
    name=field(data,"name",200)
    if not name:
        raise ValueError("Укажите название подключения к СУБД.")
    profile=connection_settings(data,old)
    share=field(data,"share",2048) if profile["kind"]=="mssql" else ""
    if profile["kind"]=="mssql" and (not share.startswith("\\\\") or share.startswith(("\\\\?\\","\\\\.\\"))):
        raise ValueError("Укажите общую UNC-папку для резервных копий SQL Server.")
    profile_id = old["id"] if old else uuid.uuid4().hex
    db.execute("""INSERT INTO sql_profiles(id,name,kind,host,username,secret,share,trust_server_certificate)
        VALUES(:id,:name,:kind,:host,:username,:secret,:share,:trust_server_certificate) ON CONFLICT(id) DO UPDATE SET
        name=excluded.name,kind=excluded.kind,host=excluded.host,username=excluded.username,
        secret=excluded.secret,share=excluded.share,trust_server_certificate=excluded.trust_server_certificate""",
        dict(profile,id=profile_id,name=name,share=share))
    return profile_id
