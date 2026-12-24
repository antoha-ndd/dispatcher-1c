"""Local Designer agent process and its authenticated command channel."""
import base64
from contextlib import contextmanager, ExitStack
import ctypes
from ctypes import wintypes
import hashlib
import hmac
import io
import json
import os
from pathlib import Path
import re
import socket
import subprocess
import time

import engine
import work_cleanup


PROMPT = b"designer> "
MAX_OUTPUT = 2 * 1024 * 1024


class AgentError(ValueError):
    pass


class AgentClosed(AgentError):
    """The operation lost its channel before Designer reported its result."""


class BasicLimits(ctypes.Structure):
    _fields_ = [
        ("process_time", ctypes.c_int64), ("job_time", ctypes.c_int64),
        ("flags", wintypes.DWORD), ("min_working_set", ctypes.c_size_t),
        ("max_working_set", ctypes.c_size_t), ("active_processes", wintypes.DWORD),
        ("affinity", ctypes.c_size_t), ("priority", wintypes.DWORD),
        ("scheduling", wintypes.DWORD),
    ]


class ExtendedLimits(ctypes.Structure):
    _fields_ = [
        ("basic", BasicLimits), ("io", ctypes.c_uint64 * 6),
        ("process_memory", ctypes.c_size_t), ("job_memory", ctypes.c_size_t),
        ("peak_process_memory", ctypes.c_size_t), ("peak_job_memory", ctypes.c_size_t),
    ]


def attached_job(process):
    """Let Windows terminate Designer if the dispatcher process disappears."""
    api = ctypes.WinDLL("kernel32", use_last_error=True)
    api.CreateJobObjectW.argtypes = [ctypes.c_void_p, wintypes.LPCWSTR]
    api.CreateJobObjectW.restype = wintypes.HANDLE
    api.SetInformationJobObject.argtypes = [wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p, wintypes.DWORD]
    api.AssignProcessToJobObject.argtypes = [wintypes.HANDLE, wintypes.HANDLE]
    api.CloseHandle.argtypes = [wintypes.HANDLE]
    job = api.CreateJobObjectW(None, None)
    if not job:
        raise ctypes.WinError(ctypes.get_last_error())
    limits = ExtendedLimits()
    limits.basic.flags = 0x2000  # JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
    if not (api.SetInformationJobObject(job, 9, ctypes.byref(limits), ctypes.sizeof(limits))
            and api.AssignProcessToJobObject(job, wintypes.HANDLE(int(process._handle)))):
        error = ctypes.get_last_error()
        api.CloseHandle(job)
        raise ctypes.WinError(error)
    return lambda: api.CloseHandle(job)


def ssh_library():
    try:
        import paramiko
    except ImportError as exc:
        raise AgentError("Установите зависимости агента из agent-requirements.txt или запустите ZIP-выпуск.") from exc
    if paramiko.__version__.split(".", 1)[0] != "4":
        raise AgentError("Для SSH агента 1С требуется Paramiko 4 из agent-requirements.txt.")
    return paramiko


def fingerprint(key):
    digest=base64.b64encode(hashlib.sha256(key.asbytes()).digest()).decode("ascii").rstrip("=")
    return "SHA256:"+digest


def validate_fingerprint(value):
    if not re.fullmatch(r"SHA256:[A-Za-z0-9+/]{43}",value):
        raise ValueError("Укажите проверенный отпечаток ключа SSH-сервера в формате SHA256.")
    return value


def verify_fingerprint(key,expected):
    actual=fingerprint(key)
    if not hmac.compare_digest(actual,expected):
        raise ValueError("Ключ SSH-сервера изменился или не совпадает. Получен "+actual+".")


@contextmanager
def exchange(host, ssh_port, opened=None, *, socket_context=None):
    ssh=ssh_library()
    with ExitStack() as stack:
        if socket_context is None:
            try:
                sock=stack.enter_context(socket.create_connection((host,ssh_port),timeout=7))
            except OSError as exc:
                raise ValueError("SSH-сервер недоступен. Проверьте адрес и порт.") from exc
            sock.setsockopt(socket.SOL_SOCKET,socket.SO_KEEPALIVE,1)
            if hasattr(socket,"SIO_KEEPALIVE_VALS"):
                sock.ioctl(socket.SIO_KEEPALIVE_VALS,(1,30000,5000))
        else:
            sock=stack.enter_context(socket_context)
        with ssh.Transport(sock) as transport:
            if opened:
                opened(transport)
            transport.banner_timeout=7
            transport.auth_timeout=8
            try:
                transport.start_client(timeout=9)
                key=transport.get_remote_server_key()
            except (OSError, EOFError, ssh.SSHException) as exc:
                raise ValueError("SSH-сервер не завершил обмен ключами.") from exc
            yield ssh,transport,key


def clean_private_key_text(contents):
    return b"\n".join(line.strip().strip(b"\\").strip()
                       for line in contents.strip().removeprefix(b"\xef\xbb\xbf").splitlines())


