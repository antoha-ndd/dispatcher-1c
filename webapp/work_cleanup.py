"""Retention for Dispatcher-owned working files."""
from contextlib import contextmanager
from datetime import datetime
from logging import LogRecord, INFO
from logging.handlers import RotatingFileHandler
import json
import os
from pathlib import Path
import re
import shutil
import stat
import sys
import tempfile
import threading
import uuid
import zipfile


DAY = 86400
CHECK_INTERVAL = 3600
TEMP_AGE = DAY
RAW_LOG_AGE = 7 * DAY
REPORT_AGE = 30 * DAY
PLAN_AGE = 7 * DAY
APPLICATION_STAGE_AGE = 7 * DAY
PLATFORM_STAGE_AGE = 30 * DAY
SERVER_LOG_LIMIT = 8 * 1024 * 1024
IDENTIFIER = re.compile(r"[a-f0-9]{32}")
TEMP_DIRECTORIES = re.compile(r"(?:(?:input|remote-input|applied-config|metadata|patches|support-check|support-snapshot|support-files)-|tmp)[a-z0-9_]{8}")
REMOTE_INPUT = re.compile(r"remote-input-[a-z0-9_]{8}")
STARTUP_TEMP = re.compile(r"(?:dispatcher-config|publication|repository-check)-[a-z0-9_]{8}")
DESIGNER_TEMP = re.compile(r"(?:create|restore|export|extension-check|repository)-[a-z0-9_]{8}")
DESIGNER_PRIVATE = re.compile(r"\.(?:export|metadata)-[0-9a-f]{32}")
DESIGNER_FILE = re.compile(r"\.(?:selection-[0-9a-f]{32}\.txt|writing-[0-9a-f]{32}\.(?:cf|cfe|dt))")
TEMP_FILES = re.compile(
    r"(?:[\w-]+-context\.json|writing-[\w.-]+\.(?:dt|cf)|"
    r"repository-(?:[0-9]+\.cf|history\.txt)|EF_[A-Za-z0-9_]+\.(?:cfe|zip)|"
    r"[\w.-]+\.zip\.partial|legacy\.partial|bsp-monitor\.partial|report\.partial|publication-recovery\.tmp)"
)
REPORT_FILES = {"operation.txt", "progress.jsonl", "report.json", "bsp-monitor.json"}
LEGACY_COMPARISON = re.compile(
    r"(?:[\w-]+-compare|check-alternative-route|check-config-state|review-current-state|verify-db-config-reset)\.txt"
)


PLATFORM_TEMP = re.compile(r"(?:designer|client|com|agent|transfer|probe|schedule)-[a-z0-9_]{8}")
PLATFORM_RESERVE = 2 * 1024**3
_platform_root = None
_platform_lock = threading.Lock()
_active_temp = set()


def configure_platform_temp(data):
    # Called once, under the exclusive profile lock, before starting any worker.
    global _platform_root
    _platform_root = data.resolve() / "platform-temp"


def check_platform_space(directory):
    free = shutil.disk_usage(directory).free
    if free < PLATFORM_RESERVE:
        raise ValueError(f"Недостаточно места для запуска 1С в {directory}. "
                         f"Свободно {free // 1024**2} МиБ, резерв {PLATFORM_RESERVE // 1024**2} МиБ.")


def check_compare_space():
    # ConfigCacheStorage lives outside TEMP and can be shared with interactive
    # 1C clients. Budget an extra 20% of the current caches, never delete them.
    local = os.environ.get("LOCALAPPDATA")
    if not local:
        return
    root = Path(local) / "1C" / "1cv8"
    if not local_directory(root):
        return
    total = 0
    for folder in directories(root, re.compile(r"[0-9a-fA-F-]{36}")):
        if local_directory(folder / "Config"):
            info = local_stat(folder / "Config" / "ConfigCacheStorage")
            if info and stat.S_ISREG(info.st_mode):
                total += info.st_size
    free = shutil.disk_usage(root).free
    required = PLATFORM_RESERVE + total // 5
    if free < required:
        raise ValueError(f"Сравнение конфигураций остановлено до запуска. Кэш 1С в {root} занимает "
                         f"{total // 1024**2} МиБ. Свободно {free // 1024**2} МиБ, нужно {required // 1024**2} МиБ.")


@contextmanager
def scratch(kind):
    root = _platform_root
    if root is not None:
        root.mkdir(exist_ok=True)
        if not local_directory(root):
            raise ValueError("Недопустимый каталог временных файлов платформы.")
    with _platform_lock:
        path = Path(tempfile.mkdtemp(prefix=kind+"-", dir=root))
        _active_temp.add(path)
    try:
        yield path
    finally:
        try:
            if local_directory(path):
                remove_tree(path)
        except OSError:
            # A child or antivirus may still hold a handle. Retry on the next sweep.
            pass
        finally:
            with _platform_lock:
                _active_temp.discard(path)


