"""Version convergence over one directly approved Dispatcher connection."""
import hashlib
import json
from pathlib import Path, PurePosixPath
import queue
import re
import shutil
import tempfile
import threading
import time
import uuid
import zipfile

from websockets.exceptions import ConnectionClosed

import application_schedule
import release_update as updater
from version import VERSION

APP = Path(__file__).resolve().parent
BLOCK = 1024 * 1024
PACKERS = threading.BoundedSemaphore(2)


def digest(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream,"sha256").hexdigest()


def manifest(root,version):
    data=json.loads((root/"release-manifest.json").read_bytes())
    if (data.get("version")!=version or not isinstance(data.get("files"),dict)
            or not {"app.py","version.py","static/app.js","runtime/python.exe","runtime/pythonw.exe",
                    "Dispatcher1C.exe","release_update.py"} <= set(data["files"])):
        raise ValueError("Нет манифеста установленной версии.")
    for name,value in data["files"].items():
        if (not name or "\\" in name or ":" in name or ".." in PurePosixPath(name).parts
                or name.startswith("/") or not re.fullmatch("[a-f0-9]{64}",value)):
            raise ValueError("Некорректный манифест.")
        source=(root/name).resolve()
        if not source.is_relative_to(root.resolve()) or digest(source)!=value:
            raise ValueError("Состав программы отличается от выпуска.")
    if not re.search(r'^VERSION\s*=\s*["\']'+re.escape(version)+r'["\']\s*$',
                     (root/"version.py").read_text("utf8"),re.M):
        raise ValueError("Версия программы не соответствует пакету.")
    return data


def package(app,target,version):
    # The original ZIP is normally removed after installation. Only ship the
    # manifest's files, never the profile, logs or other local additions.
    data=manifest(app,version)
    with zipfile.ZipFile(target,"x",compression=zipfile.ZIP_DEFLATED,compresslevel=2) as archive:
        for name in data["files"]:
            archive.write(app/name,name)
        archive.writestr("release-manifest.json",json.dumps(data))
    if target.stat().st_size>updater.MAX_PACKAGE:
        raise ValueError("Размер пакета превышает предел.")


def needs_update(local,remote):
    return updater.version_key(local)>updater.version_key(remote)


def status(desk):
    return dict(version=VERSION,msi=desk.service_mode and updater.managed_service(desk.root),
                portable=updater.portable(APP))


class Sender:
    """The controller sends only its own installed version, with per-block backpressure."""
    def __init__(self,controller):
        self.controller=controller
        self.inbox=queue.Queue(4)
        self.wake=threading.Event()
        self.stopped=threading.Event()
        self.started=False
        self.version=""
        self.note=""
        self.msi=False

    def start(self,meta):
        self.version=meta["version"]
        self.msi=meta["msi"] is True
        if self.started:
            return
        self.started=True
        if not needs_update(VERSION,self.version):
            self.note="Версии совпадают" if self.version==VERSION else "Удалённая версия новее"
        elif not meta["portable"]:
            self.note="Нужна сборка Windows x64"
        else:
            threading.Thread(target=self.worker,daemon=True,name="node-update").start()

    def close(self):
        self.stopped.set()
        self.wake.set()
        try:
            self.inbox.put_nowait(None)
        except queue.Full:
            pass

    def enabled(self):
        c=self.controller
        return (not self.stopped.is_set() and c.desk.nodes.controllers.get(c.peer) is c
                and c.desk.nodes.peers[c.peer].get("auto_update",True))

    def exchange(self,operation,data=b"",**args):
        from node_rpc import frame
        if not self.enabled():
            raise ValueError("Обновление приостановлено.")
        rid=uuid.uuid4().hex
        self.controller.socket.send(frame("update",rid,data,operation=operation,version=VERSION,**args))
        while True:
            result=self.inbox.get(timeout=340 if operation in ("finish","msi") else 45)
            if result is None:
                raise ValueError("Соединение прервано.")
            if result["id"]==rid:
                if result.get("error"):
                    raise ValueError(str(result["error"])[:180])
                return result

    def attempt(self):
        self.note="Проверка занятости"
        self.exchange("check")
        if self.msi:
            self.note="Подготовка MSI на сервере"
            self.exchange("msi")
        else:
            self.note="Проверка пакета"
            with tempfile.TemporaryDirectory(prefix="dispatcher-send-") as directory:
                path=Path(directory)/"payload.zip"
                with PACKERS:
                    package(APP,path,VERSION)
                total=path.stat().st_size
                self.exchange("begin",size=total,sha=digest(path))
                with path.open("rb") as stream:
                    while data:=stream.read(BLOCK):
                        self.exchange("block",data,offset=stream.tell()-len(data))
                        self.note=f"Передано {stream.tell()*100//total}%"
                self.note="Проверка перед установкой"
                self.exchange("finish")
        self.note="Ожидается перезапуск"

    def worker(self):
        while not self.stopped.is_set():
            delay=60
            if self.enabled():
                try:
                    self.attempt()
                    return
                except (OSError,ValueError,KeyError,TypeError,queue.Empty,ConnectionClosed,zipfile.BadZipFile) as exc:
                    self.note=str(exc)[:180] or "Нет ответа от сервера"
                    delay=30 if "занят" in self.note else 300
            else:
                self.note="Обновление отключено"
            self.wake.wait(delay)
            self.wake.clear()