def parse_private_key(ssh, contents, passphrase=None):
    from cryptography.exceptions import UnsupportedAlgorithm
    from cryptography.hazmat.primitives import serialization
    from cryptography.hazmat.primitives.asymmetric import ec, ed25519, rsa

    contents=clean_private_key_text(contents)
    loader=(serialization.load_ssh_private_key if contents.startswith(b"-----BEGIN OPENSSH PRIVATE KEY-----")
            else serialization.load_pem_private_key)
    try:
        key=loader(contents,passphrase)
        key_type=next((kind for algorithm,kind in (
            (rsa.RSAPrivateKey,ssh.RSAKey),(ec.EllipticCurvePrivateKey,ssh.ECDSAKey),
            (ed25519.Ed25519PrivateKey,ssh.Ed25519Key)) if isinstance(key,algorithm)),None)
        if key_type is None:
            raise ValueError("Unsupported key type")
        normalized=key.private_bytes(serialization.Encoding.PEM,serialization.PrivateFormat.OpenSSH,
                                     serialization.NoEncryption())
        return key_type.from_private_key(io.StringIO(normalized.decode("ascii"))),normalized
    except (ValueError,TypeError,UnsupportedAlgorithm,ssh.SSHException):
        raise ValueError("Проверьте закрытый ключ SSH и пароль к нему. Поддерживаются RSA, Ed25519 и ECDSA.") from None


def available_port():
    with socket.socket() as sock:
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


