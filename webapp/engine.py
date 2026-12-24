"""Local Windows / 1C integration. All process arguments are passed separately."""
from __future__ import annotations

import codecs
import ctypes
from contextlib import contextmanager
from ctypes import wintypes
from datetime import datetime
import hashlib
import os
from pathlib import Path, PureWindowsPath
import re
import shutil
import subprocess
import tempfile
import threading
import urllib.request
import urllib.parse
from uuid import uuid4
import zipfile
from xml.etree import ElementTree

import bsp_monitor
import com_bridge
import job_control
import job_reports
import work_cleanup


DESIGNER_OPERATIONS = {
    "/DumpIB": "Выгрузка базы в DT", "/DumpCfg": "Выгрузка конфигурации в CF",
    "/RestoreIB": "Восстановление из DT", "/DumpDBCfg": "Выгрузка применённой конфигурации",
    "/DumpDBCfgList": "Чтение списка конфигураций и расширений",
    "/DumpConfigToFiles": "Чтение метаданных конфигурации", "/CompareCfg": "Сравнение конфигураций",
    "/UpdateCfg": "Загрузка обновления конфигурации", "/LoadCfg": "Загрузка конфигурации из CF",
    "/RollbackCfg": "Возврат к конфигурации БД",
    "/UpdateDBCfg": "Применение конфигурации к БД", "/IBCheckAndRepair": "Проверка и обслуживание БД",
    "/ConfigurationRepositoryReport": "История хранилища конфигурации",
    "/ConfigurationRepositoryUpdateCfg": "Обновление из хранилища конфигурации",
    "/LoadCfgFromFiles": "Загрузка конфигурации из файлов",
    "/DeleteCfg": "Удаление конфигурации расширения",
    "/CheckCanApplyConfigurationExtensions": "Проверка возможности применения расширений",
}
COM_OPERATIONS = {
    "ping": "Проверка подключения", "metadata": "Чтение метаданных конфигурации",
    "pending": "Проверка подготовленных изменений", "application_procedure": "Прикладная процедура 1С",
    "bsp_update": "Выполнение обработчиков БСП и подтверждение обновления",
    "extensions": "Чтение списка расширений", "write_extension": "Запись расширения",
    "delete_extension": "Удаление расширения", "set_extensions_active": "Изменение активности расширений",
}


def version_key(path):
    return tuple(int(n) for n in re.findall(r"\d+", path.parent.parent.name))


def platforms():
    found = set()
    for var in ("ProgramW6432", "ProgramFiles", "ProgramFiles(x86)"):
        if os.environ.get(var):
            root = Path(os.environ[var]) / "1cv8"
            found.update(p for p in root.glob("*/bin/1cv8.exe") if p.is_file())
    return [str(p) for p in sorted(found, key=lambda p: (version_key(p), str(p)), reverse=True)]


def default_platform(options):
    return next((p for p in options if Path(p).parent.parent.name.startswith("8.3.")), options[0] if options else "")


def template_root():
    return str(Path(os.environ["APPDATA"]) / "1C/1cv8/tmplts")


def read_text(path):
    data = path.read_bytes()
    if data.startswith((b"\xff\xfe", b"\xfe\xff")):
        return data.decode("utf-16")
    try:
        return data.decode("utf-8-sig")
    except UnicodeDecodeError:
        return data.decode("cp1251", errors="replace")


def output_secrets(password, permission_code, *extra):
    values = set()
    for secret in filter(None, (password, permission_code, *extra)):
        values.update(filter(None, secret.splitlines()))
        values.update(filter(None, secret.replace('"', '""').splitlines()))
    return sorted(values, key=len, reverse=True)


def redact_output(text, secrets):
    for secret in secrets:
        text = text.replace(secret, "••••")
    return text


def _read_platform_output(path, source, secrets, stop):
    offset, pending, decoder = 0, "", None

    def publish(text, final=False):
        nonlocal pending
        pending += text
        if final:
            complete, pending = pending, ""
        else:
            complete, _, pending = pending.rpartition("\n")
        if not complete:
            return
        if re.search(r"[\udc80-\udcff]", complete):
            complete = "\n".join(
                line.encode("utf-8", "surrogateescape").decode("cp1251", "replace")
                if re.search(r"[\udc80-\udcff]", line) else line
                for line in complete.split("\n")
            )
        job_reports.log(path.parent, redact_output(complete,secrets), source=source, level="ВЫВОД")

    while True:
        final = stop.is_set()
        try:
            with path.open("rb") as stream:
                if stream.seek(0, 2) < offset:
                    offset, pending, decoder = 0, "", None
                if decoder is None:
                    stream.seek(0)
                    signature = stream.read(3)
                    if len(signature) >= 3 or final:
                        utf16 = signature.startswith((b"\xff\xfe", b"\xfe\xff"))
                        decoder = codecs.getincrementaldecoder("utf-16" if utf16 else "utf-8-sig")(
                            errors="replace" if utf16 else "surrogateescape")
                if decoder is not None:
                    stream.seek(offset)
                    while data := stream.read(65536):
                        offset += len(data)
                        publish(decoder.decode(data))
        except OSError:
            # Some builds keep their output file locked until the platform exits.
            pass
        if final:
            if decoder is not None:
                publish(decoder.decode(b"", final=True), final=True)
            return
        stop.wait(.15)


