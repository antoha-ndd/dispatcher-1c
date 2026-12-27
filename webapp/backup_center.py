"""Backup coverage, independent repeat checks and isolated database restores."""
import json
import os
from pathlib import Path
import re
import tempfile
import zipfile

import engine
import job_control
import job_reports
import native_backups as native
import sql_profiles

ACTIONS = ("verify_archive","restore_database_new")
BACKUPS = {"backup","backup_zip","sql_backup","vss_backup","legacy_zip"}


def prepare(db):
    db.execute("""CREATE TABLE IF NOT EXISTS backup_checks(
        artifact TEXT PRIMARY KEY, checked TEXT, ok INTEGER, job TEXT)""")
    db.execute("""CREATE TABLE IF NOT EXISTS backup_deadlines(
        base_id TEXT PRIMARY KEY, hours INTEGER NOT NULL)""")


def coverage(desk):
    with desk.db() as db:
        scheduled = {r[0] for r in db.execute("SELECT base_id,action FROM schedules WHERE enabled") if r[1] in BACKUPS}
        for row in db.execute("SELECT plan FROM group_schedules WHERE enabled"):
            plan = json.loads(row[0])
            if BACKUPS.intersection(plan["actions"]):
                scheduled.update(plan["base_ids"])
        bases = {r["id"]:dict(r,scheduled=r["id"] in scheduled,latest=None,attempt=None)
                 for r in db.execute("""SELECT b.id,b.name,b.connection,b.kind,COALESCE(d.hours,24) hours
                 FROM bases b LEFT JOIN backup_deadlines d ON b.id=d.base_id
                 WHERE b.kind IN ('server','file','legacy') AND NOT EXISTS
                 (SELECT 1 FROM archived_bases ar WHERE ar.id=b.id) ORDER BY b.name COLLATE NOCASE""")}
        for r in db.execute("""SELECT j.base_id,j.id,j.status,j.finished,j.action,j.message FROM jobs j
            WHERE j.action IN ('backup','backup_zip','sql_backup','vss_backup','legacy_zip')
            AND j.status NOT IN ('cancelled','queued','running') ORDER BY j.rowid DESC"""):
            base = bases.get(r["base_id"])
            if base and not base["attempt"]:
                base["attempt"] = dict(r)
        copies = []
        size = 0
        count = 0
        for row in db.execute("""SELECT a.id,a.name,a.base_id,a.job_id,a.kind,i.size,j.finished,
                x.checked,x.ok,x.job check_job,d.status delivery,j.action,
                (julianday('now')-julianday(j.finished))*24 age
            FROM artifacts a JOIN jobs j ON j.id=a.job_id
            LEFT JOIN artifact_integrity i ON i.artifact_id=a.id
            LEFT JOIN target_generations t ON t.base_id=a.base_id
            LEFT JOIN deliveries d ON d.job_id=j.id LEFT JOIN backup_checks x ON x.artifact=a.id
            WHERE a.kind IN ('dt','dt_zip','bak','pgdump','zip') AND j.status IN ('success','warning')
              AND j.action IN ('backup','backup_zip','sql_backup','vss_backup','legacy_zip')
              AND COALESCE(t.generation,'')=COALESCE(i.generation,'')
            ORDER BY julianday(j.finished) DESC,a.rowid DESC"""):
            base = bases.get(row["base_id"])
            if not base:
                continue
            entry = dict(row)
            if not base["latest"]:
                base["latest"] = entry
            count += 1
            size += entry["size"] or 0
            if len(copies)<500:
                copies.append(entry)
    return dict(bases=list(bases.values()),copies=copies,size=size,count=count)


def fetch(db, artifact):
    row = db.execute("""SELECT a.*,i.sha256,i.generation,i.size FROM artifacts a
         JOIN artifact_integrity i ON i.artifact_id=a.id JOIN jobs j ON j.id=a.job_id
         LEFT JOIN target_generations t ON t.base_id=a.base_id JOIN bases b ON b.id=a.base_id
         WHERE a.id=? AND i.generation=COALESCE(t.generation,'') AND j.status IN ('success','warning')
         AND a.kind IN ('dt','dt_zip','bak','pgdump','zip')
         AND j.action IN ('backup','backup_zip','sql_backup','vss_backup','legacy_zip')""",(artifact,)).fetchone()
    if not row:
        raise ValueError("Нужна зарегистрированная копия текущего подключения с исходной SHA-256.")
    return dict(row)


