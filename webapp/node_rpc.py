"""Dispatcher protocol v2. Only the approved controller can initiate API calls.

A frame carries a JSON envelope and optionally a binary payload. Replies are
multiplexed and windowed so a live log or a slow download cannot monopolize
the connection. Never replay a request after disconnect.
"""
from email.message import Message
from io import BytesIO
import json
import queue
import re
import threading
import uuid

from websockets.exceptions import ConnectionClosed

import accounts
import node_updates
import mcp_server
from server_panel import ChunkedArchive


BLOCK = 256 * 1024
WINDOW = 8
MAX_BODY = 13 * 1024**2
MAX_META = 32768
MAX_FRAME = MAX_BODY + MAX_META + 1
IN_HEADERS = ("Content-Type", "Authorization", "MCP-Protocol-Version", "Mcp-Method",
              "Mcp-Name", "X-CSRF", "Last-Event-ID", "X-Server-Session", "X-Operation",
              "X-Offset", "X-File-Path", "X-Revision", mcp_server.SESSION_HEADER)
OUT_HEADERS = ("Content-Type", "Content-Length", "Content-Disposition", "X-Next-Offset",
               "X-File-Size", "Allow", "WWW-Authenticate", mcp_server.SESSION_HEADER)
DISCONNECT = "Связь прервалась. Перед повтором операции проверьте её результат на удалённом диспетчере."


def frame(kind, rid, body=b"", **fields):
    meta = json.dumps(dict(kind=kind, id=rid, **fields), separators=(",", ":")).encode()
    if len(meta) > MAX_META:
        raise ValueError("Слишком большой заголовок.")
    return meta + b"\n" + body


def unpack(packet):
    if not isinstance(packet, bytes):
        raise ValueError()
    pos = packet.find(b"\n", 0, MAX_META + 1)
    if pos < 0:
        raise ValueError()
    meta = json.loads(packet[:pos])
    if not isinstance(meta, dict) or not re.fullmatch("[a-f0-9]{32}", str(meta.get("id"))):
        raise ValueError()
    return meta, packet[pos+1:]


def validate(headers, allowed):
    if not isinstance(headers, dict):
        raise ValueError()
    for key, value in headers.items():
        if key not in allowed or not isinstance(value, str) or re.search(r"[\x00-\x1f\x7f]", value):
            raise ValueError()
        value.encode("latin-1")
    return headers


def allowed(method, path):
    if not isinstance(path, str) or len(path) > 8192 or re.search(r"[\x00-\x20\\#]", path):
        return False
    url = path.partition("?")[0]
    if mcp_server.is_path(url):
        return method in ("POST", "GET", "DELETE")
    return (method in ("POST", "GET") and re.fullmatch(r"/api/[a-zA-Z0-9_./-]+", url)
            and ".." not in url and "//" not in url and not url.startswith(("/api/nodes","/api/auth","/api/users")))