@contextmanager
def follow_platform_output(path, source, secrets=()):
    stop = threading.Event()
    observer = threading.Thread(target=_read_platform_output, args=(path,source,secrets,stop), daemon=True)
    observer.start()
    background = False

    def finish_with(child, after_exit):
        nonlocal background

        def finish():
            try:
                code = child.wait()
            finally:
                stop.set()
                observer.join()
            job_reports.log(path.parent, f"Клиент завершился · код процесса {code}", source=source,
                            level="ОШИБКА" if code else "ИНФО")
            after_exit(code)

        threading.Thread(target=finish, daemon=True).start()
        background = True

    try:
        yield finish_with
    finally:
        if not background:
            stop.set()
            observer.join()


def attributes(path):
    if not path.is_file() or path.stat().st_size > 2_000_000:
        return {}
    values = {}
    for line in read_text(path).splitlines():
        if "=" in line:
            key, value = line.split("=", 1)
            values.setdefault(key.strip().lower(), value.strip())
    return values


def package_info(path):
    if not path.is_absolute() or path.suffix.lower() not in (".cfu", ".cf", ".cfe") or not path.is_file() or not path.stat().st_size:
        raise ValueError("Укажите полный путь к непустому файлу CFU, CF или CFE.")
    manifest = attributes(path.parent / "1cv8.mft")
    update = attributes(path.parent / "UpdInfo.txt")
    return dict(path=str(path.resolve()), name=path.name, kind=path.suffix[1:].upper(),
                product=manifest.get("name", ""), vendor=manifest.get("vendor",""),
                version=update.get("version") or manifest.get("version", ""),
                from_versions=[v.strip() for v in update.get("fromversions", "").split(";") if v.strip()],
                app_version=manifest.get("appversion", ""))


def discover(root):
    if not root.is_dir():
        return []
    result = []
    for folder, dirs, names in os.walk(root, followlinks=False):
        dirs[:] = [d for d in dirs if not re.fullmatch(r"\.dispatcher-[0-9a-f]{32}", d)
                   and not Path(folder, d).is_junction() and not Path(folder,d).is_symlink()]
        for name in names:
            if name.lower().endswith((".cfu", ".cf", ".cfe")):
                try:
                    result.append(package_info(Path(folder, name)))
                except (OSError, ValueError):
                    continue
    return result


def compatible(rows, config, platform, *, cf_route="off", enforce_platform=True, package_priority="cfu",
               transition_allowed=None):
    def numeric(ver):
        return tuple(map(int,ver.split("."))) if re.fullmatch(r"\d+(?:\.\d+)+",ver) else ()
    current=numeric(config["Version"])
    result=[]
    for row in rows:
        kind=row["kind"]
        if (kind!="CFU" and (kind!="CF" or cf_route=="off")) or not current or numeric(row["version"])<=current:
            continue
        if row["product"].casefold()!=config["Name"].casefold():
            continue
        if config["Version"] not in row["from_versions"] and not (kind=="CF" and cf_route=="direct"):
            continue
        if row.get("vendor") and row["vendor"].casefold()!=config["Vendor"].casefold():
            continue
        if enforce_platform and numeric(row["app_version"])>version_key(Path(platform)):
            continue
        if transition_allowed is not None and not transition_allowed(config["Version"],row):
            continue
        result.append(row)
    return sorted(result,key=lambda row:(numeric(row["version"]),row["kind"].lower()==package_priority),reverse=True)


def within_limit(version, maximum):
    if not re.fullmatch(r"\d+(?:\.\d+){1,3}",version):
        return False
    def parts(value):
        numbers=list(map(int,value.split(".")))
        return numbers+[0]*(4-len(numbers))
    return parts(version)<=parts(maximum)


def release_chain(rows, config, platform, *, sequential=False, cf_route="off", enforce_platform=True,
                  package_priority="cfu", new_paths=(), transition_allowed=None):
    """Find the highest reachable release, preferring routes that reuse local packages."""
    def number(version):
        return tuple(map(int,version.split(".")))
    current=config["Version"]
    if not re.fullmatch(r"\d+(?:\.\d+)+",current):
        raise ValueError("Не удалось определить числовую версию конфигурации.")
    versions=sorted({r["version"] for r in rows if re.fullmatch(r"\d+(?:\.\d+)+",r["version"])
                     and number(r["version"])>number(current)},key=number)
    routes={current:[]}
    scores={current:(0,0,0)}
    options=dict(cf_route=cf_route,enforce_platform=enforce_platform,package_priority=package_priority,
                 transition_allowed=transition_allowed)
    for version in [current,*versions]:
        if version not in routes:
            continue
        for option in compatible(rows,{**config,"Version":version},platform,**options):
            target=option["version"]
            downloads,length,alternatives=scores[version]
            score=(downloads+(bool(new_paths) and option["path"] in new_paths),length+(-1 if sequential else 1),
                   alternatives+(option["kind"].lower()!=package_priority))
            if target not in scores or score<scores[target]:
                routes[target]=[*routes[version],(version,option)]
                scores[target]=score
    result=[]
    for previous,chosen in routes[max(routes,key=number)]:
        candidates=compatible(rows,{**config,"Version":previous},platform,**options)
        if new_paths:
            candidates=[item for item in candidates if (item["path"] in new_paths)==(chosen["path"] in new_paths)]
        if sum(item["version"]==chosen["version"] and item["kind"]==chosen["kind"] for item in candidates)>1:
            raise ValueError("В выбранной цепочке несколько файлов одного релиза. Укажите поставку вручную.")
        result.append(chosen)
    return result


