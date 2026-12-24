"""Adapters for site-specific update steps using the selected 1C platform."""
from contextlib import contextmanager
from datetime import datetime, timedelta
import hashlib
import json
import base64
import os
from pathlib import Path
import re
import secrets
import stat
import subprocess
import threading
import time
from uuid import UUID

import com_bridge
import engine
import job_control
import job_reports
import work_cleanup
import server_profiles
from legacy import hold_readonly


_maxdop_lock=threading.RLock()


def roots(source, policy, inherited):
    listed=policy["source_dirs"]
    values=listed if inherited else [source,*listed]
    return list(dict.fromkeys(Path(path).resolve() for path in values if path))


def unique_packages(rows):
    """Identical copies of the same official release do not make a route ambiguous."""
    groups={}
    for row in rows:
        groups.setdefault((row["kind"],row["version"],tuple(sorted(row["from_versions"]))),[]).append(row)
    unique=[]
    for group in groups.values():
        if len(group)==1:
            unique.extend(group)
            continue
        fingerprints=set()
        for row in group:
            digest=engine.sha(Path(row["path"]))
            if digest not in fingerprints:
                fingerprints.add(digest)
                unique.append(row)
    return unique


def required_platform(package,policy):
    if policy["platform_min"]:
        return policy["platform_min"]
    if policy["platform_docs"]:
        parent=Path(package["path"]).parent
        for path in (parent/"Readme.txt",parent/"Дополнение к описанию.txt"):
            if path.is_file() and path.stat().st_size<=2_000_000:
                text=engine.read_text(path)
                match=re.search(r"(?:не ниже|минимальн[^.\n]{0,80}?)\s*(8\.[35]\.\d+\.\d+)",text,re.I)
                if match:
                    return match[1]
    return package.get("app_version","")


def check_platform(package,policy,platform,log):
    version=required_platform(package,policy)
    if not re.fullmatch(r"[0-9]+(?:\.[0-9]+)+",version):
        if policy["platform_unknown"]=="error":
            raise ValueError("Минимальная версия платформы для пакета неизвестна.")
        return True
    if engine.version_key(Path(platform)) >= tuple(map(int,version.split("."))):
        return True
    text=f"Пакету нужна платформа {version} или новее."
    mode=policy["platform_mismatch"]
    if mode=="error":
        raise ValueError(text)
    log("Предупреждение: "+text)
    return mode!="skip_bsp"


def update_db_options(policy):
    args=["/UpdateDBCfg"]
    if policy["restructure"]!="default":
        args.extend(["-Server","-"+policy["restructure"]])
    if policy["warnings_fatal"]:
        args.append("-WarningsAsErrors")
    args.append("-Dynamic+" if policy["dynamic"] else "-Dynamic-")
    return args


def check_database(base,platform,folder,mode,step):
    if mode=="off":
        return
    if mode=="reindex":
        return engine.designer(base,platform,["/IBCheckAndRepair","-ReIndex"],folder,step)
    if mode=="repair":
        return engine.designer(base,platform,
                               ["/IBCheckAndRepair","-LogAndRefsIntegrity","-BadRefNone","-BadDataCreate"],folder,step)
    params=["/IBCheckAndRepair","-LogIntegrity" if mode=="logical" else "-LogAndRefsIntegrity"]
    if mode=="compress":
        engine.designer(base,platform,[*params,"-TestOnly"],folder,step)
        return engine.designer(base,platform,["/IBCheckAndRepair","-IBCompression"],folder,step+"-compress")
    return engine.designer(base,platform,[*params,"-TestOnly"],folder,step)


def sqlcmd(base,query):
    if base["kind"]!="server" or base["sql_kind"]!="mssql" or not base["sql_host"] or base["sql_host"].startswith("-"):
        raise ValueError("Для MAXDOP заполните параметры MS SQL Server в карточке базы.")
    from native_backups import connection_options, sqlcmd_text, utility
    env=os.environ.copy()
    secret=engine.protect(base["sql_secret"] or b"",decrypt=True).decode() if base["sql_user"] else ""
    arguments=[utility("sqlcmd"),"-b","-x","-h","-1","-W",*connection_options(base,env,secret)]
    result=job_control.run([*arguments,"-Q","SET NOCOUNT ON; "+query],env=env,capture_output=True,timeout=45,
                          creationflags=subprocess.CREATE_NO_WINDOW)
    if result.returncode:
        details=sqlcmd_text(result.stderr)
        if secret:
            details=details.replace(secret,"••••")
        raise ValueError("SQL Server отклонил запрос конфигурации MAXDOP. "+details.strip()[-1400:])
    return result.stdout.decode("ascii",errors="replace")


def maxdop_state(base):
    result=sqlcmd(base,"SELECT CONCAT(CAST(value AS int), ':', CAST(value_in_use AS int)) "
                   "FROM sys.configurations WHERE name = 'max degree of parallelism';")
    values=re.findall(r"^\s*([0-9]+):([0-9]+)\s*$",result,re.M)
    if len(values)!=1 or values[0][0]!=values[0][1]:
        raise ValueError("У экземпляра SQL Server есть неприменённые настройки MAXDOP.")
    return int(values[0][0])


