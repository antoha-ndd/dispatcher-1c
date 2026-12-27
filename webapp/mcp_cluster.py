"""MCP administration of server infobases, RAS clusters and the local 1C agent."""
from contextlib import nullcontext
import json
import re
import threading

import maintenance
import mcp_access
import mcp_groups
import mcp_os
import server_profiles


SCHEDULED = "set_infobase_scheduled_jobs_lock"
SESSIONS_LOCK = "set_infobase_sessions_lock"
SESSIONS = "list_infobase_sessions"
TERMINATE = "terminate_infobase_session"
INFOBASES = "list_cluster_infobases"
INFO = "get_cluster_infobase_settings"
PROCESSES = "list_cluster_working_processes"
LICENSES = "list_cluster_licenses"
ALL_SESSIONS = "list_cluster_sessions"
TURN_OFF = "turn_off_cluster_working_process"
AGENT = "manage_1c_agent_service"

RIGHTS = {
    SCHEDULED: mcp_access.SETTINGS_WRITE,
    SESSIONS_LOCK: mcp_access.SETTINGS_WRITE,
    SESSIONS: mcp_access.SETTINGS_READ,
    TERMINATE: mcp_access.SETTINGS_WRITE,
    INFO: mcp_access.SETTINGS_READ,
}
GLOBAL_TOOLS = {INFOBASES, PROCESSES, LICENSES, ALL_SESSIONS, TURN_OFF, AGENT}
WRITES = {SCHEDULED, SESSIONS_LOCK, TERMINATE, TURN_OFF}
BASE_ID = dict(type="string", description="ID серверной карточки из list_infobases или list_managed_infobases.")
UUID = dict(type="string", format="uuid")
UUID_PATTERN = re.compile(r"[a-fA-F0-9]{8}(?:-[a-fA-F0-9]{4}){3}-[a-fA-F0-9]{12}")
PROFILE_ID = re.compile(r"[a-f0-9]{32}")
CONFIRM = dict(type="boolean", const=True)
LOCKED = dict(type="boolean", description="true включает блокировку, false снимает её.")
MESSAGE = dict(type="string", maxLength=512)
SERVER = dict(server_id=dict(type="string", description="ID из servers в get_dispatcher_settings."),
              platform_version=dict(type="string", description="Установленная версия платформы. По умолчанию версия Диспетчера."))
PAGE = dict(offset=dict(type="integer", minimum=0, default=0),
            limit=dict(type="integer", minimum=1, maximum=200, default=50))
AGENT_ACTIONS = ("list", *mcp_os.SERVICE_ACTIONS)
AGENT_LOCK = threading.Lock()
ZERO_DATE = "0001-01-01T00:00:00"
INFO_FIELDS = frozenset("""
    infobase name descr dbms db-server db-name db-user date-offset locale security-level
    sessions-deny denied-from denied-to denied-message scheduled-jobs-deny license-distribution
    external-session-manager-required reserve-working-processes security-profile-name
    safe-mode-security-profile-name disable-local-speech-to-text
    configuration-unload-delay-by-working-process-without-active-users
    minimum-scheduled-jobs-start-period-without-active-users
    maximum-scheduled-jobs-start-shift-without-active-users
""".split())