@contextmanager
def platform_temp(kind):
    """Own only the disposable TEMP of this invocation, never a user's 1C profile."""
    with scratch(kind) as path:
        if _platform_root is not None:
            check_platform_space(_platform_root)
            local = os.environ.get("LOCALAPPDATA")
            if local and Path(local).drive.casefold() != _platform_root.drive.casefold():
                check_platform_space(local)
        yield path, dict(os.environ, TEMP=str(path), TMP=str(path))


def directory_id(info):
    return [info.st_dev, info.st_ino, getattr(info, "st_birthtime_ns", None)]


def remove_tree(path):
    def retry_readonly(function, name, error):
        # A cancelled panel copy may already have copied the Windows read-only bit.
        info = local_stat(Path(name))
        if (function is os.unlink and isinstance(error, PermissionError) and info
                and stat.S_ISREG(info.st_mode) and info.st_nlink == 1
                and getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_READONLY):
            os.chmod(name, stat.S_IWRITE)
            function(name)
        else:
            raise error
    shutil.rmtree(path, onexc=retry_readonly)


@contextmanager
def staging(parent):
    """Keep atomic publication on the target volume. Only journal private scratch paths."""
    token = uuid.uuid4().hex
    directory = Path(parent).resolve(strict=True) / (".dispatcher-" + token)
    ticket = None
    registered = False
    identity = None
    directory.mkdir()
    try:
        identity = directory_id(directory.stat())
        if _platform_root is not None:
            pending = _platform_root.parent / "cleanup-pending"
            pending.mkdir(exist_ok=True)
            if not local_directory(pending):
                raise ValueError("Недопустимый каталог учёта временных файлов.")
            ticket = pending / token
            with _platform_lock:
                _active_temp.add(ticket)
            with ticket.open("x", encoding="utf-8") as stream:
                registered = True
                json.dump([str(directory.parent), identity], stream)
                stream.flush()
                os.fsync(stream.fileno())
        yield directory
    finally:
        try:
            if identity is None:
                directory.rmdir()
            elif local_directory(directory) and directory_id(directory.stat()) == identity:
                remove_tree(directory)
            if registered:
                unlink_temporary(ticket)
        except OSError as exc:
            if not registered:
                raise
            print(f"Отложена очистка временного каталога {directory}: {exc}", file=sys.stderr)
        finally:
            with _platform_lock:
                _active_temp.discard(ticket)


def sweep_staging(data, current):
    pending = data / "cleanup-pending"
    if not local_directory(pending):
        return
    for ticket in pending.iterdir():
        if not IDENTIFIER.fullmatch(ticket.name):
            continue
        with _platform_lock:
            if ticket in _active_temp:
                continue
        try:
            info = local_stat(ticket)
            if (not info or not stat.S_ISREG(info.st_mode) or info.st_nlink != 1
                    or info.st_size > 512*1024 or info.st_mtime > current - CHECK_INTERVAL):
                continue
            parent, identity = json.loads(ticket.read_text(encoding="utf-8"))
            parent = Path(parent)
            if not parent.is_absolute() or parent.resolve(strict=True) != parent:
                continue
            directory = parent / (".dispatcher-" + ticket.name)
            info = local_stat(directory)
            if info is not None:
                if not info.st_ino:
                    continue
                if not stat.S_ISDIR(info.st_mode) or directory_id(info) != identity:
                    # The recorded directory is gone. Never follow a replacement.
                    unlink_temporary(ticket)
                    continue
                if not remove_old(directory, current - CHECK_INTERVAL, directory=True):
                    continue
            unlink_temporary(ticket)
        except (OSError, ValueError, TypeError, RuntimeError) as exc:
            # A disconnected share may return on the next pass.
            print(f"Не удалось проверить временный каталог {ticket.name}: {exc}", file=sys.stderr)
            continue


def sweep_platform_temp(data, current):
    root = data.resolve() / "platform-temp"
    for path in directories(root, PLATFORM_TEMP):
        with _platform_lock:
            if path in _active_temp:
                continue
        remove_old(path, current - CHECK_INTERVAL, directory=True)


def local_stat(path):
    try:
        info = path.lstat()
    except FileNotFoundError:
        return None
    if stat.S_ISLNK(info.st_mode) or getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT:
        return None
    return info


def local_directory(path):
    info = local_stat(path)
    return info is not None and stat.S_ISDIR(info.st_mode)


def directories(root, pattern):
    if local_directory(root):
        for path in root.iterdir():
            if pattern.fullmatch(path.name) and local_directory(path):
                yield path


def remove_old(path, cutoff, *, directory=False):
    info = local_stat(path)
    kind = stat.S_ISDIR if directory else stat.S_ISREG
    if info is None or not kind(info.st_mode) or info.st_mtime > cutoff:
        return False
    try:
        if directory:
            remove_tree(path)
        else:
            path.unlink()
    except OSError as exc:
        print(f"Не удалось удалить временный файл или каталог {path}: {exc}", file=sys.stderr)
        return False
    return True


