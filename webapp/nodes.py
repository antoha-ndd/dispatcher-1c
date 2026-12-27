"""Direct TLS links with separately negotiated, revocable management rights."""
import base64
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
import hashlib
import ipaddress
import json
import logging
import re
import secrets
import socket
import sqlite3
import ssl
import tempfile
import threading
import time

from cryptography import x509
from cryptography.exceptions import InvalidSignature, UnsupportedAlgorithm
from cryptography.hazmat.primitives import hashes, serialization as enc
from cryptography.hazmat.primitives.asymmetric import ec
from websockets.exceptions import WebSocketException
from websockets.sync.client import connect
from websockets.sync.server import serve

import engine
import mcp_access
import node_rpc
from version import VERSION

TLS_NAME = "dispatcher.invalid"
OPTIONS = dict(compression=None, open_timeout=10, close_timeout=2, ping_interval=15,
               ping_timeout=15, max_size=node_rpc.MAX_FRAME, max_queue=2)
NETWORK_ERRORS = (OSError, EOFError, WebSocketException, TimeoutError, ValueError,
                  KeyError, TypeError, RecursionError, sqlite3.Error, InvalidSignature, UnsupportedAlgorithm)
TTL = 24 * 60 * 60
RESYNC = "dispatcher-resync"
DEFAULT_RECOVERY = dict(enabled=True, initial_delay=1, max_delay=30, max_attempts=0)


def recovery_policy(data):
    enabled, initial = data.get("enabled"), data.get("initial_delay")
    maximum, limit = data.get("max_delay"), data.get("max_attempts")
    if type(enabled) is not bool:
        raise ValueError("Укажите, нужно ли восстанавливать связь автоматически.")
    if type(initial) is not int or type(maximum) is not int or not 1 <= initial <= maximum <= 3600:
        raise ValueError("Укажите паузы от 1 до 3600 секунд. Максимальная пауза не может быть короче первой.")
    if type(limit) is not int or not 0 <= limit <= 1000:
        raise ValueError("Укажите от 0 до 1000 попыток. Ноль означает без ограничения.")
    return dict(enabled=enabled, initial_delay=initial, max_delay=maximum, max_attempts=limit)


@dataclass
class Retry:
    """Only live during an outage. Count scheduled attempts when they start."""
    attempts: int = 0
    due: float | None = None
    next_at: float | None = None

    def schedule(self, policy):
        limit = policy["max_attempts"]
        if not policy["enabled"] or (limit and self.attempts >= limit):
            self.due = self.next_at = None
            return
        # Bound the exponent even for an unlimited series. 2**12 exceeds 3600 s.
        delay = min(policy["initial_delay"] * 2 ** min(self.attempts, 12), policy["max_delay"])
        self.due = time.monotonic() + delay
        self.next_at = time.time() + delay


def prepare(db):
    db.execute("""CREATE TABLE IF NOT EXISTS node_settings(
        id INTEGER PRIMARY KEY CHECK(id=1), name TEXT, address TEXT, port INTEGER,
        enabled INTEGER, certificate BLOB, private BLOB)""")
    # v1 paired transport and administration. Never migrate these grants.
    db.execute("DROP TABLE IF EXISTS node_peers")
    db.execute("CREATE TABLE IF NOT EXISTS node_links(id TEXT PRIMARY KEY, payload TEXT NOT NULL)")


def issue():
    key = ec.generate_private_key(ec.SECP256R1())
    name = x509.Name([x509.NameAttribute(x509.NameOID.COMMON_NAME, secrets.token_hex(16))])
    now = datetime.now(timezone.utc)
    cert = (x509.CertificateBuilder().subject_name(name).issuer_name(name)
            .serial_number(x509.random_serial_number()).public_key(key.public_key())
            .not_valid_before(now - timedelta(days=1)).not_valid_after(now + timedelta(days=3650))
            .add_extension(x509.SubjectAlternativeName([x509.DNSName(TLS_NAME)]), critical=False)
            .add_extension(x509.BasicConstraints(ca=False, path_length=None), critical=True)
            .sign(key, hashes.SHA256()))
    raw = key.private_bytes(enc.Encoding.DER, enc.PrivateFormat.PKCS8, enc.NoEncryption())
    return cert.public_bytes(enc.Encoding.DER), engine.protect(raw)


