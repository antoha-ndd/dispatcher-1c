"""MCP file workspaces and bounded, resumable transfers."""
import base64
import binascii
from dataclasses import dataclass
import fnmatch
import hashlib
import itertools
import os
from pathlib import Path, PureWindowsPath
import re
import shutil
import stat
import tempfile
import threading
import time
import uuid

from mcp_access import Denied


CHUNK = 24 * 1024
HTTP_CHUNK = 4 * 1024 * 1024
MAX_FILE = 64 * 1024**3
MIN_FREE = 512 * 1024**2
LEASE = 900
TARGET = re.compile(r"[a-z0-9][a-z0-9_-]{0,47}")
TRANSFER_ID = re.compile(r"[a-f0-9]{32}")
SHA256 = re.compile(r"[a-fA-F0-9]{64}")


def number(value, lower, upper):
    if type(value) is not int or not lower <= value <= upper:
        raise ValueError(f"Допустимо целое число от {lower} до {upper}.")
    return value


def decode(value, maximum=CHUNK):
    if not isinstance(value, str) or len(value) > (maximum+2)//3*4:
        raise ValueError("Недопустимый размер данных Base64.")
    try:
        data=base64.b64decode(value,validate=True)
    except (ValueError,binascii.Error):
        raise ValueError("Ожидаются данные Base64.") from None
    if len(data)>maximum:
        raise ValueError("Превышен размер порции данных.")
    return data


def masked(st):
    return stat.S_ISLNK(st.st_mode) or bool(getattr(st,"st_file_attributes",0)&0x400)


def inspected(path, *, missing=False):
    for entry in [*reversed(path.parents),path]:
        try:
            st=entry.lstat()
        except FileNotFoundError:
            if entry==path and missing:
                return None
            raise
        if masked(st):
            raise Denied("Переходы по ссылкам и точкам соединения запрещены.")
        if entry!=path and not stat.S_ISDIR(st.st_mode):
            raise ValueError("Родительский каталог недоступен.")
    if stat.S_ISREG(st.st_mode) and st.st_nlink!=1:
        raise Denied("Файлы с несколькими жёсткими ссылками недоступны.")
    return st


def relative_parts(value):
    if not isinstance(value,str) or len(value)>1024:
        raise ValueError("Укажите относительный путь.")
    if not value:
        return ()
    parts=value.replace("\\","/").split("/")
    if any(not part or part in (".","..") or part[-1] in ". " or
            re.search(r'[<>:"|?*\x00-\x1f]',part) or PureWindowsPath(part).is_reserved()
            for part in parts):
        raise ValueError("Недопустимый относительный путь Windows.")
    return parts


def signature(st):
    return st.st_dev,st.st_ino,st.st_size,st.st_mtime_ns


@dataclass
class Transfer:
    owner: str
    direction: str
    root: str
    relative: str
    path: Path
    size: int
    sha256: str
    touched: float
    file: object
    temporary: Path | None = None
    digest: object = None
    offset: int = 0
    original: tuple | None = None
    replace: bool = False
    peer: str | None = None


