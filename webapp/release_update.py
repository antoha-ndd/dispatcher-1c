"""Download and install verified portable releases of Dispatcher 1C."""
from contextlib import closing, contextmanager
import hashlib
import json
import os
from pathlib import Path, PurePosixPath
import re
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import time
import urllib.request
import uuid
import zipfile


REPOSITORY="antoha-ndd/dispatcher-1c"
RELEASES=f"https://github.com/{REPOSITORY}/releases"
MAX_PACKAGE=320*1024*1024
VERSION_PATTERN=re.compile(r"[0-9]{1,6}(?:\.[0-9]{1,6}){2}")
ALLOWED_HOSTS={"api.github.com","github.com","release-assets.githubusercontent.com","objects.githubusercontent.com"}


class GitHubRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self,request,fp,code,msg,headers,newurl):
        check_url(newurl)
        return super().redirect_request(request,fp,code,msg,headers,newurl)


def check_url(url):
    parsed=urllib.parse.urlsplit(url)
    if parsed.scheme!="https" or parsed.hostname not in ALLOWED_HOSTS or parsed.username or parsed.password:
        raise ValueError("GitHub вернул ссылку за пределами доверенных адресов.")


def open_url(url):
    check_url(url)
    request=urllib.request.Request(url,headers={"User-Agent":"Dispatcher1C","Accept":"application/vnd.github+json"})
    return urllib.request.build_opener(GitHubRedirect).open(request,timeout=35)


def version_key(value):
    if not isinstance(value,str) or not VERSION_PATTERN.fullmatch(value):
        raise ValueError("Получен некорректный номер версии диспетчера.")
    return tuple(map(int,value.split(".")))


def latest(current):
    try:
        with open_url(f"https://api.github.com/repos/{REPOSITORY}/releases/latest") as response:
            data=response.read(1_000_001)
    except OSError:
        return latest_web_release(current)
    if len(data)>1_000_000:
        raise ValueError("Слишком большой ответ каталога GitHub.")
    release=json.loads(data)
    tag=release.get("tag_name","")
    if not isinstance(tag,str) or not tag.startswith("v") or release.get("draft") or release.get("prerelease"):
        raise ValueError("GitHub не вернул опубликованный стабильный релиз.")
    version=tag[1:]
    available=version_key(version)>version_key(current)
    name=f"Dispatcher1C-{version}-win-x64.zip"
    assets={asset.get("name"):asset for asset in release.get("assets",[]) if isinstance(asset,dict)}
    archive=assets.get(name) or {}
    checksum=assets.get(name+".sha256") or {}
    return dict(current=current,version=version,available=available,link=f"{RELEASES}/tag/{tag}",
                name=name,size=archive.get("size",0),digest=archive.get("digest"),
                archive=archive.get("browser_download_url"),checksum=checksum.get("browser_download_url"))


def latest_web_release(current):
    with open_url(f"{RELEASES}/latest") as response:
        path=urllib.parse.urlsplit(response.geturl())
    prefix=f"/{REPOSITORY}/releases/tag/v"
    if path.hostname!="github.com" or not path.path.startswith(prefix):
        raise ValueError("GitHub не вернул страницу опубликованного релиза.")
    version=path.path[len(prefix):]
    available=version_key(version)>version_key(current)
    name=f"Dispatcher1C-{version}-win-x64.zip"
    archive=f"{RELEASES}/download/v{version}/{name}"
    return dict(current=current,version=version,available=available,link=f"{RELEASES}/tag/v{version}",
                name=name,size=0,digest=None,archive=archive,checksum=archive+".sha256")


def portable(app):
    return (app/"runtime"/"pythonw.exe").is_file() and (app/"runtime"/"python.exe").is_file()


def metadata(root,identifier):
    if not isinstance(identifier,str) or not re.fullmatch(r"[a-f0-9]{32}",identifier):
        raise ValueError("Выберите подготовленный выпуск.")
    stage=root/"application-updates"/identifier
    try:
        return stage,json.loads((stage/"ready.json").read_text(encoding="utf-8"))
    except (OSError,ValueError):
        raise ValueError("Подготовленный выпуск не найден. Загрузите его заново.") from None


