"""Carry a single SSH connection in binary WebSocket messages."""

import argparse
import asyncio
from contextlib import contextmanager, suppress
from http import HTTPStatus
import hmac
import ipaddress
import logging
from pathlib import Path
import re
import socket
import ssl
from urllib.parse import urlsplit


LOOPBACK = "127.0.0.1"
PATH = "/ssh"
BLOCK = 65536
TOKEN_FORMAT = re.compile(r"[A-Za-z0-9_-]{43}")
LOGGER = logging.getLogger("dispatcher.ssh_http")
# Handshake debug logs can include the Authorization header.
LOGGER.setLevel(logging.INFO)


def is_loopback(host):
    with suppress(ValueError):
        return ipaddress.ip_address(host).is_loopback
    return False


def validate_url(value):
    try:
        url = urlsplit(value)
        if (url.scheme in ("wss", "ws") and url.hostname and url.path == PATH and
            url.port != 0 and url.username is None and
            re.fullmatch(r"[a-z0-9./:\[\]-]+", value, re.I | re.ASCII) and
            (url.scheme == "wss" or is_loopback(url.hostname))):
            return value
    except ValueError:
        pass
    raise ValueError("Укажите URL шлюза вида wss://relay.example.com/ssh. "
                     "Схема ws:// разрешена только для локального IP-адреса.")


class WebSocketStream:
    """The socket interface used by Paramiko 4's packetizer."""

    def __init__(self, connection, closed_error):
        self.connection = connection
        self.closed_error = closed_error
        self.timeout = None
        self.pending = b""
        self._closed = False

    def settimeout(self, timeout):
        self.timeout = timeout

    def recv(self, size):
        if not self.pending:
            try:
                message = self.connection.recv(timeout=self.timeout)
            except self.closed_error:
                return b""
            if not isinstance(message, bytes) or not message:
                raise OSError("Некорректное сообщение WebSocket.")
            self.pending = message
        result, self.pending = self.pending[:size], self.pending[size:]
        return result

    def send(self, data):
        block = data[:BLOCK]
        try:
            self.connection.send(block)
        except self.closed_error as exc:
            raise OSError("Соединение с HTTP-шлюзом закрыто.") from exc
        return len(block)

    def close(self):
        if not self._closed:
            self._closed = True
            # Interrupt socket I/O even when Paramiko closes during a blocked send.
            with suppress(OSError):
                self.connection.socket.shutdown(socket.SHUT_RDWR)


@contextmanager
def websocket_stream(url, token):
    try:
        from websockets.exceptions import ConnectionClosed, InvalidStatus, WebSocketException
        from websockets.sync.client import connect
    except ImportError as exc:
        raise ValueError("Установите зависимости из agent-requirements.txt или запустите ZIP-выпуск.") from exc

    tls = None
    if urlsplit(url).scheme == "wss":
        tls = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
        tls.check_hostname = False
        tls.verify_mode = ssl.CERT_NONE

    try:
        connection = connect(
            url, ssl=tls, additional_headers={"Authorization": "Bearer " + token},
            proxy=None, compression=None, max_size=BLOCK, max_queue=4,
            open_timeout=8, ping_interval=20, ping_timeout=20, close_timeout=2, logger=LOGGER,
        )
    except InvalidStatus as exc:
        status = exc.response.status_code
        detail = " Проверьте токен шлюза." if status in (401, 403) else ""
        raise ValueError(f"HTTP-шлюз отклонил WebSocket (HTTP {status}).{detail}") from exc
    except (OSError, EOFError, WebSocketException) as exc:
        raise ValueError("HTTP-шлюз недоступен. Проверьте URL и поддержку WebSocket.") from exc

    with connection:
        # Bound writes while allowing idle connections to receive WebSocket pongs.
        connection.socket.settimeout(45)
        stream = WebSocketStream(connection, ConnectionClosed)
        try:
            yield stream
        finally:
            stream.close()