def start_list():
    path = Path(os.environ["APPDATA"]) / "1C/1CEStart/ibases.v8i"
    if not path.is_file():
        raise ValueError("Список баз 1С ibases.v8i отсутствует.")
    name = None
    rows = []
    for line in read_text(path).splitlines():
        if line.startswith("[") and line.endswith("]"):
            name = line[1:-1]
        if name and line.lower().startswith("connect="):
            props = {k.lower(): v.replace('""', '"') for k, v in
                     re.findall(r'(\w+)\s*=\s*"((?:[^"]|"")*)"', line[8:])}
            if props.get("ws"):
                rows.append((name,"web",props["ws"]))
            elif props.get("file"):
                rows.append((name, "file", props["file"]))
            elif props.get("srvr") and props.get("ref"):
                rows.append((name, "server", props["srvr"] + "\\" + props["ref"]))
    return rows


class Blob(ctypes.Structure):
    _fields_ = [("cbData", wintypes.DWORD), ("pbData", ctypes.c_void_p)]


def protect(data, decrypt=False):
    if not data:
        return b""
    buf = ctypes.create_string_buffer(data)
    source = Blob(len(data), ctypes.cast(buf, ctypes.c_void_p))
    out = Blob()
    fn = ctypes.windll.crypt32.CryptUnprotectData if decrypt else ctypes.windll.crypt32.CryptProtectData
    if not fn(ctypes.byref(source), None, None, None, None, 1, ctypes.byref(out)):
        raise OSError("Windows не смогла обработать сохранённый пароль.")
    try:
        return ctypes.string_at(out.pbData, out.cbData)
    finally:
        ctypes.windll.kernel32.LocalFree(ctypes.c_void_p(out.pbData))


def sha(path):
    with path.open("rb") as stream:
        return job_control.digest(stream,"sha256").hexdigest()


@contextmanager
def staged_input(path, expected, folder):
    """Some platform builds open even read inputs exclusively. Hand off a verified private copy."""
    with tempfile.TemporaryDirectory(prefix="input-",dir=folder) as temp:
        staged=Path(temp)/path.name
        with job_reports.step(folder,"Подготовка проверенной рабочей копии",method="SHA-256"):
            with path.open("rb") as source,staged.open("xb") as target:
                digest=hashlib.sha256()
                while block:=source.read(1024*1024):
                    job_control.check()
                    target.write(block)
                    digest.update(block)
            if digest.hexdigest()!=expected:
                raise ValueError("Содержимое выбранного файла изменилось. Создайте новое задание.")
        yield staged


def create_empty(platform,location,log,*,timeout=None,locale=None):
    with job_reports.step(log.parent,"Создание пустой файловой базы",method="1С",code="CREATEINFOBASE") as stage:
        with work_cleanup.platform_temp("designer") as (_,env), follow_platform_output(log,"1С"):
            connection="File=.;"+(f"Locale={locale};" if locale else "")
            result=job_control.run([platform,"CREATEINFOBASE",connection,"/Out",str(log),
                                   "/DisableStartupDialogs","/DisableStartupMessages"],cwd=location,env=env,
                                  stdin=subprocess.DEVNULL,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL,
                                  creationflags=subprocess.CREATE_NO_WINDOW,
                                  **({"timeout":timeout} if timeout is not None else {}))
        stage["exit_code"]=result.returncode
        if result.returncode or not (location/"1Cv8.1CD").is_file():
            raise ValueError("Платформа не создала файловую базу. "+(read_text(log)[-1200:] if log.is_file() else ""))


def restore_new(base,platform,source,folder):
    target=Path(base["connection"])
    if not target.parent.is_dir():
        raise ValueError("Создайте родительский каталог для новой базы.")
    if target.exists():
        raise ValueError("Папка новой базы уже существует.")
    with work_cleanup.staging(target.parent) as staging:
        create_empty(platform,staging,folder/"create-base.log")
        designer(dict(base,connection=str(staging),user="",secret=b""),platform,
                 ["/RestoreIB",source],folder,"restore-new")
        # Windows rename fails when another process has created the destination.
        staging.rename(target)