class Workspaces:
    def __init__(self, base):
        self.base=base
        self.lock=threading.RLock()
        self.transfers={}

    def root(self, policy, name, right):
        entry=policy["roots"].get(name) if isinstance(name,str) else None
        if not entry or right not in entry["rights"]:
            raise Denied("Токену не предоставлено это право для указанного каталога.")
        path=entry["path"]
        if path.is_relative_to(self.base/"workspaces"):
            self.base.mkdir(exist_ok=True)
            inspected(self.base)
            path.parent.mkdir(exist_ok=True)
            inspected(path.parent)
            path.mkdir(exist_ok=True)
        st=inspected(path)
        if not stat.S_ISDIR(st.st_mode):
            raise ValueError("Разрешённый каталог недоступен.")
        return path

    def path(self, policy, root, value, right, *, missing=False, allow_root=False):
        directory=self.root(policy,root,right)
        parts=relative_parts(value)
        if not parts and not allow_root:
            raise ValueError("Укажите путь внутри разрешённого каталога.")
        path=directory.joinpath(*parts)
        return path,inspected(path,missing=missing)

    @staticmethod
    def entry(name, st):
        return dict(name=name,directory=stat.S_ISDIR(st.st_mode),size=st.st_size if stat.S_ISREG(st.st_mode) else None,
                    modified_ns=st.st_mtime_ns)

    def list(self, policy, root, path="", limit=100, after=""):
        directory,_=self.path(policy,root,path,"read",allow_root=True)
        limit=number(limit,1,200)
        if not isinstance(after,str) or len(after)>255:
            raise ValueError("Недопустимое имя для продолжения списка.")
        with os.scandir(directory) as entries:
            names=sorted((entry.name for entry in entries if entry.name>after))[:limit+1]
        rows=[]
        for name in names[:limit]:
            try:
                rows.append(self.entry(name,inspected(directory/name)))
            except (Denied,FileNotFoundError):
                continue
        return dict(entries=rows,next_after=names[limit-1] if len(names)>limit else None)

    def find(self, policy, root, pattern, path="", limit=100, *, files_only=False):
        directory,_=self.path(policy,root,path,"read",allow_root=True)
        if not isinstance(pattern,str) or not 1<=len(pattern)<=120 or "/" in pattern or "\\" in pattern:
            raise ValueError("Укажите маску имени файла.")
        limit=number(limit,1,200)
        matches=[]
        scanned=0
        stack=[directory]
        while stack:
            folder=stack.pop()
            inspected(folder)
            with os.scandir(folder) as entries:
                for entry in entries:
                    scanned+=1
                    if scanned>10000:
                        return dict(paths=matches,truncated=True)
                    item=Path(entry.path)
                    try:
                        st=inspected(item)
                    except (Denied,FileNotFoundError):
                        continue
                    if (not files_only or stat.S_ISREG(st.st_mode)) and fnmatch.fnmatch(entry.name,pattern):
                        matches.append(item.relative_to(directory).as_posix())
                        if len(matches)==limit:
                            return dict(paths=matches,truncated=True)
                    if stat.S_ISDIR(st.st_mode):
                        stack.append(item)
        return dict(paths=matches,truncated=False)

    def info(self, policy, root, path, sha256=False):
        file,st=self.path(policy,root,path,"read")
        result=self.entry(file.name,st)
        if sha256:
            with self.open_file(file,st) as source:
                result["sha256"]=hashlib.file_digest(source,"sha256").hexdigest()
                self.unchanged(file,source,signature(st))
        return result

    @staticmethod
    def unchanged(path, source, original):
        if signature(os.fstat(source.fileno()))!=original or signature(inspected(path))!=original:
            raise ValueError("Файл изменился. Начните чтение заново.")

    def open_file(self, path, st):
        if not stat.S_ISREG(st.st_mode) or st.st_size>MAX_FILE:
            raise ValueError("Ожидается обычный файл размером до 64 ГиБ.")
        handle=path.open("rb")
        try:
            self.unchanged(path,handle,signature(st))
        except BaseException:
            handle.close()
            raise
        return handle

    def read(self, policy, root, path, offset=0, size=CHUNK):
        file,st=self.path(policy,root,path,"read")
        with self.open_file(file,st) as source:
            source.seek(number(offset,0,st.st_size))
            data=source.read(number(size,1,CHUNK))
            self.unchanged(file,source,signature(st))
        return dict(data=base64.b64encode(data).decode("ascii"),next_offset=offset+len(data),eof=offset+len(data)==st.st_size)

    def mkdir(self, policy, root, path):
        directory,st=self.path(policy,root,path,"write",missing=True)
        if st is None:
            directory.mkdir()
        elif not stat.S_ISDIR(st.st_mode):
            raise ValueError("По этому имени существует файл.")
        return {"ok":True}

    def delete(self, policy, root, path, confirm):
        if confirm is not True:
            raise ValueError("Подтвердите удаление.")
        target,st=self.path(policy,root,path,"delete")
        if stat.S_ISDIR(st.st_mode):
            target.rmdir()
        elif stat.S_ISREG(st.st_mode):
            target.unlink()
        else:
            raise ValueError("Ожидается файл или пустой каталог.")
        return {"ok":True}

    def copy_or_move(self, policy, root, path, destination, move):
        with self.lock:
            source,st=self.path(policy,root,path,"read")
            if move:
                self.path(policy,root,path,"delete")
            target,existing=self.path(policy,root,destination,"write",missing=True)
            if existing is not None:
                raise ValueError("Файл назначения уже существует.")
            if not stat.S_ISREG(st.st_mode):
                raise ValueError("Операция поддерживается для обычных файлов.")
            if move:
                source.rename(target)
            else:
                self.publish_copy(source,st,target)
        return {"ok":True}

    def publish_copy(self, source, original, target):
        staging=self.staging()
        self.require_space(staging,original.st_size)
        with self.open_file(source,original) as handle, tempfile.NamedTemporaryFile(
                dir=staging,prefix="mcp-",delete=False) as staged:
            temporary=Path(staged.name)
            try:
                shutil.copyfileobj(handle,staged,1024*1024)
                self.unchanged(source,handle,signature(original))
                staged.flush()
                os.fsync(staged.fileno())
                staged.close()
                temporary.rename(target)
            finally:
                staged.close()
                temporary.unlink(missing_ok=True)

    @staticmethod
    def require_space(staging, size):
        if size and shutil.disk_usage(staging).free-size<MIN_FREE:
            raise ValueError("Недостаточно места для записи файла с резервом 512 МиБ.")

    def staging(self):
        self.base.mkdir(exist_ok=True)
        inspected(self.base)
        folder=self.base/"staging"
        folder.mkdir(exist_ok=True)
        inspected(folder)
        return folder

    def cleanup_staging(self, cutoff=None, scripts=()):
        folder=self.base/"staging"
        try:
            folder_stat=inspected(folder,missing=True)
        except (Denied,FileNotFoundError):
            return
        if folder_stat is None:
            return
        with self.lock:
            active={item.temporary for item in self.transfers.values()}
            for path in folder.glob("mcp-*"):
                if path in active or path in scripts or not re.fullmatch(r"mcp-[a-z0-9_]{8}(?:\.ps1)?",path.name):
                    continue
                try:
                    info=inspected(path)
                    if stat.S_ISREG(info.st_mode) and (cutoff is None or info.st_mtime<=cutoff):
                        path.unlink()
                except (Denied,OSError):
                    continue

    def reap(self, allowed=None):
        with self.lock:
            now=time.monotonic()
            for identifier,item in list(self.transfers.items()):
                if now-item.touched>LEASE or allowed is not None and item.owner not in allowed:
                    self.drop(identifier)

    def drop(self, identifier):
        item=self.transfers.pop(identifier)
        item.file.close()
        if item.temporary is not None:
            item.temporary.unlink(missing_ok=True)

    def cancel_peer(self, peer):
        with self.lock:
            for identifier, item in list(self.transfers.items()):
                if item.peer == peer:
                    self.drop(identifier)

    def close(self):
        self.reap(set())

    def begin(self, access, policy, direction, root, relative, size=None, sha256=None, replace=False, confirm=False):
        with self.lock:
            self.reap()
            if access.get("peer_id") and not access["node_active"]():
                raise Denied("Связь прервана.")
            if len(self.transfers)>=12 or sum(t.owner==access["id"] for t in self.transfers.values())>=4:
                raise ValueError("Достигнут лимит одновременных передач.")
            if direction=="upload":
                size=number(size,0,MAX_FILE)
                if not isinstance(sha256,str) or not SHA256.fullmatch(sha256):
                    raise ValueError("Укажите ожидаемый SHA-256.")
                if type(replace) is not bool or replace and confirm is not True:
                    raise ValueError("Подтвердите замену существующего файла.")
                target,existing=self.path(policy,root,relative,"write",missing=True)
                if replace:
                    self.path(policy,root,relative,"replace",missing=True)
                if existing and (not replace or not stat.S_ISREG(existing.st_mode)):
                    raise ValueError("Файл назначения уже существует.")
                staging=self.staging()
                self.require_space(staging,size)
                staged=tempfile.NamedTemporaryFile(dir=staging,prefix="mcp-",mode="w+b",delete=False)
                item=Transfer(access["id"],direction,root,relative,target,size,sha256.lower(),time.monotonic(),
                              staged,Path(staged.name),hashlib.sha256(),original=signature(existing) if existing else None,
                              replace=replace)
            else:
                target,st=self.path(policy,root,relative,"read")
                handle=self.open_file(target,st)
                try:
                    digest=hashlib.file_digest(handle,"sha256").hexdigest()
                    self.unchanged(target,handle,signature(st))
                except BaseException:
                    handle.close()
                    raise
                item=Transfer(access["id"],direction,root,relative,target,st.st_size,digest,time.monotonic(),
                              handle,original=signature(st))
            identifier=uuid.uuid4().hex
            item.peer=access.get("peer_id")
            self.transfers[identifier]=item
            return dict(id=identifier,direction=direction,size=item.size,sha256=item.sha256,offset=0,
                        http_path="/mcp/files/"+identifier)

    def transfer(self, access, policy, identifier, direction=None):
        self.reap()
        item=self.transfers.get(identifier) if isinstance(identifier,str) else None
        if not item or item.owner!=access["id"] or item.peer!=access.get("peer_id"):
            raise Denied("Передача недоступна этому токену или истёк её срок.")
        if direction and direction!=item.direction:
            raise ValueError("Недопустимое направление передачи.")
        right="write" if item.direction=="upload" else "read"
        path,_=self.path(policy,item.root,item.relative,right,missing=item.direction=="upload")
        if item.path!=path:
            raise Denied("Каталог передачи изменился.")
        item.touched=time.monotonic()
        return item

    def status(self, access, policy, identifier):
        with self.lock:
            item=self.transfer(access,policy,identifier)
            return dict(id=identifier,direction=item.direction,size=item.size,sha256=item.sha256,offset=item.offset)

    def cancel(self, access, policy, identifier):
        with self.lock:
            self.transfer(access,policy,identifier)
            self.drop(identifier)
        return {"ok":True}

    def upload(self, access, policy, identifier, offset, data):
        with self.lock:
            item=self.transfer(access,policy,identifier,"upload")
            number(offset,0,item.size)
            if len(data)+offset>item.size or offset>item.offset:
                raise ValueError(f"Следующая позиция загрузки: {item.offset}.")
            item.file.seek(offset)
            if offset<item.offset:
                if offset+len(data)>item.offset or item.file.read(len(data))!=data:
                    raise ValueError(f"Уже записанные данные отличаются. Следующая позиция: {item.offset}.")
            else:
                self.require_space(item.temporary.parent,len(data))
                item.file.write(data)
                item.file.flush()
                item.digest.update(data)
                item.offset+=len(data)
            return dict(offset=item.offset,size=item.size)

    def commit(self, access, policy, identifier):
        with self.lock:
            item=self.transfer(access,policy,identifier,"upload")
            if item.offset!=item.size:
                raise ValueError(f"Файл получен частично. Следующая позиция: {item.offset}.")
            if item.digest.hexdigest()!=item.sha256:
                self.drop(identifier)
                raise ValueError("Контрольная сумма файла не совпала.")
            target,st=self.path(policy,item.root,item.relative,"write",missing=True)
            if (signature(st) if st else None)!=item.original:
                raise ValueError("Состояние файла назначения изменилось.")
            if item.replace:
                self.path(policy,item.root,item.relative,"replace",missing=True)
            os.fsync(item.file.fileno())
            item.file.close()
            try:
                if item.replace:
                    item.temporary.replace(target)
                else:
                    item.temporary.rename(target)
            finally:
                self.drop(identifier)
            return dict(ok=True,size=item.size,sha256=item.sha256)

    def download(self, access, policy, identifier, offset, size, maximum):
        with self.lock:
            item=self.transfer(access,policy,identifier,"download")
            self.unchanged(item.path,item.file,item.original)
            item.file.seek(number(offset,0,item.size))
            data=item.file.read(number(size,1,maximum))
            self.unchanged(item.path,item.file,item.original)
            item.offset=max(item.offset,offset+len(data))
            return data,offset+len(data),item.size
