"""Adapters for site-specific update steps using the selected 1C platform."""
from contextlib import contextmanager
import json
import base64
import os
from pathlib import Path
import re
import secrets
import subprocess
import time

import com_bridge
import engine
import job_reports
import server_profiles
from legacy import hold_readonly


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
    result=subprocess.run([*arguments,"-Q","SET NOCOUNT ON; "+query],env=env,capture_output=True,timeout=45,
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
        restore_maxdop(base,recovery)
        log("Исходный MAXDOP восстановлен.")


def restore_maxdop(base,recovery):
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
                        restore_extensions(base, platform, recovery)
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
        script(after,folder,"resume-extensions",base)


@contextmanager
def publication(base,folder,policy):
    pause,resume=policy["publication_suspend"],policy["publication_resume"]
    if bool(pause)!=bool(resume):
        raise ValueError("Для временной остановки публикации укажите оба сценария.")
    if not pause:
        yield
        return
    try:
        script(pause,folder,"suspend-publication",base)
        yield
    finally:
        script(resume,folder,"resume-publication",base)


def script(path,folder,stage,base,extra=None):
    file=Path(path)
    if not file.is_absolute() or not file.is_file() or file.suffix.lower()!=".ps1" or file.is_symlink():
        raise ValueError(f"{stage}: укажите существующий локальный сценарий PowerShell .ps1.")
    if file.drive.startswith("\\"):
        raise ValueError(f"{stage}: для события требуется локальный сценарий.")
    context=folder/(stage+"-context.json")
    context.write_text(json.dumps(dict(stage=stage,base={key:base[key] for key in ("id","name","kind","connection")},
                                       artifacts=[p.name for p in folder.iterdir() if p.suffix.lower() in (".dt",".cf",".zip")],
                                       **(extra or {})),ensure_ascii=False),encoding="utf-8")
    env={**os.environ,"DISPATCHER_CONTEXT":str(context)}
    command=Path(os.environ["SystemRoot"])/"System32/WindowsPowerShell/v1.0/powershell.exe"
    with job_reports.step(folder,"Выполнение сценария обслуживания",method="PowerShell",code=stage) as report:
        with (folder/(stage+".log")).open("wb") as stream:
            result=subprocess.run([command,"-NoLogo","-NoProfile","-NonInteractive","-File",file],
                                  stdin=subprocess.DEVNULL,stdout=stream,stderr=subprocess.STDOUT,env=env,cwd=folder,
                                  timeout=600,creationflags=subprocess.CREATE_NO_WINDOW)
        report["exit_code"]=result.returncode
        if result.returncode:
            raise ValueError(f"Сценарий «{stage}» завершился с кодом {result.returncode}.")


def rac(platform,access,entity,action,*parameters,timeout=45):
    if not platform:
        raise ValueError("Для подключения через RAS нужна установленная платформа 1С.")
    exe=Path(platform).with_name("rac.exe")
    endpoint=access["ras"]
    if not exe.is_file() or not endpoint:
        raise ValueError("Для резерва включите RAS в разделе «Серверы 1С» и выберите платформу с rac.exe.")
    args=[str(exe),entity,action,*parameters]
    if access["user"] and entity!="cluster":
        args.extend(["--cluster-user="+access["user"],"--cluster-pwd="+access["password"]])
    try:
        result=subprocess.run([*args,endpoint],capture_output=True,timeout=timeout,creationflags=subprocess.CREATE_NO_WINDOW)
    except subprocess.TimeoutExpired:
        raise ValueError("RAS не ответил за отведённое время.") from None
    def decode(payload):
        try:
            return payload.decode("utf-8-sig")
        except UnicodeDecodeError:
            return payload.decode("cp866",errors="replace")
    if result.returncode:
        details=decode(result.stderr or result.stdout)[-1200:].strip()
        if access["password"]:
            details=details.replace(access["password"],"••••")
        raise ValueError(f"RAS: {entity} {action}. {details or result.returncode}")
    return [{key:value.strip().strip('"') for key,value in
             re.findall(r"^\s*([\w-]+)\s*:\s*([^\r\n]*)",part,re.M)}
            for part in re.split(r"\r?\n[ \t]*\r?\n",decode(result.stdout).strip()) if part.strip()]


def cluster_target(base,platform,access):
    requested=base["connection"].split("\\",1)[1]
    candidates=[]
    for cluster in rac(platform,access,"cluster","list"):
        item=cluster.get("cluster")
        port=cluster.get("port")
        if not item or (port and port!=str(access["port"])):
            continue
        cluster_arg="--cluster="+item
        for info in rac(platform,access,"infobase","summary","list",cluster_arg):
            if info.get("name","").casefold()==requested.casefold() and info.get("infobase"):
                candidates.append((cluster_arg,"--infobase="+info["infobase"]))
    if len(candidates)!=1:
        raise ValueError("RAS должен найти ровно одну базу по её имени в подключённом кластере.")
    return candidates[0]


def restore_ras(platform,access,recovery):
    saved=json.loads(recovery.read_text(encoding="utf-8"))
    cluster,infobase,previous=saved["cluster"],saved["infobase"],saved["previous"]
    if not access["ras"] or server_profiles.endpoint(saved["endpoint"],server_profiles.RAS_PORT)!=server_profiles.endpoint(access["ras"],server_profiles.RAS_PORT):
        raise ValueError("Адрес RAS изменился после блокировки. Проверьте конфигурацию кластера.")
    current=rac(platform,access,"infobase","info",cluster,infobase)
    if len(current)!=1:
        raise ValueError("RAS не подтвердил состояние блокировки.")
    if current[0].get("denied-message")!=saved["message"]:
        if current[0].get("sessions-deny")=="off" and current[0].get("scheduled-jobs-deny")=="off":
            recovery.unlink()
            return
        raise ValueError("Параметры блокировки изменены другим администратором. Проверьте базу.")
    values=["--sessions-deny=off","--scheduled-jobs-deny=off","--permission-code=",
            "--denied-message="+previous.get("denied-message","")]
    values.extend("--"+key+"="+previous[key] for key in ("denied-from","denied-to") if previous.get(key))
    rac(platform,access,"infobase","update",cluster,infobase,*values)
    recovery.unlink()


def _cluster_parameters(base, access):
    name = base["connection"].split("\\", 1)[1]
    user = base.get("user", "")
    return dict(endpoint="tcp://" + access["agent"], cluster_port=access["port"], database=name,
                agent_user=access["user"], agent_password=access["password"], user=user,
                password=engine.protect(base.get("secret") or b"", decrypt=True).decode() if user else "")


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
        name = com_bridge.call(platform,"cluster_database",**_cluster_parameters(base,access))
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
    if saved.get("transport") != "com":
        restore_ras(platform, access, recovery)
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
    com_bridge.call(platform, "cluster_restore", **params, previous=previous,
                    message=saved["message"], identity=saved["identity"])
    recovery.unlink()


def _wait_sessions(active, deadline, *, skip=False, current=None):
    if current is None:
        current = active()
    while current and not skip and time.monotonic() < deadline:
        time.sleep(3)
        current = active()
    return current


@contextmanager
def _com_session_lock(base, platform, policy, folder, log, params, probe, deadline):
    previous = probe["state"]
    if any(previous[key] for key in ("ConnectDenied", "SessionsDenied", "ScheduledJobsDenied")):
        raise ValueError("База уже заблокирована или у неё ограничены регламентные задания.")
    recovery = folder / "session-recovery.json"
    message = f"{policy['session_message']} [Диспетчер {folder.name}]"
    token = secrets.token_hex(16)
    saved_previous = dict(previous)
    old_code = saved_previous.pop("PermissionCode", "")
    if old_code:
        saved_previous["PermissionCodeProtected"] = base64.b64encode(engine.protect(old_code.encode())).decode()
    saved = {key: params[key] for key in ("endpoint", "cluster_port", "database")}
    saved.update(transport="com", identity=probe["identity"], message=message, previous=saved_previous)
    recovery.write_text(json.dumps(saved, ensure_ascii=False), encoding="utf-8")
    try:
        com_bridge.call(platform, "cluster_lock", **params, message=message, permission_code=token,
                        previous=previous, identity=probe["identity"])
    except com_bridge.Unavailable as exc:
        recovery.unlink()
        log(f"Блокировка через COM недоступна. {exc}")
        yield None
        return
    except com_bridge.OutcomeUnknown:
        raise
    except com_bridge.OperationError:
        recovery.unlink()
        raise

    def active():
        return com_bridge.call(platform, "cluster_sessions", **params)

    try:
        log("Новые сеансы и регламентные задания ограничены через COM.")
        current = _wait_sessions(active, deadline)
        if current and policy["session_mode"] == "terminate":
            for session in current:
                com_bridge.call(platform, "cluster_terminate", **params, **session, message=policy["session_message"])
            current = active()
        if current:
            raise ValueError("Время ожидания выхода пользователей истекло.")
        yield dict(base, permission_code=token)
    finally:
        restore_sessions(base, platform, policy["server_1c"], recovery)
        log("Настройки сеансов восстановлены через COM.")


@contextmanager
def session_guard(base,platform,policy,folder,log):
    mode=policy["session_mode"]
    if mode=="platform":
        yield base
        return
    deadline=time.monotonic()+policy["session_wait"]*60
    if base["kind"]=="file":
        if mode in ("cluster","terminate"):
            yield base
            return
        path=Path(base["connection"])/"1Cv8.1CD"
        while True:
            try:
                with hold_readonly(path):
                    break
            except OSError as exc:
                if mode=="skip" or time.monotonic()>=deadline:
                    raise ValueError("Файловая база занята или недоступна.") from exc
                time.sleep(2)
        yield base
        return
    mode_read_only = mode in ("skip", "wait")
    access = policy["server_1c"]
    try:
        params = _cluster_parameters(base, access)
        initial = com_bridge.call(platform, "cluster_sessions" if mode_read_only else "cluster_probe", **params)
        if mode_read_only:
            current = _wait_sessions(lambda: com_bridge.call(platform, "cluster_sessions", **params),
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
        with _com_session_lock(base, platform, policy, folder, log, params, initial, deadline) as active_base:
            if active_base is not None:
                yield active_base
                return

    cluster,infobase=cluster_target(base,platform,access)
    def active():
        return [r for r in rac(platform,access,"session","list",cluster,infobase) if r.get("session")]
    if mode in ("skip","wait"):
        if _wait_sessions(active, deadline, skip=mode=="skip"):
            raise ValueError("В серверной базе есть активные сеансы.")
        yield base
        return
    original=rac(platform,access,"infobase","info",cluster,infobase)
    if len(original)!=1:
        raise ValueError("Не удалось прочитать состояние блокировки базы.")
    previous=original[0]
    if previous.get("sessions-deny")!="off" or previous.get("scheduled-jobs-deny")!="off":
        raise ValueError("База уже заблокирована или у неё ограничены регламентные задания.")
    token=secrets.token_hex(16)
    recovery=folder/"session-recovery.json"
    message=f"{policy['session_message']} [Диспетчер {folder.name}]"
    recovery.write_text(json.dumps(dict(cluster=cluster,infobase=infobase,endpoint=access["ras"],message=message,previous={key:previous.get(key,"") for key in
        ("sessions-deny","scheduled-jobs-deny","denied-from","denied-to","denied-message")}),ensure_ascii=False),encoding="utf-8")
    def update(*arguments):
        return rac(platform,access,"infobase","update",cluster,infobase,*arguments)
    try:
        update("--sessions-deny=on","--scheduled-jobs-deny=on","--denied-message="+message,
               "--permission-code="+token)
        log("Ограничены новые сеансы и регламентные задания через RAS.")
        current=_wait_sessions(active, deadline)
        if mode=="terminate":
            for row in current:
                rac(platform,access,"session","terminate",cluster,"--session="+row["session"],
                    "--error-message="+policy["session_message"])
            current=active()
        if current:
            raise ValueError("Время ожидания выхода пользователей истекло.")
        yield dict(base,permission_code=token)
    finally:
        restore_ras(platform,access,recovery)
        log("Настройки сеансов восстановлены.")


def extension_inventory(base, platform, folder):
    entries = engine.try_com(base, platform, folder, "extensions", "extensions")
    if entries is not None:
        return entries, "\n".join(
            f"{item['name']} · {item['version'] or 'версия не задана'} · "
            + ("активно" if item["active"] else "отключено") for item in entries)
    output = engine.designer(base, platform, ["/DumpDBCfgList", "-AllExtensions"], folder, "extensions")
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