def set_maxdop(base,value):
    value=int(value)
    sqlcmd(base,"IF (SELECT CAST(value_in_use AS int) FROM sys.configurations WHERE name = 'show advanced options') <> 1 "
           "THROW 50000, 'show advanced options must be enabled', 1; "
           "IF EXISTS (SELECT 1 FROM sys.configurations WHERE name <> 'max degree of parallelism' AND value <> value_in_use) "
           "THROW 50001, 'unapplied SQL Server configuration', 1; "
           f"EXEC sys.sp_configure 'max degree of parallelism', {value}; RECONFIGURE;")
    if maxdop_state(base)!=value:
        raise ValueError("SQL Server не подтвердил значение MAXDOP.")


@contextmanager
def maxdop_guard(base,policy,folder,log):
    if not policy["maxdop_enabled"]:
        yield
        return
    with _maxdop_lock:
        previous=maxdop_state(base)
        target=policy["maxdop"]
        if previous==target:
            yield
            return
        recovery=folder/"maxdop-recovery.json"
        recovery.write_text(json.dumps(dict(old=previous,new=target,host=base["sql_host"])),encoding="utf-8")
        try:
            set_maxdop(base,target)
            log(f"MAXDOP экземпляра SQL Server временно установлен с {previous} на {target}.")
            yield
        finally:
            with job_control.cleanup():
                restore_maxdop(base,recovery)
            log("Исходный MAXDOP восстановлен.")


def restore_maxdop(base,recovery):
    with _maxdop_lock:
        saved=json.loads(recovery.read_text(encoding="utf-8"))
        if saved["host"]!=base["sql_host"]:
            raise ValueError("Изменился экземпляр SQL Server в карточке. Восстановите MAXDOP вручную.")
        state=maxdop_state(base)
        if state==saved["new"]:
            set_maxdop(base,saved["old"])
        elif state!=saved["old"]:
            raise ValueError("MAXDOP уже изменён другим администратором. Проверьте конфигурацию сервера.")
        recovery.unlink()


def restore_extensions(base, platform, recovery):
    saved = json.loads(recovery.read_text(encoding="utf-8"))
    if base["connection"] != saved["connection"] or base["kind"] != saved["kind"]:
        raise ValueError("Изменилось подключение базы. Восстановите активность расширений по сохранённому отчёту.")
    result = engine.try_com(base, platform, recovery.parent, "resume-extensions", "set_extensions_active",
                            extensions=saved["extensions"], active=True)
    if result is not True:
        raise ValueError("Не удалось восстановить активность расширений через COM.")
    recovery.unlink()


@contextmanager
def application_extensions(base,platform,folder,policy):
    before,after=policy["extension_suspend"],policy["extension_resume"]
    if bool(before)!=bool(after):
        raise ValueError("Для временного отключения расширений задайте оба сценария.")
    names = {name.strip().casefold() for name in policy["extension_com_names"]}
    if names:
        entries = engine.try_com(base, platform, folder, "find-extensions", "extensions")
        if entries is not None:
            selected = [item for item in entries if item["name"].casefold() in names]
            if {item["name"].casefold() for item in selected} != names:
                raise ValueError("Не все указанные расширения найдены в текущей базе.")
            enabled = [item for item in selected if item["active"]]
            if not enabled:
                yield
                return
            recovery = folder / "extension-recovery.json"
            saved = dict(connection=base["connection"], kind=base["kind"], extensions=enabled)
            recovery.write_text(json.dumps(saved, ensure_ascii=False), encoding="utf-8")
            try:
                result = engine.try_com(base, platform, folder, "suspend-extensions", "set_extensions_active",
                                        extensions=enabled, active=False)
            except job_control.Interrupted:
                with job_control.cleanup():
                    restore_extensions(base,platform,recovery)
                raise
            except com_bridge.OutcomeUnknown:
                raise
            except com_bridge.OperationError:
                recovery.unlink()
                raise
            if result is True:
                try:
                    yield
                finally:
                    try:
                        with job_control.cleanup():
                            restore_extensions(base,platform,recovery)
                    except ValueError as exc:
                        raise com_bridge.OutcomeUnknown(f"Требуется восстановить прежнюю активность расширений. {exc}") from exc
                return
            recovery.unlink()
        if not before:
            raise ValueError("Временное отключение расширений через COM недоступно. Укажите резервные сценарии.")
    if not before:
        yield
        return
    try:
        script(before,folder,"suspend-extensions",base)
        yield
    finally:
        with job_control.cleanup():
            script(after,folder,"resume-extensions",base)