def destination(db, entry, data):
    profile = sql_profiles.find(db,str(data.get("profile","")))
    target = data.get("target")
    if {"bak":"mssql","pgdump":"postgres"}.get(entry["kind"])!=profile["kind"]:
        raise ValueError("Укажите профиль СУБД, соответствующий формату файла.")
    if not isinstance(target,str) or not re.fullmatch(r"[a-zA-Z][a-zA-Z0-9_]{0,62}",target):
        raise ValueError("Имя новой БД должно начинаться с латинской буквы. Допустимы буквы, цифры и подчёркивания.")
    if target.casefold() in {"master","msdb","model","tempdb","postgres","template0","template1"}:
        raise ValueError("Укажите имя новой пользовательской базы.")
    if profile["host"]!=data.get("host") or data.get("confirm") is not True or data.get("repeat")!=target:
        raise ValueError("Проверьте сервер и повторите имя новой БД для подтверждения.")
    return profile


def submit(desk, data):
    with desk.db() as db:
        db.execute("BEGIN IMMEDIATE")
        entry = fetch(db,str(data.get("id","")))
        if entry["base_id"]!=data.get("base_id"):
            raise ValueError("Источник изменился.")
        base = desk.require_active_base(db,entry["base_id"])
        action = data.get("action")
        if action not in ACTIONS:
            raise ValueError("Выберите проверку или восстановление.")
        args = dict(artifact_id=entry["id"],digest=entry["sha256"],trigger="manual")
        if action=="restore_database_new":
            profile = destination(db,entry,data)
            args.update(profile=profile["id"],host=profile["host"],target=data["target"],
                        repeat=data["target"],confirm=True,username=profile["username"],share=profile["share"])
        jid = desk.enqueue(db,base,action,args)
    desk.wake.set()
    return dict(id=jid)


def deadline(desk,data):
    hours = data.get("hours")
    if type(hours) is not int or not 1<=hours<=87600:
        raise ValueError("Задайте срок от 1 до 87600 часов.")
    with desk.db() as db:
        bid = str(data.get("base_id",""))
        if not db.execute("SELECT 1 FROM bases WHERE id=? AND kind!='web'",(bid,)).fetchone():
            raise ValueError("База не найдена.")
        db.execute("INSERT OR REPLACE INTO backup_deadlines VALUES(?,?)",(bid,hours))
    return dict(ok=True)


def restore_mssql(profile, source, target, env, options, password, digest):
    share = native.sql_share_directory(profile["sql_share"])
    cmd = [native.utility("sqlcmd"),"-b","-x","-r","1","-W","-w","65535","-h","-1","-s","|","-d","master",*options]
    def query(statement):
        return native.run([*cmd,"-Q","SET NOCOUNT ON; "+statement],env,password=password,capture=True)
    guard = f"IF DB_ID(N'{target}') IS NOT NULL BEGIN RAISERROR(N'БД уже существует',16,1); RETURN; END; "
    with tempfile.TemporaryDirectory(dir=share,prefix="d1c-restore-") as directory:
        path = Path(directory)/"verified.bak"
        with source.open("rb") as src, path.open("xb") as dst:
            job_control.copy_stream(src,dst)
        if engine.sha(path)!=digest:
            raise ValueError("Контрольная сумма промежуточного BAK не совпала.")
        file = "N'"+str(path).replace("'","''")+"'"
        query(guard+f"RESTORE VERIFYONLY FROM DISK={file} WITH CHECKSUM;")
        files = query(f"RESTORE FILELISTONLY FROM DISK={file};")
        defaults = query("SELECT CONVERT(nvarchar(4000),SERVERPROPERTY('InstanceDefaultDataPath')), "
                         "CONVERT(nvarchar(4000),SERVERPROPERTY('InstanceDefaultLogPath'));").strip().split("|")
        if len(defaults)!=2 or not all(root.endswith(("\\","/")) and "\n" not in root for root in defaults):
            raise ValueError("SQL Server не сообщил каталоги данных и журнала.")
        moves = []
        for line in files.splitlines():
            if not line.strip():
                continue
            parts = line.split("|")
            if len(parts)<5 or parts[2] not in ("D","L") or not parts[4].isdigit():
                raise ValueError("Проверьте состав файлов BAK. Поддерживаются файлы данных и журнала.")
            logical = parts[0].replace("'","''")
            log = parts[2]=="L"
            suffix = "ldf" if log else "mdf" if not moves else "ndf"
            root = defaults[int(log)].replace("'","''")
            moves.append(f"MOVE N'{logical}' TO N'{root}{target}_{len(moves)}.{suffix}'")
        if not moves:
            raise ValueError("SQL Server не вернул файлы BAK.")
        query(guard+f"RESTORE DATABASE [{target}] FROM DISK={file} WITH CHECKSUM, "+", ".join(moves)+";")


