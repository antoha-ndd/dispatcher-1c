"""Managed off-site archive destinations, durable deliveries and retention."""
from collections import deque
from contextlib import nullcontext
import base64
import binascii
from datetime import datetime
import hmac
import ipaddress
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import work_cleanup
import time
import uuid
from urllib.parse import urlsplit
import zipfile

import cloud
import engine
import job_control
from designer_agent import exchange, fingerprint, parse_private_key, ssh_library, validate_fingerprint, verify_fingerprint


PROTOCOLS={"sftp":"SSH / SFTP","ftp":"FTP / FTPS","webdav":"WebDAV"}
RETENTION=("recent","days","weeks","months","quarters","years")
ARCHIVE_FORMATS="dt|zip|bak|pgdump"
ARCHIVE_NAMESPACE=r"[0-9a-f]{32}-[1-9][0-9]*"
LEGACY_KEY=re.compile(rf"dispatcher1c/{ARCHIVE_NAMESPACE}/([0-9a-f]{{32}})/[0-9a-f]{{32}}\.({ARCHIVE_FORMATS})")
ARCHIVE_KEY=re.compile(
    rf"dispatcher1c/{ARCHIVE_NAMESPACE}/([\w .()-]{{1,33}}) \[([a-f0-9]{{8}})\]/"
    rf"(\d{{4}}-\d{{2}}-\d{{2}})/\1_\3_(\d{{2}}-\d{{2}}-\d{{2}})_\d{{6}}_([a-z-]+)_[0-9a-f]{{12}}\.({ARCHIVE_FORMATS})"
)


def prepare(db):
    db.executescript("""
        CREATE TABLE IF NOT EXISTS archive_storages(
            id TEXT PRIMARY KEY, name TEXT NOT NULL, revision INTEGER NOT NULL,
            connection TEXT NOT NULL, secret BLOB NOT NULL, schedule TEXT NOT NULL, retention TEXT NOT NULL,
            private_key BLOB NOT NULL DEFAULT X'');
        CREATE TABLE IF NOT EXISTS archive_transfers(
            storage_id TEXT NOT NULL, revision INTEGER NOT NULL, artifact_id TEXT NOT NULL,
            job_id TEXT NOT NULL, base_id TEXT NOT NULL, archive_date TEXT NOT NULL, path TEXT NOT NULL,
            object_key TEXT NOT NULL, destination TEXT NOT NULL, status TEXT NOT NULL,
            attempts INTEGER NOT NULL DEFAULT 0, created REAL NOT NULL, due REAL NOT NULL,
            message TEXT NOT NULL DEFAULT '', expire_due REAL,
            PRIMARY KEY(storage_id,revision,artifact_id));
        CREATE INDEX IF NOT EXISTS archive_transfer_jobs ON archive_transfers(job_id,status);
        CREATE INDEX IF NOT EXISTS archive_transfer_queue ON archive_transfers(status,due);
        CREATE INDEX IF NOT EXISTS archive_transfer_base ON archive_transfers(storage_id,revision,base_id);
        CREATE INDEX IF NOT EXISTS archive_transfer_object ON archive_transfers(object_key);
    """)
    transfer_columns={row[1] for row in db.execute("PRAGMA table_info(archive_transfers)")}
    if "automatic" not in transfer_columns:
        db.execute("ALTER TABLE archive_transfers ADD COLUMN automatic INTEGER NOT NULL DEFAULT 1")
    if "sha256" not in transfer_columns:
        db.execute("ALTER TABLE archive_transfers ADD COLUMN sha256 TEXT")
    if "private_key" not in {row[1] for row in db.execute("PRAGMA table_info(archive_storages)")}:
        db.execute("ALTER TABLE archive_storages ADD COLUMN private_key BLOB NOT NULL DEFAULT X''")
    db.execute("""UPDATE archive_transfers SET status='cancelled',message='Автоматическая отправка из карточки отключена.'
                  WHERE automatic AND status IN ('pending','error','sending')""")
    db.execute("""UPDATE archive_transfers SET status='error',message='Отправка была прервана перезапуском.'
                  WHERE status='sending'""")
    db.execute("UPDATE archive_transfers SET status='delivered' WHERE status='removing'")


def unpack(row):
    return {**{k:row[k] for k in row.keys() if k!="schedule"},**json.loads(row["connection"]),
            "retention":json.loads(row["retention"])}


def listed(db):
    profiles=[]
    for row in db.execute("SELECT * FROM archive_storages ORDER BY name COLLATE NOCASE,id"):
        profile=unpack(row)
        profile["has_password"]=bool(profile.pop("secret"))
        profile["has_private_key"]=bool(profile.pop("private_key"))
        if profile["kind"]=="sftp" and profile.get("auth")=="key" and profile["has_private_key"]:
            profile["auth"]="private"
        for key in ("connection","host_key","known_hosts"):
            profile.pop(key,None)
        profiles.append(profile)
    return profiles


def find(db, storage_id):
    row=db.execute("SELECT * FROM archive_storages WHERE id=?",(storage_id,)).fetchone()
    if row is None:
        raise ValueError("Хранилище не найдено.")
    return unpack(row)


def field(data,key,limit=260):
    value=data.get(key,"")
    if not isinstance(value,str) or len(value)>limit or any(ord(char)<32 for char in value):
        raise ValueError("Проверьте параметры внешнего хранилища.")
    return value.strip()


