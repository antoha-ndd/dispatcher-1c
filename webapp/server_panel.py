"""Web-panel file manager and Windows tools with per-tab terminal sessions."""
import base64
from dataclasses import dataclass
from datetime import datetime
import hmac
import json
import os
import secrets
import socket
import stat
import subprocess
import sys
import threading
import time
from urllib.parse import parse_qs, quote, unquote

from file_operations import CHUNK, Operations
import server_files as files
import server_windows as windows
import work_cleanup
from server_terminal import dimensions

SESSION_TTL = 15 * 60
FILE_CHANGES = {"mkdir", "create", "delete", "rename", "copy", "move", "write"}
OPERATION_ACTIONS = {"operations", "operation-start", "operation-control", "upload-part"}
FILE_ACTIONS = FILE_CHANGES | {"list", "read", "upload", "download"} | OPERATION_ACTIONS


class Locked(ValueError):
    pass


@dataclass
class Session:
    scope: bytes
    touched: float
    process: object = None
    terminal_id: str = ""

    def close(self):
        if self.process:
            self.process.stop.set()
            self.process = None


class Panel:
    def __init__(self, directory):
        self.directory = directory
        self.lock = threading.RLock()
        self.sessions = {}
        self.operations = Operations()

    def reap(self, shutdown=False):
        if shutdown:
            self.operations.shutdown()
        with self.lock:
            for key, session in list(self.sessions.items()):
                if shutdown or time.monotonic() - session.touched > SESSION_TTL:
                    self.sessions.pop(key).close()

    def close_peer(self, peer):
        self.operations.cancel_peer(peer)
        with self.lock:
            for key, session in list(self.sessions.items()):
                if session.scope == peer.encode() or session.scope.startswith(peer.encode()+b":"):
                    self.sessions.pop(key).close()

    def login(self, scope):
        with self.lock:
            self.reap()
            if len(self.sessions) >= 12:
                raise Locked("Слишком много открытых сеансов.")
            token = secrets.token_urlsafe(32)
            self.sessions[token] = Session(scope, time.monotonic())
            return dict(session=token, host=os.environ.get("COMPUTERNAME", ""), user=os.environ.get("USERNAME", ""))

    def authorize(self, token, scope, touch=True):
        with self.lock:
            self.reap()
            session = self.sessions.get(token)
            if not session or session.scope != scope:
                raise Locked("Сеанс завершён. Откройте вкладку инструмента снова.")
            if touch:
                session.touched = time.monotonic()
            return session

    def audit(self, action, data):
        record = dict(time=datetime.now().isoformat(timespec="seconds"), action=action)
        for key in ("path", "destination", "pid", "name", "action", "shell"):
            if key in data:
                record[key] = str(data[key])[:1100]
        path = self.directory / "server-panel.jsonl"
        line = (json.dumps(record, ensure_ascii=False) + "\n").encode("utf-8")
        with self.lock:
            if path.exists() and path.stat().st_size + len(line) > work_cleanup.SERVER_LOG_LIMIT:
                previous = path.with_suffix(".jsonl.1")
                if previous.exists():
                    previous.replace(path.with_suffix(".jsonl.2"))
                path.replace(previous)
            with path.open("ab") as log:
                log.write(line)

    def terminal(self, token, scope, action, data):
        with self.lock:
            session = self.authorize(token, scope, action not in ("terminal-read", "terminal-resize"))
            if action == "terminal-start":
                if session.process and not session.process.done.is_set():
                    raise ValueError("Сначала закройте текущий терминал.")
                self.audit(action, data)
                cwd = files.local(data["path"], root=True) if data.get("path") else self.directory
                session.process = windows.terminal(data["shell"], cwd, data["cols"], data["rows"])
                session.terminal_id = secrets.token_urlsafe(16)
                return dict(id=session.terminal_id, build=sys.getwindowsversion().build)
            process = session.process
            if not process or session.terminal_id != data.get("id"):
                raise ValueError("Терминал закрыт.")
            if action == "terminal-stop":
                session.close()
                return {}
            if action == "terminal-send":
                raw = base64.b64decode(data["data"], validate=True)
                if not 0 < len(raw) <= 32768:
                    raise ValueError("Проверьте размер ввода терминала.")
                return process.send(raw)
            if action == "terminal-resize":
                return process.send(dimensions(data["cols"], data["rows"]))
        # A long poll must never block input, logout or another tab.
        if action == "terminal-read":
            return process.receive(data.get("offset", 0))
        raise ValueError("Неизвестная команда терминала.")

    def call(self, token, scope, action, data):
        if action in FILE_ACTIONS:
            if action in FILE_CHANGES:
                self.audit(action, data)
                job = self.operations.add(action, data["path"], data.get("destination", ""),
                                          peer=None if scope == b"local" else scope.decode())
                with self.operations.track(job):
                    if action in ("mkdir", "create", "write"):
                        job.measure(1, 1, "items")
                        job.checkpoint(final=True)
                        result = files.file_action(action, data)
                        job.advance(1, 1)
                        return result
                    return files.file_action(action, data, job)
            return files.file_action(action, data)
        if action == "login":
            return self.login(scope)
        if action.startswith("terminal-"):
            return self.terminal(token, scope, action, data)
        with self.lock:
            self.authorize(token, scope)
            if action == "logout":
                self.sessions.pop(token).close()
                return {}
        if action == "processes":
            return dict(rows=windows.processes())
        if action == "services":
            return dict(rows=windows.services())
        if action in ("terminate", "service"):
            self.audit(action, data)
        if action == "terminate":
            windows.terminate(data)
            return {}
        if action == "service":
            return windows.service(data)
        raise ValueError("Неизвестная команда сервера.")