SPECS = {
    SCHEDULED: ("Включить или снять кластерную блокировку регламентных заданий серверной ИБ.",
                dict(base_id=BASE_ID, locked=LOCKED), ("base_id", "locked")),
    SESSIONS_LOCK: ("Сразу запретить или снова разрешить начало сеансов в серверной ИБ. Действующие сеансы продолжают работу.",
                    dict(base_id=BASE_ID, locked=LOCKED, message=MESSAGE), ("base_id", "locked")),
    SESSIONS: ("Получить текущие сеансы выбранной серверной ИБ через RAS.",
               dict(base_id=BASE_ID, **PAGE), ("base_id",)),
    TERMINATE: ("Принудительно завершить сеанс выбранной серверной ИБ по UUID из list_infobase_sessions.",
                dict(base_id=BASE_ID, session_id=UUID, message=MESSAGE), ("base_id", "session_id")),
    INFOBASES: ("Получить все ИБ кластера, в том числе без карточки Диспетчера.",
                dict(**SERVER, **PAGE), ("server_id",)),
    INFO: ("Прочитать настройки ИБ из кластера. Укажите base_id или, для общего доступа к кластеру, server_id и infobase_id "
           "из list_cluster_infobases.",
           dict(base_id=BASE_ID, **SERVER, infobase_id=UUID), ()),
    LICENSES: ("Занятые лицензии сеансов и процессов выбранного кластера, с признаками неполного опроса.",
               dict(**SERVER, **PAGE), ("server_id",)),
    ALL_SESSIONS: ("Сеансы всех ИБ выбранного кластера с PID и показателями ожиданий.",
                   dict(**SERVER, **PAGE), ("server_id",)),
    PROCESSES: ("Получить рабочие процессы кластера или свойства одного процесса по UUID.",
                dict(**SERVER, **PAGE, process_id=UUID), ("server_id",)),
    TURN_OFF: ("Штатно выключить один рабочий процесс кластера через RAS. Кластер управляет замещением процесса.",
               dict(**SERVER, process_id=UUID), ("server_id", "process_id")),
    AGENT: ("Показать службы агента 1С на компьютере Диспетчера или выполнить status, start, stop, restart "
            "по системному имени службы из list. Для изменения требуется confirm=true.",
            dict(action=dict(type="string", enum=list(AGENT_ACTIONS)),
                 name=dict(type="string", maxLength=256), confirm=CONFIRM), ("action",)),
}


def object_id(value, field):
    if not isinstance(value, str) or not UUID_PATTERN.fullmatch(value) or not value.strip("0-"):
        raise ValueError(f"Укажите UUID в поле {field}.")
    return value.lower()


def audit_target(args):
    parts = []
    for key in ("server_id", "infobase_id", "process_id", "session_id", "action", "name"):
        value = args.get(key)
        if isinstance(value, str):
            parts.append(re.sub(r"[\x00-\x1f\x7f]", " ", value[:256]))
    return " / ".join(parts)[:300]


def page(rows, key, args):
    offset, limit = args.get("offset", 0), args.get("limit", 50)
    if type(offset) is not int or offset < 0 or type(limit) is not int or not 1 <= limit <= 200:
        raise ValueError("Укажите offset от 0 и limit от 1 до 200.")
    following = offset + limit
    return {key: rows[offset:following], "total": len(rows),
            "next_offset": following if following < len(rows) else None}


def ras(platform, access, entity, action, *options, base=None):
    return maintenance.rac(platform, access, entity, action, *options, base=base, timeout=8)


def infobase_info(platform, access, target, base=None):
    rows = ras(platform, access, "infobase", "info", *target, base=base)
    if len(rows) != 1 or rows[0].get("infobase", "").lower() != target[1].split("=", 1)[1].lower():
        raise ValueError("RAS не подтвердил идентификатор выбранной ИБ.")
    return rows[0]


def public_info(info):
    return {key: value for key, value in info.items() if key in INFO_FIELDS}


def set_lock(name, args, platform, access, target, base):
    locked = args["locked"]
    if type(locked) is not bool or (not locked and "message" in args):
        raise ValueError("Укажите логическое значение locked. Сообщение задаётся при блокировке.")
    flag = "scheduled-jobs-deny" if name == SCHEDULED else "sessions-deny"
    expected = {flag: "on" if locked else "off"}
    if name == SESSIONS_LOCK and locked:
        expected.update({"denied-from": ZERO_DATE, "denied-to": ZERO_DATE})
    if "message" in args:
        expected["denied-message"] = args["message"]

    def matches(state):
        desired = dict(expected)
        if "denied-message" in desired:
            desired["denied-message"] = desired["denied-message"].strip().strip('"')
        return all(state.get(key, "") in ("", ZERO_DATE) if key in ("denied-from", "denied-to")
                   else state.get(key, "") == value for key, value in desired.items())

    current = infobase_info(platform, access, target, base)
    changed = not matches(current)
    if changed:
        ras(platform, access, "infobase", "update", *target,
            *(f"--{key}={value}" for key, value in expected.items()), base=base)
        current = infobase_info(platform, access, target, base)
        if not matches(current):
            raise ValueError("RAS не подтвердил запрошенное состояние блокировки.")
    return dict(locked=locked, changed=changed)