def ssh_public_key(value):
    from cryptography.hazmat.primitives import serialization
    from cryptography.exceptions import UnsupportedAlgorithm

    if not isinstance(value,str) or len(value)>12000 or not value.strip():
        raise ValueError("Вставьте текст открытого SSH-ключа пользователя.")
    value=value.strip().lstrip("\ufeff").strip()
    try:
        if value.startswith("---- BEGIN SSH2 PUBLIC KEY ----"):
            lines=value.splitlines()
            if lines[-1].strip()!="---- END SSH2 PUBLIC KEY ----":
                raise ValueError
            body=[]
            continued=False
            for entry in lines[1:-1]:
                if continued or ":" in entry:
                    continued=entry.rstrip().endswith("\\")
                elif entry.strip():
                    body.append(entry.strip())
            value="".join(body)
        if value.startswith("-----BEGIN "):
            key=serialization.load_pem_public_key(value.encode("ascii"))
        else:
            if re.fullmatch(r"[A-Za-z0-9+/=\s]+",value) and not re.match(r"\S+[ \t]+[A-Za-z0-9+/=]",value):
                compact="".join(value.split())
                wire=base64.b64decode(compact,validate=True)
                length=int.from_bytes(wire[:4],"big")
                if not 1<=length<=128 or len(wire)<=length+4:
                    raise ValueError
                algorithm=wire[4:4+length].decode("ascii")
                value=f"{algorithm} {compact}"
            key=serialization.load_ssh_public_identity(value.encode("utf-8"))
            if isinstance(key,serialization.SSHCertificate):
                if key.type!=serialization.SSHCertificateType.USER:
                    raise ValueError
                return key.public_bytes().decode("ascii")
        return key.public_bytes(serialization.Encoding.OpenSSH,serialization.PublicFormat.OpenSSH).decode("ascii")
    except (ValueError,TypeError,UnsupportedAlgorithm,binascii.Error):
        raise ValueError("Не удалось прочитать открытый SSH-ключ. Поддерживаются OpenSSH, SSH2, PEM и Base64.") from None


def sftp_credentials(data,parts,previous):
    if not parts["username"]:
        raise ValueError("Укажите пользователя SSH.")
    parts["auth"]=field(data,"auth") or "password"
    if parts["auth"]=="password":
        return b""
    if parts["auth"]=="private":
        contents=data.get("private_key","")
        passphrase=data.get("key_passphrase","")
        if not isinstance(contents,str) or len(contents)>16384 or not isinstance(passphrase,str) or len(passphrase)>512:
            raise ValueError("Проверьте закрытый ключ SSH и пароль к нему.")
        if not contents.strip():
            if previous and previous.get("private_key"):
                return previous["private_key"]
            raise ValueError("Вставьте закрытый SSH-ключ пользователя.")
        _,normalized=parse_private_key(ssh_library(),contents.encode("utf-8"),passphrase.encode("utf-8") if passphrase else None)
        return engine.protect(normalized)
    if parts["auth"]!="key":
        raise ValueError("Выберите способ входа в SSH.")
    public=ssh_public_key(data.get("client_public_key"))
    parts["client_public_key"]=public
    return previous["private_key"] if previous and public==previous.get("client_public_key") else b""


def server_address(data,default_port):
    host=field(data,"host").removeprefix("[").removesuffix("]")
    if ":" in host:
        try:
            host=str(ipaddress.IPv6Address(host))
        except ValueError:
            raise ValueError("Укажите имя или IP-адрес сервера отдельно от порта.") from None
    elif not re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9_.-]*",host):
        raise ValueError("Укажите имя или IP-адрес сервера отдельно от порта.")
    port=data.get("port") or default_port
    if type(port) is not int or not 1<=port<=65535:
        raise ValueError("Укажите порт от 1 до 65535.")
    return host.casefold(),port


def inspect_host(data):
    host,port=server_address(data,22)
    with exchange(host,port) as (_,_,key):
        return {"fingerprint":fingerprint(key)}


def sftp_host_options(data,parts,old):
    same_endpoint=old and all(old.get(key)==parts[key] for key in ("kind","host","port"))
    if same_endpoint:
        for key in ("fingerprint","host_key","known_hosts"):
            if old.get(key):
                parts[key]=old[key]
    if "fingerprint" in data:
        expected=field(data,"fingerprint",64)
        if expected:
            parts["fingerprint"]=validate_fingerprint(expected)
        else:
            parts.pop("fingerprint",None)


