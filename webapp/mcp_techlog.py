"""Time-limited, per-infobase technological logs on the local 1C server."""
import base64
from collections import Counter
import ctypes
from datetime import datetime, timedelta, timezone
import hashlib
import json
import logging
import os
from pathlib import Path
import re
import shutil
import stat
import tempfile
import threading
import uuid
from xml.dom import minidom
from xml.parsers.expat import ExpatError
import work_cleanup


NAMESPACE = "http://v8.1c.ru/v8/tech-log"
SQL_EVENTS = ("DBMSSQL", "DBPOSTGRS", "DBORACLE", "DB2")
PROFILES = {
    "slow_sql": SQL_EVENTS,
    "locks": ("TLOCK", "TTIMEOUT", "TDEADLOCK"),
    "errors": ("EXCP", "EXCPCNTX"),
    "server_calls": ("CALL", "SCALL"),
}
EVENTS = tuple(sorted({name for names in PROFILES.values() for name in names}))
CONFIG_LIMIT = 256 * 1024
SCAN_LIMIT = 32 * 1024 * 1024
MAX_RECORD = 512 * 1024
CAPTURE_LIMIT = 128 * 1024 * 1024
RELOAD_SECONDS = 65
CAPTURE_RETENTION = 7 * work_cleanup.DAY
FREE_SPACE = 1024 * 1024 * 1024
LOG_NAME = re.compile(r"[0-9]{8}(?:[0-9]{2})?\.log", re.I)
HEADER = re.compile(rb"^(?:\xef\xbb\xbf)?(\d{2}):(\d{2})\.(\d{1,6})-(\d{1,18}),([A-Z][A-Z0-9_]*),\d+(?:,|\r?\n|$)")
FIELD = re.compile(r"([^=,\r\n]+)=")
DETAILS = {"sql", "context", "descr"}
LOGGER = logging.getLogger(__name__)


def integer(lo, hi, default=None):
    schema = dict(type="integer", minimum=lo, maximum=hi)
    if default is not None:
        schema["default"] = default
    return schema


ID = dict(type="string", pattern="^[a-f0-9]{32}$")
CONFIRM = dict(type="boolean", const=True)
FILTERS = {
    "session_id": ID,
    "event": dict(type="string", enum=list(EVENTS)),
    "min_duration_ms": integer(0, 3_600_000, 0),
    "start_after": dict(type="string", maxLength=19, description="Местное время сервера, YYYY-MM-DDTHH:MM:SS."),
    "end_before": dict(type="string", maxLength=19, description="Местное время сервера, YYYY-MM-DDTHH:MM:SS."),
}
SPECS = {
    "techlog_status": (
        "Показать настройки технологического журнала, профили и сеансы на локальном сервере 1С.",
        {"session_id": ID}, ()),
    "techlog_start": (
        "Временно включить технологический журнал для выбранной серверной базы на этом узле 1С.",
        dict(base_id=ID, profile=dict(type="string", enum=list(PROFILES)), minutes=integer(2, 60),
             min_duration_ms=integer(0, 3_600_000), confirm=CONFIRM),
        ("base_id", "profile", "minutes", "confirm")),
    "techlog_stop": (
        "Завершить сеанс технологического журнала и восстановить прежние настройки 1С.",
        dict(session_id=ID, confirm=CONFIRM), ("session_id", "confirm")),
    "techlog_read": (
        "Прочитать события сеанса технологического журнала с фильтрами и постраничной выборкой.",
        dict(FILTERS, limit=integer(1, 100, 25), cursor=dict(type="string", maxLength=512),
             include_details=dict(type="boolean", default=False)), ("session_id",)),
    "techlog_analyze": (
        "Подсчитать события и найти самые длительные операции и контексты вызова в технологическом журнале.",
        dict(FILTERS, limit=integer(1, 30, 10)), ("session_id",)),
    "techlog_cleanup": (
        "Удалить файлы завершённого сеанса, созданные Диспетчером.",
        dict(session_id=ID, confirm=CONFIRM), ("session_id", "confirm")),
}
WRITES = {"techlog_start", "techlog_stop", "techlog_cleanup"}


def sha(data):
    return hashlib.sha256(data).hexdigest() if data is not None else None