@contextmanager
def publication(base,folder,policy):
    pause,resume=policy["publication_suspend"],policy["publication_resume"]
    if bool(pause)!=bool(resume):
        raise ValueError("Для временной остановки публикации укажите оба сценария.")
    if not pause:
        yield
        return
    marker=folder/"publication-recovery.json"
    staged=marker.with_suffix(".tmp")
    try:
        staged.write_text(json.dumps({"script":str(resume),"sha256":engine.sha(Path(resume))}),encoding="utf-8")
        staged.replace(marker)
    finally:
        work_cleanup.unlink_temporary(staged)
    try:
        script(pause,folder,"suspend-publication",base)
        yield
    finally:
        with job_control.cleanup():
            resume_publication(base,folder,marker)


def resume_publication(base,folder,marker):
    saved=json.loads(marker.read_text(encoding="utf-8"))
    path=Path(saved["script"])
    if engine.sha(path)!=saved["sha256"]:
        raise ValueError("Сценарий возобновления публикации изменился. Верните исходный сценарий перед повтором.")
    script(path,folder,"resume-publication",base)
    marker.unlink()


def script(path,folder,stage,base,extra=None):
    file=Path(path)
    if not file.is_absolute() or not file.is_file() or file.suffix.lower()!=".ps1" or file.is_symlink():
        raise ValueError(f"{stage}: укажите существующий локальный сценарий PowerShell .ps1.")
    if file.drive.startswith("\\"):
        raise ValueError(f"{stage}: для события требуется локальный сценарий.")
    context=folder/(stage+"-context.json")
    env={**os.environ,"DISPATCHER_CONTEXT":str(context)}
    if stage=="rib-exchange" and base.get("permission_code"):
        env["DISPATCHER_PERMISSION_CODE"]=base["permission_code"]
    command=Path(os.environ["SystemRoot"])/"System32/WindowsPowerShell/v1.0/powershell.exe"
    try:
        context.write_text(json.dumps(dict(stage=stage,base={key:base[key] for key in ("id","name","kind","connection")},
                                           artifacts=[p.name for p in folder.iterdir() if p.suffix.lower() in (".dt",".cf",".zip")],
                                           **(extra or {})),ensure_ascii=False),encoding="utf-8")
        with job_reports.step(folder,"Выполнение сценария обслуживания",method="PowerShell",code=stage) as report:
            with (folder/(stage+".log")).open("wb") as stream:
                result=job_control.run([command,"-NoLogo","-NoProfile","-NonInteractive","-File",file],
                                      stdin=subprocess.DEVNULL,stdout=stream,stderr=subprocess.STDOUT,env=env,cwd=folder,
                                      timeout=600,creationflags=subprocess.CREATE_NO_WINDOW)
            report["exit_code"]=result.returncode
            if result.returncode:
                raise ValueError(f"Сценарий «{stage}» завершился с кодом {result.returncode}.")
    finally:
        work_cleanup.unlink_temporary(context)


def rac(platform,access,entity,action,*parameters,timeout=45,base=None):
    if not platform:
        raise ValueError("Для подключения через RAS нужна установленная платформа 1С.")
    exe=Path(platform).with_name("rac.exe")
    endpoint=access["ras"]
    if not exe.is_file() or not endpoint:
        raise ValueError("Для резерва включите RAS в разделе «Серверы 1С» и выберите платформу с rac.exe.")
    args=[str(exe),entity,action,*parameters]
    if access["user"] and (entity not in ("cluster","agent") or entity=="cluster" and action=="admin"):
        args.extend(["--cluster-user="+access["user"],"--cluster-pwd="+access["password"]])
    password=""
    if base and base["user"]:
        password=engine.protect(base.get("secret") or b"",decrypt=True).decode()
        args.extend(["--infobase-user="+base["user"],"--infobase-pwd="+password])
    try:
        result=job_control.run([*args,endpoint],capture_output=True,timeout=timeout,creationflags=subprocess.CREATE_NO_WINDOW)
    except subprocess.TimeoutExpired:
        raise ValueError("RAS не ответил за отведённое время.") from None
    def decode(payload):
        try:
            return payload.decode("utf-8-sig")
        except UnicodeDecodeError:
            return payload.decode("cp866",errors="replace")
    if result.returncode:
        details=decode(result.stderr or result.stdout).strip()
        codes=[arg.partition("=")[2] for arg in parameters if arg.startswith(("--permission-code=","--agent-pwd=","--pwd=","--db-pwd="))]
        for secret in (access["password"],password,*codes):
            if secret:
                details=details.replace(secret,"••••")
        raise ValueError(f"RAS: {entity} {action}. {details[-1200:] or result.returncode}")
    return [{key:value.strip().strip('"') for key,value in
             re.findall(r"^[ \t]*([\w-]+)[ \t]*:[ \t]*([^\r\n]*)",part,re.M)}
            for part in re.split(r"\r?\n[ \t]*\r?\n",decode(result.stdout).strip()) if part.strip()]