def connection_options(data,old=None):
    kind=field(data,"kind")
    if kind not in PROTOCOLS:
        raise ValueError("Выберите протокол SSH / SFTP, FTP или WebDAV.")
    parts={"kind":kind,"username":field(data,"username"),"folder":field(data,"folder",1000)}
    folder=parts["folder"].replace("\\","/")
    segments=folder.split("/")
    if any(part in (".","..") or ":" in part for part in segments):
        raise ValueError("Укажите каталог на хранилище без переходов в родительский каталог.")
    relative="/".join(part for part in segments if part)
    parts["folder"]=("/" if folder.startswith("/") and kind!="webdav" else "")+relative
    if kind=="webdav":
        url=field(data,"url",1500)
        parsed=urlsplit(url)
        if (parsed.scheme not in ("http","https") or not parsed.hostname or parsed.username is not None
            or parsed.password is not None or parsed.query or parsed.fragment or any(char.isspace() for char in url)):
            raise ValueError("Укажите HTTP или HTTPS адрес WebDAV без учётных данных и параметров.")
        if parsed.port is not None and not 1<=parsed.port<=65535:
            raise ValueError("Некорректный порт WebDAV.")
        parts.update(url=url.rstrip("/"))
    else:
        security=field(data,"security") or "plain"
        if kind=="ftp" and security not in ("plain","explicit","implicit"):
            raise ValueError("Выберите режим защиты FTP.")
        default_port=22 if kind=="sftp" else 990 if security=="implicit" else 21
        host,port=server_address(data,default_port)
        parts.update(host=host,port=port)
        if kind=="ftp":
            parts["security"]=security
        else:
            sftp_host_options(data,parts,old)
    previous=old if old and all(old.get(key)==parts.get(key) for key in ("kind","host","port","url","username","security")) else None
    private_key=sftp_credentials(data,parts,previous) if kind=="sftp" else b""
    password=data.get("password","")
    if not isinstance(password,str) or len(password)>512 or any(char in password for char in ("\r","\n","\0")):
        raise ValueError("Проверьте пароль хранилища.")
    if parts.get("auth") in ("key","private"):
        secret=b""
    elif password:
        secret=engine.protect(password.encode())
    elif previous and not data.get("clear_password"):
        secret=previous["secret"]
    else:
        secret=b""
    return {**parts,"secret":secret,"private_key":private_key}


def save(db,data,storage_id=""):
    current=datetime.now()
    old=find(db,storage_id) if storage_id else None
    name=field(data,"name",200)
    if not name:
        raise ValueError("Укажите название внешнего хранилища.")
    connection=connection_options(data,old)
    secret=connection.pop("secret")
    private_key=connection.pop("private_key")
    limits=data.get("retention",{})
    if not isinstance(limits,dict):
        raise ValueError("Проверьте глубину хранения архивов.")
    retention={key:limits.get(key,0) for key in RETENTION}
    if any(type(value) is not int or not 0<=value<=999 for value in retention.values()):
        raise ValueError("Глубина хранения указывается целым числом от 0 до 999.")
    if old:
        check_idle(db,storage_id)
        changed_target=any(old.get(key)!=connection.get(key) for key in
                           ("kind","host","port","url","username","folder","security"))
        revision=old["revision"]+int(changed_target)
    else:
        storage_id,revision=uuid.uuid4().hex,1
    db.execute("""INSERT INTO archive_storages(id,name,revision,connection,secret,schedule,retention,private_key)
               VALUES(?,?,?,?,?,'{}',?,?) ON CONFLICT(id) DO UPDATE SET
               name=excluded.name,revision=excluded.revision,connection=excluded.connection,secret=excluded.secret,
               schedule=excluded.schedule,retention=excluded.retention,private_key=excluded.private_key""",
               (storage_id,name,revision,json.dumps(connection),secret,json.dumps(retention),private_key))
    db.execute("""UPDATE archive_transfers SET status='cancelled',message='Назначение отправки изменилось.'
                  WHERE storage_id=? AND status IN ('pending','error') AND revision<>?""",(storage_id,revision))
    refresh_expiry(db,current,find(db,storage_id))
    return storage_id


def check_idle(db,storage_id):
    if db.execute("""SELECT 1 FROM archive_transfers WHERE storage_id=?
                  AND status IN ('sending','removing')""",(storage_id,)).fetchone() or db.execute(
        """SELECT 1 FROM jobs WHERE status IN ('queued','running')
           AND json_extract(args,'$.remote_archive.storage_id')=?""",(storage_id,)).fetchone():
        raise ValueError("Дождитесь завершения заданий с этим внешним хранилищем.")


def remove(db,storage_id):
    find(db,storage_id)
    check_idle(db,storage_id)
    db.execute("DELETE FROM archive_storages WHERE id=?",(storage_id,))
    db.execute("""UPDATE archive_transfers SET status='cancelled',message='Хранилище удалено из настроек.'
                 WHERE storage_id=? AND status IN ('pending','error')""",(storage_id,))


def archives(db,base_ids,job_id=None,*,latest=False,profile=None):
    return db.execute("""SELECT a.id,a.job_id,a.base_id,a.path,a.kind,a.name,j.base_name,j.created,j.finished,t.status transfer_status FROM artifacts a
        JOIN jobs j ON j.id=a.job_id JOIN bases b ON b.id=a.base_id
        LEFT JOIN archive_transfers t ON t.artifact_id=a.id AND t.storage_id=? AND t.revision=?
        WHERE ((j.status='success' AND (j.action IN ('backup','sql_backup','import_backup','backup_zip') AND a.kind='dt_zip'
          OR j.action IN ('backup','sql_backup','import_backup') AND a.kind IN ('dt','bak','pgdump')
          OR j.action IN ('backup_zip','vss_backup','legacy_zip') AND a.kind='zip'))
          OR (j.finished IS NOT NULL AND a.kind IN ('dt','dt_zip','bak','pgdump')
              AND (a.name='before-change.'||a.kind OR a.name GLOB '*_before-change_*.'||
                   CASE WHEN a.kind='dt_zip' THEN 'zip' ELSE a.kind END)))
        AND (? IS NULL OR j.id=?) AND (NOT ? OR a.base_id IN (SELECT value FROM json_each(?)))
        ORDER BY julianday(COALESCE(j.finished,j.created)) DESC,j.rowid DESC,
          (a.kind IN ('bak','pgdump')) DESC,a.rowid DESC LIMIT ?""",
        (profile["id"] if profile else None,profile["revision"] if profile else None,
         job_id,job_id,bool(base_ids),json.dumps(base_ids),1 if latest else -1))