def checked(path):
    for part in (path, *path.parents):
        try:
            info = part.lstat()
        except FileNotFoundError:
            continue
        if stat.S_ISLNK(info.st_mode) or getattr(info, "st_file_attributes", 0) & 0x400:
            raise ValueError(f"Недопустимая ссылка в пути технологического журнала: {part}")
    return path


def read_config(path):
    try:
        with checked(path).open("rb") as source:
            data = source.read(CONFIG_LIMIT + 1)
    except FileNotFoundError:
        return None
    if len(data) > CONFIG_LIMIT:
        raise ValueError("Размер logcfg.xml превышает 256 КиБ.")
    return data


def atomic_write(path, data, *, preserve=False):
    fd, temporary = tempfile.mkstemp(prefix=".dispatcher-techlog-", dir=path.parent)
    try:
        with os.fdopen(fd, "wb") as target:
            target.write(data)
            target.flush()
            os.fsync(target.fileno())
        if preserve and os.name == "nt" and path.exists():
            # ReplaceFile preserves the existing DACL and file attributes on Windows.
            kernel = ctypes.WinDLL("kernel32", use_last_error=True)
            replace = kernel.ReplaceFileW
            replace.argtypes = [ctypes.c_wchar_p] * 3 + [ctypes.c_uint32, ctypes.c_void_p, ctypes.c_void_p]
            if not replace(str(path), temporary, None, 0, None, None):
                raise ctypes.WinError(ctypes.get_last_error())
        else:
            if preserve and path.exists():
                shutil.copymode(path, temporary)
            os.replace(temporary, path)
    finally:
        Path(temporary).unlink(missing_ok=True)


def parse_config(data):
    if data is None:
        data = f'<config xmlns="{NAMESPACE}"/>'.encode()
    if b"<!DOCTYPE" in data.replace(b"\0", b"").upper():
        raise ValueError("Файл logcfg.xml содержит неподдерживаемый DOCTYPE.")
    try:
        doc = minidom.parseString(data)
    except (ExpatError, ValueError, LookupError) as error:
        raise ValueError("Не удалось разобрать XML технологического журнала.") from error
    root = doc.documentElement
    if root.localName != "config" or root.namespaceURI != NAMESPACE:
        raise ValueError("Файл logcfg.xml имеет неизвестный формат.")
    return doc


def config_with_capture(data, directory, ref, events, duration_ms):
    doc = parse_config(data)
    root = doc.documentElement

    def add(parent, tag, **attrs):
        prefix = f"{root.prefix}:" if root.prefix else ""
        node = doc.createElementNS(NAMESPACE, prefix + tag)
        for key, value in attrs.items():
            node.setAttribute(key.rstrip("_"), str(value))
        return parent.appendChild(node)

    log = add(root, "log", location=directory, history=2)
    for event in events:
        selector = add(log, "event")
        add(selector, "eq", property_="Name", value=event)
        add(selector, "eq", property_="p:processName", value=ref)
        if duration_ms:
            add(selector, "ge", property_="Durationus", value=duration_ms * 1000)
    add(log, "property", name="all")
    return doc.toxml(encoding="UTF-8")


def managed_section(doc, directory):
    return [node for node in doc.documentElement.childNodes
            if node.nodeType == node.ELEMENT_NODE and node.namespaceURI == NAMESPACE
            and node.localName == "log" and node.getAttribute("location") == str(directory)]


def local_date(value):
    if not isinstance(value, str) or not re.fullmatch(r"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d", value):
        raise ValueError("Укажите местное время сервера в формате YYYY-MM-DDTHH:MM:SS.")
    return datetime.fromisoformat(value)


def arguments_for(name, arguments):
    _, allowed, required = SPECS[name]
    if not isinstance(arguments, dict) or set(arguments) - allowed.keys() or set(required) - arguments.keys():
        raise ValueError("Проверьте аргументы инструмента технологического журнала.")
    for key, value in arguments.items():
        rule = allowed[key]
        if rule["type"] == "integer":
            valid = type(value) is int and rule["minimum"] <= value <= rule["maximum"]
        elif rule["type"] == "boolean":
            valid = type(value) is bool and value is rule.get("const", value)
        else:
            valid = isinstance(value, str) and len(value) <= rule.get("maxLength", 128)
            valid = valid and value in rule.get("enum", (value,))
            valid = valid and re.fullmatch(rule.get("pattern", r"[\s\S]*"), value) is not None
        if not valid:
            raise ValueError(f"Недопустимое значение параметра {key}.")
    return arguments