def base_call(desk, token, name, args):
    base_id = args["base_id"]
    if name in WRITES:
        lease = desk.designer.local_operation(base_id, token)
    else:
        with desk.db() as db:
            lease = nullcontext(desk.designer.allowed_base(db, base_id, token))
    with lease as base:
        if base["kind"] != "server":
            raise ValueError("Для администрирования через RAS выберите серверную ИБ.")
        with desk.db() as db:
            access = maintenance.session_ras_access(base, server_profiles.access(db, base))
        platform = base["platform"] or desk.default
        target = maintenance.cluster_target(base, platform, access)
        if name == INFO:
            return dict(settings=public_info(infobase_info(platform, access, target, base)))
        if name in (SCHEDULED, SESSIONS_LOCK):
            return set_lock(name, args, platform, access, target, base)
        rows = maintenance._ras_session_rows(platform, access, *target)
        expected = target[1].split("=", 1)[1].lower()
        if any(row.get("infobase", "").lower() != expected for row in rows):
            raise ValueError("RAS не подтвердил принадлежность сеансов выбранной ИБ.")
        if name == SESSIONS:
            return page(sorted(rows, key=lambda row: row["session"]), "sessions", args)
        session_id = object_id(args["session_id"], "session_id")
        if not any(row["session"].lower() == session_id for row in rows):
            raise ValueError("Сеанс с указанным UUID отсутствует в выбранной ИБ.")
        ras(platform, access, "session", "terminate", target[0], f"--session={session_id}",
            "--error-message=" + args.get("message", "Сеанс завершён администратором 1С."))
        remaining = maintenance._ras_session_rows(platform, access, *target)
        terminated = not any(row["session"].lower() == session_id for row in remaining)
        return dict(session_id=session_id, terminated=terminated)


def profile_target(desk, args):
    server_id = args.get("server_id")
    if not isinstance(server_id, str) or not PROFILE_ID.fullmatch(server_id):
        raise ValueError("Укажите server_id из списка серверов 1С Диспетчера.")
    version = args.get("platform_version")
    if "platform_version" in args and (not isinstance(version, str) or not re.fullmatch(r"\d+(?:\.\d+){3}", version)):
        raise ValueError("Укажите установленную версию платформы 1С.")
    platform = desk.designer.platform({"platform": ""}, version)
    with desk.db() as db:
        profile = server_profiles.find(db, server_id)
        access = server_profiles.profile_access(profile)
    if not access["ras"]:
        raise ValueError("Укажите адрес RAS в профиле сервера 1С.")
    rows = ras(platform, access, "cluster", "list")
    port = str(access["port"])
    clusters = [row.get("cluster") for row in rows if row.get("port") == port]
    if len(clusters) != 1:
        raise ValueError("RAS должен найти ровно один кластер на порту из профиля сервера 1С.")
    return platform, access, "--cluster=" + object_id(clusters[0], "cluster")


def cluster_call(desk, name, args):
    if name in (ALL_SESSIONS, LICENSES):
        import cluster_monitor
        key = "licenses" if name==LICENSES else "sessions"
        result = cluster_monitor.snapshot(desk,dict(server_id=args.get("server_id"),version=args.get("platform_version"),
                                                   section="licenses" if name==LICENSES else "session"))
        rows = result.pop("rows")
        for row in rows:
            row.pop("revision",None)
            row.pop("context",None)
        result.pop("context",None)
        result.pop("pools",None)
        result["cluster_id"] = result.pop("cluster")
        return dict(result, **page(rows,key,args))
    platform, access, cluster = profile_target(desk, args)
    cluster_id = cluster.split("=", 1)[1]
    if name == INFOBASES:
        rows = ras(platform, access, "infobase", "summary", "list", cluster)
        rows = [public_info(row) for row in rows]
        return dict(cluster_id=cluster_id, **page(sorted(rows, key=lambda row: row.get("infobase", "")), "infobases", args))
    if name == INFO:
        infobase_id = object_id(args.get("infobase_id"), "infobase_id")
        return dict(cluster_id=cluster_id,
                    settings=public_info(infobase_info(platform, access, (cluster, "--infobase=" + infobase_id))))
    if name == PROCESSES and "process_id" not in args:
        rows = ras(platform, access, "process", "list", cluster)
        return dict(cluster_id=cluster_id, **page(sorted(rows, key=lambda row: row.get("process", "")), "processes", args))
    process_id = object_id(args["process_id"], "process_id")
    target = cluster, "--process=" + process_id
    rows = ras(platform, access, "process", "info", *target)
    if len(rows) != 1 or rows[0].get("process", "").lower() != process_id:
        raise ValueError("RAS не подтвердил идентификатор рабочего процесса в выбранном кластере.")
    if name == PROCESSES:
        return dict(cluster_id=cluster_id, process=rows[0])
    if rows[0].get("turned-on", rows[0].get("is-enable")) != "no":
        ras(platform, access, "process", "turn-off", *target)
    remaining = ras(platform, access, "process", "list", cluster)
    current = next((row for row in remaining if row.get("process", "").lower() == process_id), None)
    return dict(cluster_id=cluster_id, process_id=process_id, process=current,
                disabled=current is None or current.get("turned-on", current.get("is-enable")) == "no")