def send_options(db,data):
    profile=find(db,field(data,"storage_id",64))
    mode=data.get("archive_mode","all")
    if mode not in ("all","latest"):
        raise ValueError("Выберите последнюю копию или все недоставленные архивы.")
    return dict(storage_id=profile["id"],storage_revision=profile["revision"],archive_mode=mode)


def send_profile(db,args):
    profile=find(db,args["storage_id"])
    if profile["revision"]!=args["storage_revision"]:
        raise ValueError("Назначение хранилища изменилось. Выберите его заново.")
    return profile


def describe_object(key):
    match=ARCHIVE_KEY.fullmatch(key)
    if match:
        name,base,day,hour,purpose,kind=match.groups()
        try:
            created=datetime.fromisoformat(day+"T"+hour.replace("-",":")).isoformat(timespec="seconds")
        except ValueError:
            return None
        return dict(source_id=base,source=name,created=created,purpose=purpose,kind=kind)
    match=LEGACY_KEY.fullmatch(key)
    if match:
        base,kind=match.groups()
        return dict(source_id=base[:8],source="База "+base[:8],created="",purpose="",kind=kind)


def restore_modes(kind,purpose):
    if kind=="zip" and purpose=="vss":
        return ["new"]
    if kind=="dt" or (kind=="zip" and purpose!="legacy"):
        return ["new","existing"]
    return []


def object_version(info):
    size,modified=info.get("Size"),info.get("ModTime","")
    if not info.get("IsDir") and type(size) is int and size>0 and isinstance(modified,str) and len(modified)<=64:
        return dict(size=size,modified=modified)


def selection_token(secret,profile,item):
    payload=base64.urlsafe_b64encode(json.dumps({
        **item,"storage_id":profile["id"],"storage_revision":profile["revision"],"expires":int(time.time())+1800
    },ensure_ascii=False,separators=(",",":")).encode("utf-8")).decode("ascii")
    return payload+"."+hmac.digest(secret,payload.encode("ascii"),"sha256").hex()


def selected_object(secret,value):
    if isinstance(value,str) and len(value)<=8192 and re.fullmatch(r"[A-Za-z0-9_=-]+\.[a-f0-9]{64}",value):
        payload,signature=value.split(".")
        if hmac.compare_digest(signature,hmac.digest(secret,payload.encode("ascii"),"sha256").hex()):
            item=json.loads(base64.urlsafe_b64decode(payload))
            if item.pop("expires")>=time.time() and describe_object(item["key"]):
                return item
    raise ValueError("Выбор копии устарел. Обновите список внешних копий и выберите файл заново.")


def remote_catalog(db,profile,objects,secret,*,source="",offset=0):
    items={}
    for info in objects:
        relative=info.get("Path")
        if not isinstance(relative,str):
            continue
        key="dispatcher1c/"+relative
        details=describe_object(key)
        version=object_version(info)
        if details and version:
            items[key]=dict(details,**version,key=key,filename=key.rsplit("/",1)[1],sha256="")
    if items:
        rows=db.execute("""SELECT t.object_key,t.archive_date,t.sha256 transfer_hash,i.sha256 local_hash,
                                  COALESCE(j.base_name,b.name) base_name,j.action,t.status
                           FROM json_each(?) keys JOIN archive_transfers t ON t.object_key=keys.value
                           LEFT JOIN artifact_integrity i ON i.artifact_id=t.artifact_id
                           LEFT JOIN jobs j ON j.id=t.job_id LEFT JOIN bases b ON b.id=t.base_id""",
                        (json.dumps(list(items)),))
        for row in rows:
            item=items[row["object_key"]]
            if row["base_name"]:
                item["source"]=row["base_name"]
            if row["action"] in ("vss_backup","legacy_zip") and item["kind"]=="zip":
                item["purpose"]="vss" if row["action"]=="vss_backup" else "legacy"
            if row["status"] in ("sending","removing"):
                item["busy"]=True
            item["created"]=row["archive_date"]
            item["sha256"]=row["transfer_hash"] or row["local_hash"] or ""
    available=[item for item in items.values() if not item.get("busy")]
    def creation_order(item):
        try:
            stamp=datetime.fromisoformat(item["created"] or item["modified"]).astimezone()
            return stamp.timestamp(),item["key"]
        except (ValueError,OSError,OverflowError):
            return 0,item["key"]
    available.sort(key=creation_order,reverse=True)
    groups={}
    for item in available:
        group=groups.setdefault(item["source_id"],dict(id=item["source_id"],name=item["source"],count=0))
        group["count"]+=1
    # An empty filtered result is meaningful. Never silently broaden the selection.
    listed=[item for item in available if not source or item["source_id"]==source]
    page=listed[offset:offset+100]
    return dict(source=source,sources=sorted(groups.values(),key=lambda item:(item["name"].casefold(),item["id"])),
                items=[dict(key=item["key"],source=item["source"],source_id=item["source_id"],filename=item["filename"],
                            created=local_archive_time(item["created"] or item["modified"]),
                            kind=item["kind"],purpose=item["purpose"],
                            size=item["size"],verified=bool(item["sha256"]),modes=restore_modes(item["kind"],item["purpose"]),
                            selection=selection_token(secret,profile,item)) for item in page],
                total=len(listed),next_offset=offset+100 if offset+100<len(listed) else None)