def cluster_target(base,platform,access, *, timeout=None):
    requested=base["connection"].split("\\",1)[1]
    candidates=[]
    deadline = None if timeout is None else time.monotonic() + timeout

    def list_rows(entity, *options):
        if deadline is None:
            return rac(platform, access, entity, *options)
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            raise ValueError("RAS не ответил за отведённое время.")
        return rac(platform, access, entity, *options, timeout=remaining)

    for cluster in list_rows("cluster", "list"):
        item=cluster.get("cluster")
        port=cluster.get("port")
        if not item or (port and port!=str(access["port"])):
            continue
        cluster_arg="--cluster="+item
        for info in list_rows("infobase", "summary", "list", cluster_arg):
            if info.get("name","").casefold()==requested.casefold() and info.get("infobase"):
                candidates.append((cluster_arg,"--infobase="+info["infobase"]))
    if len(candidates)!=1:
        raise ValueError("RAS должен найти ровно одну базу по её имени в подключённом кластере.")
    return candidates[0]


def restore_ras(base,platform,access,recovery):
    saved=json.loads(recovery.read_text(encoding="utf-8"))
    cluster,infobase,previous=saved["cluster"],saved["infobase"],saved["previous"]
    if not access["ras"] or server_profiles.endpoint(saved["endpoint"],server_profiles.RAS_PORT)!=server_profiles.endpoint(access["ras"],server_profiles.RAS_PORT):
        raise ValueError("Адрес RAS изменился после блокировки. Проверьте конфигурацию кластера.")
    current=rac(platform,access,"infobase","info",cluster,infobase,base=base)
    if len(current)!=1:
        raise ValueError("RAS не подтвердил состояние блокировки.")
    scheduled=previous.get("scheduled-jobs-deny","off")
    if current[0].get("denied-message")!=saved["message"]:
        if current[0].get("sessions-deny")=="off" and current[0].get("scheduled-jobs-deny")==scheduled:
            recovery.unlink()
            return
        raise ValueError("Параметры блокировки изменены другим администратором. Проверьте базу.")
    protected=previous.get("permission-code-protected","")
    old_code=engine.protect(base64.b64decode(protected),decrypt=True).decode() if protected else ""
    values=["--sessions-deny=off","--scheduled-jobs-deny="+scheduled,"--permission-code="+old_code,
            "--denied-message="+previous.get("denied-message","")]
    values.extend("--"+key+"="+previous[key] for key in ("denied-from","denied-to") if previous.get(key))
    rac(platform,access,"infobase","update",cluster,infobase,*values,base=base)
    restored=rac(platform,access,"infobase","info",cluster,infobase,base=base)
    if (len(restored)!=1 or restored[0].get("sessions-deny")!="off"
            or restored[0].get("scheduled-jobs-deny")!=scheduled):
        raise ValueError("RAS не подтвердил снятие блокировки сеансов.")
    recovery.unlink()


def _cluster_parameters(base, access):
    name = base["connection"].split("\\", 1)[1]
    user = base.get("user", "")
    return dict(endpoint="tcp://" + access["agent"], cluster_port=access["port"], database=name,
                agent_user=access["user"], agent_password=access["password"], user=user,
                password=engine.protect(base.get("secret") or b"", decrypt=True).decode() if user else "")


def session_ras_access(base,access):
    if access["ras"]:
        return access
    host,_=server_profiles.address(base["connection"])
    return dict(access,ras=f"{host}:{server_profiles.RAS_PORT}")


def check_cluster_connection(platform, access):
    checks=[]
    try:
        com_bridge.call(platform,"cluster_connection",timeout=15,endpoint="tcp://"+access["agent"],
                        cluster_port=access["port"],agent_user=access["user"],agent_password=access["password"])
    except (OSError,ValueError) as exc:
        checks.append(dict(method="Агент 1С (COM)",ok=False,message=str(exc)))
    else:
        checks.append(dict(method="Агент 1С (COM)",ok=True,message="Доступ к кластеру подтверждён."))
    if access["ras"]:
        try:
            clusters=rac(platform,access,"cluster","list",timeout=12)
            matches=[item["cluster"] for item in clusters if item.get("cluster") and item.get("port")==str(access["port"])]
            if len(matches)!=1:
                raise ValueError("RAS не нашёл единственный кластер на указанном порту.")
            rac(platform,access,"infobase","summary","list","--cluster="+matches[0],timeout=12)
        except (OSError,ValueError) as exc:
            checks.append(dict(method="RAS",ok=False,message=str(exc)))
        else:
            checks.append(dict(method="RAS",ok=True,message="Доступ к кластеру подтверждён."))
    return checks


def registered_database(base, platform, access):
    try:
        name = com_bridge.call_for_base(base, platform,"cluster_database",**_cluster_parameters(base,access))
    except com_bridge.Unavailable:
        name = ""
    if not name and access["ras"]:
        cluster,infobase=cluster_target(base,platform,access)
        rows=rac(platform,access,"infobase","info",cluster,infobase)
        if len(rows)==1:
            name=rows[0].get("db-name","")
    if not isinstance(name,str) or not name.strip():
        raise ValueError("Кластер не вернул имя базы в СУБД. Укажите его в карточке базы.")
    return name