class Controller:
    """One pending-response queue per local HTTP request."""
    def __init__(self, socket, desk, peer):
        self.socket = socket
        self.desk = desk
        self.peer = peer
        self.directory_lock = threading.Lock()
        self.ready = threading.Event()
        self.updates = node_updates.Sender(self)
        self.pending = {}
        self.lock = threading.Lock()
        self.closed = False

    def publish(self):
        with self.directory_lock:
            if self.desk.nodes.connected.get(self.peer) is not self.socket:
                return
            try:
                payload=json.dumps(self.desk.accounts.directory(),ensure_ascii=False).encode()
                self.socket.send(frame("directory",uuid.uuid4().hex,payload))
            except (ConnectionClosed,OSError):
                self.socket.close()

    def verify_login(self,meta):
        try:
            actor=self.desk.accounts.authenticate(meta.get("login"),meta.get("password"),remote=True)
        except ValueError:
            actor={}
        if self.desk.nodes.connected.get(self.peer) is self.socket:
            self.socket.send(frame("verified",meta["id"],user=actor.get("id"),revision=actor.get("revision")))

    def run(self):
        try:
            self.publish()
            for packet in self.socket:
                meta, data = unpack(packet)
                if meta["kind"]=="update-result":
                    self.updates.inbox.put_nowait(meta)
                    continue
                if meta["kind"]=="synced":
                    self.updates.start(meta)
                    self.ready.set()
                    continue
                if meta["kind"]=="login":
                    if data:
                        if "password" in meta or len(data)>65536:
                            raise ValueError()
                        meta["password"]=data.decode("utf8")
                    self.verify_login(meta)
                    continue
                if len(data) > BLOCK or meta["kind"] not in ("headers", "data", "end", "error"):
                    raise ValueError()
                with self.lock:
                    response = self.pending.get(meta["id"])
                    if response is not None:
                        response.put_nowait((meta, data))
        finally:
            self.updates.close()
            with self.lock:
                self.closed = True
                for response in self.pending.values():
                    if not response.full():
                        response.put_nowait(({"kind":"error"}, b""))

    def forward(self, handler, path):
        if not self.ready.wait(5):
            return handler.answer({"error":"Ожидается синхронизация пользователей."},503)
        origin = handler.headers.get_all("Origin", [])
        if origin and origin != ["http://" + handler.headers["Host"]]:
            return handler.answer({"error":"Origin не разрешён."}, 403)
        if not allowed(handler.command, path):
            return handler.answer({"error":"Нет такого маршрута ноды."}, 404)
        sizes = handler.headers.get_all("Content-Length", [])
        if (handler.headers.get("Transfer-Encoding") is not None or len(sizes) > 1
                or any(len(handler.headers.get_all(k, [])) > 1 for k in IN_HEADERS)
                or handler.command == "POST" and not sizes
                or sizes and not re.fullmatch("[0-9]{1,10}", sizes[0])):
            return handler.answer({"error":"Проверьте заголовки запроса."}, 400)
        size = int(sizes[0]) if sizes else 0
        if size > MAX_BODY:
            return handler.answer({"error":"Слишком большой запрос."}, 413)
        rid = uuid.uuid4().hex
        response = queue.Queue(WINDOW + 3)
        with self.lock:
            busy = self.closed or len(self.pending) >= 24
            if not busy:
                self.pending[rid] = response
        if busy:
            return handler.answer({"error":"Соединение занято или закрыто."}, 503)
        sent = done = chunked = False
        output = handler.wfile
        try:
            headers = validate({k:handler.headers[k] for k in IN_HEADERS if k in handler.headers}, IN_HEADERS)
            body = handler.rfile.read(size)
            if len(body) != size:
                raise ValueError()
            actor=getattr(handler,"actor",None) or {}
            self.socket.send(frame("call", rid, body, method=handler.command, path=path, headers=headers,
                                   user=actor.get("id"),revision=actor.get("revision"),mcp_sessions=True))
            while True:
                meta, data = response.get(timeout=600)
                if meta["kind"] == "headers" and not sent:
                    headers = validate(meta["headers"], OUT_HEADERS)
                    status = meta["status"]
                    if type(status) is not int or not 200 <= status <= 599:
                        raise ValueError()
                    mime = headers.pop("Content-Type", "application/octet-stream")
                    size = headers.pop("Content-Length", None)
                    if size is not None and not re.fullmatch("[0-9]{1,20}", size):
                        raise ValueError()
                    chunked = mime == "application/zip" and path == "/api/server/download" and size is None
                    if chunked:
                        handler.protocol_version = "HTTP/1.1"
                        handler.close_connection = True
                        headers["Transfer-Encoding"] = "chunked"
                        headers["Connection"] = "close"
                        output = ChunkedArchive(handler.wfile)
                    # Never run code supplied by a peer under the local panel's origin.
                    if not chunked and mime not in ("application/json", "application/json; charset=utf-8",
                                    "text/event-stream; charset=utf-8"):
                        if "Content-Disposition" not in headers:
                            headers["Content-Disposition"] = 'attachment; filename="report.html"'
                        mime = "application/octet-stream"
                    handler.headers_for(status, mime, size)
                    for key, value in headers.items():
                        handler.send_header(key, value)
                    handler.end_headers()
                    sent = True
                elif meta["kind"] == "data" and sent:
                    output.write(data)
                    self.socket.send(frame("ack", rid))
                elif meta["kind"] == "end" and sent:
                    if chunked:
                        handler.wfile.write(b"0\r\n\r\n")
                    done = True
                    return
                else:
                    raise ValueError()
        except (ValueError, KeyError, TypeError, OSError, ConnectionClosed, queue.Empty):
            if not sent:
                handler.answer({"error": DISCONNECT}, 502)
            handler.close_connection = True
        finally:
            with self.lock:
                self.pending.pop(rid, None)
            if not done:
                try:
                    self.socket.send(frame("cancel", rid))
                except ConnectionClosed:
                    pass