def stage_release(root,current,requested):
    release=latest(current)
    if not release["available"] or release["version"]!=requested:
        raise ValueError("Список релизов изменился. Проверьте обновления снова.")
    size=release["size"]
    if not release["archive"] or type(size) is not int or not 0<=size<=MAX_PACKAGE:
        raise ValueError("В выпуске отсутствует подходящий архив Windows x64.")
    digest=release["digest"] or ""
    if not re.fullmatch(r"sha256:[0-9a-f]{64}",digest):
        if not release["checksum"]:
            raise ValueError("Для выпуска не опубликована контрольная сумма SHA-256.")
        with open_url(release["checksum"]) as response:
            checksum=response.read(1001).decode("ascii").split()
        if len(checksum)!=2 or checksum[1]!=release["name"] or not re.fullmatch(r"[0-9a-f]{64}",checksum[0]):
            raise ValueError("Файл контрольной суммы имеет неизвестный формат.")
        digest="sha256:"+checksum[0]
    identifier=uuid.uuid4().hex
    stage=root/"application-updates"/identifier
    stage.mkdir(parents=True)
    try:
        archive=stage/"release.zip"
        count=0
        sha=hashlib.sha256()
        with open_url(release["archive"]) as response,archive.open("xb") as target:
            while block:=response.read(1024*1024):
                count+=len(block)
                if count>(size or MAX_PACKAGE):
                    raise ValueError("Размер выпуска отличается от опубликованного.")
                target.write(block)
                sha.update(block)
        if (size and count!=size) or "sha256:"+sha.hexdigest()!=digest:
            raise ValueError("Контрольная сумма выпуска не совпала.")
        files=stage/"files"
        files.mkdir()
        extract(archive,files)
        version_file=(files/"version.py").read_text(encoding="utf-8")
        if not re.search(r'^VERSION\s*=\s*["\']'+re.escape(requested)+r'["\']\s*$',version_file,re.M):
            raise ValueError("Версия в архиве отличается от опубликованной.")
        if not portable(files) or not (files/"app.py").is_file() or not (files/"static"/"app.js").is_file():
            raise ValueError("Архив не содержит переносимую сборку диспетчера.")
        shutil.copyfile(__file__,stage/"apply_release.py")
        (stage/"ready.json").write_text(json.dumps({"version":requested}),encoding="utf-8")
        archive.unlink()
    except Exception:
        shutil.rmtree(stage,ignore_errors=True)
        raise
    return {"id":identifier,"version":requested}


def extract(archive,folder):
    with zipfile.ZipFile(archive) as release:
        if sum(item.file_size for item in release.infolist())>640*1024*1024:
            raise ValueError("Распакованный выпуск превышает допустимый размер.")
        keyset=set()
        for item in release.infolist():
            path=PurePosixPath(item.filename)
            parts=item.filename.rstrip("/").split("/")
            if (path.is_absolute() or any(not part or part in (".","..") or part.endswith((".", " "))
                or any(char in part for char in '\\:*?"<>|') or Path(part).is_reserved() for part in parts)):
                raise ValueError("Архив содержит недопустимый путь.")
            if item.is_dir():
                continue
            key=path.as_posix().casefold()
            if key in keyset:
                raise ValueError("В выпуске повторяются пути.")
            keyset.add(key)
            target=folder.joinpath(*path.parts)
            target.parent.mkdir(parents=True,exist_ok=True)
            with release.open(item) as source,target.open("xb") as output:
                shutil.copyfileobj(source,output)


SERVICE = "Dispatcher1C"


def service_command(action):
    sc = Path(os.environ["SystemRoot"]) / "System32" / "sc.exe"
    result = subprocess.run([sc, action, SERVICE], capture_output=True, timeout=15,
                            creationflags=subprocess.CREATE_NO_WINDOW)
    if result.returncode:
        raise OSError(f"Ошибка службы {SERVICE} ({action}, код {result.returncode}).")
    return result.stdout


def service_state():
    # The number precedes the invariant SCM state name even on localized Windows.
    match = re.search(rb"(?m)^[^\r\n:]*:\s*([1-7])\s+[A-Z_]+\s*$", service_command("queryex"))
    if not match:
        raise OSError("Не удалось определить состояние службы Диспетчера.")
    return int(match[1])