def restore(profile, path, target, digest):
    base = sql_profiles.apply({},profile)
    env = os.environ.copy()
    password = engine.protect(base["sql_secret"] or b"",decrypt=True).decode()
    options = native.connection_options(base,env,password)
    if base["sql_kind"]=="postgres":
        psql, pg = native.utility("psql"),native.utility("pg_restore")
        native.run([pg,"--file",os.devnull,str(path)],env)
        native.run([psql,*options,"-X","-v","ON_ERROR_STOP=1","-d","postgres","-c",
                    f'CREATE DATABASE "{target}" TEMPLATE template0'],env,password=password)
        native.run([pg,*options,"--no-owner","--no-privileges","--exit-on-error","--single-transaction",
                    "--dbname",target,str(path)],env,password=password)
    else:
        restore_mssql(base,path,target,env,options,password,digest)


def execute(desk,job,folder):
    args = json.loads(job["args"])
    verify = job["action"]=="verify_archive"
    with desk.db() as db:
        desk.require_active_base(db,job["base_id"])
        entry = fetch(db,args["artifact_id"])
        if entry["base_id"]!=job["base_id"] or entry["sha256"]!=args["digest"]:
            raise ValueError("Копия изменилась после постановки задания.")
        if not verify:
            profile = dict(destination(db,entry,args))
            if profile["username"]!=args["username"] or profile["share"]!=args["share"]:
                raise ValueError("Изменились параметры профиля СУБД.")
    path = Path(entry["path"])
    desk.log(folder,f'{entry["name"]} · сверка размера и SHA-256')
    ok = False
    try:
        if desk.file_integrity(path)!=(entry["sha256"],entry["size"]):
            raise ValueError("Файл изменился после создания копии.")
        if verify and entry["kind"] in ("dt_zip","zip"):
            with zipfile.ZipFile(path) as archive:
                job_control.zip_test(archive)
        if verify and entry["kind"]=="pgdump":
            native.run([native.utility("pg_restore"),"--file",os.devnull,str(path)])
        if not verify:
            desk.log(folder,f'Новая база {args["host"]} / {args["target"]}. При сбое проверьте состояние цели перед повтором.')
            if entry["kind"]=="pgdump":
                with engine.staged_input(path,entry["sha256"],folder) as staged:
                    restore(profile,staged,args["target"],entry["sha256"])
            else:
                restore(profile,path,args["target"],entry["sha256"])
            return "success",f'Восстановлена новая БД {args["host"]} / {args["target"]}. Регистрация в 1С не выполнялась.'
        ok = True
        return "success","Размер и SHA-256 совпали."+(" Архив полностью прочитан." if entry["kind"] in ("zip","dt_zip","pgdump") else "")
    finally:
        if verify and not (job_control.current.get() and job_control.current.get().requested.is_set()):
            with desk.db() as db:
                db.execute("INSERT OR REPLACE INTO backup_checks VALUES(?,?,?,?)",
                           (entry["id"],job_reports.timestamp(),int(ok),job["id"]))