class Reply:
    def __init__(self, socket, rid):
        self.socket, self.rid = socket, rid
        self.window = threading.BoundedSemaphore(WINDOW)
        self.cancelled = threading.Event()

    def shutdown(self, *_):
        self.cancelled.set()

    def send(self, kind, body=b"", **fields):
        if self.cancelled.is_set():
            raise BrokenPipeError()
        self.socket.send(frame(kind, self.rid, body, **fields))

    def flush(self):
        # send() publishes every frame immediately.
        pass

    def write(self, data):
        for start in range(0, len(data), BLOCK):
            while not self.window.acquire(timeout=1):
                if self.cancelled.is_set():
                    raise BrokenPipeError()
            self.send("data", data[start:start+BLOCK])
        return len(data)


def serve_calls(socket, control, peer, active, grant):
    """Run the same Dispatcher handlers without listening on a second HTTP socket."""
    calls = {}
    updates = node_updates.Receiver(socket,control,peer,active)
    lock = threading.Lock()

    class NodeRequest(control.RequestHandlerClass):
        def __init__(self, meta, body, reply):
            self.node_id = peer
            self.node_grant = grant
            # Older controllers reject response headers outside their original allowlist.
            self.mcp_sessions = meta.get("mcp_sessions") is True
            self.node_active = lambda: active() and not reply.cancelled.is_set()
            self.server = control
            with control.desk.db() as db:
                self.actor=accounts.peer_user(db,peer,grant,meta.get("user"),meta.get("revision"))
            self.command, self.path = meta["method"], meta["path"]
            self.headers = Message()
            self.headers["Host"] = "127.0.0.1:" + str(control.server_port)
            self.headers["Content-Length"] = str(len(body))
            for key, value in validate(meta["headers"], IN_HEADERS).items():
                self.headers[key] = value
            self.rfile, self.wfile = BytesIO(body), reply
            self.connection = reply
            if not allowed(self.command, self.path) or not self.node_active():
                raise ValueError()
            getattr(self, "do_" + self.command)()

        def headers_for(self, status, mime, size=None):
            self.status = status
            self.out = {"Content-Type": mime}
            if size is not None:
                self.out["Content-Length"] = str(size)

        def send_header(self, key, value):
            if key in OUT_HEADERS:
                self.out[key] = value

        def end_headers(self):
            self.wfile.send("headers", status=self.status, headers=self.out)

    def serve(meta, body, reply):
        try:
            NodeRequest(meta, body, reply)
            reply.send("end")
        except Exception:
            try:
                reply.send("error")
            except (ConnectionClosed, OSError):
                pass
        finally:
            with lock:
                calls.pop(reply.rid, None)

    try:
        for packet in socket:
            meta, body = unpack(packet)
            rid = meta["id"]
            if not active():
                return
            if meta["kind"]=="update":
                updates.receive(meta,body)
                continue
            if meta["kind"]=="directory":
                control.desk.accounts.accept_directory(peer,grant,json.loads(body),active)
                socket.send(frame("synced",rid,**node_updates.status(control.desk)))
                continue
            if meta["kind"]=="verified":
                control.desk.accounts.login_reply(socket,meta)
                continue
            with lock:
                if meta["kind"] == "call":
                    if len(calls) >= 24 or rid in calls or len(body) > MAX_BODY:
                        raise ValueError()
                    reply = calls[rid] = Reply(socket, rid)
                    threading.Thread(target=serve, args=(meta, body, reply), daemon=True).start()
                elif meta["kind"] == "ack":
                    if rid in calls:
                        calls[rid].window.release()
                elif meta["kind"] == "cancel":
                    if rid in calls:
                        calls[rid].shutdown()
                else:
                    raise ValueError()
    finally:
        updates.close()
        with lock:
            for reply in calls.values():
                reply.shutdown()