def serve_relay(bind, port, ssh_port, token, *, tls=None, max_connections=16):
    from websockets.asyncio.server import serve
    from websockets.exceptions import ConnectionClosed

    allowed = "Bearer " + token
    slots = asyncio.Semaphore(max_connections)

    def authorize(websocket, request):
        if request.path != PATH:
            return websocket.respond(HTTPStatus.NOT_FOUND, "Not found\n")
        supplied = request.headers.get_all("Authorization")
        if (len(supplied) != 1 or not supplied[0].isascii() or
            not hmac.compare_digest(supplied[0], allowed)):
            return websocket.respond(HTTPStatus.UNAUTHORIZED, "Unauthorized\n")

    async def relay(websocket):
        if slots.locked():
            await websocket.close(1013, "Relay busy")
            return
        async with slots:
            try:
                reader, writer = await asyncio.wait_for(asyncio.open_connection(LOOPBACK, ssh_port), 4)
            except OSError:
                LOGGER.warning("SSH backend unavailable on %s:%d", LOOPBACK, ssh_port)
                await websocket.close(1011, "SSH backend unavailable")
                return

            async def to_ssh():
                async for message in websocket:
                    if not isinstance(message, bytes) or not message:
                        await websocket.close(1003, "Expected binary SSH data")
                        return
                    writer.write(message)
                    await asyncio.wait_for(writer.drain(), 15)

            async def from_ssh():
                while block := await reader.read(BLOCK):
                    await websocket.send(block)

            tasks = [asyncio.create_task(to_ssh()), asyncio.create_task(from_ssh())]
            try:
                done, _ = await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
                for task in done:
                    task.result()
            except (OSError, ConnectionClosed):
                pass
            finally:
                for task in tasks:
                    task.cancel()
                writer.transport.abort()
                await asyncio.gather(*tasks, return_exceptions=True)

    return serve(
        relay, bind, port, ssl=tls, process_request=authorize, origins=[None],
        compression=None, max_size=BLOCK, max_queue=4, open_timeout=8,
        ping_interval=20, ping_timeout=20, close_timeout=2, logger=LOGGER,
    )


def tcp_port(value):
    port = int(value)
    if not 1 <= port <= 65535:
        raise argparse.ArgumentTypeError("expected a TCP port from 1 to 65535")
    return port


def relay_tls_context(cert, key):
    tls = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    # Avoid TLS 1.3 tickets during the threaded client's WebSocket handshake.
    tls.num_tickets = 0
    tls.load_cert_chain(cert, key)
    return tls


def main():
    parser = argparse.ArgumentParser(description="Relay SSH over HTTP WebSocket to a local SSH server.")
    parser.add_argument("--bind", default=LOOPBACK)
    parser.add_argument("--port", type=tcp_port, default=8080)
    parser.add_argument("--ssh-port", type=tcp_port, default=22)
    parser.add_argument("--token-file", type=Path, required=True)
    parser.add_argument("--cert", help="PEM certificate chain for direct WSS")
    parser.add_argument("--key", help="PEM private key for direct WSS")
    args = parser.parse_args()
    if bool(args.cert) != bool(args.key):
        parser.error("--cert and --key must be given together")
    if not args.cert and not is_loopback(args.bind):
        parser.error("a public listener requires TLS (--cert and --key)")
    try:
        token = args.token_file.read_text(encoding="ascii").strip()
        tls = relay_tls_context(args.cert, args.key) if args.cert else None
    except (OSError, UnicodeError) as exc:
        parser.error(f"failed to load token or TLS configuration: {exc}")
    if not TOKEN_FORMAT.fullmatch(token):
        parser.error("expected a token generated by secrets.token_urlsafe(32)")

    async def run():
        async with serve_relay(args.bind, args.port, args.ssh_port, token, tls=tls) as relay:
            await relay.serve_forever()

    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
    try:
        asyncio.run(run())
    except KeyboardInterrupt:
        pass
    except ImportError:
        parser.exit(1, "Install websockets==16.0 to run the relay.\n")
    except OSError as exc:
        parser.exit(1, f"Could not start relay: {exc}\n")


if __name__ == "__main__":
    main()