def log_files(directory):
    for folder in checked(directory).iterdir():
        if not folder.name.startswith(("rphost_", "ragent_", "rmngr_")) or not folder.is_dir():
            continue
        for item in checked(folder).iterdir():
            if LOG_NAME.fullmatch(item.name) and not item.is_symlink() and item.is_file():
                yield checked(item)


def total_bytes(directory):
    return sum(path.stat().st_size for path in log_files(directory)) if directory.is_dir() else 0


def file_hour(path):
    return datetime.strptime(path.name[:8], "%y%m%d%H")


def properties(data, wanted):
    text = data.decode("utf-8", errors="replace").rstrip("\r\n")
    result = {}
    offset = 0
    while match := FIELD.match(text, offset):
        name = match[1].casefold()
        begin = match.end()
        quote = text[begin:begin + 1]
        if quote in ("'", '"'):
            end = begin + 1
            while True:
                end = text.find(quote, end)
                if end < 0:
                    return result
                if text[end + 1:end + 2] != quote:
                    break
                end += 2
            if name in wanted:
                result[name] = text[begin + 1:end].replace(quote * 2, quote)[:wanted[name]]
            offset = end + 2
        else:
            end = text.find(",", begin)
            if end < 0:
                end = len(text)
            if name in wanted:
                result[name] = text[begin:end][:wanted[name]]
            offset = end + 1
    return result


def encode_cursor(path, offset, session):
    data = json.dumps([path, offset, session], separators=(",", ":")).encode()
    return base64.urlsafe_b64encode(data).decode()


def decode_cursor(value, session):
    try:
        path, offset, owner = json.loads(base64.b64decode(value, altchars=b"-_", validate=True))
        if owner == session and isinstance(path, str) and type(offset) is int and offset >= 0:
            return path, offset
    except (ValueError, TypeError):
        pass
    raise ValueError("Некорректный курсор событий.")