def start_operation(panel, control, data, check_access, peer=None):
    action = data["action"]
    items = data["items"]
    if action not in ("upload", "copy", "move", "delete") or not isinstance(items, list) or not items:
        raise ValueError("Выберите действие и объекты.")
    if action in ("move", "delete") and data.get("confirm") is not True:
        raise ValueError("Подтвердите операцию.")
    if action == "upload":
        targets = []
        for item in items:
            path = files.local(item["path"])
            size = item["size"]
            if type(size) is not int or not 0 <= size <= 2**53-1:
                raise ValueError("Проверьте размер файла.")
            targets.append((path, size, item.get("revision")))
        first = targets[0][0]
        if any(path.parent != first.parent for path, _, _ in targets):
            raise ValueError("Выберите одну папку для загрузки.")
        job = panel.operations.add(action, first.name, first.parent, peer=peer)
        job.measure(sum(size for _, size, _ in targets), len(targets))

        def work():
            for i, (path, size, revision) in enumerate(targets):
                job.checkpoint(path)
                check_access()
                panel.audit(action, {"path": path})
                files.upload(str(path), job, size, revision, check_access, job=job, last=i == len(targets)-1)
                job.advance(items=1)
    else:
        folder = None if action == "delete" else files.local(data["destination"], root=True)
        paths = []
        for item in items:
            path = files.local(item["path"])
            paths.append((path, item["revision"], folder / path.name if folder else None))
        if any(path.parent != paths[0][0].parent for path, _, _ in paths):
            raise ValueError("Выберите объекты в одной папке.")
        job = panel.operations.add(action, paths[0][0], folder or "", peer=peer)

        def work():
            check_access()
            files.run_batch(job, paths, panel.audit)

    return panel.operations.start(job, work, control)


class ChunkedArchive:
    """Non-seekable ZIP output. Only a complete archive gets the final HTTP chunk."""
    def __init__(self, stream):
        self.stream = stream

    def write(self, data):
        if data:
            self.stream.write(f"{len(data):x}\r\n".encode("ascii"))
            self.stream.write(data)
            self.stream.write(b"\r\n")
        return len(data)

    def flush(self):
        self.stream.flush()


def download(handler, panel, form, check_access, peer=None):
    archive = "items" in form
    items = json.loads(form["items"][0]) if archive else [
        dict(path=form["path"][0], revision=form["revision"][0])]
    if not isinstance(items, list) or not items:
        raise ValueError("Выберите объекты для скачивания.")
    job = panel.operations.add("download", items[0]["path"], peer=peer)
    sent = False
    try:
        with panel.operations.track(job):
            entries = files.archive_entries(items, job)
            check_access()
            for item in items:
                panel.audit("download", item)
            size = sum(st.st_size for _, _, st in entries if not stat.S_ISDIR(st.st_mode))
            job.measure(size, len(entries))
            job.checkpoint()
            if archive:
                handler.protocol_version = "HTTP/1.1"
                handler.close_connection = True
                handler.headers_for(200, "application/zip")
                handler.send_header("Content-Disposition", 'attachment; filename="Dispatcher-files.zip"')
                handler.send_header("Transfer-Encoding", "chunked")
                handler.send_header("Connection", "close")
                handler.end_headers()
                sent = True
                job.interrupt = lambda: handler.connection.shutdown(socket.SHUT_RDWR)
                if getattr(handler, "node_id", None):
                    # Only the workstation talking to the browser applies HTTP framing.
                    files.write_archive(handler.wfile, entries, job)
                else:
                    files.write_archive(ChunkedArchive(handler.wfile), entries, job)
                    handler.wfile.write(b"0\r\n\r\n")
            else:
                path, _, st = entries[0]
                with path.open("rb") as stream:
                    if files.revision(os.fstat(stream.fileno())) != items[0]["revision"]:
                        raise ValueError("Файл изменился. Обновите список.")
                    handler.headers_for(200, "application/octet-stream", size)
                    handler.send_header("Content-Disposition", "attachment; filename*=UTF-8''" + quote(path.name, safe=""))
                    handler.end_headers()
                    sent = True
                    job.interrupt = lambda: handler.connection.shutdown(socket.SHUT_RDWR)
                    files.transfer(stream, handler.wfile, st, job)
                    job.advance(items=1)
    except (OSError, ValueError):
        if not sent:
            raise
        if getattr(handler, "node_id", None):
            handler.wfile.shutdown()
        # A truncated attachment must not be followed by a JSON response.
        handler.close_connection = True


