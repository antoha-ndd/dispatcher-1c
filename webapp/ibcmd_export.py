"""Explicit DT transfer through the local standalone 1C utility."""
import json
from pathlib import Path
import subprocess
import tempfile

import engine
import job_control
import maintenance
import server_profiles
import sql_profiles


def program(platform):
    if not platform:
        raise ValueError("Выберите платформу 1С.")
    binary = Path(platform).with_name("ibcmd.exe")
    if not binary.is_file():
        raise ValueError("Для выгрузки установите ibcmd.exe вместе с выбранной платформой 1С.")
    return binary


def settings(desk, db, bid):
    row = desk.require_active_base(db,bid)
    if row["kind"]!="server":
        raise ValueError("Выберите серверную базу.")
    base = dict(row)
    profile = sql_profiles.find(db,base["sql_profile_id"])
    access = server_profiles.access(db,base)
    if not access["ras"]:
        raise ValueError("Для проверки монопольного доступа укажите RAS в профиле сервера.")
    platform = base["platform"] or desk.default
    program(platform)
    stamp = [desk.target_generation(db,bid),base["connection"],platform,base["sql_database"],
             profile["id"],profile["host"],profile["kind"],profile["username"],base["user"],
             base["server_id"],access["port"],access["ras"],bool(access.get("temporary"))]
    return sql_profiles.apply(base,profile),access,platform,stamp


def queue(desk,data):
    if data.get("confirm") is not True:
        raise ValueError("Подтвердите блокировку базы на время выгрузки.")
    with desk.db() as db:
        db.execute("BEGIN IMMEDIATE")
        base,_,_,stamp = settings(desk,db,str(data.get("base_id","")))
        if data.get("connection")!=base["connection"]:
            raise ValueError("Проверьте выбранное подключение.")
        jid = desk.enqueue(db,base,"backup",dict(trigger="manual",ibcmd=stamp))
    desk.wake.set()
    return dict(id=jid)


def dump(base,platform,folder,dbms,db_name):
    path = folder/"backup.dt"
    if path.exists():
        raise ValueError("Файл выгрузки уже существует.")
    with tempfile.TemporaryDirectory(dir=folder) as temp:
        args = [str(program(platform)),"infobase","dump","--data="+temp,"--dbms="+dbms.lower(),
                "--database-server="+base["sql_host"],"--database-name="+db_name]
        for prefix,user,blob in (("database-",base["sql_user"],base["sql_secret"]),("",base["user"],base["secret"])):
            if user:
                args.append("--"+prefix+"user="+user)
                if blob:
                    args.append("--"+prefix+"password="+engine.protect(blob,decrypt=True).decode())
        try:
            result = job_control.run([*args,str(path)],stdin=subprocess.DEVNULL,stdout=subprocess.DEVNULL,
                                     stderr=subprocess.DEVNULL,creationflags=subprocess.CREATE_NO_WINDOW,
                                     kill_on_close=True,timeout=86400)
        except subprocess.TimeoutExpired:
            raise ValueError("Превышено время ожидания ibcmd.") from None
        if result.returncode or not path.is_file() or not path.stat().st_size:
            raise ValueError(f"Выгрузка ibcmd не подтверждена. Код {result.returncode}. Проверьте права 1С и СУБД.")
    return path


def execute(desk,job,folder):
    with desk.db() as db:
        base,access,platform,stamp = settings(desk,db,job["base_id"])
        delivery = db.execute("SELECT value FROM settings WHERE key='delivery'").fetchone()[0]
    if json.loads(job["args"])["ibcmd"]!=stamp:
        raise ValueError("Настройки выгрузки изменились, повторите выбор базы.")
    target = maintenance.cluster_target(base,platform,access,timeout=20)
    current = maintenance._ras_lock_state(base,platform,access,target)
    dbms = {"postgres":"PostgreSQL","mssql":"MSSQLServer"}[base["sql_kind"]]
    name = current.get("db-name")
    if (not name or current.get("infobase")!=target[1].partition("=")[2] or
            current.get("dbms","").lower()!=dbms.lower() or
            current.get("db-server","").casefold()!=base["sql_host"].casefold() or
            base["sql_database"] and base["sql_database"]!=name):
        raise ValueError("СУБД, сервер и имя БД должны совпадать с регистрацией в кластере.")
    if current["sessions-deny"]!="off" or maintenance._ras_session_rows(platform,access,*target):
        raise ValueError("Перед выгрузкой проверьте запрет входа и завершите сеансы базы.")
    log = lambda message:desk.log(folder,message)
    policy = dict(session_message="Выгрузка DT через ibcmd")
    with maintenance._ras_session_lock(base,platform,access,policy,folder,log,target,current,block_only=True):
        if (maintenance._ras_session_rows(platform,access,*target) or
                maintenance.rac(platform,access,"connection","list",*target,base=base,timeout=15)):
            raise ValueError("Остались подключения к базе. Выгрузка отменена.")
        log("Монопольная выгрузка DT через ibcmd")
        result = dump(base,platform,folder,dbms,name)
    saved = desk.record_backup(job,result,"backup")
    if delivery:
        desk.queue_delivery(job,saved,delivery)
    return "success","Выгрузка DT через ibcmd завершена."