class TechLog:
    def __init__(self, desk):
        self.desk = desk
        self.settings_path = desk.root / "mcp-techlog.json"
        self.state = desk.root / "mcp-techlog"
        self.lock = threading.RLock()
        self.worker = None
        if self.settings_path.exists() or self.state.exists():
            self.ensure_monitor()

    def ensure_monitor(self):
        if self.worker is None or not self.worker.is_alive():
            self.worker = threading.Thread(target=self.monitor, name="1c-techlog", daemon=True)
            self.worker.start()

    def settings(self):
        if not self.settings_path.exists():
            return None
        data = json.loads(self.settings_path.read_text(encoding="utf-8-sig"))
        config, logs = (Path(data[key]) for key in ("config", "logs"))
        names = data["servers"]
        if (not config.is_absolute() or config.name.lower() != "logcfg.xml" or not logs.is_absolute()
                or not isinstance(names, list) or not names or any(not isinstance(n, str) for n in names)
                or any(str(path).startswith(("\\\\", "//")) for path in (config, logs))):
            raise ValueError("Проверьте настройки mcp-techlog.json.")
        return checked(config), checked(logs), {name.casefold() for name in names}

    def save(self, session):
        atomic_write(self.state / (session["id"] + ".json"),
                     json.dumps(session, ensure_ascii=False).encode("utf-8"))

    def load(self, session_id):
        path = self.state / (session_id + ".json")
        try:
            return json.loads(checked(path).read_text(encoding="utf-8"))
        except FileNotFoundError:
            raise ValueError("Сеанс технологического журнала не найден.") from None

    def sessions(self):
        files = sorted(self.state.glob("*.json"), key=lambda f: f.stat().st_mtime, reverse=True)
        return [self.load(file.stem) for file in files if re.fullmatch(ID["pattern"], file.stem)]

    @staticmethod
    def view(session):
        fields = ("id", "base_id", "base_name", "profile", "state", "events", "min_duration_ms",
                  "started_at", "expires_at", "finished_at", "reason", "error")
        result = {key: session[key] for key in fields if key in session}
        result["bytes"] = total_bytes(Path(session["directory"]))
        return result

    def status(self, session_id=None):
        settings = self.settings()
        result = dict(configured=settings is not None, profiles=PROFILES, reload_seconds=RELOAD_SECONDS,
                      capture_limit_bytes=CAPTURE_LIMIT)
        if settings:
            config, logs, servers = settings
            data = read_config(config)
            doc = parse_config(data)
            logs_config = [node for node in doc.documentElement.childNodes if node.nodeType == node.ELEMENT_NODE
                           and node.namespaceURI == NAMESPACE and node.localName == "log"]
            result.update(config=str(config), config_sha256=sha(data), log_sections=len(logs_config),
                          logs=str(logs), servers=sorted(servers))
        sessions = [self.load(session_id)] if session_id else self.sessions()
        result["sessions"] = [self.view(session) for session in sessions[:30]]
        result["more_sessions"] = len(sessions) > 30
        return result

    def start(self, base_id, profile, minutes, confirm, min_duration_ms=None):
        settings = self.settings()
        if not settings:
            raise ValueError("Администратор должен задать локальные пути в mcp-techlog.json.")
        config, logs, servers = settings
        if any(s["state"] in ("running", "restore_pending") for s in self.sessions()):
            raise ValueError("На узле уже есть активный сеанс или требуется восстановить logcfg.xml.")
        with self.desk.db() as db:
            row = db.execute("SELECT kind, name, connection FROM bases WHERE id=?", (base_id,)).fetchone()
        if not row or row["kind"] != "server":
            raise ValueError("Выберите зарегистрированную серверную базу 1С.")
        server, _, ref = row["connection"].partition("\\")
        if server.casefold() not in servers or not ref or not all(ord(char) >= 32 for char in ref):
            raise ValueError("Карточка базы не соответствует локальному серверу, указанному в настройках журнала.")
        if not logs.is_dir() or shutil.disk_usage(logs).free < FREE_SPACE:
            raise ValueError("Каталог журнала отсутствует или свободно менее 1 ГиБ.")
        checked(self.state).mkdir(exist_ok=True)
        session_id = uuid.uuid4().hex
        directory = logs / session_id
        original = read_config(config)
        threshold = min_duration_ms if min_duration_ms is not None else {"slow_sql": 1000, "server_calls": 1000}.get(profile, 0)
        if profile in ("slow_sql", "server_calls") and threshold == 0:
            raise ValueError("Для SQL и серверных вызовов задайте положительный порог длительности.")
        modified = config_with_capture(original, directory, ref, PROFILES[profile], threshold)
        section = managed_section(parse_config(modified), directory)[0].toxml()
        now = datetime.now(timezone.utc)
        session = dict(id=session_id, base_id=base_id, base_name=row["name"], ref=ref, profile=profile,
                       events=PROFILES[profile], min_duration_ms=threshold, state="running",
                       started_at=now.isoformat(), expires_at=(now + timedelta(minutes=minutes)).isoformat(),
                       config=str(config), directory=str(directory), managed_xml=section,
                       original=None if original is None else base64.b64encode(original).decode(),
                       original_sha=sha(original), applied_sha=sha(modified))
        directory.mkdir()
        # Record rollback data before publishing logcfg.xml.
        try:
            self.save(session)
        except OSError:
            try:
                directory.rmdir()
            except OSError:
                pass
            raise
        self.ensure_monitor()
        if sha(read_config(config)) != session["original_sha"]:
            self.finish(session, "start_conflict")
            raise ValueError("logcfg.xml изменился перед запуском. Повторите после проверки.")
        try:
            atomic_write(config, modified, preserve=True)
        except OSError:
            self.finish(session, "start_error")
            raise
        return self.view(session)

    def finish(self, session, reason):
        if session["state"] not in ("running", "restore_pending"):
            return
        config = Path(session["config"])
        current = read_config(config)
        digest = sha(current)
        if digest == session["applied_sha"]:
            if session["original"] is None:
                config.unlink()
            else:
                atomic_write(config, base64.b64decode(session["original"]), preserve=True)
        elif current is not None and digest != session["original_sha"]:
            doc = parse_config(current)
            sections = managed_section(doc, session["directory"])
            if len(sections) > 1:
                raise ValueError("В logcfg.xml несколько секций для каталога этого сеанса.")
            if sections:
                if sections[0].toxml() != session["managed_xml"]:
                    raise ValueError("Секция этого сеанса была изменена извне. Требуется проверить logcfg.xml.")
                doc.documentElement.removeChild(sections[0])
                if sha(read_config(config)) != digest:
                    raise ValueError("logcfg.xml одновременно изменён другой программой.")
                atomic_write(config, doc.toxml(encoding="UTF-8"), preserve=True)
        session.update(state="stopped", reason=reason, finished_at=datetime.now(timezone.utc).isoformat())
        session.pop("error", None)
        self.save(session)

    def restore(self, session, reason):
        try:
            self.finish(session, reason)
        except (ValueError, OSError) as error:
            message = str(error)
            if session.get("error") != message:
                LOGGER.warning("Не удалось восстановить logcfg.xml сеанса %s: %s", session["id"], message)
                session.update(state="restore_pending", error=message)
                self.save(session)

    def monitor(self):
        while not self.desk.stopping.is_set():
            try:
                with self.lock:
                    for session in self.sessions():
                        if session["state"] not in ("running", "restore_pending"):
                            continue
                        directory = Path(session["directory"])
                        if datetime.now(timezone.utc) >= datetime.fromisoformat(session["expires_at"]):
                            self.restore(session, "expired")
                        elif session["state"] == "restore_pending":
                            self.restore(session, "retry")
                        elif total_bytes(directory) >= CAPTURE_LIMIT or shutil.disk_usage(directory.parent).free < FREE_SPACE:
                            self.restore(session, "disk_limit")
            except (OSError, ValueError):
                LOGGER.exception("Ошибка проверки сеансов технологического журнала")
            self.desk.stopping.wait(5)

    def stop(self, session_id, confirm):
        session = self.load(session_id)
        self.restore(session, "stopped_by_client")
        return dict(ok=session["state"] == "stopped", **self.view(session))

    def cleanup(self, session_id, confirm):
        session = self.load(session_id)
        if session["state"] == "cleaned":
            return self.view(session)
        if session["state"] != "stopped":
            raise ValueError("Сначала завершите сбор и проверьте восстановление logcfg.xml.")
        if datetime.now(timezone.utc) < datetime.fromisoformat(session["finished_at"]) + timedelta(seconds=RELOAD_SECONDS):
            raise ValueError("Дождитесь перечитывания logcfg.xml процессами 1С перед удалением файлов.")
        directory = checked(Path(session["directory"]))
        if directory.is_dir():
            shutil.rmtree(directory)
        session.pop("original", None)
        session["state"] = "cleaned"
        self.save(session)
        return self.view(session)

    def expire_captures(self, current):
        if not self.state.is_dir():
            return
        with self.lock:
            try:
                settings = self.settings()
                if settings is None:
                    return
                config, logs, _ = settings
                document = parse_config(read_config(config))
                for session in self.sessions():
                    if session["state"] != "stopped" or Path(session["directory"]) != logs / session["id"]:
                        continue
                    finished = work_cleanup.timestamp(session.get("finished_at"))
                    if finished is None or finished > current - CAPTURE_RETENTION:
                        continue
                    if not managed_section(document, session["directory"]):
                        try:
                            self.cleanup(session["id"], confirm=True)
                        except (OSError, ValueError):
                            LOGGER.exception("Не удалось удалить файлы сеанса %s", session["id"])
            except (OSError, ValueError, KeyError):
                LOGGER.exception("Не удалось проверить сроки хранения технологического журнала")

    def scan(self, session_id, *, analyze=False, event=None, min_duration_ms=0, start_after=None,
             end_before=None, limit=None, cursor=None, include_details=False):
        session = self.load(session_id)
        if session["state"] == "cleaned":
            raise ValueError("Файлы этого сеанса удалены.")
        directory = Path(session["directory"])
        start = local_date(start_after) if start_after is not None else None
        end = local_date(end_before) if end_before is not None else None
        if start is not None and end is not None and start > end:
            raise ValueError("Начало интервала позже его окончания.")
        cursor_key, cursor_offset = decode_cursor(cursor, session_id) if cursor is not None else ("", 0)
        wanted = dict.fromkeys(("p:processname", "process", "sessionid", "exception", "func", "regions"), 240)
        if analyze or include_details:
            wanted.update(dict.fromkeys(DETAILS, 1200))
        rows = []
        counts = Counter()
        duration_totals = Counter()
        limit = limit or (10 if analyze else 25)
        budget = SCAN_LIMIT
        next_cursor = None
        files = []
        for path in log_files(directory) if directory.is_dir() else ():
            try:
                hour = file_hour(path)
            except ValueError:
                continue
            if (start and hour + timedelta(hours=1) <= start) or (end and hour > end):
                continue
            relative = path.relative_to(directory)
            key = f"{relative.name}/{relative.parent.name}"
            if key >= cursor_key:
                files.append((key, path, hour))
        for key, path, hour in sorted(files):
            offset = cursor_offset if key == cursor_key else 0
            try:
                stream = path.open("rb")
            except FileNotFoundError:  # 1C rotates files independently.
                continue
            with stream:
                stream.seek(offset)
                header, record, record_offset = None, bytearray(), offset
                while True:
                    position = stream.tell()
                    line = stream.readline(MAX_RECORD + 1)
                    match = HEADER.match(line)
                    if not line or match:
                        if header is not None and record is not None:
                            row = self.event_row(header, record, hour, session, wanted, event,
                                                 min_duration_ms, start, end)
                            if row:
                                counts[row["event"]] += 1
                                duration_totals[row["event"]] += row["duration_us"]
                                rows.append(row)
                                if analyze:
                                    rows.sort(key=lambda item: item["duration_us"], reverse=True)
                                    del rows[limit:]
                                elif len(rows) == limit:
                                    if line:
                                        next_cursor = encode_cursor(key, position, session_id)
                                    else:
                                        following = next((name for name, _, _ in sorted(files) if name > key), None)
                                        if following:
                                            next_cursor = encode_cursor(following, 0, session_id)
                                    break
                        if not line:
                            break
                        header, record, record_offset = match, bytearray(), position
                        line = line[match.end():]
                    budget -= stream.tell() - position
                    if record is not None:
                        if len(record) + len(line) > MAX_RECORD:
                            record = None
                        else:
                            record.extend(line)
                    if budget <= 0:
                        next_cursor = encode_cursor(key, record_offset if record is not None else stream.tell(),
                                                    session_id)
                        break
            if next_cursor or (not analyze and len(rows) >= limit):
                break
        result = dict(session_id=session_id, truncated=bool(next_cursor), next_cursor=next_cursor,
                      scanned_bytes=SCAN_LIMIT - budget)
        if analyze:
            result.update(event_counts=dict(counts), total_duration_us=dict(duration_totals), longest=rows)
        else:
            result["events"] = rows
        return result

    @staticmethod
    def event_row(header, record, hour, session, wanted, event, threshold, start, end):
        minute, second, fraction, duration, name = header.groups()
        name = name.decode("ascii")
        duration_us = int(duration)
        if name not in session["events"] or (event and name != event) or duration_us < threshold * 1000:
            return None
        try:
            timestamp = hour.replace(minute=int(minute), second=int(second),
                                     microsecond=int(fraction.ljust(6, b"0")))
        except ValueError:
            return None
        if (start and timestamp < start) or (end and timestamp > end):
            return None
        fields = properties(record, wanted)
        if fields.get("p:processname", "").casefold() != session["ref"].casefold():
            return None
        return dict(time=timestamp.isoformat(timespec="microseconds"), event=name, duration_us=duration_us,
                    properties=fields)

    def call(self, name, arguments):
        args = arguments_for(name, arguments)
        if name in ("techlog_read", "techlog_analyze"):
            with self.lock:
                return self.scan(analyze=name == "techlog_analyze", **args)
        methods = {
            "techlog_status": self.status, "techlog_start": self.start,
            "techlog_stop": self.stop, "techlog_cleanup": self.cleanup,
        }
        with self.lock:
            return methods[name](**args)