def sweep_profile(root, current, busy, *, startup):
    cutoff = current - TEMP_AGE
    for path in directories(root, STARTUP_TEMP):
        remove_old(path, cutoff, directory=True)
    for name in ("application-update.partial", "service-update-request.partial"):
        remove_old(root / name, cutoff)
    techlog = root / "mcp-techlog"
    if local_directory(techlog):
        for path in techlog.iterdir():
            if re.fullmatch(r"\.dispatcher-techlog-[a-z0-9_]{8}", path.name):
                remove_old(path, cutoff)
    for base in directories(root / "mcp-designer", IDENTIFIER):
        if base.name in busy:
            continue
        for path in directories(base, DESIGNER_TEMP):
            remove_old(path, cutoff, directory=True)
        for path in base.iterdir():
            if re.fullmatch(r"host-[0-9]{1,5}\.pem", path.name):
                # Legacy one-time AgentMode keys cannot be reused after a restart.
                remove_old(path, current if startup else cutoff)
        remove_old(base / "designer.log", current - RAW_LOG_AGE)
        files = base / "0"
        if local_directory(files):
            for path in files.iterdir():
                if DESIGNER_PRIVATE.fullmatch(path.name):
                    remove_old(path, cutoff, directory=True)
                elif DESIGNER_FILE.fullmatch(path.name):
                    remove_old(path, cutoff)
    platform = root / "platform"
    if local_directory(platform):
        for version in directories(platform / "thin-client", re.compile(r"8(?:\.[0-9]{1,5}){3}")):
            for arch in directories(version, re.compile("x86|x64")):
                for path in directories(arch, re.compile(r"\.download-[a-z0-9_]{8}")):
                    remove_old(path, cutoff, directory=True)


def signature(path):
    info = local_stat(path)
    if info and stat.S_ISREG(info.st_mode) and info.st_nlink == 1:
        return info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns


def matches_dump(source, target):
    """Compare the actual DT bytes, including ZIP CRC, without extracting to disk."""
    with zipfile.ZipFile(target) as archive:
        members = archive.infolist()
        if (len(members) != 1 or members[0].filename != target.with_suffix(".dt").name
                or members[0].file_size != source.stat().st_size):
            return False
        with archive.open(members[0]) as member, source.open("rb") as stream:
            while block := stream.read(1024 * 1024):
                if member.read(len(block)) != block:
                    return False
            return not member.read(1)


def unlink_temporary(path):
    try:
        path.unlink(missing_ok=True)
    except OSError:
        # A Windows handle may outlive the operation. The periodic pass retries.
        pass


def timestamp(value):
    try:
        return datetime.fromisoformat(value).timestamp()
    except (ValueError, TypeError, OSError, OverflowError):
        return None


def legacy_metadata(path):
    if not local_directory(path):
        return False
    selection = path / "selected.txt"
    info = local_stat(selection)
    if info is None or not stat.S_ISREG(info.st_mode) or info.st_size > 32:
        return False
    return selection.read_bytes() in (b"\xef\xbb\xbfConfiguration\n", b"\xef\xbb\xbfConfiguration\r\n")


def job_files(folder, current, finished, protected, *, keep_plan):
    for path in folder.iterdir():
        if path in protected:
            continue
        if TEMP_DIRECTORIES.fullmatch(path.name) or legacy_metadata(path):
            remove_old(path, current - TEMP_AGE, directory=True)
        elif TEMP_FILES.fullmatch(path.name) or LEGACY_COMPARISON.fullmatch(path.name):
            remove_old(path, current - TEMP_AGE)
        elif path.name == "update-plan.json":
            if not keep_plan and finished <= current - PLAN_AGE:
                remove_old(path, current - PLAN_AGE)
        elif path.suffix in (".log", ".result") and finished <= current - RAW_LOG_AGE:
            remove_old(path, current - RAW_LOG_AGE)
        elif path.name in REPORT_FILES and finished <= current - REPORT_AGE:
            remove_old(path, current - REPORT_AGE)
        elif path.name == "download" and local_directory(path):
            try:
                path.rmdir()
            except OSError:
                pass
    try:
        folder.rmdir()
    except OSError:
        pass


def protect_under(root, names):
    """Include parent directories of registered files below the managed root."""
    protected = set()
    for name in names:
        if not name:
            continue
        path = Path(name)
        if path.is_absolute():
            path = Path(os.path.abspath(path))
            while path != root and path.is_relative_to(root):
                protected.add(path)
                path = path.parent
    return protected


class ServerLog(RotatingFileHandler):
    terminator = ""

    def __init__(self, path):
        info = local_stat(path)
        if info and stat.S_ISREG(info.st_mode) and info.st_size > SERVER_LOG_LIMIT:
            with path.open("r+b") as stream:
                stream.seek(-SERVER_LOG_LIMIT // 2, os.SEEK_END)
                tail = stream.read().partition(b"\n")[2]
                stream.seek(0)
                stream.write(tail)
                stream.truncate()
        super().__init__(path, maxBytes=SERVER_LOG_LIMIT, backupCount=2, encoding="utf-8", errors="backslashreplace")

    def write(self, text):
        if text:
            self.handle(LogRecord("dispatcher", INFO, "", 0, text, (), None))
        return len(text)

    def handleError(self, record):
        # stderr can be this handler. Avoid a recursive failure on a full disk.
        pass
