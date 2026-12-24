"""Run the selected 1C COM component in an isolated Windows process."""
import json
import os
from pathlib import Path
import re
import shutil
import struct
import subprocess
import job_control
import work_cleanup


WORKER = Path(__file__).with_name("com_worker.ps1")
MUTATIONS = {"write_extension", "delete_extension", "set_extensions_active", "application_procedure", "bsp_update", "cluster_lock",
             "cluster_restore", "cluster_terminate", "mcp_write_catalog",
             "mcp_write_infobase_object", "mcp_write_register_records", "mcp_set_infobase_constant",
             "mcp_create_document", "mcp_update_document", "mcp_post_document", "mcp_unpost_document",
             "mcp_write_tabular_section",
             "mcp_create_infobase_user", "mcp_update_infobase_user", "mcp_delete_infobase_user",
             "mcp_set_infobase_user_active", "mcp_set_infobase_user_password",
             "update_infobase_scheduled_job", "run_infobase_scheduled_job"}


class Unavailable(ValueError):
    """The COM operation can be handed to the native fallback."""


class VersionMismatch(Unavailable):
    """The connector rejected the login before starting the operation."""

    def __init__(self, message, required):
        super().__init__(message)
        self.required = required


_BUILD = r"8(?:\.[0-9]{1,5}){3}"
_VERSION_PAIR = re.compile(
    r"(?:различаются версии клиента и сервера|версии клиента и сервера (?:различаются|не совпадают)"
    r"|(?:несоответствие|несовпадение) версий клиента и сервера(?: 1[СC]:Предприяти[ея])?"
    r"|client and server versions (?:differ|do not match)|client/server version mismatch)"
    rf"\s*:?\s*\(\s*({_BUILD})\s*[-–—−]\s*({_BUILD})\s*\)", re.IGNORECASE)
_LABELED_VERSIONS = re.compile(
    rf"версия клиента\s*[:=]?\s*({_BUILD})[\s,;.]+версия сервера\s*[:=]?\s*({_BUILD})(?!\d|\.\d)", re.IGNORECASE)


def required_version(message, current):
    pair = _VERSION_PAIR.search(message) or _LABELED_VERSIONS.search(message)
    if pair and pair[1] == current and pair[2] != current:
        return pair[2]
    return None


def call_for_base(base, platform, operation, **options):
    switch = base.get("_switch_platform")
    if switch:
        platform = base["platform"] or platform
    try:
        return call(platform, operation, **options)
    except VersionMismatch as exc:
        if not switch:
            raise
        job_control.check()
        platform = switch(base, exc.required)
    # Never replay the job or retry a second failure, including an uncertain write.
    return call(platform, operation, **options)


class OperationError(ValueError):
    """A business-level refusal, such as a false result from an adapter."""


class OutcomeUnknown(OperationError):
    """A modifying call was started but did not confirm its outcome."""


def _powershell(dll):
    with dll.open("rb") as stream:
        if stream.read(2) != b"MZ":
            raise Unavailable("Неизвестный формат COM-библиотеки платформы.")
        stream.seek(0x3c)
        stream.seek(struct.unpack("<I", stream.read(4))[0])
        signature, machine = struct.unpack("<4sH", stream.read(6))
    if signature != b"PE\0\0" or machine not in (0x14c, 0x8664):
        raise Unavailable("Разрядность COM-библиотеки платформы не поддерживается.")
    system = Path(os.environ["SystemRoot"])
    if machine == 0x14c and (system / "SysWOW64").is_dir():
        directory = "SysWOW64"
    elif machine == 0x8664 and (system / "Sysnative").is_dir():
        directory = "Sysnative"
    else:
        directory = "System32"
    return system / directory / "WindowsPowerShell" / "v1.0" / "powershell.exe"


def call(platform, operation, *, timeout=60, on_start=None, **fields):
    if os.name != "nt" or not platform:
        raise Unavailable("Для внешнего соединения нужна установленная платформа 1С в Windows.")
    dll = Path(platform).resolve().with_name("comcntr.dll")
    try:
        executable = _powershell(dll)
        # A fixed local script reads credentials from a private stdin pipe.
        command = "& ([ScriptBlock]::Create([IO.File]::ReadAllText('" + str(WORKER).replace("'", "''") + "')))"
    except (OSError, KeyError, struct.error) as exc:
        raise Unavailable("COM-библиотека выбранной платформы недоступна.") from exc
    try:
        with work_cleanup.platform_temp("com") as (directory, env):
            manifest = directory / "connector.manifest"
            # Windows resolves the manifest's type library relative to the manifest.
            shutil.copyfile(dll, manifest.with_name(dll.name))
            payload = json.dumps(
                dict(fields, dll=str(dll), manifest=str(manifest), operation=operation), ensure_ascii=True
            ).encode("ascii")
            proc = job_control.run([str(executable), "-NoLogo", "-NoProfile", "-NonInteractive", "-Command", command],
                                  input=payload, capture_output=True, timeout=timeout, env=env,
                                  creationflags=subprocess.CREATE_NO_WINDOW, on_start=on_start)
    except subprocess.TimeoutExpired as exc:
        _failed(operation, exc.stdout or b"", "Истекло время ожидания COM.")
    except OSError as exc:
        raise Unavailable("Не удалось запустить процесс внешнего соединения.") from exc

    try:
        lines = proc.stdout.decode("utf-8-sig").rstrip("\r\n").split("\n")
        result = json.loads(lines[-1])
        status = result["status"]
    except (ValueError, KeyError, TypeError, IndexError):
        details = f" Код процесса: 0x{proc.returncode & 0xFFFFFFFF:08X}." if proc.returncode else ""
        _failed(operation, proc.stdout, "Процесс COM завершился без результата." + details)
    if status == "ok":
        return result["value"]
    details = str(result.get("error") or "Платформа не вернула описание.")
    required = required_version(details, dll.parent.parent.name) if status == "connect" else None
    secrets = [fields.get(key) for key in ("connection", "password", "agent_password", "permission_code", "new_password")]
    secrets.append(fields.get("previous", {}).get("PermissionCode"))
    for secret in filter(None, secrets):
        details = details.replace(secret.replace('"', '""'), "••••").replace(secret, "••••")
    details = details[:750]
    if required:
        raise VersionMismatch(details, required)
    if status in ("unavailable", "connect"):
        raise Unavailable(details)
    if status == "uncertain":
        raise OutcomeUnknown(details)
    raise OperationError(details)


def _failed(operation, output, message):
    if operation in MUTATIONS and b"DISPATCHER_COM_WRITE\n" in output.replace(b"\r\n", b"\n"):
        raise OutcomeUnknown(message + " Вызов изменения начат. Подтверждение платформы не получено.")
    raise Unavailable(message)