def restore_sessions(base, platform, access, recovery):
    saved = json.loads(recovery.read_text(encoding="utf-8"))
    if saved.get("transport") == "file":
        lock=Path(base["connection"])/"1Cv8.cdn"
        if base["kind"]!="file" or lock!=Path(saved["path"]):
            raise ValueError("Изменился каталог файловой базы. Проверьте прежнюю блокировку.")
        try:
            if engine.sha(lock)!=saved["sha256"]:
                raise ValueError("Файл блокировки изменён извне. Проверьте состояние базы.")
            lock.unlink()
        except FileNotFoundError:
            pass
        recovery.unlink()
        return
    if saved.get("transport") != "com":
        restore_ras(base,platform,session_ras_access(base,access),recovery)
        return
    params = _cluster_parameters(base, access)
    saved_agent = server_profiles.endpoint(saved["endpoint"].removeprefix("tcp://"),server_profiles.AGENT_PORT)
    if saved_agent != server_profiles.endpoint(access["agent"],server_profiles.AGENT_PORT) or any(
        params[key] != saved[key] for key in ("cluster_port","database")
    ):
        raise ValueError("Изменилось подключение к кластеру COM. Проверьте прежнюю блокировку базы.")
    previous = saved["previous"]
    encrypted = previous.pop("PermissionCodeProtected", "")
    previous["PermissionCode"] = engine.protect(base64.b64decode(encrypted), decrypt=True).decode() if encrypted else ""
    com_bridge.call_for_base(base, platform, "cluster_restore", **params, previous=previous,
                    message=saved["message"], identity=saved["identity"])
    recovery.unlink()


def cleanup_sessions(base, platform, access, recovery, log):
    for attempt in range(3):
        try:
            with job_control.cleanup(), job_reports.step(recovery.parent,"Восстановление исходной блокировки сеансов",
                                                         code="restore_sessions",attempt=attempt+1):
                restore_sessions(base,platform,access,recovery)
            break
        except (OSError,ValueError) as exc:
            if attempt==2:
                raise ValueError(f"Не удалось подтвердить снятие блокировки сеансов. {exc}") from exc
            time.sleep(1)
    log("Исходное состояние блокировки сеансов подтверждено.")


@contextmanager
def file_session_lock(base, folder, log, message):
    path=Path(base["connection"])/"1Cv8.cdn"
    recovery=folder/"session-recovery.json"
    token=secrets.token_hex(16)
    start=(datetime.now()-timedelta(minutes=1)).strftime("%Y%m%d%H%M%S")
    text=message.replace('"','""')
    payload=f'{{1,{start},00010101000000,"{text}","{token}",""}}'.encode("utf-8-sig")
    saved=dict(transport="file",path=str(path),sha256=hashlib.sha256(payload).hexdigest())
    with work_cleanup.staging(path.parent) as directory:
        staged=directory/"session.partial"
        staged.write_bytes(payload)
        recovery.write_text(json.dumps(saved,ensure_ascii=False),encoding="utf-8")
        try:
            try:
                existing=path.lstat()
            except FileNotFoundError:
                # A new lock that appears here must not be overwritten.
                staged.rename(path)
            else:
                if not stat.S_ISREG(existing.st_mode) or getattr(existing,"st_file_attributes",0) & 0x400:
                    raise ValueError("Файл блокировки сеансов перенаправлен или имеет неподдерживаемый тип.")
                job_control.check()
                if path.lstat() != existing:
                    raise ValueError("Блокировка сеансов изменилась во время подготовки.")
                staged.replace(path)
                log("Исходная блокировка сеансов заменена блокировкой задания.")
        except (OSError,ValueError,job_control.Interrupted):
            recovery.unlink()
            raise
    try:
        log("Начало сеансов файловой базы заблокировано.")
        yield dict(base,permission_code=token)
    finally:
        cleanup_sessions(base,"",None,recovery,log)


def _wait_sessions(active, deadline, *, skip=False, current=None):
    if current is None:
        current = active()
    while current and not skip and time.monotonic() < deadline:
        job_control.check()
        time.sleep(3)
        current = active()
    return current


def _drain_sessions(active, terminate, deadline, mode, force, log, *, interrupt=None):
    current = _wait_sessions(active, deadline, skip=force or mode=="skip")
    if current and mode == "terminate":
        initial_count=len(current)
        for attempt in range(2):
            for session in current:
                if attempt and interrupt is not None:
                    try:
                        interrupt(session)
                    except (OSError,ValueError) as exc:
                        log(f"Не удалось прервать вызов сеанса {session['session']}. {exc}")
                try:
                    terminate(session)
                except (OSError,ValueError) as exc:
                    log(f"Не удалось подтвердить команду завершения сеанса {session['session']}. {exc}")
            current=_wait_sessions(active,time.monotonic()+15)
            if not current:
                log(f"Кластер подтвердил завершение сеансов: {initial_count}.")
                return
        remaining=", ".join(
            " ".join(str(session[key]) for key in ("session","app-id","user-name","host") if session.get(key))
            for session in current[:10])
        raise ValueError(f"Кластер не подтвердил завершение всех сеансов. Осталось: {len(current)}. {remaining}")
    if current:
        if mode=="skip":
            raise ValueError("В серверной базе есть активные сеансы.")
        raise ValueError("Время ожидания выхода пользователей истекло.")


