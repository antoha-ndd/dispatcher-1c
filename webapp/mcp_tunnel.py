"""Outbound SSH connection forwarding relay loopback ports to MCP and the web panel."""
import base64
from contextlib import closing,ExitStack
from dataclasses import dataclass
import io
import ipaddress
import json
import re
import secrets
import socket
import threading
from urllib.parse import urlsplit

from archive_storage import ssh_public_key
from designer_agent import (AgentError, clean_private_key_text, exchange, fingerprint, parse_private_key,
                            ssh_library, validate_fingerprint, verify_fingerprint)
import engine
from ssh_http_relay import TOKEN_FORMAT, validate_url, websocket_stream


LOOPBACK = "127.0.0.1"
DEFAULTS = dict(host="", ssh_port=22, username="", remote_port=8765, fingerprint="",
                method="key", enabled=False, web_enabled=False, web_port=8791, web_auth_required=True,
                transport="ssh", relay_url="")
STATUS = dict(disabled="Туннель выключен.", connecting="Подключение к SSH-серверу…",
              active="Удалённый порт подтверждён сервером SSH.")


def prepare(db):
    db.execute("""CREATE TABLE IF NOT EXISTS mcp_tunnel(
        id INTEGER PRIMARY KEY CHECK(id=1), settings TEXT NOT NULL, password BLOB NOT NULL,
        private_key BLOB NOT NULL, public_key TEXT NOT NULL, panel_secret BLOB NOT NULL DEFAULT X'',
        relay_secret BLOB NOT NULL DEFAULT X'')""")
    columns={row[1] for row in db.execute("PRAGMA table_info(mcp_tunnel)")}
    for name in ("panel_secret","relay_secret"):
        if name not in columns:
            db.execute(f"ALTER TABLE mcp_tunnel ADD COLUMN {name} BLOB NOT NULL DEFAULT X''")
    db.execute("INSERT OR IGNORE INTO mcp_tunnel(id,settings,password,private_key,public_key) VALUES (1,?,?,?,?)",
               (json.dumps(DEFAULTS),b"",b"",""))
    db.execute("""UPDATE mcp_tunnel SET settings=json_remove(settings,'$.public_url')
                  WHERE json_type(settings,'$.public_url') IS NOT NULL""")


def text(data, name, maximum):
    value=data.get(name,DEFAULTS.get(name,""))
    if not isinstance(value,str) or len(value)>maximum or any(ord(char)<32 or ord(char)==127 for char in value):
        raise ValueError(f"Недопустимое значение поля {name}.")
    return value.strip()


def port(data, name):
    value=data.get(name,DEFAULTS[name])
    if type(value) is not int or not 1<=value<=65535:
        raise ValueError("Укажите порт от 1 до 65535.")
    return value


def ssh_host(data):
    value=text(data,"host",255)
    if value.startswith("[") and value.endswith("]"):
        value=value[1:-1]
    if "%" not in value:
        try:
            return str(ipaddress.ip_address(value))
        except ValueError:
            pass
    if not re.fullmatch(r"[a-z0-9](?:[a-z0-9.-]*[a-z0-9])?",value,re.I) or ".." in value:
        raise ValueError("Укажите адрес SSH-сервера без протокола и порта.")
    return value.lower()


def endpoint(data):
    transport=text(data,"transport",8)
    if transport not in ("ssh","http"):
        raise ValueError("Выберите транспорт туннеля.")
    host=ssh_host(data) if transport=="ssh" or text(data,"host",255) else ""
    url=validate_url(text(data,"relay_url",512)) if transport=="http" else ""
    return dict(host=host,ssh_port=port(data,"ssh_port"),transport=transport,relay_url=url)


def connection(settings, relay_secret, opened=None):
    socket_context=None
    if settings["transport"]=="http":
        token=engine.protect(relay_secret,decrypt=True).decode("ascii")
        socket_context=websocket_stream(settings["relay_url"],token)
    return exchange(settings["host"],settings["ssh_port"],opened,socket_context=socket_context)