class DesignerAgent:
    def __init__(self, base_id, base, platform, workdir, owner):
        self.base_id = base_id
        self.base = base
        self.platform = platform
        self.workdir = workdir
        self.owner = owner
        self.port = None
        self.process = None
        self.close_job = None
        self.resources = ExitStack()
        self.client = None
        self.channel = None
        self.connected = False
        self.key = None
        self.last_used = time.monotonic()

    @property
    def files(self):
        return self.workdir / "0"

    @property
    def alive(self):
        return self.process is not None and self.process.poll() is None

    def status(self):
        return dict(base_id=self.base_id, alive=self.alive, connected=self.connected and self.alive,
                    port=self.port, pid=self.process.pid if self.alive else None,
                    platform=Path(self.platform).parent.parent.name, workspace=str(self.files))

    def start(self, *, port=None, visible=False):
        paramiko = ssh_library()
        if self.base["kind"] == "file" and not (Path(self.base["connection"]) / "1Cv8.1CD").is_file():
            raise AgentError("В папке базы отсутствует 1Cv8.1CD.")
        if not self.platform or not Path(self.platform).is_file():
            raise AgentError("Установленная платформа 1С не найдена.")
        self.workdir.mkdir(parents=True, exist_ok=True)
        self.files.mkdir(exist_ok=True)
        self.port = port or available_port()
        self.key = paramiko.RSAKey.generate(2048)
        temp, env = self.resources.enter_context(work_cleanup.platform_temp("agent"))
        key_path = temp / "host.pem"
        platform_log = self.workdir / "designer.log"
        try:
            self.key.write_private_key_file(str(key_path))
            platform_log.unlink(missing_ok=True)
            option = "/F" if self.base["kind"] == "file" else "/S"
            args = [self.platform, "DESIGNER", option, self.base["connection"], "/AgentMode",
                    "/AgentPort", str(self.port), "/AgentListenAddress", "127.0.0.1",
                    "/AgentSSHHostKey", str(key_path), "/AgentBaseDir", str(self.workdir),
                    "/Out", str(platform_log), "/DisableStartupDialogs", "/DisableStartupMessages"]
            if visible:
                args.append("/Visible")
            self.process = subprocess.Popen(args, cwd=self.workdir, env=env, stdin=subprocess.DEVNULL,
                                            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                                            creationflags=subprocess.CREATE_NO_WINDOW)
            self.close_job = attached_job(self.process)
            end = time.monotonic() + 30
            while self.alive and time.monotonic() < end:
                try:
                    with socket.create_connection(("127.0.0.1", self.port), timeout=.5):
                        break
                except OSError:
                    time.sleep(.15)
            else:
                detail = engine.read_text(platform_log)[-1000:] if platform_log.is_file() else ""
                raise AgentError("Конфигуратор не открыл SSH-порт. " + detail)
        finally:
            key_path.unlink(missing_ok=True)

    def open_channel(self):
        if self.channel is not None and not self.channel.closed:
            return
        if not self.alive:
            raise AgentClosed("Процесс агента остановлен.")
        self.disconnect_channel()
        paramiko = ssh_library()
        password = engine.protect(self.base["secret"] or b"", decrypt=True).decode("utf-8")
        try:
            client = paramiko.SSHClient()
            client.get_host_keys().add(f"[127.0.0.1]:{self.port}", self.key.get_name(), self.key)
            self.client = client
            client.connect("127.0.0.1", port=self.port, username=self.base["user"] or "",
                           password=password, allow_agent=False, look_for_keys=False,
                           timeout=10, banner_timeout=15, auth_timeout=30)
            self.channel = client.get_transport().open_session(timeout=15)
            self.channel.settimeout(10)
            self.channel.invoke_shell()
            self.receive(20)
            self.send("options set --output-format=json", 20)
        except (OSError, EOFError, paramiko.SSHException, AgentError) as exc:
            self.disconnect_channel()
            if isinstance(exc, paramiko.BadHostKeyException):
                raise AgentError("Ключ запущенного агента 1С не совпал.") from exc
            raise AgentError("Не удалось открыть SSH-сеанс агента. Проверьте права пользователя 1С и режим Конфигуратора.") from exc

    def receive(self, timeout, *, may_close=False):
        end = time.monotonic() + timeout
        data = bytearray()
        while time.monotonic() < end:
            self.channel.settimeout(min(1, max(.01, end - time.monotonic())))
            try:
                block = self.channel.recv(65536)
            except socket.timeout:
                continue
            if not block:
                if may_close:
                    break
                raise AgentClosed("SSH-канал закрыт до ответа агента 1С.")
            data.extend(block)
            if len(data) > MAX_OUTPUT:
                raise AgentClosed("Ответ Конфигуратора превысил 2 МБ.")
            if data.endswith(PROMPT):
                del data[-len(PROMPT):]
                break
        else:
            raise AgentClosed("Истекло время ожидания ответа Конфигуратора.")
        return data.decode("utf-8", "replace").strip()

    def send(self, command, timeout, *, may_close=False):
        self.channel.settimeout(10)
        self.channel.sendall((command + "\n").encode())
        raw = self.receive(timeout, may_close=may_close)
        if raw.startswith(command + "\n") or raw.startswith(command + "\r\n"):
            raw = raw[len(command):].lstrip()
        return raw

    def run(self, command, timeout, *, may_close=False):
        self.open_channel()
        try:
            raw = self.send(command, timeout, may_close=may_close)
        except (OSError, EOFError, AgentClosed) as exc:
            self.disconnect_channel()
            if isinstance(exc, AgentClosed):
                raise
            raise AgentClosed("SSH-канал прервался до ответа агента 1С.") from exc
        self.last_used = time.monotonic()
        password = engine.protect(self.base["secret"] or b"", decrypt=True).decode("utf-8")
        try:
            # AgentMode can concatenate progress and final JSON arrays without a separator.
            decoder = json.JSONDecoder()
            records = []
            pos = 0
            while pos < len(raw):
                part, pos = decoder.raw_decode(raw, pos)
                if not isinstance(part, list):
                    raise AgentError("Конфигуратор вернул неожиданный JSON.")
                records.extend(part)
                while pos < len(raw) and raw[pos].isspace():
                    pos += 1
        except AgentError:
            raise
        except ValueError:
            if raw.startswith(("[", "{")):
                raise AgentError("Конфигуратор вернул неполный или некорректный JSON.")
            if password:
                raw = raw.replace(password, "••••")
            return dict(ok=bool(raw) and not re.search(
                r"(?im)^\s*(ошибка|error|не удалось|failed)(?:\s|:|$)", raw),
                output=raw[:65536], truncated=len(raw) > 65536)
        if not isinstance(records, list) or not all(isinstance(item, dict) for item in records):
            raise AgentError("Конфигуратор вернул неожиданный JSON.")
        ok = (any(item.get("type") == "success" or (
                  "body" in item and item.get("type") not in ("log", "warning", "progress", "error")) for item in records)
              and not any(item.get("type") == "error" for item in records))
        if password:
            records = sanitize(records, password)
        records_output = [item.get("message", "") for item in records if item.get("message")]
        if not ok:
            for item in records:
                body = item.get("body")
                for issue in body if isinstance(body, list) else [body]:
                    if isinstance(issue, dict) and issue.get("message"):
                        records_output.append(issue["message"])
        return dict(ok=ok, output="\n".join(map(str, records_output)), records=records)

    def disconnect_channel(self):
        if self.client is not None:
            self.client.close()
        self.client = self.channel = None
        self.connected = False

    def stop(self, graceful=True):
        if graceful and self.alive and self.channel is not None:
            try:
                self.send("common shutdown", 5, may_close=True)
            except (AgentError, OSError, EOFError):
                pass
        self.disconnect_channel()
        if self.alive:
            self.process.terminate()
        if self.close_job is not None:
            self.close_job()
            self.close_job = None
        if self.process is not None:
            self.process.wait(timeout=10)
        self.resources.close()


def sanitize(value, password):
    if isinstance(value, dict):
        return {key: sanitize(item, password) for key, item in value.items()}
    if isinstance(value, list):
        return [sanitize(item, password) for item in value]
    return value.replace(password, "••••") if isinstance(value, str) else value