def fingerprint(der):
    return hashlib.sha256(der).hexdigest()


def encode(data):
    return base64.urlsafe_b64encode(data).decode()


def decode(value):
    return base64.b64decode(value, altchars=b"-_", validate=True)


def certificate(value):
    der = decode(value)
    cert = x509.load_der_x509_certificate(der)
    key = cert.public_key()
    if (len(der) > 1024 or not isinstance(key, ec.EllipticCurvePublicKey)
            or not isinstance(key.curve, ec.SECP256R1) or cert.issuer != cert.subject):
        raise ValueError("Недопустимый сертификат ноды.")
    cert.verify_directly_issued_by(cert)
    return der


def checked_name(value):
    if not isinstance(value, str) or not re.fullmatch(r"[\w .()\-]{1,60}", value.strip()):
        raise ValueError("Введите имя диспетчера до 60 символов без специальных знаков.")
    return value.strip()


def endpoint(host, port):
    if (not isinstance(host, str) or len(host) > 253
            or not all(re.fullmatch(r"[a-zA-Z0-9_-]{1,63}", part) for part in host.split("."))
            or type(port) is not int or not 1 <= port <= 65535):
        raise ValueError("Укажите IP или DNS-имя и порт от 1 до 65535.")
    return f"wss://{host}:{port}/nodes/v2"


def peer_der(ws):
    try:
        return ws.socket.getpeercert(binary_form=True)
    except AttributeError:
        # The WebSocket reader can close the TLS socket during admission.
        raise ConnectionAbortedError("Соединение закрыто во время проверки сертификата.") from None


def message(ws, **fields):
    ws.send(json.dumps(fields))


def receive(ws):
    packet = ws.recv(timeout=8)
    if not isinstance(packet, str) or len(packet) > 4096:
        raise ValueError()
    data = json.loads(packet)
    if not isinstance(data, dict):
        raise ValueError()
    return data