def agent_services():
    script = r"""
$ErrorActionPreference = 'Stop'
[Console]::OutputEncoding = [System.Text.UTF8Encoding]::new($false)
$services = @(Get-CimInstance Win32_Service | Where-Object {
    $_.PathName -match '^\s*(?:"[^"]*\\ragent\.exe"|[^\s"]*\\ragent\.exe)(?:\s|$)'
} | Select-Object Name, DisplayName, State | Sort-Object Name)
ConvertTo-Json -InputObject $services -Compress
"""
    raw = mcp_os.execute("WindowsPowerShell/v1.0/powershell.exe", "-NoProfile", "-NonInteractive", "-Command", script)
    rows = json.loads(raw.decode("utf-8-sig"))
    return [dict(name=row["Name"], display_name=row["DisplayName"], state=row["State"])
            for row in rows if row["Name"].casefold() not in mcp_os.BLOCKED_SERVICES]


def agent_call(args):
    action, name = args["action"], args.get("name")
    if action not in AGENT_ACTIONS or (action == "list" and "name" in args):
        raise ValueError("Укажите действие из списка. Для list поле name не требуется.")
    if action != "list" and (not isinstance(name, str) or not 1 <= len(name) <= 256):
        raise ValueError("Укажите системное имя службы из списка.")
    if action not in ("list", "status") and args.get("confirm") is not True:
        raise ValueError("Подтвердите изменение состояния службы агента 1С.")
    if not AGENT_LOCK.acquire(blocking=False):
        raise ValueError("Уже выполняется запрос к службам агента 1С.")
    try:
        services = agent_services()
        if action == "list":
            return dict(services=services)
        service = next((item for item in services if item["name"].casefold() == name.casefold()), None)
        if service is None:
            raise ValueError("Служба агента 1С с таким именем отсутствует на компьютере Диспетчера.")
        if action == "status":
            return dict(service=service)
        name = service["name"]
        result = mcp_os.manage_service({"services": {name: mcp_os.SERVICE_ACTIONS}}, name, action, True, wait_for_state=True)
        if result["state"] != (1 if action == "stop" else 4):
            raise ValueError("Windows не подтвердил запрошенное состояние службы агента 1С.")
        return dict(service=dict(service, state="Stopped" if action == "stop" else "Running"))
    finally:
        AGENT_LOCK.release()


def call(desk, token, name, args):
    scoped = name in RIGHTS and "base_id" in args
    if not scoped and not mcp_groups.common_allowed(token, name):
        raise mcp_access.Denied("Нет общего доступа к этой операции кластера или службы агента 1С.")
    if name in WRITES and args.get("confirm") is not True:
        raise ValueError("Подтвердите изменение через confirm=true.")
    if "message" in args:
        message = args["message"]
        if not isinstance(message, str) or len(message) > 512 or any(ord(char) < 32 or ord(char) == 127 for char in message):
            raise ValueError("Передайте однострочное сообщение длиной до 512 символов.")
    if scoped:
        base_id = args["base_id"]
        if not isinstance(base_id, str) or not PROFILE_ID.fullmatch(base_id):
            raise ValueError("Укажите ID серверной карточки в поле base_id.")
        if name == INFO and any(key in args for key in (*SERVER, "infobase_id")):
            raise ValueError("Укажите либо base_id, либо server_id и infobase_id.")
        if not token.get("super_access") and RIGHTS[name] not in token["grants"].get(base_id, ()):
            raise mcp_access.Denied("Токену не предоставлено право на эту операцию в выбранной базе.")
        return base_call(desk, token, name, args)
    return agent_call(args) if name == AGENT else cluster_call(desk, name, args)