class Receiver:
    def __init__(self,ws,control,peer,active):
        self.socket=ws
        self.control=control
        self.desk=control.desk
        self.peer=peer
        self.active=active
        self.archive=None
        self.installing=False
        self.lock=threading.Lock()

    def ensure(self,version):
        pair=self.desk.nodes.peers.get(self.peer,{})
        if not self.active() or not pair.get("auto_update",True):
            raise ValueError("Получение обновлений отключено.")
        if version!=pair.get("version") or not needs_update(version,VERSION):
            raise ValueError("Версия не соответствует управляющему серверу.")
        if not updater.portable(APP):
            raise ValueError("Нужна сборка Windows x64.")

    def check_idle(self,db):
        if application_schedule.busy(self.control,db):
            raise ValueError("Сервер занят. Повтор через 30 секунд.")

    def close(self):
        with self.lock:
            self.discard()

    def discard(self):
        if self.archive:
            self.archive.close()
            self.archive=None

    def send(self,rid,error=""):
        from node_rpc import frame
        if self.active():
            self.socket.send(frame("update-result",rid,error=error))

    def receive(self,meta,body):
        rid=meta["id"]
        try:
            op=meta["operation"]
            version=meta["version"]
            self.ensure(version)
            with self.lock:
                if self.installing:
                    raise ValueError("Сервер занят установкой.")
                if op in ("check","begin","msi"):
                    self.discard()
                    with self.control.request_lock,self.desk.db() as db:
                        self.check_idle(db)
                if op=="check":
                    pass
                elif op=="begin":
                    if (type(meta["size"]) is not int or not 0<meta["size"]<=updater.MAX_PACKAGE
                            or not re.fullmatch("[a-f0-9]{64}",meta["sha"]) or status(self.desk)["msi"]):
                        raise ValueError("Некорректный пакет.")
                    self.archive=tempfile.TemporaryFile(dir=self.desk.root)
                    self.expected=meta["size"],meta["sha"]
                    self.hasher=hashlib.sha256()
                elif op=="block":
                    if (not self.archive or self.archive.tell()!=meta["offset"] or not 0<len(body)<=BLOCK
                            or self.archive.tell()+len(body)>self.expected[0]):
                        raise ValueError("Нарушена последовательность передачи.")
                    self.archive.write(body)
                    self.hasher.update(body)
                elif op in ("finish","msi"):
                    msi=op=="msi"
                    if msi!=status(self.desk)["msi"]:
                        raise ValueError("Тип установки изменился.")
                    if not msi and (not self.archive or (self.archive.tell(),self.hasher.hexdigest())!=self.expected):
                        raise ValueError("Не совпадает размер или SHA-256.")
                    self.installing=True
                    archive,self.archive=self.archive,None
                    threading.Thread(target=self.install,args=(rid,version,msi,archive),daemon=True).start()
                    return
                else:
                    raise ValueError("Неизвестный шаг обновления.")
            self.send(rid)
        except (OSError,ValueError,TypeError,KeyError) as exc:
            self.close()
            self.send(rid,str(exc)[:180] or "Передача прервана.")

    def install(self,rid,version,msi,archive):
        stage=None
        try:
            self.ensure(version)
            if not self.desk.staging_lock.acquire(False):
                raise ValueError("Сервер занят другим обновлением.")
            try:
                if msi:
                    # Elevated Windows Installer only consumes the official
                    # package obtained by the protected installation task.
                    info=updater.stage_release(self.desk.root,VERSION,version,msi=True)
                    identifier=info["id"]
                    stage=self.desk.root/"application-updates"/identifier
                else:
                    identifier=uuid.uuid4().hex
                    stage=self.desk.root/"application-updates"/identifier
                    files=stage/"files"
                    files.mkdir(parents=True)
                    archive.seek(0)
                    updater.extract(archive,files)
                    data=manifest(files,version)
                    actual={p.relative_to(files).as_posix() for p in files.rglob("*") if p.is_file()}
                    if actual!=set(data["files"])|{"release-manifest.json"}:
                        raise ValueError("Лишние файлы в пакете.")
                    shutil.copyfile(updater.__file__,stage/"apply_release.py")
                    updater.write_update_json(stage/"ready.json",dict(version=version))
            finally:
                self.desk.staging_lock.release()
            with self.control.request_lock,self.desk.staging_lock,self.desk.db() as db:
                db.execute("BEGIN IMMEDIATE")
                self.ensure(version)
                self.check_idle(db)
                updater.launch_installer(self.desk.root,identifier,APP,self.control.server_port,
                                         service=self.desk.service_mode)
                stage=None
                self.desk.stopping.set()
                self.desk.wake.set()
            try:
                self.send(rid)
            finally:
                threading.Thread(target=self.control.shutdown,daemon=True).start()
        except Exception as exc:
            self.send(rid,str(exc)[:180] or "Не удалось установить обновление.")
        finally:
            if stage:
                shutil.rmtree(stage,ignore_errors=True)
            if archive:
                archive.close()
            with self.lock:
                self.installing=False
