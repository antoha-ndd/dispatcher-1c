"""Source snapshot, HTTP debug endpoint and local Windows service management."""
import http.client
import json
import os
from pathlib import Path
import re
import subprocess
import time

import designer_code
import engine
import mcp_cluster
import mcp_designer
import mcp_os


def endpoint(host, port):
    client = http.client.HTTPConnection(host, port, timeout=3)
    try:
        client.request("GET", "/")
        response = client.getresponse()
        return response.status == 200 and b"debug server" in response.read(4096).replace(b"\x00", b"").lower()
    except (OSError, http.client.HTTPException):
        return False
    finally:
        client.close()


def start_server(platform, root):
    notify = root / "port.txt"
    process = subprocess.Popen([str(Path(platform).with_name("dbgs.exe")), "--addr=127.0.0.1",
        "--portRange=15600:15699", f"--ownerPID={os.getpid()}", f"--notify={notify}"],
        stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
        creationflags=subprocess.CREATE_NO_WINDOW)
    try:
        for _ in range(120):
            if process.poll() is not None:
                break
            try:
                return process, int(engine.read_text(notify).strip().split(":")[-1])
            except (OSError, ValueError):
                time.sleep(.1)
        raise ValueError("Локальный сервер отладки 1С не сообщил порт.")
    except BaseException:
        process.kill()
        process.wait()
        raise


def export(base, platform, root):
    agent = mcp_designer.DesignerAgent(base["id"], base, platform, root / "designer", "debug")
    try:
        agent.start()
        mcp_designer.checked(agent.run("common connect-ib", 120))
        agent.connected = True
        extensions = [x["name"] for x in mcp_designer.extension_inventory(agent, 120).values() if x["active"]]
    finally:
        agent.stop()
    if "расширениеконтурлогистика" in {x.casefold() for x in extensions}:
        raise ValueError("Сначала отключите «Контур Логистика» и завершите старые тестовые сеансы.")
    if engine.configuration_difference(base, platform, root, "debug-compare", timeout=900):
        raise ValueError("Основная конфигурация отличается от конфигурации базы.")
    out = root / "source"
    out.mkdir()
    for name in ["", *extensions]:
        if name and not re.fullmatch(designer_code.IDENTIFIER, name):
            raise ValueError("Некорректное имя расширения.")
        folder = out / ("extensions/" + name if name else "main")
        folder.mkdir(parents=True)
        extra = ["-Extension", name] if name else []
        if name:
            hashes = []
            for op in ("DumpCfg", "DumpDBCfg"):
                path = root / (op + ".cfe")
                engine.designer(base, platform, ["/" + op, path, *extra], root, "debug-" + op, timeout=900)
                hashes.append(engine.sha(path))
                path.unlink()
            if hashes[0] != hashes[1]:
                raise ValueError("Расширение отличается от применённой версии.")
        engine.designer(base, platform, ["/DumpConfigToFiles", folder, *extra], root, "debug-export", timeout=1800)
        if not (folder / "Configuration.xml").is_file():
            raise ValueError("В выгрузке нет Configuration.xml.")
    return out, extensions


def attach(dap, base, src, extensions, host, port, external):
    dap.request("initialize", adapterID="onec", linesStartAt1=True, columnsStartAt1=True,
                pathFormat="path", supportsVariableType=True)
    dap.request("attach", timeout=180, request="attach", connectionString=(
        "/F" if base["kind"] == "file" else "/S") + base["connection"],
        rootProject=str(src / "main"), extensions=[str(src / "extensions" / n) for n in extensions],
        externalFilesSrc=[str(external)] if external else [], externalFilesBuilds=[str(external)] if external else [],
        debugServerHost=host, debugServerPort=port, autoAttachTypes=[])