def wait_service_stopped():
    deadline = time.monotonic() + 60
    while service_state() != 1:
        if time.monotonic() >= deadline:
            raise TimeoutError("Служба не остановилась за минуту.")
        time.sleep(.5)


def verify_service(app):
    import ctypes
    from ctypes import wintypes
    scm = ctypes.WinDLL("advapi32", use_last_error=True)
    scm.OpenSCManagerW.argtypes = (wintypes.LPCWSTR, wintypes.LPCWSTR, wintypes.DWORD)
    scm.OpenSCManagerW.restype = wintypes.HANDLE
    scm.OpenServiceW.argtypes = (wintypes.HANDLE, wintypes.LPCWSTR, wintypes.DWORD)
    scm.OpenServiceW.restype = wintypes.HANDLE
    scm.CloseServiceHandle.argtypes = (wintypes.HANDLE,)
    manager = scm.OpenSCManagerW(None, None, 1)
    handle = None
    try:
        # SERVICE_QUERY_STATUS | SERVICE_START | SERVICE_STOP
        handle = manager and scm.OpenServiceW(manager, SERVICE, 0x34)
        if not handle:
            raise ValueError("Учётной записи службы нужны права на перезапуск Диспетчера.")
        info = (wintypes.DWORD * 9)()
        needed = wintypes.DWORD()
        if not scm.QueryServiceStatusEx(wintypes.HANDLE(handle), 0, ctypes.byref(info),
                                        ctypes.sizeof(info), ctypes.byref(needed)) or (
                info[1] != 4 or info[7] != os.getppid()):
            raise ValueError("Не удалось подтвердить процесс службы Dispatcher1C.")
    finally:
        if handle:
            scm.CloseServiceHandle(handle)
        if manager:
            scm.CloseServiceHandle(manager)
    with tempfile.NamedTemporaryFile(dir=app, prefix=".dispatcher-check-"):
        pass


def service_startup(app, root):
    # The SCM launcher supplies fixed arguments. Only a live installer may hold
    # startup behind its gate. A stale pointer takes the usual recovery path.
    try:
        stage = Path((app/UPDATE_POINTER).read_text(encoding="utf-8"))
        if stage.parent != root.resolve()/"application-updates" or not re.fullmatch("[0-9a-f]{32}", stage.name):
            return None
        state = json.loads((stage/UPDATE_JOURNAL).read_text(encoding="utf-8"))
        pid = int(state["service_installer"])
        gate = stage/"start-work"
        if state["phase"] == "verifying" and gate.is_file():
            try:
                wait_exit(pid, 0)
            except TimeoutError:
                return gate, pid
    except (OSError, KeyError, TypeError, ValueError):
        pass
    return None


def launch_installer(root,identifier,app,port,service=False):
    stage,info=metadata(root,identifier)
    runtime=stage/"files"/"runtime"/"python.exe"
    if not runtime.is_file() or not portable(app):
        raise ValueError("Установка из GitHub доступна в переносимой сборке.")
    if (app/UPDATE_POINTER).exists():
        raise ValueError("Предыдущее обновление ещё требует восстановления.")
    if service:
        verify_service(app)
        if not (stage/"files"/"Dispatcher1C.exe").is_file() or "service_startup(" not in (
                stage/"files"/"app.py").read_text(encoding="utf-8"):
            raise ValueError("Этот выпуск не поддерживает обновление службы Windows.")
    subprocess.Popen([str(runtime),"-B",str(stage/"apply_release.py"),str(app),str(root),str(port),
                      str(os.getpid()),info["version"],*(["--service"] if service else [])],cwd=stage,stdin=subprocess.DEVNULL,
                     stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL,
                     creationflags=subprocess.DETACHED_PROCESS|subprocess.CREATE_NEW_PROCESS_GROUP)
    return info