class Nodes:
    def __init__(self, desk):
        self.desk = desk
        self.lock = threading.RLock()
        self.connected = {}
        self.controllers = {}
        self.dialing = set()
        self.retries = {}
        self.listener = self.control = None
        self.offers = {}
        self.failure = ""
        self.closed = False
        with desk.db() as db:
            row = db.execute("SELECT * FROM node_settings").fetchone()
            if not row:
                der, key = issue()
                db.execute("INSERT INTO node_settings VALUES(1,?,?,8793,0,?,?)",
                           (socket.gethostname()[:60], "0.0.0.0", der, key))
                row = db.execute("SELECT * FROM node_settings").fetchone()
            self.settings = dict(row)
            self.peers = {r["id"]:json.loads(r["payload"]) for r in db.execute("SELECT * FROM node_links")}
            db.execute("DELETE FROM peer_users")
            if not db.execute("SELECT 1 FROM panel_users LIMIT 1").fetchone():
                for peer in self.peers.values():
                    if peer["grant"] or peer["granted"] or peer["offer"] or peer["ask"]:
                        self.clear_control(peer)
                        db.execute("UPDATE node_links SET payload=? WHERE id=?",(json.dumps(peer),peer["id"]))
                db.execute("UPDATE mcp_tokens SET revoked=CURRENT_TIMESTAMP WHERE revoked IS NULL AND node_peer<>''")
        self.id = fingerprint(self.settings["certificate"])

    def context(self, remote=None, *, pairing=False):
        ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT if remote else ssl.PROTOCOL_TLS_SERVER)
        ctx.minimum_version = ssl.TLSVersion.TLSv1_3
        if remote:
            # Pin the exact leaf for every connection.
            ctx.load_verify_locations(cadata=remote)
        else:
            # The first enrollment message carries a public certificate only.
            ctx.verify_mode = ssl.CERT_OPTIONAL
            ctx.verify_flags |= ssl.VERIFY_X509_PARTIAL_CHAIN
            ctx.num_tickets = 0
            for peer in self.peers.values():
                if not peer["host"] and peer["state"] != "blocked":
                    ctx.load_verify_locations(cadata=decode(peer["certificate"]))
        if not pairing:
            raw = engine.protect(self.settings["private"], decrypt=True)
            key = enc.load_der_private_key(raw, password=None)
            password = secrets.token_bytes(32).hex().encode()
            with tempfile.TemporaryDirectory() as folder:
                with tempfile.NamedTemporaryFile(dir=folder, delete=False) as temp:
                    temp.write(key.private_bytes(enc.Encoding.PEM, enc.PrivateFormat.PKCS8,
                                                 enc.BestAvailableEncryption(password)))
                    temp.write(ssl.DER_cert_to_PEM_cert(self.settings["certificate"]).encode())
                ctx.load_cert_chain(temp.name, password=password)
        return ctx

    def start(self, control):
        with self.lock:
            self.control = control
            if self.settings["enabled"] and not self.closed and not self.listener:
                try:
                    self.listen()
                except NETWORK_ERRORS:
                    self.failure = "Не удалось запустить приём. Проверьте адрес, порт и учётную запись службы."
        while not self.desk.stopping.wait(.5):
            with self.lock:
                if self.closed:
                    return
                for peer in list(self.peers.values()):
                    self.expire(peer)
                    key = peer["id"]
                    if (self.peers.get(key) is not peer or not peer["host"]
                            or peer["state"] not in ("pending","linked","closing")
                            or key in self.dialing or self.blocked(peer["ip"])):
                        continue
                    retry = self.retries.get(key)
                    if retry:
                        if retry.due is None or retry.due > time.monotonic():
                            continue
                        retry.attempts += 1
                    self.dialing.add(key)
                    threading.Thread(target=self.dial, args=(peer,), daemon=True).start()

    def listen(self):
        ctx = self.context()
        sock = socket.socket()
        try:
            sock.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
            sock.bind((self.settings["address"], self.settings["port"]))
            sock.listen(32)
            listener = serve(self.incoming, sock=sock, ssl=ctx, origins=[None], **OPTIONS)
        except Exception:
            sock.close()
            raise
        # Bound unauthenticated handshakes as well as active peers.
        slots = threading.BoundedSemaphore(144)
        accept = listener.handler

        def limited(client, address):
            if self.blocked(address[0]) or not slots.acquire(blocking=False):
                client.close()
                return
            try:
                accept(client, address)
            finally:
                slots.release()

        listener.handler = limited
        self.listener, self.tls = listener, ctx
        threading.Thread(target=listener.serve_forever, daemon=True).start()

    def disconnect(self, identifier, *, resync=False):
        self.controllers.pop(identifier, None)
        ws = self.connected.pop(identifier, None)
        if ws:
            if self.peers[identifier]["grant"]:
                self.desk.accounts.drop_peer(identifier)
                self.desk.server_panel.close_peer(identifier)
                self.desk.os_management.cancel_peer(identifier)
            # A role change requires a fresh handshake even with automatic retries off.
            threading.Thread(target=ws.close, kwargs={"reason":RESYNC if resync else ""}, daemon=True).start()

    def stop_listening(self):
        self.offers.clear()
        if self.listener:
            self.listener.shutdown()
            self.listener = None
        for key in list(self.connected):
            if not self.peers[key]["host"]:
                self.disconnect(key)

    def close(self):
        with self.lock:
            self.closed = True
            self.stop_listening()
            for key in list(self.connected):
                self.disconnect(key)

    def save(self, data):
        name = checked_name(data.get("name"))
        address = str(ipaddress.IPv4Address(str(data.get("address", ""))))
        port = data.get("port")
        endpoint(address, port)
        enabled = data.get("enabled") is True
        if enabled and self.control and self.control.server_port == port:
            raise ValueError("Выберите отдельный порт для входящих соединений.")
        previous = self.settings.copy()
        changed = (port, address) != (previous["port"], previous["address"])
        if changed or not enabled:
            self.stop_listening()
        self.settings.update(name=name, address=address, port=port, enabled=enabled)
        try:
            if enabled and not self.listener:
                self.listen()
            with self.desk.db() as db:
                db.execute("UPDATE node_settings SET name=?, address=?, port=?, enabled=?",
                           (name, address, port, enabled))
            self.failure = ""
        except (OSError, sqlite3.Error, ValueError):
            self.stop_listening()
            self.settings = previous
            if previous["enabled"]:
                try:
                    self.listen()
                except NETWORK_ERRORS:
                    self.failure = "Не удалось восстановить приём соединений."
            raise ValueError("Не удалось включить приём. Проверьте IP, порт и права доступа.") from None

    def blocked(self, ip):
        return any(p["state"] == "blocked" and p["ip"] == ip for p in tuple(self.peers.values()))

    def persist(self, peer, *, revoke=False):
        with self.desk.db() as db:
            if revoke:
                db.execute("DELETE FROM peer_users WHERE peer=?",(peer["id"],))
                for row in list(db.execute("SELECT id FROM mcp_tokens WHERE node_peer=? AND revoked IS NULL",
                                           (peer["id"],))):
                    mcp_access.revoke(db, row[0])
            db.execute("INSERT OR REPLACE INTO node_links VALUES(?,?)",
                       (peer["id"], json.dumps(peer)))
        self.peers[peer["id"]] = peer
        if revoke:
            self.desk.accounts.drop_peer(peer["id"])
            self.desk.server_panel.close_peer(peer["id"])
            self.desk.os_management.cancel_peer(peer["id"])
            self.desk.wake.set()

    def add(self, name, der, pairing, ip, host="", port=0):
        key = fingerprint(der)
        old = self.peers.get(key)
        if (self.closed or key == self.id or self.blocked(ip)
                or old and old["state"] not in ("closed", "rejected", "closing")
                or not old and sum(p["state"] not in ("closed","rejected") for p in self.peers.values()) >= 128):
            raise ValueError("Нельзя добавить этот диспетчер. Проверьте список связей.")
        peer = dict(id=key, name=name, certificate=encode(der), host=host, port=port, ip=ip,
                    pairing=pairing, state="pending", expires=int(time.time()) + TTL,
                    ask="", ask_until=0, offer="", offer_until=0, grant="", granted="", denied="")
        self.persist(peer)
        self.retries.pop(key, None)
        return peer

    def expire(self, peer):
        now = time.time()
        if peer["expires"] and peer["expires"] <= now:
            if peer["state"] in ("closed", "rejected"):
                with self.desk.db() as db:
                    db.execute("DELETE FROM node_links WHERE id=?", (peer["id"],))
                del self.peers[peer["id"]]
                self.retries.pop(peer["id"], None)
            else:
                self.end_link(peer, "closed")
            return
        if ((peer["ask_until"] and peer["ask_until"] <= now)
                or (peer["offer_until"] and peer["offer_until"] <= now)):
            self.end_control(peer)

    @staticmethod
    def clear_control(peer):
        if peer["offer"]:
            peer["denied"] = peer["offer"]
        peer.update(ask="", ask_until=0, offer="", offer_until=0, grant="", granted="")

    def end_control(self, peer):
        self.disconnect(peer["id"], resync=True)
        self.clear_control(peer)
        self.persist(peer, revoke=True)

    def end_link(self, peer, state):
        # Keep a deletion notice until the next authenticated contact, even
        # if the other endpoint stays offline longer than the request TTL.
        pending_notice = state == "closing" or (state == "closed" and not peer["host"]
                                                and peer["state"] in ("linked", "blocked"))
        peer.update(state=state, expires=0 if pending_notice or state == "blocked" else int(time.time()) + TTL)
        self.retries.pop(peer["id"], None)
        self.end_control(peer)

    def code(self, peer):
        value = "".join(sorted((self.id, peer["id"]))) + peer["pairing"]
        return fingerprint(value.encode())[:12].upper()

    def recovery_status(self, peer):
        if not peer["host"] or peer["state"] != "linked":
            return None
        key = peer["id"]
        policy = peer.get("recovery", DEFAULT_RECOVERY)
        retry = self.retries.get(key)
        if key in self.connected:
            status = "online"
        elif not retry or key in self.dialing:
            status = "connecting"
        elif retry.due is not None:
            status = "waiting"
        else:
            status = "exhausted" if policy["enabled"] else "manual"
        return dict(policy, status=status, attempts=retry.attempts if retry else 0,
                    next_at=retry.next_at if status == "waiting" else None)

    def save_recovery(self, peer, data):
        policy = recovery_policy(data)
        previous = peer.get("recovery", DEFAULT_RECOVERY)
        if policy == previous:
            return
        peer["recovery"] = policy
        try:
            self.persist(peer)
        except sqlite3.Error:
            peer["recovery"] = previous
            raise
        key = peer["id"]
        if key in self.retries:
            self.retries[key] = Retry()
            self.retries[key].schedule(policy)

    def snapshot(self):
        with self.lock:
            rows = []
            for key, peer in self.peers.items():
                if peer["state"] in ("closed", "closing"):
                    continue
                controller=self.controllers.get(key)
                rows.append(dict(version=peer.get("version",""),auto_update=peer.get("auto_update",True),
                    update_note=controller.updates.note if controller else "",id=key, name=peer["name"], host=peer["host"], port=peer["port"],
                    ip=peer["ip"], outgoing=bool(peer["host"]), state=peer["state"],
                    online=key in self.connected, code=self.code(peer), expires=peer["expires"],
                    managing=bool(peer["granted"]), managed=bool(peer["grant"]),
                    requested=bool(peer["ask"] and not peer["granted"]),
                    incoming=bool(peer["offer"] and not peer["grant"]),
                    request=peer["offer"] or peer["ask"],
                    deadline=peer["offer_until"] or peer["ask_until"],
                    blocked_ip=self.blocked(peer["ip"]), recovery=self.recovery_status(peer),
                    error="Нет связи. Проверьте адрес, сертификат и доступ на другом сервере."
                    if key in self.retries else ""))
            return dict(id=self.id, version=VERSION,name=self.settings["name"], enabled=bool(self.settings["enabled"]),
                        address=self.settings["address"], port=self.settings["port"], error=self.failure,
                        listening=bool(self.listener), peers=rows)

    def action(self, action, data):
        if action == "join":
            return self.join(data)
        with self.lock:
            if action == "save":
                self.save(data)
                return self.snapshot()
            peer = self.peers.get(str(data.get("id")))
            if peer:
                self.expire(peer)
            if (not peer or self.peers.get(peer["id"]) is not peer
                    or data.get("code") != self.code(peer) or peer["state"] in ("closed", "closing")):
                raise ValueError("Заявка устарела. Обновите список связей.")
            key = peer["id"]
            state = peer["state"]
            if action in ("recovery", "reconnect"):
                if state != "linked" or not peer["host"] or self.blocked(peer["ip"]) or self.closed:
                    raise ValueError("Восстановление настраивается на стороне исходящей связи.")
                if action == "reconnect":
                    if key in self.connected or key in self.dialing or key not in self.retries:
                        raise ValueError("Подключение уже установлено или выполняется.")
                    self.retries.pop(key)
                else:
                    self.save_recovery(peer, data)
                return self.snapshot()
            if action in ("auto-update","retry-update") and state=="linked":
                if action=="auto-update":
                    peer["auto_update"]=data.get("enabled") is True
                    self.persist(peer)
                controller=self.controllers.get(key)
                if controller:
                    controller.updates.wake.set()
                return self.snapshot()
            if state == "blocked":
                if action != "unblock":
                    raise ValueError("Сначала снимите блокировку.")
                self.end_link(peer, "closing" if peer["host"] else "closed")
                if self.listener and not peer["host"]:
                    self.tls.load_verify_locations(cadata=decode(peer["certificate"]))
            elif action == "block":
                self.end_link(peer, "blocked")
                for other in list(self.peers.values()):
                    if other is not peer and other["ip"] == peer["ip"] and other["state"] in ("pending","linked"):
                        self.end_link(other, "closing" if other["host"] else "closed")
                self.offers.clear()
            elif action == "remove":
                self.end_link(peer, "closing" if peer["host"] and state != "rejected" else "closed")
            elif action in ("accept", "reject") and state == "pending" and not peer["host"]:
                if action == "accept":
                    peer.update(state="linked", expires=0)
                    self.persist(peer)
                    self.disconnect(key, resync=True)
                else:
                    self.end_link(peer, "rejected")
            elif state == "linked":
                if action in ("request","allow") and not peer.get("version"):
                    raise ValueError("Обновите оба диспетчера до версии 1.6.57 или новее.")
                if action == "request" and not (peer["offer"] or peer["ask"]) and key in self.connected:
                    peer.update(ask=secrets.token_hex(16), ask_until=int(time.time()) + TTL)
                elif not data.get("request") or data["request"] != (peer["offer"] or peer["ask"]):
                    raise ValueError("Состояние управления изменилось. Обновите список.")
                elif action == "allow" and peer["offer"] and not peer["grant"]:
                    peer.update(grant=peer["offer"], offer_until=0)
                elif action == "end":
                    self.end_control(peer)
                    return self.snapshot()
                else:
                    raise ValueError("Действие недоступно.")
                self.persist(peer)
                self.disconnect(key, resync=True)
            else:
                raise ValueError("Действие недоступно.")
            return self.snapshot()

    def join(self, data):
        host, port = str(data.get("host", "")).strip(), data.get("port")
        url = endpoint(host, port)
        stage = "адрес"
        try:
            # Bootstrap only. Pin the discovered leaf before exchanging any application data.
            address = socket.gethostbyname(host)
            with self.lock:
                if self.blocked(address):
                    raise ValueError()
            # Discover the self-signed public key anonymously. The administrator
            # verifies both endpoints out of band using the pairing code.
            bootstrap = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
            bootstrap.minimum_version = ssl.TLSVersion.TLSv1_3
            bootstrap.check_hostname = False
            bootstrap.verify_mode = ssl.CERT_NONE
            stage = "сертификат"
            with connect(url, ssl=bootstrap, proxy=None, **OPTIONS) as ws:
                der = certificate(encode(peer_der(ws)))
            key = fingerprint(der)
            with self.lock:
                if key == self.id or self.peers.get(key, {}).get("state") in ("linked","pending","blocked"):
                    raise ValueError()
            stage = "регистрация"
            with self.open(url, der, pairing=True) as ws:
                message(ws, enroll=encode(self.settings["certificate"]))
                pairing = receive(ws)["pairing"]
                if not re.fullmatch("[a-f0-9]{32}", pairing):
                    raise ValueError()
            # The receiver creates a visible request only after proof of the client's private key.
            stage = "подтверждение заявки"
            with self.open(url, der) as ws:
                # The peer may close immediately after its reply, before
                # receive() returns control to this thread.
                ip = ws.remote_address[0]
                message(ws, submit=pairing, name=self.settings["name"])
                reply = receive(ws)
                if reply.get("submitted") != pairing:
                    raise ValueError()
            stage = "сохранение"
            with self.lock:
                self.add(checked_name(reply["name"]), der, pairing, ip, host, port)
        except NETWORK_ERRORS as exc:
            logging.getLogger(__name__).warning("Связь, этап %s — %s (код %s)",
                                                stage, type(exc).__name__, getattr(exc, "errno", None))
            raise ValueError("Запрос связи не отправлен. Проверьте адрес, порт, блокировки и версию Диспетчера.") from None
        return self.snapshot()

    def open(self, url, der, pairing=False):
        ws = connect(url, ssl=self.context(der, pairing=pairing), server_hostname=TLS_NAME,
                     proxy=None, **OPTIONS)
        if peer_der(ws) != der or self.blocked(ws.remote_address[0]):
            ws.close()
            raise ValueError()
        return ws

    def enroll(self, request, ip):
        now = time.monotonic()
        self.offers = {k:v for k,v in self.offers.items() if v[1] > now}
        if len(self.offers) >= 64 or sum(v[0] == ip for v in self.offers.values()) >= 8:
            raise ValueError()
        der = certificate(request["enroll"])
        key = fingerprint(der)
        if key == self.id or self.peers.get(key, {}).get("state") in ("blocked", "linked", "pending"):
            raise ValueError()
        pairing = secrets.token_hex(16)
        self.offers[pairing] = (ip, now + 45, key)
        self.tls.load_verify_locations(cadata=der)
        return dict(pairing=pairing)

    def describe(self, peer):
        return dict(name=self.settings["name"], pairing=peer["pairing"], state=peer["state"],
                    version=VERSION,
                    ask=peer["ask"], until=peer["ask_until"], grant=peer["grant"], denied=peer["denied"])

    def sync(self, peer, request, ip):
        # Each endpoint owns its own request and the permission it gives. A remote
        # assertion can never create a local grant. B arbitrates simultaneous requests.
        if self.blocked(ip) or self.closed or request["pairing"] != peer["pairing"]:
            raise ValueError()
        before = peer.copy()
        local, remote = peer["state"], request["state"]
        if local in ("closed", "rejected", "blocked"):
            return
        if remote in ("closed", "closing", "rejected") or local == "closing":
            self.end_link(peer, "rejected" if remote == "rejected" else "closed")
            return
        if remote not in ("linked","pending"):
            raise ValueError()
        name = checked_name(request["name"])
        ask, until = request["ask"], request["until"]
        for field in ("ask","grant","denied"):
            if not isinstance(request[field], str) or not re.fullmatch(r"(?:[a-f0-9]{32})?", request[field]):
                raise ValueError()
        if type(until) is not int or until < 0:
            raise ValueError()
        version=request.get("version","")
        if not isinstance(version,str) or not re.fullmatch(r"(?:[0-9]{1,6}\.[0-9]{1,6}\.[0-9]{1,6})?",version):
            raise ValueError()
        peer.update(ip=ip, name=name,version=version)
        if peer["host"] and remote == "linked":
            peer.update(state="linked", expires=0)
        if not version:
            self.clear_control(peer)
        elif peer["state"] == "linked":
            if peer["ask"] and (request["denied"] == peer["ask"]
                                or peer["granted"] and request["grant"] != peer["ask"]):
                peer.update(ask="", ask_until=0, granted="")
            if peer["offer"] != ask:
                peer.update(offer="", offer_until=0, grant="")
            if ask and peer["denied"] != ask and (not until or until > time.time()):
                if peer["ask"] and not peer["host"]:
                    peer["denied"] = ask
                else:
                    if peer["ask"]:
                        peer.update(ask="", ask_until=0, granted="")
                    if not peer["offer"]:
                        deadline = int(time.time()) + TTL
                        peer.update(offer=ask, offer_until=min(until or deadline, deadline))
            if peer["ask"] and request["grant"] == peer["ask"]:
                peer.update(granted=peer["ask"], ask_until=0)
        if before != peer:
            self.persist(peer, revoke=bool(before["grant"] and not peer["grant"]))

    def register(self, peer, ws):
        key = peer["id"]
        self.connected[key] = ws
        self.retries.pop(key, None)
        if peer["granted"]:
            self.controllers[key] = node_rpc.Controller(ws,self.desk,key)
        return self.controllers.get(key), peer["grant"]

    def run_channel(self, ws, key, controller, grant):
        if controller:
            controller.run()
        elif grant:
            node_rpc.serve_calls(ws, self.control, key, lambda: self.connected.get(key) is ws
                                 and self.peers[key]["grant"] == grant, grant)
        else:
            # An idle connection carries only WebSocket keepalives. A change of
            # permissions closes the old stream before negotiating the next role.
            ws.recv()

    def cleanup(self, key, ws):
        with self.lock:
            if ws is not None and key and self.connected.get(key) is ws:
                self.connected.pop(key, None)
                if self.peers[key]["grant"]:
                    self.desk.accounts.drop_peer(key)
                    self.desk.server_panel.close_peer(key)
                    self.desk.os_management.cancel_peer(key)
                self.controllers.pop(key, None)

    def incoming(self, ws):
        key = None
        try:
            if ws.request.path != "/nodes/v2":
                return
            ip = ws.remote_address[0]
            der = peer_der(ws)
            try:
                request = receive(ws)
            except WebSocketException:
                return
            with self.lock:
                if not self.listener or self.closed or ws.socket.context is not self.tls or self.blocked(ip):
                    return
                if not der:
                    message(ws, **self.enroll(request, ip))
                    return
                key = fingerprint(der)
                if "submit" in request:
                    pairing = request["submit"]
                    addr, expiry, expected = self.offers.pop(pairing)
                    if expected != key or addr != ip or expiry <= time.monotonic():
                        return
                    self.add(checked_name(request["name"]), der, pairing, ip)
                    message(ws, submitted=pairing, name=self.settings["name"])
                    return
                peer = self.peers[key]
                if peer["host"] or key in self.connected or self.blocked(ip):
                    return
                self.expire(peer)
                self.sync(peer, request, ip)
                response = self.describe(peer)
                if peer["state"] not in ("pending","linked"):
                    message(ws, **response)
                    if peer["state"] == "closed" and not peer["expires"]:
                        peer["expires"] = int(time.time()) + TTL
                        self.persist(peer)
                    return
                message(ws, **response)
                role = self.register(peer, ws)
            self.run_channel(ws, key, *role)
        except NETWORK_ERRORS:
            pass
        finally:
            self.cleanup(key, ws)

    def dial(self, peer):
        key = peer["id"]
        ws = sent = None
        registered = False
        try:
            with self.lock:
                if (self.closed or self.desk.stopping.is_set() or self.peers.get(key) is not peer
                        or peer["state"] not in ("pending","linked","closing") or self.blocked(peer["ip"])):
                    return
                sent = self.describe(peer)
            url = endpoint(peer["host"], peer["port"])
            if self.blocked(socket.gethostbyname(peer["host"])):
                raise ValueError()
            with self.open(url, decode(peer["certificate"])) as ws:
                ip = ws.remote_address[0]
                message(ws, **sent)
                request = receive(ws)
                with self.lock:
                    if self.peers.get(key) is not peer or sent != self.describe(peer):
                        return
                    self.expire(peer)
                    self.sync(peer, request, ip)
                    if peer["state"] not in ("pending","linked"):
                        return
                    role = self.register(peer, ws)
                    registered = True
                self.run_channel(ws, key, *role)
        except NETWORK_ERRORS:
            pass
        finally:
            with self.lock:
                self.dialing.discard(key)
                # Both a normal close and a network exception can end an RPC stream.
                # Only a planned role change or stale handshake skips the outage policy.
                if registered:
                    lost = self.connected.get(key) is ws and ws.close_reason != RESYNC
                else:
                    lost = sent is not None and sent == self.describe(peer)
                self.cleanup(key, ws)
                if (lost and not self.closed and self.peers.get(key) is peer
                        and peer["state"] in ("pending", "linked", "closing")):
                    # Enrollment and deletion notices must not depend on a link's retry limit.
                    policy = peer.get("recovery", DEFAULT_RECOVERY) if peer["state"] == "linked" else DEFAULT_RECOVERY
                    self.retries.setdefault(key, Retry()).schedule(policy)

    def forward(self, handler):
        match = re.fullmatch(r"/nodes/([a-f0-9]{64})(/.*)", handler.path)
        with self.lock:
            controller = match and self.controllers.get(match[1])
        if not controller:
            return handler.answer({"error":"Нет связи с выбранным диспетчером или нет права управления."}, 503)
        return controller.forward(handler, match[2])
