"""Managed off-site archive destinations, durable deliveries and retention."""
from contextlib import nullcontext
import base64
import binascii
from datetime import datetime
import ipaddress
import json
import os
from pathlib import Path
import re
import subprocess
import tempfile
import uuid
from urllib.parse import urlsplit

import cloud
import engine
import job_control
from designer_agent import exchange, fingerprint, parse_private_key, ssh_library, validate_fingerprint, verify_fingerprint


PROTOCOLS={"sftp":"SSH / SFTP","ftp":"FTP / FTPS","webdav":"WebDAV"}
RETENTION=("recent","days","weeks","months","quarters","years")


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
    """)
    if "automatic" not in {row[1] for row in db.execute("PRAGMA table_info(archive_transfers)")}:
        db.execute("ALTER TABLE archive_transfers ADD COLUMN automatic INTEGER NOT NULL DEFAULT 1")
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
        for key in ("connection","revision","host_key","known_hosts"):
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
                  AND status IN ('sending','removing')""",(storage_id,)).fetchone():
        raise ValueError("Дождитесь завершения передачи или очистки этого хранилища.")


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
        WHERE ((j.status='success' AND (j.action IN ('backup','sql_backup','import_backup') AND a.kind IN ('dt','bak','pgdump')
          OR j.action IN ('backup_zip','vss_backup','legacy_zip') AND a.kind='zip'))
          OR (j.finished IS NOT NULL AND a.kind='dt'
              AND (a.name='before-change.dt' OR a.name GLOB '*_before-change_*.dt')))
        AND (? IS NULL OR j.id=?) AND (NOT ? OR a.base_id IN (SELECT value FROM json_each(?)))
        ORDER BY COALESCE(j.finished,j.created) DESC,a.rowid DESC LIMIT ?""",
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


def claim_file(db,args,row):
    profile=send_profile(db,args)
    current=datetime.now().timestamp()
    relative=engine.backup_relative_path(Path(row["path"]),row["job_id"])
    if relative is None:
        relative=engine.backup_location(row["base_name"],row["base_id"],row["id"],
                                        "before-change" if row["name"]=="before-change.dt" else "backup",
                                        row["kind"],created=datetime.fromisoformat(row["finished"] or row["created"]))
    key=f"dispatcher1c/{profile['id']}-{profile['revision']}/{relative.as_posix()}"
    db.execute("""INSERT INTO archive_transfers(storage_id,revision,artifact_id,job_id,base_id,archive_date,path,
                  object_key,destination,status,created,due,message,automatic) VALUES (?,?,?,?,?,?,?,?,?,'pending',?,0,'В очереди',0)
                  ON CONFLICT(storage_id,revision,artifact_id) DO UPDATE SET status='pending',automatic=0,message=excluded.message
                  WHERE status='cancelled'""",
               (profile["id"],profile["revision"],row["id"],row["job_id"],row["base_id"],
                row["finished"] or row["created"],row["path"],key,profile["name"],current))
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
                     AND base_id=? AND status='delivered' ORDER BY archive_date DESC,created DESC,artifact_id DESC""",
                    identity).fetchall()
    policy=profile["retention"]
    today=calendar(current.date())
    seen=set()
    for index,row in enumerate(rows):
        day=calendar(datetime.fromisoformat(row["archive_date"]).date())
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


def finish(db,item,profile,error,current):
    db.execute("""UPDATE archive_transfers SET status=?,message=? WHERE storage_id=? AND revision=? AND artifact_id=?""",
               ("error" if error else "delivered",f"Ошибка отправки: {error}" if error else "Архив отправлен и проверен.",
                *transfer_id(item)))
    if not error:
        mark_expiry(db,profile,item["base_id"],current)


def report_rows(db,job_id):
    return db.execute("""SELECT CASE WHEN status='removing' THEN 'delivered' ELSE status END status,
        message,attempts,path,destination || ' · ' || object_key destination,created,NULL due,0 can_retry
        FROM archive_transfers WHERE job_id=? ORDER BY created,storage_id,revision""",(job_id,))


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

    def run(self,command,*args,data=None,timeout=14400,missing_ok=False):
        try:
            needs_files=self.known_host or self.public_key
            with (tempfile.TemporaryDirectory(prefix="dispatcher-sftp-") if needs_files else nullcontext()) as directory:
                env=self.env.copy()
                if self.known_host:
                    file=Path(directory)/"known_hosts"
                    file.write_text(self.known_host,encoding="ascii")
                    env["RCLONE_CONFIG_ARCHIVE_KNOWN_HOSTS_FILE"]=str(file)
                if self.public_key:
                    file=Path(directory)/"identity.pub"
                    file.write_text(self.public_key+"\n",encoding="ascii")
                    env["RCLONE_CONFIG_ARCHIVE_KEY_FILE"]=str(file)
                result=job_control.run([str(self.binary),command,"--config","","--ask-password=false",
                                       "--contimeout","10s","--timeout","60s","--retries","1","--low-level-retries","1",*args],
                                      env=env,input=data,capture_output=True,timeout=timeout,kill_on_close=True,
                                      creationflags=subprocess.CREATE_NO_WINDOW)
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
        with tempfile.TemporaryDirectory(prefix="dispatcher-archive-check-") as directory:
            source=Path(directory)/"probe"
            contents=os.urandom(32)
            source.write_bytes(contents)
            self.run("copyto","--immutable",str(source),destination,timeout=24)
            try:
                if self.run("cat",destination,timeout=15)!=contents:
                    raise ValueError("Пробный файл прочитан с ошибкой.")
            finally:
                self.run("deletefile",destination,timeout=15,missing_ok=True)

    def upload(self,source,key,*,expected=None):
        with source.open("rb") as stream:
            digest=job_control.digest(stream,"sha256").hexdigest()
        if expected and digest!=expected:
            raise ValueError("Архив изменился после сохранения.")
        destination=self.root+key
        self.run("copyto","--immutable",str(source),destination)
        result=self.run("hashsum","SHA-256","--download",destination).split()
        if not result or result[0].decode("ascii",errors="replace").lower()!=digest:
            raise ValueError("Не совпала контрольная сумма внешнего архива.")

    def delete(self,key):
        if not re.fullmatch(r"dispatcher1c/[0-9a-f]{32}-[1-9][0-9]*/[0-9a-f]{32}/[0-9a-f]{32}\.(?:dt|zip|bak|pgdump)",key):
            raise ValueError("Очистка разрешена только для архивов диспетчера.")
        self.run("deletefile",self.root+key,timeout=60,missing_ok=True)