def _prepare_cluster_sessions(active, terminate, policy, log, *, interrupt=None):
    force=policy.get("force_terminate_sessions",False)
    mode="terminate" if force else policy["session_mode"]
    if mode!="platform":
        deadline=time.monotonic()+policy["session_wait"]*60
        message=policy["session_message"]
        _drain_sessions(active,lambda session:terminate(session,message),deadline,mode,force,log,
                        interrupt=(lambda session:interrupt(session,message)) if interrupt else None)


def _ras_session_rows(platform,access,cluster,infobase, *, timeout=12):
    rows=rac(platform,access,"session","list",cluster,infobase,timeout=timeout)
    for row in rows:
        try:
            UUID(row["session"])
            if row.get("infobase") and UUID(row["infobase"])!=UUID(infobase.split("=",1)[1]):
                raise ValueError
        except (KeyError,ValueError) as exc:
            raise ValueError("RAS вернул неполные данные или сеанс другой базы.") from exc
    return rows


def bsp_cluster_probe(base, platform, policy):
    if base["kind"] != "server":
        return None
    access = session_ras_access(base, policy["server_1c"])
    target = base.get("bsp_ras_target")
    previous = {}
    work_fields = ("cpu-time-total", "duration-all-dbms", "read-total", "write-total")

    def sample():
        nonlocal target, previous
        try:
            if target is None:
                target = cluster_target(base, platform, access, timeout=5)
            rows = _ras_session_rows(platform, access, *target, timeout=5)
        except (OSError, ValueError):
            target = None
            previous = {}
            raise

        def count(field):
            values = [row.get(field, "") for row in rows]
            return sum(int(value) > 0 for value in values) if all(value.isdecimal() for value in values) else None

        current = {row["session"]: {key: int(row[key]) for key in work_fields if row.get(key, "").isdecimal()}
                   for row in rows}
        changed = any(value > previous.get(session, {}).get(field, value)
                      for session, counters in current.items() for field, value in counters.items())
        previous = current
        return dict(state="observed", sessions=len(rows), busy=count("duration-current"), changed=changed,
                    blocked_dbms=count("blocked-by-dbms"), blocked_1c=count("blocked-by-ls"))

    return sample


def _ras_lock_state(base,platform,access,target):
    rows=rac(platform,access,"infobase","info",*target,base=base,timeout=12)
    if len(rows)!=1 or rows[0].get("sessions-deny") not in ("on","off") or rows[0].get("scheduled-jobs-deny") not in ("on","off"):
        raise ValueError("RAS не подтвердил состояние блокировки выбранной базы.")
    return rows[0]


@contextmanager
def _com_session_lock(base, platform, policy, folder, log, params, probe, *, block_only):
    previous = probe["state"]
    had_session_lock=previous["ConnectDenied"] or previous["SessionsDenied"]
    recovery = folder / "session-recovery.json"
    message = f"{policy['session_message']} [Диспетчер {folder.name}]"
    token = secrets.token_hex(16)
    saved_previous = dict(previous,ConnectDenied=False,SessionsDenied=False)
    old_code = saved_previous.pop("PermissionCode", "")
    if old_code:
        saved_previous["PermissionCodeProtected"] = base64.b64encode(engine.protect(old_code.encode())).decode()
    saved = {key: params[key] for key in ("endpoint", "cluster_port", "database")}
    saved.update(transport="com", identity=probe["identity"], message=message, previous=saved_previous)
    job_control.check()
    recovery.write_text(json.dumps(saved, ensure_ascii=False), encoding="utf-8")
    def active():
        return com_bridge.call_for_base(base, platform, "cluster_sessions", **params)

    def terminate(session,message):
        com_bridge.call_for_base(base, platform,"cluster_terminate",**params,**session,message=message)

    def drain(current_policy,logger):
        _prepare_cluster_sessions(active,terminate,current_policy,logger)

    try:
        try:
            # Wait for the lock write to settle before attempting to restore it.
            with job_control.cleanup(), job_reports.step(folder,"Установка блокировки сеансов",method="COM",
                                                         code="cluster_lock"):
                com_bridge.call_for_base(base, platform,"cluster_lock",**params,message=message,permission_code=token,
                                previous=previous,identity=probe["identity"])
        except com_bridge.Unavailable as exc:
            recovery.unlink()
            log(f"Блокировка через COM недоступна. {exc}")
            yield None
            return
        except com_bridge.OutcomeUnknown as exc:
            raise com_bridge.OutcomeUnknown(f"Блокировка сеансов через COM: {exc}") from exc
        except com_bridge.OperationError:
            recovery.unlink()
            raise
        if had_session_lock:
            log("Исходная блокировка сеансов заменена блокировкой задания через COM.")
        log("Новые сеансы и регламентные задания ограничены через COM.")
        job_control.check()
        if not block_only:
            drain(policy,log)
        yield dict(base,permission_code=token,drain_sessions=drain)
    finally:
        if recovery.is_file():
            cleanup_sessions(base,platform,policy["server_1c"],recovery,log)


