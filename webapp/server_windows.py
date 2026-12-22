"""Windows snapshots and controls used by the server panel."""
import ctypes
from ctypes import wintypes
import json
import os
import subprocess
import threading

import mcp_os

POWERSHELL = r"WindowsPowerShell\v1.0\powershell.exe"
PROTECTED = {"csrss", "wininit", "winlogon", "lsass", "services", "system", "smss",
             "registry", "svchost", "dispatcher1c", "msmpeng", "secure system", "memory compression"}


def snapshot(script):
    command = ("$ErrorActionPreference='Stop';[Console]::OutputEncoding=[Text.UTF8Encoding]::new($false);"
               "$rows=@(" + script + ");ConvertTo-Json -InputObject $rows -Compress")
    result = subprocess.run([mcp_os.system_executable(POWERSHELL), "-NoProfile", "-NonInteractive",
                             "-Command", command], capture_output=True, timeout=30,
                            creationflags=subprocess.CREATE_NO_WINDOW)
    if result.returncode:
        raise ValueError(result.stderr.decode("utf-8", "replace")[:500] or "Не удалось получить сведения Windows.")
    return json.loads(result.stdout)


def processes():
    rows = snapshot("""
        Get-Process | ForEach-Object {
            $p=$_; $started=''; $cpu=$null
            try { $started=[string]$p.StartTime.ToFileTimeUtc(); $cpu=[math]::Round($p.TotalProcessorTime.TotalSeconds,1) } catch {}
            [pscustomobject]@{name=$p.ProcessName;pid=$p.Id;memory=$p.WorkingSet64;
                             started=$started;cpu=$cpu;session=$p.SessionId}
        }""")
    for row in rows:
        row["protected"] = (not row["started"] or row["pid"] in (0, 4, os.getpid(), os.getppid())
                            or row["name"].casefold() in PROTECTED)
    return rows


def terminate(data):
    pid = data["pid"]
    if type(pid) is not int or not 4 < pid < 2**32 or data.get("confirm") is not True:
        raise ValueError("Подтвердите завершение процесса.")
    row = next((p for p in processes() if p["pid"] == pid), None)
    if not row or row["protected"] or row["started"] != data["started"]:
        raise ValueError("Процесс защищён или уже сменился. Обновите список.")
    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel.OpenProcess.restype = wintypes.HANDLE
    handle = wintypes.HANDLE(kernel.OpenProcess(0x1001, False, pid))  # query limited info + terminate
    if not handle:
        raise ctypes.WinError(ctypes.get_last_error())
    try:
        times = [ctypes.c_ulonglong() for _ in range(4)]
        critical = wintypes.BOOL()
        if not kernel.IsProcessCritical(handle, ctypes.byref(critical)) or critical.value:
            raise ValueError("Нельзя завершить системный процесс.")
        if (not kernel.GetProcessTimes(handle, *(ctypes.byref(t) for t in times))
                or str(times[0].value) != row["started"]):
            raise ValueError("Процесс сменился. Обновите список.")
        if not kernel.TerminateProcess(handle, 1):
            raise ctypes.WinError(ctypes.get_last_error())
    finally:
        kernel.CloseHandle(handle)


def services():
    rows = snapshot("""
        Get-CimInstance Win32_Service | ForEach-Object {
            [pscustomobject]@{name=$_.Name;display=$_.DisplayName;state=$_.State;mode=$_.StartMode;
                             pid=$_.ProcessId;canStop=$_.AcceptStop;account=$_.StartName}
        }""")
    for row in rows:
        row["protected"] = (row["name"].casefold() in mcp_os.BLOCKED_SERVICES or
                            row["pid"] in (os.getpid(), os.getppid()))
    return rows


def service(data):
    name, action = data["name"], data["action"]
    row = next((s for s in services() if s["name"] == name), None)
    if not row or row["protected"] or data.get("confirm") is not True:
        raise ValueError("Служба защищена, не найдена или действие не подтверждено.")
    if action not in ("start", "stop", "restart"):
        raise ValueError("Недопустимое действие.")
    if row["state"] != ("Stopped" if action == "start" else "Running"):
        raise ValueError("Состояние службы изменилось. Обновите список.")
    if action != "stop" and row["mode"] == "Disabled":
        raise ValueError("Запуск службы отключён.")
    return mcp_os.manage_service({"services": {name: [action]}}, name, action, True, wait_for_state=True)


def terminal(shell, cwd):
    if shell == "cmd":
        launch = ("cmd.exe", ["/D"], True)
    elif shell == "powershell":
        launch = (POWERSHELL, ["-NoLogo", "-NoProfile", "-NoExit", "-Command",
                  "[Console]::InputEncoding=[Console]::OutputEncoding=$OutputEncoding=[Text.UTF8Encoding]::new($false)"], True)
    else:
        raise ValueError("Выберите CMD или PowerShell.")
    process = mcp_os.Process("panel", shell, 3600, launch)
    threading.Thread(target=process.run, args=(cwd,), daemon=True).start()
    return process
