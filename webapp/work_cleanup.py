"""Retention for Dispatcher-owned working files."""
from contextlib import contextmanager
from datetime import datetime
from logging import LogRecord, INFO
from logging.handlers import RotatingFileHandler
import os
from pathlib import Path
import re
import shutil
import stat
import tempfile
import threading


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
STARTUP_TEMP = re.compile(r"(?:dispatcher-config|publication)-[a-z0-9_]{8}")
TEMP_FILES = re.compile(
    r"(?:[\w-]+-context\.json|writing-[\w.-]+\.(?:dt|cf)|"
    r"repository-(?:[0-9]+\.cf|history\.txt)|EF_[A-Za-z0-9_]+\.(?:cfe|zip)|"
    r"[\w.-]+\.zip\.partial|legacy\.partial|bsp-monitor\.partial|report\.partial|publication-recovery\.tmp)"
)
REPORT_FILES = {"operation.txt", "progress.jsonl", "report.json", "bsp-monitor.json"}
LEGACY_COMPARISON = re.compile(
    r"(?:[\w-]+-compare|check-alternative-route|check-config-state|review-current-state|verify-db-config-reset)\.txt"
)


PLATFORM_TEMP = re.compile(r"(?:designer|client|com)-[a-z0-9_]{8}")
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
def platform_temp(kind):
    """Own only the disposable TEMP of this invocation, never a user's 1C profile."""
    root = _platform_root
    if root is not None:
        root.mkdir(exist_ok=True)
        if not local_directory(root):
            raise ValueError("Недопустимый каталог временных файлов платформы.")
        check_platform_space(root)
        local = os.environ.get("LOCALAPPDATA")
        if local and Path(local).drive.casefold() != root.drive.casefold():
            check_platform_space(local)
    with _platform_lock:
        path = Path(tempfile.mkdtemp(prefix=kind+"-", dir=root))
        _active_temp.add(path)
    try:
        yield path, dict(os.environ, TEMP=str(path), TMP=str(path))
    finally:
        try:
            if local_directory(path):
                shutil.rmtree(path)
        except OSError:
            # A child or antivirus may still hold a handle. Retry on the next sweep.
            pass
        finally:
            with _platform_lock:
                _active_temp.discard(path)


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
            shutil.rmtree(path)
        else:
            path.unlink()
    except (FileNotFoundError, PermissionError):
        return False
    return True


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