@contextmanager
def session_guard(base,platform,policy,folder,log,*,block_only=False):
    if base.get("sessions_prepared"):
        yield base
        return
    force=policy.get("force_terminate_sessions",False)
    mode="terminate" if force else policy["session_mode"]
    if block_only and base["kind"]=="file":
        if not (Path(base["connection"])/"1Cv8.1CD").is_file():
            yield base
            return
        with file_session_lock(base,folder,log,policy["session_message"]) as active_base:
            yield dict(active_base,drain_sessions=lambda p,logger:prepare_file_sessions(base,p,logger))
        return
    if base.get("drain_sessions"):
        base["drain_sessions"](policy,log)
        yield base
        return
    if mode=="platform" and not block_only:
        yield base
        return
    if base["kind"]=="file":
        prepare_file_sessions(base,policy,log)
        yield base
        return
    mode_read_only = not block_only and mode in ("skip", "wait")
    access = policy["server_1c"]
    if mode=="terminate":
        ras_access=session_ras_access(base,access)
        try:
            with job_reports.step(folder,"Чтение исходных настроек сеансов",method="RAS",code="session_state"):
                target=cluster_target(base,platform,ras_access)
                previous=_ras_lock_state(base,platform,ras_access,target)
        except (OSError,ValueError) as exc:
            log(f"RAS недоступен для начала обслуживания. Проверяется COM. {exc}")
        else:
            with _ras_session_lock(base,platform,ras_access,policy,folder,log,target,previous,
                                   block_only=block_only) as active_base:
                yield active_base
            return
    try:
        params = _cluster_parameters(base, access)
        with job_reports.step(folder,"Проверка состояния сеансов",method="COM",code="session_probe"):
            initial = com_bridge.call_for_base(base, platform, "cluster_sessions" if mode_read_only else "cluster_probe", **params)
        if mode_read_only:
            deadline=time.monotonic()+policy["session_wait"]*60
            current = _wait_sessions(lambda: com_bridge.call_for_base(base, platform, "cluster_sessions", **params),
                                     deadline, skip=mode == "skip", current=initial)
    except com_bridge.Unavailable as exc:
        log(f"Администрирование кластера через COM недоступно. {exc}")
    else:
        if mode_read_only:
            if current:
                raise ValueError("В серверной базе есть активные сеансы.")
            log("Активные сеансы проверены через COM.")
            yield base
            return
        with _com_session_lock(base,platform,policy,folder,log,params,initial,block_only=block_only) as active_base:
            if active_base is not None:
                yield active_base
                return

    target=cluster_target(base,platform,access)
    if mode_read_only:
        deadline=time.monotonic()+policy["session_wait"]*60
        if _wait_sessions(lambda:_ras_session_rows(platform,access,*target),deadline,skip=mode=="skip"):
            raise ValueError("В серверной базе есть активные сеансы.")
        yield base
        return
    previous=_ras_lock_state(base,platform,access,target)
    with _ras_session_lock(base,platform,access,policy,folder,log,target,previous,block_only=block_only) as active_base:
        yield active_base


def prepare_file_sessions(base,policy,log):
    mode=policy["session_mode"]
    if mode in ("platform","cluster"):
        return
    deadline=time.monotonic()+policy["session_wait"]*60
    path=Path(base["connection"])/"1Cv8.1CD"
    while True:
        job_control.check()
        try:
            with hold_readonly(path,exclusive=True):
                pass
        except OSError as exc:
            if getattr(exc,"winerror",None) not in (32,33):
                raise
            if mode=="skip" or time.monotonic()>=deadline:
                raise ValueError("Файловая база занята. Не удалось подтвердить выход пользователей.") from exc
            time.sleep(2)
        else:
            log("Подтверждён монопольный доступ к файлу базы.")
            return