def config(data):
    method=text(data,"method",16)
    username=text(data,"username",128)
    expected=text(data,"fingerprint",64)
    enabled=data.get("enabled",False)
    web_enabled=data.get("web_enabled",False)
    web_auth_required=data.get("web_auth_required",DEFAULTS["web_auth_required"])
    if not username or method not in ("key","agent","password") or type(enabled) is not bool:
        raise ValueError("Проверьте пользователя и способ входа в SSH.")
    validate_fingerprint(expected)
    settings=dict(**endpoint(data),username=username,method=method,
                fingerprint=expected,remote_port=port(data,"remote_port"),
                enabled=enabled,web_enabled=web_enabled,web_port=port(data,"web_port"),
                web_auth_required=web_auth_required)
    if type(web_enabled) is not bool or type(web_auth_required) is not bool:
        raise ValueError("Проверьте настройку проброса веб-интерфейса.")
    if web_enabled and settings["remote_port"]==settings["web_port"]:
        raise ValueError("Укажите разные удалённые порты для MCP и веб-интерфейса.")
    if method=="agent":
        value=data.get("agent_public_key")
        if isinstance(value,str) and re.match(rb"-----BEGIN (?:[A-Z0-9]+ )*PRIVATE KEY-----",
                                              clean_private_key_text(value.encode("utf-8"))):
            raise ValueError("Это закрытый ключ. Выберите способ входа «Закрытый SSH-ключ».")
        settings["agent_public_key"]=ssh_public_key(value)
    return settings


def origins(remote):
    allowed={f"{host}:{remote}":f"http://{host}:{remote}" for host in (LOOPBACK,"localhost")}
    if remote==80:
        allowed.update({host:f"http://{host}" for host in (LOOPBACK,"localhost")})
    return allowed


def panel_host_allowed(authority,ssh_server):
    # With password protection disabled, a browser must reach the panel through a known DNS name or an IP literal.
    if not re.fullmatch(r"(?:\[[a-f0-9:.]+\]|[a-z0-9.-]+)(?::[0-9]{1,5})?",authority,re.I):
        return False
    try:
        host=urlsplit("//"+authority)
        if host.port == 0:
            return False
    except ValueError:
        return False
    if host.hostname in ("localhost",ssh_server):
        return True
    try:
        ipaddress.ip_address(host.hostname)
    except ValueError:
        return False
    return True


def authenticate(ssh, transport, key, settings, password, private_key):
    verify_fingerprint(key,settings["fingerprint"])
    try:
        if settings["method"]=="key":
            identity,_=parse_private_key(ssh,engine.protect(private_key,decrypt=True))
            transport.auth_publickey(settings["username"],identity)
        elif settings["method"]=="agent":
            _,encoded=settings["agent_public_key"].split()
            public=base64.b64decode(encoded)
            with closing(ssh.Agent()) as agent:
                identity=next((key for key in agent.get_keys() if key.asbytes()==public),None)
                if identity is None:
                    raise ValueError("SSH-агент учётной записи Диспетчера не предоставил ключ для указанного открытого ключа.")
                transport.auth_publickey(settings["username"],identity)
        else:
            transport.auth_password(settings["username"],engine.protect(password,decrypt=True).decode("utf-8"),
                                    fallback=False)
    except (OSError, EOFError, ssh.SSHException) as exc:
        raise ValueError("SSH-сервер отклонил вход. Проверьте пользователя и способ аутентификации.") from exc
    if not transport.is_authenticated():
        raise ValueError("SSH-сервер требует дополнительный способ аутентификации.")
    transport.set_keepalive(20)


def open_port(ssh, transport, remote_port, handle):
    timeout=threading.Timer(10,transport.close)
    timeout.daemon=True
    timeout.start()
    try:
        transport.request_port_forward(LOOPBACK,remote_port,handler=handle)
    except (OSError, EOFError, ssh.SSHException) as exc:
        raise ValueError(f"SSH-сервер не открыл {LOOPBACK}:{remote_port}. "
                         "Проверьте разрешение обратного проброса и занятость порта.") from exc
    finally:
        timeout.cancel()