def platform_login(base,platform,mode):
    if base.get("_switch_platform"):
        platform = base["platform"] or platform
    cmd = [platform, mode, "/F" if base["kind"] == "file" else "/S", base["connection"]]
    password = ""
    if base["user"]:
        cmd += ["/N", base["user"]]
        password = protect(base["secret"], decrypt=True).decode()
        if password:
            cmd += ["/P", password]
    if base.get("permission_code"):
        cmd += ["/UC",base["permission_code"]]
    return cmd,password


def bsp_session(base,platform,folder,mode="client",minimum=0):
    step_id = uuid4().hex
    with job_reports.step(folder,"Выполнение прикладных обработчиков БСП",method="Клиент 1С",
                          code="bsp-client",step_id=step_id) as stage:
        monitor = bsp_monitor.Monitor(folder, step_id, mode, base.get("bsp_sessions"))
        return _bsp_session(base,platform,folder,mode,minimum,stage,monitor)


def _bsp_session(base,platform,folder,mode,minimum,stage,monitor):
    cmd,password=platform_login(base,platform,"ENTERPRISE")
    log=folder/"bsp.log"
    secrets=output_secrets(password,base.get("permission_code"))
    cmd+=["/C","ЗапуститьОбновлениеИнформационнойБазы;ВыполнитьОбновлениеИЗавершитьРаботу",
          "/DisableStartupDialogs","/DisableStartupMessages","/Out",str(log)]
    detached = interrupted = False
    code = None
    options = dict(cwd=folder, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    try:
        with follow_platform_output(log,"Клиент 1С",secrets) as finish_with:
            if mode in ("client_nowait","client_min"):
                child = subprocess.Popen(cmd, **options)
                monitor.start(child)
                try:
                    if mode == "client_min":
                        code = child.wait(timeout=minimum)
                except subprocess.TimeoutExpired:
                    pass
                if code is None:
                    finish_with(child, monitor.finish)
                    detached = True
                    message = ("Минимальное время ожидания истекло. Клиент 1С продолжает работу."
                               if mode == "client_min" else "Клиент 1С запущен.")
                    stage.update(status="warning", output=message + " Мониторинг доступен в отчёте.")
                    return stage["output"]
            else:
                with work_cleanup.platform_temp("client") as (_,env):
                    code = job_control.run(cmd, on_start=monitor.start, env=env, **options).returncode
    except job_control.Interrupted:
        interrupted = True
        if monitor.process is not None:
            code = monitor.process.returncode
        if secrets and log.is_file():
            log.write_text(redact_output(read_text(log),secrets),encoding="utf-8")
        raise
    finally:
        if not detached:
            verify = (lambda: bsp_application_status(base, platform, folder)) if code == 0 and not interrupted else None
            monitor.finish(code, interrupted=interrupted, verify=verify)
    output=redact_output(read_text(log),secrets) if log.is_file() else ""
    if log.is_file() and secrets:
        log.write_text(output,encoding="utf-8")
    stage.update(exit_code=code,output=output[-1000:],output_logged=True)
    if code:
        raise ValueError(f"Клиент 1С завершился с кодом {code}. {output[-1000:]}")
    if monitor.snapshot["application"]["state"] != "confirmed":
        stage["status"] = "warning"
    return output[-1000:]


def designer(base, platform, args, folder, step, *, timeout=None, full_output=False):
    commands=[arg for arg in args if isinstance(arg,str) and arg in DESIGNER_OPERATIONS]
    title=("Автоматический откат из предоперационной DT" if step=="auto-rollback" else
           " и ".join(DESIGNER_OPERATIONS[arg] for arg in commands) or "Операция Конфигуратора")
    with job_reports.step(folder,title,method="Конфигуратор",code=step) as stage:
        return _designer(base,platform,args,folder,step,stage,timeout,full_output=full_output)


class DesignerFailure(ValueError):
    def __init__(self, step, stage, output):
        self.output = output
        self.result = stage["platform_result"]
        super().__init__(f"{step}: код процесса {stage['exit_code']}, результат платформы: {self.result}. {output[-1600:]}")


def _designer(base, platform, args, folder, step, stage, timeout, *, full_output=False):
    if "/CompareCfg" in args:
        work_cleanup.check_compare_space()
    if not platform or not Path(platform).is_file():
        raise ValueError("Не найдена выбранная платформа 1С.")
    if base["kind"] == "file" and not (Path(base["connection"]) / "1Cv8.1CD").is_file():
        raise ValueError("В выбранном каталоге нет файла 1Cv8.1CD.")
    log = folder / (step + ".log")
    result = folder / (step + ".result")
    cmd,password=platform_login(base,platform,"DESIGNER")
    repository=[str(args[args.index(key)+1]) for key in ("/ConfigurationRepositoryP",) if key in args]
    secrets=output_secrets(password,base.get("permission_code"),*repository)
    cmd += [*map(str, args), "/DisableStartupDialogs", "/DisableStartupMessages",
            "/Out", str(log), "/DumpResult", str(result)]
    try:
        with work_cleanup.platform_temp("designer") as (_,env), follow_platform_output(log,"Конфигуратор",secrets):
            process = job_control.run(cmd, cwd=folder, env=env, stdin=subprocess.DEVNULL,
                                     stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                                     creationflags=subprocess.CREATE_NO_WINDOW,
                                     **({"timeout":timeout} if timeout is not None else {}))
    except job_control.Interrupted:
        if secrets and log.is_file():
            log.write_text(redact_output(read_text(log),secrets),encoding="utf-8")
        raise
    except subprocess.TimeoutExpired:
        raise subprocess.TimeoutExpired("Конфигуратор 1С", timeout) from None
    stage["exit_code"]=process.returncode
    msg = read_text(log).strip() if log.is_file() else ""
    if secrets:
        msg = redact_output(msg,secrets)
        if log.exists():
            log.write_text(msg, encoding="utf-8")
    result_code = read_text(result).strip() if result.is_file() else None
    stage["platform_result"]=("Нет файла результата" if result_code is None else
                              result_code if re.fullmatch(r"-?\d{1,12}",result_code) else "Некорректный результат")
    if msg:
        stage["output"]=msg if len(msg)<=8000 else "…\n"+msg[-8000:]
        stage["output_logged"]=True
    if process.returncode or result_code != "0":
        raise DesignerFailure(step, stage, msg)
    return msg if full_output else msg[-1800:]


def make_dump(base, platform, folder, label, extension="dt"):
    path = folder / (label + "." + extension)
    partial = folder / ("writing-" + path.name)
    try:
        designer(base, platform, ["/DumpIB" if extension == "dt" else "/DumpCfg", partial], folder, label)
        if not partial.is_file() or partial.stat().st_size == 0:
            raise ValueError("Платформа завершилась без файла выгрузки.")
        partial.replace(path)
    finally:
        partial.unlink(missing_ok=True)
    return path


def com_credentials(base):
    def parameter(key, value):
        return key + '="' + value.replace('"', '""') + '";'

    if base["kind"] == "file":
        if not (Path(base["connection"]) / "1Cv8.1CD").is_file():
            return None
        connection = parameter("File", base["connection"])
    elif base["kind"] == "server":
        server, name = base["connection"].split("\\", 1)
        connection = parameter("Srvr", server) + parameter("Ref", name)
    else:
        return None
    password = ""
    if base.get("user"):
        password = protect(base.get("secret") or b"", decrypt=True).decode()
        connection += parameter("Usr", base["user"]) + parameter("Pwd", password)
    code = base.get("permission_code", "")
    if code:
        connection += parameter("UC", code)
    return dict(connection=connection, password=password, permission_code=code)


def infobase_com_timeout(base, timeout):
    # Killing PowerShell while Connect is loading a server configuration leaves
    # a disconnected session in the cluster. Keep native/Designer limits separate.
    return max(120, timeout) if base["kind"] == "server" else timeout


def bsp_application_status(base, platform, folder):
    try:
        credentials = com_credentials(base)
        result = com_bridge.call_for_base(base, platform, "bsp_status", timeout=infobase_com_timeout(base, 30),
                                 **credentials) if credentials else None
    except (OSError, ValueError):
        result = None
    state = "unavailable"
    if isinstance(result, dict):
        if result.get("update_required") is True:
            state = "pending"
        elif result.get("update_required") is False:
            deferred = result.get("deferred_complete")
            state = "confirmed" if deferred is True else "deferred_pending" if deferred is False else "deferred_unknown"
    job_reports.log(folder, job_reports.BSP_APPLICATION[state], source="БСП",
                    level="ГОТОВО" if state == "confirmed" else "ВНИМАНИЕ")
    return {"state": state}


def try_com(base, platform, folder, step, operation, *, timeout=60, **options):
    bsp_update = operation == "bsp_update"
    credentials = com_credentials(base)
    if credentials is None:
        if bsp_update:
            raise ValueError("Для штатного обновления БСП требуется внешнее соединение с базой 1С.")
        return None
    monitor = None
    step_id = None
    if bsp_update or (step == "bsp-update" and operation == "application_procedure"):
        step_id = uuid4().hex
        monitor = bsp_monitor.Monitor(folder, step_id, "com", base.get("bsp_sessions"))
        options["on_start"] = monitor.start
    with job_reports.step(folder,COM_OPERATIONS.get(operation,"Внешнее соединение с 1С"),
                          method="COM",code=step,step_id=step_id) as stage:
        result = None
        interrupted = False
        try:
            result = com_bridge.call_for_base(base, platform, operation, timeout=infobase_com_timeout(base, timeout),
                                     **credentials, **options)
            if bsp_update and not (isinstance(result, dict) and result.get("version")
                    and result.get("update_result") in ("Успешно", "НеТребуется")
                    and result.get("update_required") is False and result.get("deferred_complete") is True
                    and result.get("confirmation_required") is False
                    and type(result.get("confirmation_written")) is bool):
                result = None
                raise com_bridge.OutcomeUnknown("COM не подтвердил завершение обработчиков БСП и подтверждение обновления.")
        except com_bridge.Unavailable as exc:
            if bsp_update:
                stage["output"] = f"Штатное обновление БСП через COM недоступно. {exc}"
                raise ValueError(stage["output"]) from exc
            stage.update(status="fallback",output=f"COM недоступен. {exc}")
            return None
        except com_bridge.OutcomeUnknown as exc:
            interrupted = True
            stage.update(status="interrupted",output=str(exc))
            raise
        except com_bridge.OperationError as exc:
            stage["output"]=str(exc)
            raise
        except job_control.Interrupted:
            interrupted = True
            raise
        finally:
            if monitor and monitor.process is not None:
                verify = None
                if bsp_update and result:
                    verify = lambda: {"state": "confirmed"}
                elif result is True:
                    verify = lambda: bsp_application_status(base, platform, folder)
                monitor.finish(monitor.process.returncode, interrupted=interrupted, verify=verify)
        if monitor and not bsp_update and monitor.snapshot["application"]["state"] != "confirmed":
            stage["status"] = "warning"
        return result


def bsp_com_update(base, platform, folder, expected_version):
    result = try_com(base, platform, folder, "bsp-update", "bsp_update", timeout=3600,
                     expected_version=expected_version, server_database=base["kind"] == "server",
                     admin_name=base.get("user", ""))
    confirmation = ("Подтверждение записано" if result["confirmation_written"]
                    else "Подтверждение уже зарегистрировано или не требуется")
    job_reports.event(folder, "facts", bsp_applied_version=result["version"],
                      bsp_handler_result=result["update_result"], bsp_confirmation=confirmation)
    job_reports.log(folder, f"БСП {result['version']}: {result['update_result']}. {confirmation}.",
                    source="COM", level="ГОТОВО")


def call_application_procedure(base, platform, folder, step, procedure):
    if not procedure:
        return False
    if not re.fullmatch(r"[^\W\d]\w*\.[^\W\d]\w*", procedure):
        raise ValueError("Укажите COM-процедуру в виде ОбщийМодуль.ИмяМетода.")
    module, method = procedure.split(".")
    return try_com(base, platform, folder, step, "application_procedure", module=module, method=method, timeout=600) is True


def configuration_from_files(base,platform,folder,step,*,timeout=None,include_uuid=False):
    with tempfile.TemporaryDirectory(prefix="metadata-",dir=folder,ignore_cleanup_errors=True) as temp:
        dest=Path(temp)
        selection=dest/"selected.txt"
        selection.write_text("Configuration\n",encoding="utf-8-sig")
        designer(base,platform,["/DumpConfigToFiles",dest,"-listFile",selection],folder,step,timeout=timeout)
        try:
            xml=ElementTree.parse(dest/"Configuration.xml")
        except (OSError, ElementTree.ParseError) as exc:
            raise ValueError("Не удалось прочитать выгруженные метаданные конфигурации.") from exc
    config=xml.find(".//{*}Configuration")
    props=config.find("{*}Properties") if config is not None else None
    if props is None:
        raise ValueError("Выгрузка не содержит свойств конфигурации.")
    metadata={key:props.findtext("{*}"+key,default="") for key in ("Name","Version","Vendor")}
    if include_uuid:
        metadata["UUID"]=config.get("uuid", "")
    return metadata


def full_support_file_metadata(platform, source, folder, step):
    state,metadata=support_file_state(platform,source,folder,step,read_metadata=True)
    if state!="full":
        raise ValueError("Файл не устанавливает режим полной поддержки. Укажите полный CF поставщика.")
    return metadata


def support_file_state(platform, source, folder, step, *, read_metadata=False):
    """Probe a disposable copy because disabling support can change the loaded configuration."""
    with tempfile.TemporaryDirectory(prefix="support-check-", dir=folder, ignore_cleanup_errors=True) as temp:
        location=Path(temp)
        create_empty(platform,location,folder/(step+"-create.log"))
        scratch=dict(kind="file",connection=str(location),user="",secret=b"")
        designer(scratch,platform,["/LoadCfg",source],folder,step+"-load")
        with job_reports.step(folder,"Определение режима поддержки",method="Конфигуратор",code=step) as stage:
            try:
                output=_designer(scratch,platform,["/ManageCfgSupport","-disableSupport","/Lru"],folder,step,stage,None)
            except DesignerFailure as exc:
                # Without -force, 1C refuses to disable full support. Other failures are inconclusive.
                if (exc.result!="1" or "Невозможно снять конфигурацию с поддержки" not in exc.output
                        or "-force" not in exc.output):
                    raise
                state="full"
            else:
                if "Снятие конфигурации с поддержки успешно завершено" in output:
                    state="editable"
                elif not output.strip():
                    state="unsupported"
                else:
                    raise ValueError(f"Не удалось определить режим поддержки по ответу Конфигуратора. {output}")
        metadata=configuration_from_files(scratch,platform,folder,step+"-metadata",include_uuid=True) if read_metadata and state=="full" else None
        return state,metadata


def configuration_support_states(base,platform,folder):
    with tempfile.TemporaryDirectory(prefix="support-snapshot-",dir=folder,ignore_cleanup_errors=True) as temp:
        main=Path(temp)/"main.cf"
        applied=Path(temp)/"applied.cf"
        designer(base,platform,["/DumpCfg",main],folder,"support-snapshot-main")
        designer(base,platform,["/DumpDBCfg",applied],folder,"support-snapshot-db")
        main_state,_=support_file_state(platform,main,folder,"support-mode-main")
        same=main.stat().st_size==applied.stat().st_size and sha(main)==sha(applied)
        if same:
            return main_state,main_state,False
        applied_state,_=support_file_state(platform,applied,folder,"support-mode-db")
        pending=main_state==applied_state=="full" and pending_changes(base,platform,folder,"support-pending")
        return main_state,applied_state,pending


def configuration(base, platform, folder, step):
    meta = try_com(base, platform, folder, step, "metadata", include_pending=True)
    if meta is not None and not meta.pop("Changed"):
        return meta
    return configuration_from_files(base, platform, folder, step)


def configuration_difference(base,platform,folder,step,*,timeout=None):
    with tempfile.TemporaryDirectory(prefix="metadata-",dir=folder,ignore_cleanup_errors=True) as temp:
        report=Path(temp)/"comparison.txt"
        designer(base,platform,["/CompareCfg","-FirstConfigurationType","MainConfiguration",
            "-SecondConfigurationType","DBConfiguration","-ReportType","Brief","-IncludeChangedObjects",
            "-IncludeDeletedObjects","-IncludeAddedObjects","-ReportFormat","txt","-ReportFile",report],
            folder,step,timeout=timeout)
        result=read_text(report)
    if not result.strip():
        raise ValueError("Платформа вернула пустой отчёт сравнения конфигураций.")
    return bool(re.search(r"^\s*[-+]\s+\S",result,re.M))


def pending_changes(base, platform, folder, step):
    changed = try_com(base, platform, folder, step, "pending")
    return configuration_difference(base, platform, folder, step) if changed is None else changed


def background_configuration(base, platform):
    # A periodic Designer /CompareCfg can grow ConfigCacheStorage on every attempt,
    # even when Designer times out. Only explicit jobs may request that fallback.
    credentials = com_credentials(base)
    if credentials is None:
        raise ValueError("Нет подключения для фонового чтения версии через COM.")
    metadata = com_bridge.call_for_base(base, platform, "metadata", timeout=infobase_com_timeout(base, 15), **credentials)
    if not isinstance(metadata, dict) or not all(isinstance(metadata.get(k), str) for k in ("Name", "Version")):
        raise ValueError("COM не вернул сведения о конфигурации.")
    return metadata


def applied_configuration(base,platform,folder,step,*,timeout=None):
    meta = try_com(base, platform, folder, step, "metadata", timeout=60 if timeout is None else timeout)
    if meta is not None:
        return meta
    platform = base.get("platform") or platform
    if not configuration_difference(base,platform,folder,step+"-compare",timeout=timeout):
        return configuration_from_files(base,platform,folder,step,timeout=timeout)
    with tempfile.TemporaryDirectory(prefix="applied-config-",dir=folder) as temp:
        root=Path(temp)
        cf=root/"applied.cf"
        designer(base,platform,["/DumpDBCfg",cf],folder,step+"-dump-db",timeout=timeout)
        db=root/"base"
        db.mkdir()
        create_empty(platform,db,folder/(step+"-create.log"),timeout=timeout)
        fixture=dict(kind="file",connection=str(db),user="",secret=b"")
        designer(fixture,platform,["/LoadCfg",cf],folder,step+"-load-db",timeout=timeout)
        return configuration_from_files(fixture,platform,folder,step,timeout=timeout)


def compress_dump(path, *, target=None):
    target = target or path.with_suffix(".zip")
    member = target.with_suffix(".dt").name
    with backup_writer():
        target.parent.mkdir(parents=True,exist_ok=True)
        if target.exists():
            raise ValueError("Файл ZIP этой копии уже существует.")
        size = path.stat().st_size
        # A DT can already be compressed. Allow for DEFLATE expansion and ZIP headers.
        backup_capacity(target.parent, size + size // 1000 + 65536)
        with work_cleanup.staging(target.parent) as temp:
            partial = temp/"writing.zip"
            with zipfile.ZipFile(partial, "x", zipfile.ZIP_DEFLATED, allowZip64=True) as archive:
                job_control.zip_write(archive,path,member)
            with zipfile.ZipFile(partial) as archive:
                if (archive.namelist()!=[member] or archive.getinfo(member).file_size!=size
                        or job_control.zip_test(archive) is not None):
                    raise ValueError("Контрольная проверка ZIP не прошла.")
            job_control.check()
            partial.rename(target)
    return target


def backup_location(base_name, base_id, job_id, purpose, extension, *, created=None):
    name = re.sub(r'[^\w .()-]+', "_", base_name).strip(" .")[:32].rstrip(" .") or "База"
    if PureWindowsPath(name).is_reserved():
        name = "_" + name
    created = datetime.now() if created is None else created
    day = created.date().isoformat()
    stamp = created.strftime("%H-%M-%S_%f")
    return Path(f"{name} [{base_id[:8]}]", day, f"{name}_{day}_{stamp}_{purpose}_{job_id[:12]}.{extension}")


def backup_relative_path(path, job_id):
    base, day = path.parent.parent.name, path.parent.name
    if not re.fullmatch(r".+ \[[a-f0-9]{8}\]", base) or not re.fullmatch(r"\d{4}-\d{2}-\d{2}", day):
        return None
    name = base.rsplit(" [", 1)[0]
    pattern = (re.escape(f"{name}_{day}_") + r"\d{2}-\d{2}-\d{2}_\d{6}_[a-z-]+_"
               + re.escape(job_id[:12]) + r"\.(dt|zip|bak|pgdump|cf)")
    if re.fullmatch(pattern, path.name):
        return Path(base, day, path.name)
    return None


# SQL staging and local publication must not spend the same free space twice.
_backup_writer = threading.RLock()


@contextmanager
def backup_writer():
    while not _backup_writer.acquire(timeout=.5):
        job_control.check()
    try:
        job_control.check()
        yield
    finally:
        _backup_writer.release()


def backup_capacity(directory, needed=0):
    usage = shutil.disk_usage(directory)
    reserve = min(64 * 1024**3, usage.total // 10)
    available = usage.free - reserve
    if available <= 0 or available < needed:
        raise ValueError(f"Недостаточно места в {directory}. Свободно {usage.free / 1024**3:.2f} ГиБ, "
                         f"резерв {reserve / 1024**3:.2f} ГиБ, для записи нужно {needed / 1024**3:.2f} ГиБ.")
    return available


def deliver(path, destination, job_id, *, relative=None):
    relative = relative or Path(job_id + "-" + path.name)
    if destination.startswith("rclone:"):
        remote = destination.removeprefix("rclone:").rstrip("/")
        if not re.fullmatch(r"[\w .-]+:[^\r\n]*", remote) or remote.startswith("-"):
            raise ValueError("Укажите rclone:имя_подключения:каталог.")
        bundled=Path(__file__).resolve().parent/"tools"/"rclone.exe"
        binary = str(bundled) if bundled.is_file() else (shutil.which("rclone") or str(Path(os.environ["LOCALAPPDATA"])/"Dispatcher1C/tools/rclone.exe"))
        if not Path(binary).is_file():
            raise ValueError("Для этого назначения нужен rclone с настроенным подключением.")
        dest = remote + ("" if remote.endswith(":") else "/") + relative.as_posix()
        outcome = job_control.run([binary, "copyto", "--immutable", "--", str(path), dest],
                                  creationflags=subprocess.CREATE_NO_WINDOW,capture_output=True,timeout=3600)
        if outcome.returncode:
            raise ValueError(f"rclone завершился с кодом {outcome.returncode}.")
        return dest
    with backup_writer():
        return deliver_local(path, Path(destination), relative)


def deliver_local(path, target, relative):
    if not target.is_absolute() or not target.is_dir():
        raise ValueError("Каталог доставки недоступен.")
    final = target / relative
    final.parent.mkdir(parents=True, exist_ok=True)
    if final.exists():
        if sha(path) == sha(final):
            return str(final)
        raise ValueError("Файл назначения уже существует с другой контрольной суммой.")
    backup_capacity(final.parent, path.stat().st_size)
    with work_cleanup.staging(final.parent) as temp:
        partial = temp/"writing.partial"
        with path.open("rb") as source,partial.open("xb") as target_stream:
            job_control.copy_stream(source,target_stream)
        if sha(path) != sha(partial):
            raise ValueError("Контрольные суммы исходной и доставленной копий различаются.")
        partial.rename(final)
    return str(final)


def checked_url(url):
    u = urllib.parse.urlsplit(url)
    if u.scheme != "https" or not u.hostname or u.username or u.password:
        raise ValueError("Укажите прямую HTTPS-ссылку на файл без учётных данных.")
    return u


class HTTPSRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        checked_url(newurl)
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def download(url, folder):
    u = checked_url(url)
    name = Path(urllib.parse.unquote(u.path)).name
    if not re.fullmatch(r"[\w .()-]+\.(?:cfu|cf)", name, re.I):
        raise ValueError("Ссылка должна вести непосредственно на файл CFU или CF.")
    folder.parent.mkdir(parents=True, exist_ok=True)
    opener = urllib.request.build_opener(HTTPSRedirect)
    with work_cleanup.staging(folder.parent) as stage:
        path = stage / name
        with opener.open(url, timeout=60) as response, path.open("xb") as out:
            if "html" in response.headers.get("Content-Type","").lower():
                raise ValueError("Сервер вернул HTML вместо пакета.")
            job_control.copy_stream(response,out)
            expected = response.headers.get("Content-Length")
            if not out.tell() or (expected and out.tell() != int(expected)):
                raise ValueError("Файл загружен не полностью.")
        package = package_info(path)
        stage.rename(folder)
        return dict(package, path=str((folder / name).resolve()))