@contextmanager
def _ras_session_lock(base,platform,access,policy,folder,log,target,previous,*,block_only):
    cluster,infobase=target
    had_session_lock=previous["sessions-deny"]=="on"
    if had_session_lock:
        current=_ras_lock_state(base,platform,access,target)
        if current!=previous:
            raise ValueError("Блокировка сеансов изменилась во время подготовки.")
    token=secrets.token_hex(16)
    recovery=folder/"session-recovery.json"
    message=f"{policy['session_message']} [Диспетчер {folder.name}]"
    saved_previous={key:previous.get(key,"") for key in
                    ("sessions-deny","scheduled-jobs-deny","denied-from","denied-to","denied-message")}
    if previous.get("permission-code"):
        saved_previous["permission-code-protected"]=base64.b64encode(engine.protect(previous["permission-code"].encode())).decode()
    job_control.check()
    recovery.write_text(json.dumps(dict(cluster=cluster,infobase=infobase,endpoint=access["ras"],
                                       message=message,previous=saved_previous),ensure_ascii=False),encoding="utf-8")
    def update(*arguments):
        return rac(platform,access,"infobase","update",cluster,infobase,*arguments,base=base)
    def active():
        return _ras_session_rows(platform,access,cluster,infobase)
    def terminate(row,message):
        return rac(platform,access,"session","terminate",cluster,"--session="+row["session"],
                   "--error-message="+message,timeout=12)
    def interrupt(row,message):
        return rac(platform,access,"session","interrupt-current-server-call",cluster,"--session="+row["session"],
                   "--error-message="+message,timeout=12)
    def drain(current_policy,logger):
        _prepare_cluster_sessions(active,terminate,current_policy,logger,interrupt=interrupt)
    try:
        interval=[arg for key,arg in (("denied-from","--denied-from=2000-01-01T00:00:00"),
                                      ("denied-to","--denied-to=2099-12-31T23:59:59"))
                  if saved_previous[key]]
        with job_control.cleanup():
            update("--sessions-deny=on","--scheduled-jobs-deny=on","--denied-message="+message,
                   "--permission-code="+token,*interval)
        job_control.check()
        locked=_ras_lock_state(base,platform,access,target)
        if (locked["sessions-deny"]!="on" or locked["scheduled-jobs-deny"]!="on" or locked.get("denied-message")!=message):
            raise ValueError("RAS не подтвердил блокировку новых сеансов и регламентных заданий.")
        if had_session_lock:
            log("Исходная блокировка сеансов заменена блокировкой задания через RAS.")
        log("Ограничены новые сеансы и регламентные задания через RAS.")
        if not block_only:
            drain(policy,log)
        yield dict(base,permission_code=token,drain_sessions=drain,bsp_ras_target=target)
    finally:
        cleanup_sessions(base,platform,access,recovery,log)


def extension_inventory(base, platform, folder):
    entries = engine.try_com(base, platform, folder, "extensions", "extensions")
    if entries is not None:
        return entries, "\n".join(
            f"{item['name']} · {item['version'] or 'версия не задана'} · "
            + ("активно" if item["active"] else "отключено") for item in entries)
    output = engine.designer(base, platform, ["/DumpDBCfgList", "-AllExtensions"], folder, "extensions", full_output=True)
    return None, output


def extensions(base, platform, folder):
    entries, output = extension_inventory(base, platform, folder)
    names = (item["name"] for item in entries) if entries is not None else re.findall(r"\bEF_[A-Za-z0-9_]+\b",output,re.I)
    return {name for name in names if re.fullmatch(r"EF_[A-Za-z0-9_]+", name, re.I)}


def extension_update(base,platform,folder,source,name,step,*,fingerprint=None):
    if not re.fullmatch(r"[A-Za-zА-Яа-яЁё_][\w]{0,127}",name) or source.suffix.lower()!=".cfe":
        raise ValueError("Укажите допустимое имя расширения и файл CFE.")
    with engine.staged_input(source,fingerprint or engine.sha(source),folder) as staged:
        if engine.try_com(base, platform, folder, step, "write_extension", source=str(staged), name=name) is True:
            return
        engine.designer(base,platform,["/LoadCfg",staged,"-Extension",name],folder,step+"-load")
    engine.designer(base,platform,["/CheckCanApplyConfigurationExtensions","-Extension",name],folder,step+"-check")
    engine.designer(base,platform,["/UpdateDBCfg","-Extension",name],folder,step+"-apply")


def extension_remove(base, platform, folder, name, step):
    if engine.try_com(base, platform, folder, step, "delete_extension", name=name) is None:
        engine.designer(base, platform, ["/DeleteCfg", "-Extension", name], folder, step)


def local_patches(base,platform,folder,policy,product,version,log):
    directory=Path(policy["patch_dir"])
    if not directory.is_dir():
        raise ValueError("Папка локальных исправлений EF недоступна.")
    installed=extensions(base,platform,folder)
    revoked=set()
    file=directory/"revoked.txt"
    if policy["patch_revoke"] and file.is_file():
        revoked=set(re.findall(r"\bEF_[A-Za-z0-9_]+\b",engine.read_text(file),re.I))
        for name in sorted(installed & revoked):
            extension_remove(base,platform,folder,name,"revoke-"+name)
            log("Отозвано исправление "+name)
    if policy["patch_apply"]:
        for row in engine.discover(directory):
            path=Path(row["path"])
            if (row["kind"]!="CFE" or not path.stem.upper().startswith("EF_") or path.stem in installed|revoked
                or not product or row["product"].casefold()!=product.casefold()
                or version not in row["from_versions"]):
                continue
            extension_update(base,platform,folder,path,path.stem,"patch-"+path.stem)
            log("Установлено исправление "+path.stem)
            installed.add(path.stem)