def local_archive_time(value):
    try:
        return datetime.fromisoformat(value).astimezone().isoformat(timespec="seconds")
    except (ValueError,OSError,OverflowError):
        return ""


def claim_file(db,args,row):
    profile=send_profile(db,args)
    current=datetime.now().timestamp()
    archive_date=datetime.fromisoformat(row["finished"] or row["created"]).astimezone()
    relative=engine.backup_relative_path(Path(row["path"]),row["job_id"])
    if relative is None:
        relative=engine.backup_location(row["base_name"],row["base_id"],row["id"],
                                        "before-change" if row["name"]==f"before-change.{row['kind']}" else "backup",
                                        row["kind"],created=archive_date)
    key=f"dispatcher1c/{profile['id']}-{profile['revision']}/{relative.as_posix()}"
    db.execute("""INSERT INTO archive_transfers(storage_id,revision,artifact_id,job_id,base_id,archive_date,path,
                  object_key,destination,status,created,due,message,automatic) VALUES (?,?,?,?,?,?,?,?,?,'pending',?,0,'В очереди',0)
                  ON CONFLICT(storage_id,revision,artifact_id) DO UPDATE SET status='pending',automatic=0,message=excluded.message
                  WHERE status='cancelled'""",
               (profile["id"],profile["revision"],row["id"],row["job_id"],row["base_id"],
                archive_date.isoformat(),row["path"],key,profile["name"],current))
    identity=(profile["id"],profile["revision"],row["id"])
    item=dict(db.execute("SELECT * FROM archive_transfers WHERE storage_id=? AND revision=? AND artifact_id=?",identity).fetchone())
    if item["status"] in ("pending","error"):
        db.execute("""UPDATE archive_transfers SET status='sending',attempts=attempts+1
                      WHERE storage_id=? AND revision=? AND artifact_id=?""",identity)
    return item,profile