def bridge(channel, target):
    with channel,socket.create_connection(target,timeout=4) as local:
        local.settimeout(10)
        channel.settimeout(10)

        def copy(source,destination):
            # An MCP call can spend minutes inside the configurator without sending HTTP data.
            while not channel.closed:
                try:
                    data=source.recv(65536)
                except TimeoutError:
                    continue
                if not data:
                    return
                destination.sendall(data)

        def receive():
            try:
                copy(channel,local)
                local.shutdown(socket.SHUT_WR)
            except (OSError,EOFError):
                channel.close()

        incoming=threading.Thread(target=receive,daemon=True)
        incoming.start()
        try:
            copy(local,channel)
        finally:
            channel.close()
            incoming.join()


def forward_to(target):
    slots=threading.BoundedSemaphore(16)

    def accepted(channel,origin,server):
        if not slots.acquire(blocking=False):
            channel.close()
            return

        def run():
            try:
                bridge(channel,target)
            except (OSError,EOFError):
                channel.close()
            finally:
                slots.release()

        threading.Thread(target=run,name="mcp-tunnel-stream",daemon=True).start()

    return accepted


class Changed(Exception):
    pass


@dataclass
class PanelAccess:
    host: str
    authorization: bytes | None


class Tunnel:
    def __init__(self,desk):
        self.desk=desk
        self.lock=threading.RLock()
        self.wake=threading.Event()
        self.revision=0
        self.transport=None
        self.panel_access=None
        self.set_status("disabled")

    def set_status(self,state,message=None):
        self.status=dict(state=state,message=message or STATUS[state])

    def read(self,db):
        row=db.execute("SELECT settings,password,private_key,public_key FROM mcp_tunnel WHERE id=1").fetchone()
        return {**DEFAULTS,**json.loads(row["settings"])},row["password"],row["private_key"],row["public_key"]

    def panel_password(self,db):
        stored=db.execute("SELECT panel_secret FROM mcp_tunnel WHERE id=1").fetchone()[0]
        return engine.protect(stored,decrypt=True).decode("ascii") if stored else ""

    def panel_authorization(self,db,settings):
        if not settings["web_auth_required"]:
            return None
        password=self.panel_password(db)
        if not password:
            raise ValueError("Сохраните настройки веб-интерфейса туннеля.")
        return b"Basic "+base64.b64encode(("panel:"+password).encode("ascii"))

    def snapshot(self):
        with self.lock,self.desk.db() as db:
            settings,password,_,key=self.read(db)
            return dict(settings=settings,has_password=bool(password),public_key=key,status=dict(self.status),
                        has_relay_token=bool(self.stored_relay_secret(db)),
                        web_password=self.panel_password(db) if settings["web_enabled"] and settings["web_auth_required"] else "")

    def stored_relay_secret(self,db):
        return db.execute("SELECT relay_secret FROM mcp_tunnel WHERE id=1").fetchone()[0]

    def relay_secret(self,db,settings,data,old):
        if settings["transport"]!="http":
            return b""
        supplied=text(data,"relay_token",128)
        stored=self.stored_relay_secret(db) if settings["relay_url"]==old["relay_url"] else b""
        if not supplied and stored:
            return stored
        if not TOKEN_FORMAT.fullmatch(supplied):
            raise ValueError("Укажите токен HTTP-шлюза из 43 символов.")
        token=supplied.encode("ascii")
        if stored and secrets.compare_digest(token,engine.protect(stored,decrypt=True)):
            return stored
        return engine.protect(token)

    def credentials(self,settings,data):
        supplied=data.get("password","")
        if not isinstance(supplied,str) or len(supplied)>512 or "\0" in supplied:
            raise ValueError("Некорректный пароль SSH.")
        with self.desk.db() as db:
            old,password,private_key,public=self.read(db)
        if settings["method"]=="agent":
            return b"",private_key,public
        if settings["method"]=="key":
            contents=data.get("private_key","")
            passphrase=data.get("key_passphrase","")
            if not isinstance(contents,str) or len(contents)>16384 or not isinstance(passphrase,str) or len(passphrase)>512:
                raise ValueError("Проверьте закрытый ключ SSH и пароль к нему.")
            if contents.strip():
                key,normalized=parse_private_key(ssh_library(),contents.strip().encode("utf-8"),
                                                 passphrase.encode("utf-8") if passphrase else None)
                public=f"{key.get_name()} {key.get_base64()} Dispatcher1C-MCP"
                return b"",engine.protect(normalized),public
            if not private_key:
                raise ValueError("Вставьте закрытый ключ или создайте ключ диспетчера.")
            return b"",private_key,public
        if supplied:
            return engine.protect(supplied.encode("utf-8")),private_key,public
        identity=("host","ssh_port","username","fingerprint","method")
        if not password or any(old[key]!=settings[key] for key in identity):
            raise ValueError("Укажите пароль SSH для этого подключения.")
        return password,private_key,public

    def save(self,data):
        settings=config(data)
        with self.lock:
            password,private_key,public=self.credentials(settings,data)
            with self.desk.db() as db:
                old,old_password,old_key,_=self.read(db)
                relay_secret=self.relay_secret(db,settings,data,old)
                old_relay_secret=self.stored_relay_secret(db)
                same_credentials=(old_password,old_key,old_relay_secret)==(password,private_key,relay_secret)
                if old==settings and same_credentials:
                    return self.snapshot()
                db.execute("UPDATE mcp_tunnel SET settings=?,password=?,private_key=?,public_key=?,relay_secret=? WHERE id=1",
                           (json.dumps(settings),password,private_key,public,relay_secret))
                if settings["web_enabled"] and settings["web_auth_required"]:
                    db.execute("UPDATE mcp_tunnel SET panel_secret=? WHERE id=1 AND length(panel_secret)=0",
                               (engine.protect(secrets.token_urlsafe(24).encode("ascii")),))
                # Changing only the panel password requirement can keep the HTTP request and the MCP forward alive.
                same_connection=(old | {"web_auth_required":settings["web_auth_required"]})==settings
                access=self.panel_access if same_connection and same_credentials else None
                if access is not None:
                    authorization=self.panel_authorization(db,settings)
            if access is None:
                self.invalidate(settings["enabled"])
            else:
                access.authorization=authorization
            return self.snapshot()

    def disable(self):
        with self.lock:
            with self.desk.db() as db:
                settings,_,_,_=self.read(db)
                settings["enabled"]=False
                db.execute("UPDATE mcp_tunnel SET settings=? WHERE id=1",(json.dumps(settings),))
            self.invalidate(False)
            return self.snapshot()

    def invalidate(self,enabled):
        self.revision+=1
        self.panel_access=None
        self.set_status("connecting" if enabled else "disabled")
        if self.transport:
            self.transport.close()
        self.wake.set()

    def make_key(self):
        with self.lock,self.desk.db() as db:
            _,_,_,public=self.read(db)
            if not public:
                key=ssh_library().RSAKey.generate(3072)
                private=io.StringIO()
                key.write_private_key(private)
                public=f"{key.get_name()} {key.get_base64()} Dispatcher1C-MCP"
                db.execute("UPDATE mcp_tunnel SET private_key=?,public_key=? WHERE id=1",
                           (engine.protect(private.getvalue().encode("ascii")),public))
        return {"public_key":public}

    def inspect_host(self,data):
        settings=endpoint(data)
        with self.lock,self.desk.db() as db:
            old,*_=self.read(db)
            relay_secret=self.relay_secret(db,settings,data,old)
        with connection(settings,relay_secret) as (_,_,key):
            return {"fingerprint":fingerprint(key)}

    def check(self,data):
        settings=config(data)
        with self.lock,self.desk.db() as db:
            old,_,_,_=self.read(db)
            identity=("username","fingerprint","method","agent_public_key")
            route=("host","ssh_port","transport","relay_url")
            ports={settings["remote_port"]}
            if settings["web_enabled"]:
                ports.add(settings["web_port"])
            same_ssh=all(old.get(key)==settings.get(key) for key in identity)
            same_route=all(old[key]==settings[key] for key in route)
            if (self.status["state"]=="active" and not data.get("password") and not data.get("private_key") and
                same_ssh and (same_route or old["transport"]=="http" or settings["transport"]=="http")):
                # The active connection already holds these ports on the verified SSH peer.
                ports.discard(old["remote_port"])
                if old["web_enabled"]:
                    ports.discard(old["web_port"])
                if not ports and same_route and not data.get("relay_token"):
                    return {"message":self.status["message"]}
            password,private_key,_=self.credentials(settings,data)
            relay_secret=self.relay_secret(db,settings,data,old)
        with connection(settings,relay_secret) as (ssh,transport,key):
            authenticate(ssh,transport,key,settings,password,private_key)
            for remote in sorted(ports):
                open_port(ssh,transport,remote,lambda channel,*_:channel.close())
        message=("Вход выполнен. SSH-сервер открыл и освободил пробные порты." if ports
                 else "Вход выполнен. Порты открыты действующим туннелем.")
        return {"message":message}

    def run(self,listener,panel_listener=None):
        delay=2
        while not self.desk.stopping.is_set():
            with self.lock,self.desk.db() as db:
                self.wake.clear()
                revision=self.revision
                settings,password,private_key,_=self.read(db)
                relay_secret=self.stored_relay_secret(db)
                self.set_status("connecting" if settings["enabled"] else "disabled")
            if not settings["enabled"]:
                self.wake.wait()
                delay=2
                continue

            def remember(transport):
                with self.lock:
                    if revision!=self.revision or self.desk.stopping.is_set():
                        raise Changed
                    self.transport=transport

            try:
                with connection(settings,relay_secret,remember) as (ssh,transport,key):
                    authenticate(ssh,transport,key,settings,password,private_key)
                    with ExitStack() as listeners:
                        target=listeners.enter_context(listener(origins(settings["remote_port"])))
                        routes={settings["remote_port"]:forward_to(target)}
                        panel_access=None
                        if settings["web_enabled"]:
                            if panel_listener is None:
                                raise ValueError("Сохраните настройки веб-интерфейса туннеля.")
                            with self.desk.db() as db:
                                host=urlsplit(settings["relay_url"]).hostname if settings["transport"]=="http" else settings["host"]
                                panel_access=PanelAccess(host,self.panel_authorization(db,settings))
                            web=listeners.enter_context(panel_listener(panel_access))
                            routes[settings["web_port"]]=forward_to(web)

                        # Paramiko installs one callback for all forwarded TCP ports on this connection.
                        def dispatch(channel,origin,server):
                            handler=routes.get(server[1])
                            if handler is None:
                                channel.close()
                            else:
                                handler(channel,origin,server)

                        for remote in routes:
                            open_port(ssh,transport,remote,dispatch)
                        with self.lock:
                            if revision!=self.revision:
                                raise Changed
                            self.panel_access=panel_access
                            self.set_status("active","SSH-сервер открыл порты MCP и веб-интерфейса."
                                            if settings["web_enabled"] else None)
                        delay=2
                        while transport.is_active() and not self.wake.wait(1):
                            pass
                raise ValueError("Соединение с SSH-сервером закрыто.")
            except Changed:
                continue
            except (ValueError,OSError,EOFError,AgentError) as exc:
                with self.lock:
                    if revision==self.revision and not self.desk.stopping.is_set():
                        self.set_status("retry",f"{exc} Повтор через {delay} с.")
            finally:
                with self.lock:
                    self.transport=None
                    self.panel_access=None
            if self.wake.wait(delay):
                delay=2
            else:
                delay=min(delay*2,60)

    def close(self):
        with self.lock:
            self.invalidate(False)