def wait_exit(pid,seconds=120):
    import ctypes
    from ctypes import wintypes
    kernel=ctypes.WinDLL("kernel32",use_last_error=True)
    kernel.OpenProcess.argtypes=(wintypes.DWORD,wintypes.BOOL,wintypes.DWORD)
    kernel.OpenProcess.restype=wintypes.HANDLE
    kernel.WaitForSingleObject.argtypes=(wintypes.HANDLE,wintypes.DWORD)
    kernel.WaitForSingleObject.restype=wintypes.DWORD
    kernel.CloseHandle.argtypes=(wintypes.HANDLE,)
    handle=kernel.OpenProcess(0x00100000,False,pid)
    if not handle:
        if ctypes.get_last_error()==87:
            return
        raise OSError("Не удалось дождаться завершения предыдущего диспетчера.")
    try:
        if kernel.WaitForSingleObject(handle,seconds*1000)!=0:
            raise TimeoutError("Предыдущий диспетчер не завершился.")
    finally:
        kernel.CloseHandle(handle)


def replace_file(source,target):
    target.parent.mkdir(parents=True,exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=target.parent,prefix=".dispatcher-update-",delete=False) as temporary:
        staged=Path(temporary.name)
    try:
        shutil.copy2(source,staged)
        staged.replace(target)
    finally:
        staged.unlink(missing_ok=True)


UPDATE_POINTER=".dispatcher-update-stage"
UPDATE_JOURNAL="installation.json"


def write_update_json(path,data):
    temporary=path.with_suffix(".partial")
    with temporary.open("w",encoding="utf-8") as stream:
        json.dump(data,stream,ensure_ascii=False)
        stream.flush()
        os.fsync(stream.fileno())
    temporary.replace(path)


@contextmanager
def installation_lock(path):
    import msvcrt
    with path.open("a+b") as lock:
        lock.seek(0)
        try:
            msvcrt.locking(lock.fileno(),msvcrt.LK_NBLCK,1)
        except OSError:
            raise ValueError("Установка обновления уже выполняется.") from None
        yield


def rollback_files(app,stage,state):
    root=Path(state["root"])
    for entry in reversed(state["files"]):
        relative=Path(entry["path"])
        target=app/relative
        if not target.resolve().is_relative_to(app):
            raise ValueError("Запись восстановления выходит за пределы программы.")
        if entry["existed"]:
            replace_file(stage/"previous"/relative,target)
        else:
            target.unlink(missing_ok=True)
    if state["database_may_have_changed"]:
        database=root/"desk.sqlite3"
        for suffix in ("-wal","-shm","-journal"):
            database.with_name(database.name+suffix).unlink(missing_ok=True)
        if state["snapshot"]:
            replace_file(stage/"desk-before-update.sqlite3",database)
        else:
            database.unlink(missing_ok=True)


def recover_installation(app):
    pointer=app/UPDATE_POINTER
    if not pointer.is_file():
        return
    stage=Path(pointer.read_text(encoding="utf-8"))
    script=stage/"apply_release.py"
    if not stage.is_absolute() or stage.resolve()!=stage or not script.is_file():
        raise ValueError("Не найден подготовленный установщик восстановления.")
    result=subprocess.run([stage/"files"/"runtime"/"python.exe","-B",script,"--recover",app],
                          cwd=stage,timeout=75,creationflags=subprocess.CREATE_NO_WINDOW)
    if result.returncode:
        raise ValueError("Не удалось восстановить прерванное обновление. Проверьте журнал обновления.")


def recover_from_stage(app,stage):
    pointer=app/UPDATE_POINTER
    with installation_lock(stage/"install.lock"):
        if not pointer.is_file() or Path(pointer.read_text(encoding="utf-8"))!=stage:
            return
        state=json.loads((stage/UPDATE_JOURNAL).read_text(encoding="utf-8"))
        root=Path(state["root"])
        if state["phase"]=="committed":
            (stage/"start-work").unlink(missing_ok=True)
        else:
            deadline=time.monotonic()+55
            while True:
                try:
                    with installation_lock(root/"server.lock"):
                        rollback_files(app,stage,state)
                    break
                except ValueError as exc:
                    if time.monotonic()>=deadline:
                        raise exc
                    time.sleep(.5)
            write_update_json(root/"application-update.json",
                              {"ok":False,"stage":stage.name,"error":"После прерывания обновления восстановлена прежняя версия."})
        pointer.unlink()


