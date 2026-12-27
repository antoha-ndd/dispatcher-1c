"""Text protocol and local components used by the Dispatcher RAC adapter."""
import atexit
from contextlib import contextmanager
from pathlib import Path
import re
import socket
import subprocess
import threading
import time
from uuid import UUID

import job_control


def decode(raw):
    try:
        return raw.decode("utf-8-sig")
    except UnicodeDecodeError:
        return raw.decode("cp866", errors="replace")


def _complete(value):
    # A closing quotation mark must be at the end of the field. Keep Windows
    # paths literal. Quotation marks inside the text are doubled by RAC.
    text = value.rstrip()
    return len(text) > 1 and text.endswith('"') and (len(text)-len(text.rstrip('"')) == len(text)
        or (len(text)-len(text.rstrip('"'))) % 2 == 1)


def records(text):
    row = {}
    pending = []
    for line in text.splitlines():
        if pending:
            pending.append(line)
            if not _complete(line) and line.strip() != '"':
                continue
            value = "\n".join(pending)
        elif not line.strip():
            if row:
                yield row
                row = {}
            continue
        else:
            field = re.fullmatch(r"\s*([\w-]+)\s*:[ \t]*(.*)", line)
            if not field:
                continue
            key, value = field.groups()
            if value.startswith('"') and not _complete(value):
                pending.append(value)
                continue
        value = value.rstrip()
        if value.startswith('"'):
            value = value[1:-1].replace('""', '"')
        row[key] = value
        pending.clear()
    if pending:
        raise ValueError("RAC вернул незавершённое текстовое поле. Повторите чтение.")
    if row:
        yield row


LICENCE_FIELDS = set("""license license-file license-type full-name series net issued-by-server
    short-presentation full-presentation rmngr-address rmngr-port rmngr-pid max-users-all max-users-cur""".split())


def parse(text, entity, action, arguments=()):
    rows = list(records(text))
    if entity not in ("session", "process") or action not in ("list", "info"):
        return rows
    # Only recognised licence continuations can extend an owner. Unrecognised
    # records remain visible to strict session validation (maintenance).
    licenses = "--licenses" in arguments
    result = []
    owner = None
    for row in rows:
        if entity in row:
            try:
                owner = row if UUID(row[entity]).int else None
            except ValueError:
                owner = None
        elif owner and row.keys() <= LICENCE_FIELDS:
            if not licenses:
                for key, value in row.items():
                    owner.setdefault(key, value)
                continue
            if result[-1] is owner and not LICENCE_FIELDS.intersection(owner):
                owner.update(row)
                continue
            row = {**{k:v for k,v in owner.items() if k not in LICENCE_FIELDS}, **row}
        else:
            owner = None
        result.append(row)
    return result


def choose(platform, installed, access, explicit=False):
    """Probe only the saved RAS destination. Never retry a modifying command."""
    if not platform or not access.get("ras") or access.get("temporary"):
        return platform, "", ""
    choices = [p for p in dict.fromkeys([platform, *installed]) if Path(p).with_name("rac.exe").is_file()]
    if not choices:
        return platform, "", ""
    current = platform if explicit else choices[0]
    try:
        result = job_control.run([str(Path(current).with_name("rac.exe")), "agent", "version", access["ras"]],
                                 capture_output=True, timeout=4, creationflags=subprocess.CREATE_NO_WINDOW)
    except (OSError, subprocess.TimeoutExpired):
        result = None
    match = result and not result.returncode and re.search(
        r'(?im)^\s*(?:version\s*:\s*)?\"?(\d+\.\d+\.\d+\.\d+)\"?\s*$', decode(result.stdout))
    if not match:
        return current, "", "Версия не определена. Проверьте совместимость RAC."
    remote = match[1]
    if not explicit:
        current = next((p for p in choices if Path(p).parent.parent.name == remote), current)
    warning = "" if Path(current).parent.parent.name == remote else "Сборки различаются. Для изменений выберите RAC "+remote+"."
    return current, remote, warning


# A temporary RAS belongs only to this process. A Windows Job also tears it
# down on abnormal exit. A lease covers the entire RAC subprocess lifetime.
_pool = {}
_lock = threading.Lock()


def _expire(key, entry):
    with _lock:
        if _pool.get(key) is entry and not entry["leases"]:
            _dispose(key)


def _dispose(key):
    item = _pool.pop(key)
    if item["timer"]:
        item["timer"].cancel()
    try:
        item["kill"]()
    finally:
        item["tree"].__exit__(None, None, None)


@atexit.register
def close():
    with _lock:
        for key in list(_pool):
            _dispose(key)


def _start(exe, agent):
    if not exe.is_file():
        raise ValueError("В выбранной версии 1С отсутствует ras.exe.")
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
    tree = job_control.process_tree([str(exe), "cluster", f"--port={port}", agent],
        dict(stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
             creationflags=subprocess.CREATE_NO_WINDOW), kill_on_close=True)
    proc, kill = tree.__enter__()
    try:
        end = time.monotonic()+8
        while proc.poll() is None and time.monotonic()<end:
            with socket.socket() as probe:
                probe.settimeout(.15)
                if probe.connect_ex(("127.0.0.1", port)) == 0:
                    # Do not send cluster credentials to another process in
                    # case something acquired the port between bind and spawn.
                    import os
                    netstat = Path(os.environ["SystemRoot"])/"System32/netstat.exe"
                    listeners = subprocess.run([str(netstat), "-ano", "-p", "tcp"], capture_output=True,
                                                creationflags=subprocess.CREATE_NO_WINDOW, timeout=4)
                    owners = {cols[-1] for l in listeners.stdout.decode("ascii", "ignore").splitlines()
                              if len(cols:=l.split()) == 5 and cols[1].endswith(f":{port}") and cols[2].endswith(":0")}
                    if owners == {str(proc.pid)} and proc.poll() is None:
                        return dict(proc=proc, kill=kill, tree=tree, address=f"127.0.0.1:{port}", leases=0, timer=None)
                    break
            time.sleep(.1)
        raise ValueError("Не удалось подтвердить запуск временного RAS. Проверьте версию и порт агента.")
    except BaseException:
        kill()
        tree.__exit__(None, None, None)
        raise


@contextmanager
def endpoint(platform, access):
    if not access.get("temporary"):
        yield access["ras"]
        return
    key = Path(platform).with_name("ras.exe"), access["agent"]
    with _lock:
        if key in _pool and _pool[key]["proc"].poll() is not None:
            _dispose(key)
        if key not in _pool:
            _pool[key] = _start(*key)
        item = _pool[key]
        item["leases"] += 1
        if item["timer"]:
            item["timer"].cancel()
    try:
        yield item["address"]
    finally:
        with _lock:
            item["leases"] -= 1
            if not item["leases"]:
                item["timer"] = threading.Timer(120, _expire, (key,item))
                item["timer"].daemon = True
                item["timer"].start()