def calendar(day):
    month=day.year*12+day.month-1
    return (day.toordinal(),(day.toordinal()-1)//7,month,month//3,day.year)


def mark_expiry(db,profile,base_id,current):
    identity=(profile["id"],profile["revision"],base_id)
    rows=db.execute("""SELECT artifact_id,archive_date FROM archive_transfers WHERE storage_id=? AND revision=?
                     AND base_id=? AND status='delivered'
                     ORDER BY julianday(archive_date) DESC,created DESC,artifact_id DESC""",
                    identity).fetchall()
    policy=profile["retention"]
    today=calendar(current.date())
    seen=set()
    for index,row in enumerate(rows):
        day=calendar(datetime.fromisoformat(row["archive_date"]).astimezone().date())
        keep=not any(policy.values()) or index<max(1,policy["recent"])
        for key,period,latest in zip(RETENTION[1:],day,today):
            if 0<=latest-period<policy[key] and (key,period) not in seen:
                seen.add((key,period))
                keep=True
        db.execute("""UPDATE archive_transfers SET expire_due=CASE WHEN ? THEN NULL ELSE COALESCE(expire_due,?) END
                      WHERE storage_id=? AND revision=? AND base_id=? AND artifact_id=?""",
                   (keep,current.timestamp(),*identity,row["artifact_id"]))


def refresh_expiry(db,current,profile=None):
    if profile is None:
        for row in db.execute("SELECT * FROM archive_storages"):
            refresh_expiry(db,current,unpack(row))
        return
    for base in db.execute("""SELECT DISTINCT base_id FROM archive_transfers WHERE storage_id=? AND revision=?
                           AND status='delivered'""",(profile["id"],profile["revision"])):
        mark_expiry(db,profile,base["base_id"],current)


def active(db):
    return db.execute("SELECT 1 FROM archive_transfers WHERE status IN ('sending','removing')").fetchone()


def claim_expired(db,current):
    row=db.execute("""SELECT t.* FROM archive_transfers t JOIN archive_storages s ON s.id=t.storage_id
        AND s.revision=t.revision WHERE t.status='delivered' AND t.expire_due<=?
        AND NOT EXISTS (SELECT 1 FROM jobs WHERE status IN ('queued','running')
                        AND json_extract(args,'$.remote_archive.key')=t.object_key)
        ORDER BY t.expire_due,t.created LIMIT 1""",(current,)).fetchone()
    if row is None:
        return None
    item=dict(row)
    db.execute("""UPDATE archive_transfers SET status='removing'
                  WHERE storage_id=? AND revision=? AND artifact_id=?""",transfer_id(item))
    return item,find(db,item["storage_id"])


def transfer_id(item):
    return item["storage_id"],item["revision"],item["artifact_id"]


def finish_cleanup(db,item,error,current):
    db.execute("""UPDATE archive_transfers SET status=?,expire_due=?,message=?
                  WHERE storage_id=? AND revision=? AND artifact_id=?""",
               ("delivered" if error else "expired",current.timestamp()+3600 if error else None,
                f"Ошибка очистки хранилища: {error}" if error else "Удалено по правилам хранения.",*transfer_id(item)))


def finish(db,item,profile,error,current,*,sha256=None):
    db.execute("""UPDATE archive_transfers SET status=?,message=?,sha256=COALESCE(?,sha256)
                  WHERE storage_id=? AND revision=? AND artifact_id=?""",
               ("error" if error else "delivered",f"Ошибка отправки: {error}" if error else "Архив отправлен и проверен.",
                sha256 if not error else None,*transfer_id(item)))
    if not error:
        mark_expiry(db,profile,item["base_id"],current)


def report_rows(db,job_id):
    return db.execute("""SELECT CASE WHEN status='removing' THEN 'delivered' ELSE status END status,
        message,attempts,path,destination || ' · ' || object_key destination,created,NULL due,0 can_retry
        FROM archive_transfers WHERE job_id=? ORDER BY created,storage_id,revision""",(job_id,))


class TransferProgress:
    """One file at a time. Every pass over the file has its own byte counter."""

    def __init__(self, filename, size, index=1, count=1):
        self.file = dict(filename=filename, total_bytes=size, file_index=index, file_count=count)
        self.samples = deque()
        self.phase = None
        self(0, "prepare")

    def __call__(self, transferred, phase):
        now = time.monotonic()
        size = self.file["total_bytes"]
        done = min(size, max(0, transferred))
        if self.phase != phase or done < self.samples[-1][1]:
            self.samples.clear()
            self.phase = phase
            self.started = self.moved = now
        if self.samples and done != self.samples[-1][1]:
            self.moved = now
        # The local hash reader can report thousands of chunks per second.
        if self.samples and now - self.samples[-1][0] < .25 and done < size:
            return
        self.samples.append((now, done))
        while len(self.samples)>2 and self.samples[1][0] < now-6:
            self.samples.popleft()
        first, start_bytes = self.samples[0]
        speed = round((done-start_bytes)/(now-first)) if now-first >= .5 else 0
        # Publish a single immutable snapshot for concurrent history/report readers.
        self.latest = (self.started, self.moved, dict(self.file, phase=phase, bytes=done,
            percent=done*100//size if size else None, bytes_per_second=speed))

    def snapshot(self):
        started, moved, data = self.latest
        now = time.monotonic()
        idle = int(now-moved)
        remaining = data["total_bytes"]-data["bytes"]
        speed = data["bytes_per_second"] if idle<5 and remaining else 0
        return dict(data, elapsed_seconds=int(now-started), idle_seconds=idle, bytes_per_second=speed,
                    eta_seconds=(remaining+speed-1)//speed if speed else None)


def local_checksum(path, phase, on_progress):
    if on_progress is None:
        return engine.sha(path)
    on_progress(0, phase)
    with path.open("rb") as stream:
        return job_control.digest(stream, "sha256", on_bytes=lambda n:on_progress(n, phase)).hexdigest()


def run_transfer(command, log_file, on_bytes, **options):
    messages = deque(maxlen=12)
    with log_file.open("wb") as target, log_file.open("rb") as reader:
        def read_updates():
            while True:
                offset=reader.tell()
                line=reader.readline()
                if not line.endswith(b"\n"):
                    reader.seek(offset)
                    return
                try:
                    entry=json.loads(line)
                except ValueError:
                    messages.append(line.decode("utf-8",errors="replace").strip())
                    continue
                if not isinstance(entry,dict):
                    continue
                stats=entry.get("stats")
                if isinstance(stats,dict):
                    transferred=stats.get("bytes")
                    if type(transferred) is int and transferred>=0:
                        on_bytes(transferred)
                elif isinstance(entry.get("msg"),str):
                    messages.append(entry["msg"])

        result=job_control.run(command,stdout=subprocess.PIPE,stderr=target,on_poll=read_updates,**options)
        read_updates()
        trailing=reader.read().decode("utf-8",errors="replace").strip()
        if trailing:
            messages.append(trailing)
    result.stderr="\n".join(messages).encode("utf-8")
    return result


class Transport:
    def __init__(self,profile):
        self.binary=cloud.executable()
        if self.binary is None:
            raise ValueError("Для внешнего хранилища нужен rclone из комплекта диспетчера.")
        self.env={key:value for key,value in os.environ.items() if not key.upper().startswith("RCLONE_")}
        self.known_host=""
        self.public_key=""
        kind=profile["kind"]
        options={"type":kind,"user":profile["username"]}
        if kind=="webdav":
            options.update(url=profile["url"],vendor="other")
        else:
            options.update(host=profile["host"],port=str(profile["port"]))
            if kind=="sftp":
                options["disable_hashcheck"]="true"
                host_key=profile.get("host_key")
                if profile.get("fingerprint"):
                    with exchange(profile["host"],profile["port"]) as (_,transport,key):
                        verify_fingerprint(key,profile["fingerprint"])
                        host_key=f"{key.get_name()} {key.get_base64()}"
                        options["host_key_algorithms"]=transport.host_key_type
                if host_key:
                    address=profile["host"] if profile["port"]==22 else f"[{profile['host']}]:{profile['port']}"
                    self.known_host=address+" "+host_key+"\n"
                else:
                    known_hosts=Path(profile.get("known_hosts") or Path.home()/".ssh"/"known_hosts")
                    if not known_hosts.is_absolute() or not known_hosts.is_file():
                        raise ValueError("Укажите проверенный отпечаток ключа SSH-сервера в настройках SFTP-хранилища "
                                         f"или добавьте ключ в {known_hosts}.")
                    options["known_hosts_file"]=str(known_hosts)
                if profile.get("auth") in ("key","private"):
                    if profile.get("private_key"):
                        private=engine.protect(profile["private_key"],decrypt=True).decode("ascii")
                        options["key_pem"]=private.replace("\n","\\n")
                    elif profile["auth"]=="key":
                        self.public_key=profile["client_public_key"]
                        options["key_use_agent"]="true"
                    else:
                        raise ValueError("Вставьте закрытый SSH-ключ пользователя.")
                elif not profile["secret"]:
                    raise ValueError("Укажите пароль пользователя SSH.")
            else:
                options.update(tls=str(profile["security"]=="implicit").lower(),
                               explicit_tls=str(profile["security"]=="explicit").lower())
        self.password=engine.protect(profile["secret"],decrypt=True).decode() if profile["secret"] else ""
        if self.password:
            options["pass"]=self.run("obscure","-",data=self.password.encode()+b"\n",timeout=8).strip().decode("ascii")
        self.env.update({f"RCLONE_CONFIG_ARCHIVE_{key.upper()}":value for key,value in options.items()})
        self.root="archive:"+(profile["folder"].rstrip("/")+"/" if profile["folder"] else "")

    def run(self,command,*args,data=None,timeout=14400,missing_ok=False,on_bytes=None):
        try:
            needs_files=self.known_host or self.public_key or on_bytes is not None
            with (work_cleanup.scratch("transfer") if needs_files else nullcontext()) as directory:
                env=self.env.copy()
                if self.known_host:
                    file=Path(directory)/"known_hosts"
                    file.write_text(self.known_host,encoding="ascii")
                    env["RCLONE_CONFIG_ARCHIVE_KNOWN_HOSTS_FILE"]=str(file)
                if self.public_key:
                    file=Path(directory)/"identity.pub"
                    file.write_text(self.public_key+"\n",encoding="ascii")
                    env["RCLONE_CONFIG_ARCHIVE_KEY_FILE"]=str(file)
                invocation=[str(self.binary),command,"--config","","--ask-password=false",
                            "--contimeout","10s","--timeout","60s","--retries","1","--low-level-retries","1",*args]
                options=dict(env=env,input=data,timeout=timeout,kill_on_close=True,creationflags=subprocess.CREATE_NO_WINDOW)
                if on_bytes is not None:
                    invocation.extend(("--use-json-log","--stats","1s","--stats-log-level","NOTICE"))
                    result=run_transfer(invocation,Path(directory)/"transfer.log",on_bytes,**options)
                else:
                    result=job_control.run(invocation,capture_output=True,**options)
        except subprocess.TimeoutExpired:
            raise ValueError("Истекло время операции с внешним хранилищем.") from None
        if result.returncode and not (missing_ok and result.returncode in (3,4)):
            details=result.stderr.decode("utf-8",errors="replace").strip()
            if self.public_key and "private key not found in the ssh-agent" in details:
                raise ValueError("В SSH-агенте учётной записи Диспетчера нет закрытого ключа для указанного открытого ключа.")
            if self.public_key and ("connect to ssh-agent" in details or "read ssh agent signers" in details):
                raise ValueError("Диспетчеру недоступен SSH-агент. Проверьте службу OpenSSH Authentication Agent.")
            if "PRIVATE KEY-----" in details:
                details="rclone не удалось использовать закрытый ключ SSH."
            for secret in (self.password,self.env.get("RCLONE_CONFIG_ARCHIVE_PASS","")):
                if secret:
                    details=details.replace(secret,"••••")
            raise ValueError(details[-1000:] or f"rclone вернул код {result.returncode}.")
        return result.stdout

    def check(self):
        key="dispatcher1c/.access-"+uuid.uuid4().hex
        destination=self.root+key
        with work_cleanup.scratch("probe") as directory:
            source=Path(directory)/"probe"
            contents=os.urandom(32)
            source.write_bytes(contents)
            try:
                self.run("copyto","--immutable",str(source),destination,timeout=24)
                if self.run("cat",destination,timeout=15)!=contents:
                    raise ValueError("Пробный файл прочитан с ошибкой.")
            except Exception as error:
                try:
                    self.run("deletefile",destination,timeout=15,missing_ok=True)
                except (OSError,ValueError) as cleanup:
                    raise ValueError(f"{error} Не удалось убрать пробный файл {key}: {cleanup}") from error
                raise
            self.run("deletefile",destination,timeout=15,missing_ok=True)

    def upload(self,source,key,*,expected=None,on_progress=None):
        size=source.stat().st_size
        digest=local_checksum(source,"hash_source",on_progress)
        if source.stat().st_size!=size or (expected and digest!=expected):
            raise ValueError("Архив изменился после сохранения.")
        destination=self.root+key
        on_bytes=None
        if on_progress is not None:
            on_progress(0,"upload")
            on_bytes=lambda transferred: on_progress(transferred,"upload")
        self.run("copyto","--immutable",str(source),destination,on_bytes=on_bytes)
        if self.checksum(destination,on_progress)!=digest:
            raise ValueError("Не совпала контрольная сумма внешнего архива.")
        return digest

    def checksum(self,remote,on_progress=None):
        on_bytes=None
        if on_progress is not None:
            on_progress(0,"verify")
            on_bytes=lambda count:on_progress(count,"verify")
        result=self.run("hashsum","SHA-256","--download",remote,on_bytes=on_bytes).split()
        if not result or not re.fullmatch(rb"[a-fA-F0-9]{64}",result[0]):
            raise ValueError("Не удалось прочитать SHA-256 внешнего архива.")
        return result[0].decode("ascii").lower()

    def objects(self):
        output=self.run("lsjson","--files-only","--recursive","--max-depth","4","--no-mimetype",
                        self.root+"dispatcher1c",timeout=60,missing_ok=True)
        rows=json.loads(output) if output.strip() else []
        if not isinstance(rows,list) or any(not isinstance(row,dict) for row in rows):
            raise ValueError("Хранилище вернуло некорректный список файлов.")
        return rows

    def download(self,item,target,on_progress):
        key=item["key"]
        if not describe_object(key):
            raise ValueError("Выберите архив Диспетчера из каталога хранилища.")
        remote=self.root+key
        version={name:item[name] for name in ("size","modified")}

        def verify_version():
            output=self.run("lsjson","--stat","--no-mimetype",remote,timeout=30,missing_ok=True)
            info=json.loads(output) if output.strip() else {}
            if not isinstance(info,dict) or object_version(info)!=version:
                raise ValueError("Файл в хранилище исчез или изменился. Обновите список копий.")

        verify_version()
        require_free_space(target.parent,item["size"])
        on_progress(0,"download")
        self.run("copyto","--immutable",remote,str(target),on_bytes=lambda count:on_progress(count,"download"))
        digest=local_checksum(target,"hash_download",on_progress)
        expected=item["sha256"] or self.checksum(remote,on_progress)
        if target.stat().st_size!=item["size"] or digest!=expected:
            raise ValueError("Размер или SHA-256 скачанного архива не совпадает.")
        on_progress(0,"confirm")
        verify_version()
        return digest

    def delete(self,key):
        if not LEGACY_KEY.fullmatch(key):
            raise ValueError("Очистка разрешена только для архивов диспетчера.")
        self.run("deletefile",self.root+key,timeout=60,missing_ok=True)


def require_free_space(directory,size):
    if shutil.disk_usage(directory).free<size:
        raise ValueError(f"Недостаточно места для архива ({size:,} байт) в {directory}.")


def unpack_backup(stream,folder,*,new_target):
    with zipfile.ZipFile(stream) as archive:
        files=[entry for entry in archive.infolist() if not entry.is_dir()]
        if len(files)!=1 or not re.fullmatch(r"[^/\\:]+\.(?:dt|1cd)",files[0].filename,re.I):
            raise ValueError("Для восстановления ZIP должен содержать один файл DT или снимок 1Cv8.1CD.")
        entry=files[0]
        snapshot=entry.filename.casefold()=="1cv8.1cd"
        if not snapshot and not entry.filename.casefold().endswith(".dt"):
            raise ValueError("В ZIP отсутствует DT или снимок 1Cv8.1CD.")
        if snapshot and not new_target:
            raise ValueError("Снимок 1Cv8.1CD можно восстановить в новую файловую базу.")
        require_free_space(folder,entry.file_size)
        path=folder/("1Cv8.1CD" if snapshot else "source.dt")
        with archive.open(entry) as source,path.open("xb") as target:
            job_control.copy_stream(source,target)
        if path.stat().st_size!=entry.file_size:
            raise ValueError("Размер распакованного файла не совпадает с данными ZIP.")
    return path


def check_backup_header(path):
    with path.open("rb") as stream:
        header=stream.read(16)
    if len(header)<16 or not header.startswith(b"1CDBMSV8" if path.suffix==".1CD" else b"1CIBDmp"):
        raise ValueError("Заголовок файла не соответствует формату базы 1С.")


def restore_file(path,digest,folder,*,new_target):
    if path.suffix==".zip":
        path=unpack_backup(path,folder,new_target=new_target)
        digest=engine.sha(path)
    check_backup_header(path)
    return path,digest


def install_snapshot(source,digest,connection):
    target=Path(connection)
    if target.exists() or not target.parent.is_dir():
        raise ValueError("Для снимка выберите новую папку внутри существующего каталога.")
    require_free_space(target.parent,source.stat().st_size)
    with work_cleanup.staging(target.parent) as staging:
        copy=staging/"1Cv8.1CD"
        with source.open("rb") as stream,copy.open("xb") as output:
            job_control.copy_stream(stream,output)
        if engine.sha(copy)!=digest:
            raise ValueError("Контрольная сумма файла базы изменилась во время копирования.")
        job_control.check()
        staging.rename(target)