def apply_release(app,root,port,pid,expected,service=False):
    stage=Path(__file__).resolve().parent
    payload=stage/"files"
    report=root/"application-update.json"
    gate=stage/"start-work"
    pointer=app/UPDATE_POINTER
    database=root/"desk.sqlite3"
    snapshot=stage/"desk-before-update.sqlite3"
    journal=stage/UPDATE_JOURNAL
    def start(verify=False):
        if service:
            service_command("start")
            return None
        extra=["--startup-gate",str(gate),"--installer-pid",str(os.getpid())] if verify else []
        return subprocess.Popen([str(app/"runtime"/"pythonw.exe"),"-B",str(app/"app.py"),
                                 "--data",str(root),"--port",str(port),*extra],cwd=app,
                                creationflags=subprocess.DETACHED_PROCESS|subprocess.CREATE_NEW_PROCESS_GROUP)

    with installation_lock(stage/"install.lock"):
        wait_exit(pid)
        if service:
            wait_service_stopped()
        state={"root":str(root),"phase":"preparing","snapshot":False,
               "database_may_have_changed":False,"files":[]}
        process=None
        try:
            if database.is_file():
                with closing(sqlite3.connect(database)) as source,closing(sqlite3.connect(snapshot)) as saved_db:
                    source.backup(saved_db)
                state["snapshot"]=True
            write_update_json(journal,state)
            temporary=pointer.with_suffix(".partial")
            with temporary.open("w",encoding="utf-8") as stream:
                stream.write(str(stage))
                stream.flush()
                os.fsync(stream.fileno())
            temporary.replace(pointer)
            for source in sorted(payload.rglob("*")):
                if not source.is_file():
                    continue
                relative=source.relative_to(payload)
                target=app/relative
                if not target.resolve().is_relative_to(app):
                    raise ValueError("Файл обновления выходит за пределы каталога программы.")
                exists=target.is_file()
                if exists:
                    replace_file(target,stage/"previous"/relative)
                state["files"].append({"path":str(relative),"existed":exists})
                write_update_json(journal,state)
                replace_file(source,target)
            gate.touch()
            state["database_may_have_changed"]=True
            if service:
                state.update(phase="verifying", service_installer=os.getpid())
            write_update_json(journal,state)
            process=start(verify=True)
            deadline=time.monotonic()+35
            http=urllib.request.build_opener(urllib.request.ProxyHandler({}))
            while time.monotonic()<deadline and (service or process.poll() is None):
                try:
                    with http.open(f"http://127.0.0.1:{port}/api/health",timeout=1) as response:
                        health=json.load(response)
                    if health.get("application")=="dispatcher-1c" and health.get("version")==expected and (
                            not service or (health.get("installer_pid")==os.getpid() and service_state()==4)):
                        break
                except (OSError,ValueError):
                    pass
                time.sleep(.5)
            else:
                raise RuntimeError("Новая версия не ответила на проверку запуска.")
            state["phase"]="committed"
            write_update_json(journal,state)
        except Exception as exc:
            if service and state["phase"]=="verifying":
                if service_state() == 4:
                    service_command("stop")
                wait_service_stopped()
            if process and process.poll() is None:
                process.terminate()
                process.wait(timeout=15)
            if pointer.is_file():
                rollback_files(app,stage,state)
                pointer.unlink()
            start()
            write_update_json(report,{"ok":False,"stage":stage.name,"error":str(exc)})
        else:
            write_update_json(report,{"ok":True,"stage":stage.name,"version":expected})
            gate.unlink(missing_ok=True)
            pointer.unlink()


if __name__=="__main__":
    if len(sys.argv)==3 and sys.argv[1]=="--recover":
        recover_from_stage(Path(sys.argv[2]).resolve(),Path(__file__).resolve().parent)
    else:
        app,root,port,pid,expected=sys.argv[1:6]
        try:
            apply_release(Path(app).resolve(),Path(root).resolve(),int(port),int(pid),expected,service=sys.argv[6:]==["--service"])
        except Exception as exc:
            write_update_json(Path(root)/"application-update.json",{"ok":False,"stage":Path(__file__).parent.name,"error":str(exc)})