def launch(platform, base, host, port, parameter):
    # No credentials on the client command line. Authentication is interactive.
    exe = Path(platform).with_name("1cv8c.exe")
    proc = subprocess.Popen([str(exe), "ENTERPRISE", "/F" if base["kind"] == "file" else "/S",
        base["connection"], "/DEBUG", "-http", "-attach", "/DEBUGGERURL", f"http://{host}:{port}",
        "/DisableStartupMessages", *(["/C", parameter] if parameter else [])], creationflags=subprocess.CREATE_NO_WINDOW)
    return proc


def service_info(name):
    if not any(s["name"] == name for s in mcp_cluster.agent_services()):
        raise ValueError("Выберите локальную службу агента 1С.")
    script = """$ErrorActionPreference='Stop'
[Console]::OutputEncoding=[Text.UTF8Encoding]::new($false)
Get-CimInstance Win32_Service | Where-Object Name -eq '%s' | Select-Object PathName,State | ConvertTo-Json -Compress""" % name.replace("'", "''")
    raw = mcp_os.execute("WindowsPowerShell/v1.0/powershell.exe", "-NoProfile", "-NonInteractive", "-Command", script)
    info = json.loads(raw.decode("utf-8-sig"))
    path = info["PathName"]
    if not re.match(r'^\s*(?:"[^"]*\\ragent\.exe"|[^\s"]*\\ragent\.exe)(?:\s|$)', path, re.I):
        raise ValueError("Служба агента изменилась.")
    return path, info["State"]


def service_options(path):
    # Match only entire unquoted switches, preserving quoted paths verbatim.
    tokens = re.findall(r'(?:[^\s"]+|"[^"]*")+', path)
    flags = [t.lower() for t in tokens]
    try:
        port = int(tokens[flags.index("-debugserverport")+1]) if "-debugserverport" in flags else 1550
    except (IndexError, ValueError) as exc:
        raise ValueError("Проверьте порт службы.") from exc
    if not 1 <= port <= 65535:
        raise ValueError("Проверьте порт службы.")
    return flags, port


def service(name, enabled=None):
    with mcp_cluster.AGENT_LOCK:
        old, state = service_info(name)
        flags, port = service_options(old)
        current = "-debug" in flags and "-http" in flags
        if enabled is not None and current != enabled:
            if enabled and endpoint("127.0.0.1", port):
                raise ValueError("На этом порту уже работает сервер отладки.")
            if state != "Running" or ("-debug" in flags) != ("-http" in flags) or "-tcp" in flags:
                raise ValueError("Нужна запущенная служба без конфликтующих параметров отладки.")
            new = old + " -debug -http" if enabled else re.sub(
                r'"[^"]*"|(?<!\S)-(?:debug|http)(?!\S)', lambda m: m[0] if m[0].startswith('"') else "", old,
                flags=re.I).strip()

            def apply(path):
                mcp_os.execute("sc.exe", "config", name, "binPath=", path)
                if service_info(name)[0] != path:
                    raise ValueError("Windows не подтвердила параметры службы.")
                policy = {"services": {name: mcp_os.SERVICE_ACTIONS}}
                for action in ("stop", "start"):
                    if action == "stop" and service_info(name)[1] == "Stopped":
                        continue
                    mcp_os.manage_service(policy, name, action, True, wait_for_state=True)
                if service_info(name)[1] != "Running":
                    raise ValueError("Не подтверждён запуск службы.")

            try:
                apply(new)
                if enabled and not any(endpoint("127.0.0.1", port) or time.sleep(.5) for _ in range(20)):
                    raise ValueError("Сервер отладки не отвечает.")
            except (ValueError, OSError, subprocess.TimeoutExpired):
                if service_info(name)[0] == new:
                    try:
                        apply(old)
                    except (ValueError, OSError, subprocess.TimeoutExpired) as exc:
                        raise ValueError("Не удалось восстановить службу. Проверьте её вручную.") from exc
                raise ValueError("Изменение режима не подтверждено. Проверьте состояние службы.")
            current = enabled
        return dict(service=name, state=state, enabled=current, port=port, protocol="HTTP" if current else "—",
                    reachable=endpoint("127.0.0.1", port))