def handle(handler, control, action):
    desk = control.desk
    panel = desk.server_panel
    origin = getattr(handler, "node_id", None)
    actor = handler.actor
    peer = ":".join([actor["peer"] or "local",actor["id"],actor["revision"]])
    with control.request_lock:
        if desk.stopping.is_set():
            return handler.answer({"error": "Диспетчер завершает работу."}, 503)
        control.active_posts += 1
    try:
        try:
            headers = handler.headers
            size = int(headers.get("Content-Length", "-1"))
            if size < 0 or headers.get("Transfer-Encoding") or len(headers.get_all("Content-Length", [])) != 1:
                raise ValueError("Не указан размер запроса.")
            token = headers.get("X-Server-Session", "")
            csrf = headers.get("X-CSRF", "")
            mime = headers.get_content_type()
            if action == "download":
                if size > 4 * 1024**2 or mime != "application/x-www-form-urlencoded":
                    raise ValueError("Ожидается запрос на скачивание.")
                form = parse_qs(handler.rfile.read(size).decode(), max_num_fields=4)
                csrf = form.get("csrf", [""])[0]
            if not hmac.compare_digest(csrf.encode(), desk.token.encode()):
                raise Locked("Обновите страницу для подтверждения запроса.")
            def check_access():
                if origin and not handler.node_active():
                    raise Locked("Связь с диспетчером прервана.")

            if action == "download":
                return download(handler, panel, form, check_access, peer)
            if action == "upload-part":
                if mime != "application/octet-stream" or not 0 < size <= CHUNK:
                    raise ValueError("Проверьте размер и формат блока.")
                job = panel.operations.get(headers.get("X-Operation"), peer)
                block = handler.rfile.read(size)
                if len(block) != size:
                    raise ValueError("Передача блока прервалась.")
                check_access()
                result = job.feed(int(headers.get("X-Offset", "-1")), block)
            elif action == "upload":
                if mime != "application/octet-stream":
                    raise ValueError("Ожидается файл.")
                path = unquote(headers["X-File-Path"] or "")
                panel.audit(action, {"path": path})
                with panel.operations.track(panel.operations.add(action, path, peer=peer)) as job:
                    job.measure(size, 1)
                    job.interrupt = lambda: handler.connection.shutdown(socket.SHUT_RD)
                    result = files.upload(path, handler.rfile, size, headers.get("X-Revision"), check_access, job)
                    job.advance(items=1)
            else:
                limit = {"write": 13 * 1024**2, "operation-start": 4 * 1024**2}.get(action, 65536)
                if size > limit or mime != "application/json":
                    raise ValueError("Проверьте размер и формат запроса.")
                data = json.loads(handler.rfile.read(size))
                if not isinstance(data, dict):
                    raise ValueError("Ожидается объект JSON.")
                check_access()
                if action == "operations":
                    result = {"operations": panel.operations.snapshots(peer)}
                elif action == "operation-control":
                    job = panel.operations.get(data["id"], peer)
                    result = job.control(data["command"])
                elif action == "operation-start":
                    result = start_operation(panel, control, data, check_access, peer)
                else:
                    scope = peer.encode() if peer else b"local"
                    result = panel.call(token, scope, action, data)
        except Locked as exc:
            return handler.answer({"error": str(exc)}, 403)
        except (ValueError, KeyError, TypeError, OSError, subprocess.TimeoutExpired) as exc:
            return handler.answer({"error": str(exc)}, 400)
        handler.answer(result)
    finally:
        with control.request_lock:
            control.active_posts -= 1
