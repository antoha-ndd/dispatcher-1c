"""MCP Streamable HTTP endpoint for registered 1C infobases."""
import base64
from collections import OrderedDict
from contextlib import closing, nullcontext
from urllib.parse import parse_qs,urlsplit
import json
import re
import sqlite3
import subprocess
import threading
import uuid
from zipfile import BadZipFile

import com_bridge
import engine
import mcp_access
import mcp_groups
import mcp_cluster
import mcp_data
import mcp_users
import mcp_designer
import mcp_debug
import mcp_dispatcher
import mcp_files
import mcp_jobs
import mcp_os
import mcp_scripts
import mcp_techlog
from version import VERSION


PATH = "/mcp"
FILE_PATH = re.compile(r"/mcp/files/([a-f0-9]{32})")
MODERN = "2026-07-28"
HANDSHAKE = ("2025-11-25", "2025-06-18", "2025-03-26")
PROTOCOL_KEY = "io.modelcontextprotocol/protocolVersion"
CAPABILITIES_KEY = "io.modelcontextprotocol/clientCapabilities"
CLIENT_KEY = "io.modelcontextprotocol/clientInfo"
SESSION_HEADER = "Mcp-Session-Id"
SERVER_KEY = "io.modelcontextprotocol/serverInfo"
SERVER = dict(name="dispatcher-1c", title="Диспетчер 1С", version=VERSION)
CAPABILITIES = {"tools": {}}
IDENTIFIER = r"[^\W\d]\w*"
QUERY_TOKEN = re.compile(r'"(?:[^"]|"")*"|//[^\r\n]*|\w+|[^\s]', re.UNICODE)
COM_SLOTS = threading.BoundedSemaphore(2)


def client_info(info):
    """Keep only short, printable, self-reported labels. They never grant access."""
    def label(key, limit):
        value = info.get(key)
        if (not isinstance(value, str) or len(value) > limit or not value.isprintable()
                or re.search(r"[a-zA-Z0-9_-]{43}", value)):
            return ""
        return value.strip()

    name = label("name", 100) if isinstance(info, dict) else ""
    return (name, label("version", 64)) if name else ("", "")


class ClientSessions:
    """Legacy HTTP handshakes, private to this dispatcher and bound to the authenticated route."""
    def __init__(self):
        self.lock = threading.Lock()
        self.sessions = OrderedDict()

    def open(self, access, client):
        key = uuid.uuid4().hex
        with self.lock:
            self.sessions[key] = (access["id"], access.get("peer_id"), client)
            if len(self.sessions) > 1024:
                self.sessions.popitem(last=False)
        return key

    def find(self, access, key, *, close=False):
        with self.lock:
            found = self.sessions.get(key)
            if not found or found[:2] != (access["id"], access.get("peer_id")):
                return None
            if close:
                del self.sessions[key]
            else:
                self.sessions.move_to_end(key)
            return found[2]


def activity(db):
    result = mcp_access.activity(db)
    calls = []
    for call in result["calls"]:
        name = call["tool"]
        if name not in TOOLS and name not in mcp_designer.TOOLS and name not in mcp_os.SPECS:
            continue
        call["service"] = mcp_groups.service_title(name, call["base_id"])
        calls.append(call)
    result["calls"] = calls
    return result


def is_path(path):
    return path == PATH or FILE_PATH.fullmatch(path) is not None


def public_schema(value):
    # In JavaScript \w is ASCII. Leave Unicode 1C identifiers to server-side validation.
    if isinstance(value, dict):
        return {key:public_schema(v) for key,v in value.items()
                if key!="pattern" or not isinstance(v,str) or r"\w" not in v}
    if isinstance(value, list):
        return [public_schema(item) for item in value]
    return value


def tool(name, description, properties, required=()):
    return dict(name=name, description=description,
                inputSchema=dict(type="object", properties=properties, required=list(required),
                                 additionalProperties=False),
                annotations=dict(readOnlyHint=True, destructiveHint=False, openWorldHint=False))


BASE_ID = dict(type="string", description="Идентификатор из list_infobases.")
TOOLS = {
    item["name"]: item for item in (
        tool("list_infobases", "Показать файловые и серверные базы 1С, доступные этому клиенту.", {}),
        tool(mcp_access.REGISTRY_TOOL, "Показать все зарегистрированные в Диспетчере карточки 1С, "
             "включая веб-публикации и базы 1С 7.7. Возвращает идентификатор, название и тип.", {}),
        tool("describe_infobase", "Прочитать конфигурацию и список таблиц 1С через COM. "
             "Укажите source, чтобы получить поля объекта метаданных.",
             dict(base_id=BASE_ID, prefix=dict(type="string", maxLength=250, description="Например, Справочник."),
                  source=dict(type="string", maxLength=250, description="Например, Справочник.Номенклатура.")),
             ("base_id",)),
        tool("query_infobase", "Выполнить один запрос ВЫБРАТЬ (SELECT) на языке запросов 1С через COM.",
             dict(base_id=BASE_ID, query=dict(type="string", maxLength=16000),
                  parameters=dict(type="object", maxProperties=50,
                                  description="Значения параметров &Имя. Ключи задаются без &.",
                                  additionalProperties=mcp_data.VALUE),
                  limit=dict(type="integer", minimum=1, maximum=500, default=100)),
             ("base_id", "query")),
        tool("write_catalog_item", "Записать простые реквизиты элемента справочника 1С. "
             "Для создания передайте новый UUID и create=true.",
             dict(base_id=BASE_ID, catalog=dict(type="string", description="Имя справочника в метаданных."),
                  item_id=dict(type="string", format="uuid"), create=dict(type="boolean", default=False),
                  fields=dict(type="object", minProperties=1, maxProperties=50,
                              additionalProperties=dict(type=["string", "boolean", "number"])),
                  confirm=dict(type="boolean", const=True)),
             ("base_id", "catalog", "item_id", "fields", "confirm")),
    )
}


for name, (_, title, fields, required, write) in mcp_debug.SPECS.items():
    TOOLS[name] = tool(name, title, fields, required)
    TOOLS[name]["annotations"].update(readOnlyHint=not write, destructiveHint=write)

TOOLS["write_catalog_item"]["annotations"].update(readOnlyHint=False, destructiveHint=True)
for name, (description, properties, required) in mcp_data.SPECS.items():
    TOOLS[name] = tool(name, description, dict(base_id=BASE_ID, **properties, confirm=mcp_dispatcher.CONFIRM),
                       ("base_id", *required, "confirm"))
    TOOLS[name]["annotations"].update(readOnlyHint=False, destructiveHint=True)
for name, (description, properties, required) in (mcp_jobs.SPECS | mcp_users.SPECS).items():
    properties = dict(base_id=BASE_ID, **properties)
    if name in mcp_jobs.WRITES or name in mcp_users.WRITES:
        properties["confirm"] = mcp_dispatcher.CONFIRM
        required = (*required, "confirm")
    TOOLS[name] = tool(name, description, properties, ("base_id", *required))
    if name in mcp_jobs.WRITES or name in mcp_users.WRITES:
        TOOLS[name]["annotations"].update(readOnlyHint=False, destructiveHint=True, openWorldHint=name == mcp_jobs.RUN)
for name, (description, properties, required) in mcp_techlog.SPECS.items():
    TOOLS[name] = tool(name, description, properties, required)
    if name in mcp_techlog.WRITES:
        TOOLS[name]["annotations"].update(readOnlyHint=False, destructiveHint=True, openWorldHint=True)
for name, (description, properties, required) in mcp_cluster.SPECS.items():
    if name in mcp_cluster.WRITES:
        properties = properties | {"confirm": mcp_cluster.CONFIRM}
        required = (*required, "confirm")
    TOOLS[name] = tool(name, description, properties, required)
    TOOLS[name]["annotations"]["openWorldHint"] = True
    if name in mcp_cluster.WRITES or name == mcp_cluster.AGENT:
        TOOLS[name]["annotations"].update(readOnlyHint=False, destructiveHint=True)
DISPATCHER_GLOBAL_TOOLS = mcp_dispatcher.GLOBAL_TOOLS
for name, spec in mcp_dispatcher.TOOLS.items():
    properties = spec.properties
    required = spec.required
    if spec.write:
        properties = properties | {"confirm": mcp_dispatcher.CONFIRM}
        required = (*required, "confirm")
    TOOLS[name] = tool(name, spec.description, properties, required)
    if spec.write:
        TOOLS[name]["annotations"].update(readOnlyHint=False, destructiveHint=True)
    if spec.group in ("operations", "storage"):
        TOOLS[name]["annotations"]["openWorldHint"] = True

BASIC_RIGHTS = {
    "describe_infobase": mcp_access.CONFIG_READ,
    "query_infobase": mcp_access.DATA_READ,
    "write_catalog_item": mcp_access.DATA_WRITE,
    **dict.fromkeys(mcp_data.SPECS, mcp_access.DATA_WRITE),
    **mcp_jobs.RIGHTS,
    **mcp_users.RIGHTS,
}


def base_kinds(name):
    if name in mcp_cluster.RIGHTS or name == mcp_jobs.RUN:
        return ("server",)
    if name in mcp_debug.SPECS and mcp_debug.SPECS[name][0] != "admin":
        return ("server","file")
    if name in mcp_designer.TOOLS or name in BASIC_RIGHTS:
        return ("server","file")
    return ()


def tool_catalog(*, include_super_only=True):
    entries = _catalog(include_super_only=include_super_only)
    for entry in entries:
        entry["kinds"] = list(base_kinds(entry["name"]))
    return entries


def _catalog(*, include_super_only):
    base_groups = dict.fromkeys(mcp_jobs.SPECS, "infobase_jobs")
    base_groups.update(dict.fromkeys(mcp_users.SPECS, "users"))
    base_groups[mcp_jobs.EVENT_LOG] = "event_log"
    return [
        *[dict(name=name, group="debug_" + group, description=title,
               **(dict(group_required=True) if group=="admin" else dict(base_rights=[[mcp_access.CONFIG_READ]])))
          for name,(group,title,*_) in mcp_debug.SPECS.items()],
        *[dict(name=name, group="registry", description=TOOLS[name]["description"],
               base_rights=[[]] if name == "list_infobases" else None)
          for name in ("list_infobases", mcp_access.REGISTRY_TOOL)],
        *[dict(name=name, group=base_groups.get(name, "data"),
               description=TOOLS[name]["description"], base_rights=[[right]])
          for name, right in BASIC_RIGHTS.items()],
        *[dict(name=name, group=spec.group, description=spec.description,
               base_rights=[[right] for right in spec.rights] if spec.rights else None)
          for name, spec in mcp_dispatcher.TOOLS.items()],
        *[dict(name=name, group="techlog", description=TOOLS[name]["description"], group_required=True)
          for name in mcp_techlog.SPECS if include_super_only],
        *[dict(name=name, group="cluster", description=TOOLS[name]["description"], base_rights=[[right]])
          for name, right in mcp_cluster.RIGHTS.items()],
        *[dict(name=name, group="cluster", description=TOOLS[name]["description"], group_required=True)
          for name in mcp_cluster.SPECS if name in mcp_cluster.GLOBAL_TOOLS and include_super_only],
        *[dict(name=name, group="extensions" if name in mcp_designer.EXTENSION_TOOLS else mcp_designer.GROUPS.get(name,"designer"),
               description=spec.description,
               base_rights=[sorted(rights) for rights in mcp_designer.base_requirements(name)])
          for name, spec in mcp_designer.TOOLS.items()],
        *[dict(name=name, group="powershell" if name in mcp_scripts.SPECS else "os", description=description)
          for name, (_, description, _) in mcp_os.SPECS.items()],
    ]


def explicit_tool(name):
    return (name in mcp_debug.SPECS or name in mcp_os.v8.SPECS or name in mcp_users.SPECS or name in mcp_designer.GROUPS
            or name in mcp_data.SPECS or name in mcp_dispatcher.TOOLS or name in mcp_scripts.SPECS or name in mcp_jobs.SPECS
            or name in mcp_techlog.SPECS or name in mcp_cluster.SPECS or name == mcp_os.PROGRAM_START)


def available_tool(access, name, policy, *, by_base=False):
    dispatcher = mcp_dispatcher.TOOLS.get(name)
    if not mcp_access.tool_enabled(access, name, explicit=explicit_tool(name)):
        return False
    if not by_base and name == mcp_cluster.INFO and mcp_groups.common_allowed(access, name):
        return True
    access = mcp_groups.scoped(access, name, by_base=by_base)
    if access is None:
        return False
    kinds = base_kinds(name)
    if kinds and "base_kinds" in access and not access.get("super_access"):
        access = dict(access, grants={k:v for k,v in access["grants"].items()
                                      if access["base_kinds"].get(k) in kinds})
    if name in mcp_debug.SPECS:
        return (mcp_groups.common_allowed(access, name) if not kinds else access.get("super_access")
                or bool(access.get("permissions") and access["grants"]))
    if name in mcp_techlog.SPECS or name in mcp_cluster.GLOBAL_TOOLS:
        return mcp_groups.common_allowed(access, name)
    if dispatcher:
        return (not dispatcher.rights or access.get("super_access")
                or any(mcp_dispatcher.permits_base(access, base_id, dispatcher.rights) for base_id in access["grants"]))
    if name in mcp_os.SPECS:
        return policy is not None and mcp_os.permits(policy, mcp_os.SPECS[name][0])
    if name in mcp_designer.TOOLS:
        return mcp_designer.permits(access, name)
    right = BASIC_RIGHTS.get(name) or mcp_cluster.RIGHTS.get(name)
    if right:
        return access.get("super_access") or any(right in rights for rights in access["grants"].values())
    return name != "list_infobases" or access.get("super_access") or access.get("tools") is None or bool(access["grants"])


def issue_token(desk, db, data):
    owner = data.get("owner")
    super_access = data.get("super_access", False)
    grants = data.get("grants", {})
    profile = data.get("os_profile", "")
    selected = data.get("tools")
    if type(super_access) is not bool or not isinstance(profile, str):
        raise ValueError("Проверьте режим доступа и профиль ОС.")
    if "permissions" in data:
        if super_access or "tools" in data or "grants" in data:
            raise ValueError("Нельзя совмещать группы с полным доступом или отдельными инструментами.")
        policy = mcp_os.policy_for(desk.root, profile) if profile else None
        kinds = dict(db.execute("SELECT id,kind FROM bases WHERE id NOT IN (SELECT id FROM archived_bases)"))
        requested = data["permissions"]
        os_keys = requested.get("windows") if isinstance(requested, dict) else None
        program = isinstance(os_keys, list) and "program.write" in os_keys
        permissions, grants, selected = mcp_groups.expand(
            requested, kinds, tool_catalog(), mcp_os.profile_groups(policy, program=program) if policy else {})
        if policy and not permissions["windows"]:
            raise ValueError("Для выбранного профиля ОС укажите права Windows.")
        return mcp_access.issue(db, owner, grants, tools=selected, permissions=permissions,
                                os_profile=profile + ":" + policy["fingerprint"] if policy else "")
    if super_access:
        if grants != {} or profile or selected is not None:
            raise ValueError("Для супер-токена действует полный доступ.")
        return mcp_access.issue(db, owner, {}, super_access=True)
    if not isinstance(grants, dict) or any(
        not isinstance(rights, list) or not rights or any(right not in mcp_access.PERMISSIONS for right in rights)
        for rights in grants.values()
    ):
        raise ValueError("Проверьте базы и права доступа к ним.")
    policy = mcp_os.policy_for(desk.root, profile) if profile else None
    if selected is not None:
        known = TOOLS.keys() | mcp_designer.TOOLS.keys() | mcp_os.SPECS.keys()
        if (not isinstance(selected, list) or not 1 <= len(selected) <= len(known)
                or any(not isinstance(name, str) or name not in known for name in selected)
                or len(set(selected)) != len(selected)):
            raise ValueError("Выберите инструменты MCP из списка.")
        access = dict(grants=grants, legacy=None, tools=selected,
                      base_kinds=dict(db.execute("SELECT id,kind FROM bases")))
        if any(not available_tool(access, name, policy) for name in selected):
            raise ValueError("Для выбранных инструментов назначьте права по базам или выберите профиль ОС.")
    elif policy or any(right not in mcp_access.COM_PERMISSIONS for rights in grants.values() for right in rights):
        raise ValueError("Для прав управления Диспетчером и профиля ОС выберите инструменты MCP.")
    return mcp_access.issue(db, owner, grants, os_profile=profile + ":" + policy["fingerprint"] if policy else "",
                            tools=selected)


def configure_token(directory, base_ids, *, revoke=False, designer=""):
    database = (directory / "desk.sqlite3").resolve()
    if not database.is_file():
        raise ValueError("Каталог не инициализирован. Запустите Диспетчер 1С с этим каталогом данных.")
    with closing(sqlite3.connect(database.as_uri() + "?mode=rw", uri=True, timeout=30)) as db, db:
        db.execute("BEGIN IMMEDIATE")
        mcp_access.prepare(db)
        db.row_factory = sqlite3.Row
        return mcp_access.replace_cli_token(db, list(dict.fromkeys(base_ids)), designer, revoke)


def authorize(handler):
    if len(handler.headers.get_all("Host", [])) != 1:
        handler.answer({"error": "Недопустимый заголовок Host."}, 403)
        return None
    host = handler.headers["Host"]
    expected = "http://" + host
    origin = handler.headers.get_all("Origin", [])
    if origin and origin != [expected]:
        handler.answer({"error": "Origin не разрешён."}, 403)
        return None
    headers = handler.headers.get_all("Authorization", [])
    if len(headers) == 1 and (match := re.fullmatch(r"Bearer ([a-zA-Z0-9_-]{43})", headers[0], re.IGNORECASE)):
        with handler.server.desk.db() as db:
            access = mcp_access.lookup(db, mcp_access.token_digest(match[1]))
        peer = getattr(handler, "node_id", None)
        if access and (not peer or handler.node_active()) and (
                not access["node_peer"] or peer == access["node_peer"] and handler.node_grant == access["node_grant"]):
            return dict(access, via_node=bool(peer), peer_id=peer, node_active=getattr(handler, "node_active", None))
    handler.headers_for(401, "application/json", 0)
    handler.send_header("WWW-Authenticate", 'Bearer realm="Dispatcher1C MCP"')
    handler.end_headers()
    return None


def read_query(text):
    if not isinstance(text, str) or not text or len(text) > 16000:
        raise ValueError("Укажите текст запроса длиной до 16 000 символов.")
    tokens = ["<string>" if match[0].startswith('"') and len(match[0]) > 1 else match[0].upper()
              for match in QUERY_TOKEN.finditer(text) if not match[0].startswith("//")]
    if tokens and tokens[-1] == ";":
        tokens.pop()
    forbidden = {";", '"', "ПОМЕСТИТЬ", "INTO", "УНИЧТОЖИТЬ", "DROP"}
    if (not tokens or tokens[0] not in ("ВЫБРАТЬ", "SELECT") or forbidden.intersection(tokens)
            or any(pair in (("ДЛЯ", "ИЗМЕНЕНИЯ"), ("FOR", "UPDATE")) for pair in zip(tokens, tokens[1:]))):
        raise ValueError("Разрешён один запрос ВЫБРАТЬ без временных таблиц и блокировки для изменения.")
    return text


def query_parameters(values):
    return [] if values == {} else mcp_data.fields(values, limit=50)


def catalog_options(arguments):
    catalog, item_id = arguments["catalog"], arguments["item_id"]
    create = arguments.get("create", False)
    if (not isinstance(catalog, str) or not re.fullmatch(IDENTIFIER, catalog) or len(catalog) > 128
            or not isinstance(item_id, str)
            or not re.fullmatch(r"[a-fA-F0-9]{8}(?:-[a-fA-F0-9]{4}){3}-[a-fA-F0-9]{12}", item_id)
            or not uuid.UUID(item_id).int or type(create) is not bool or arguments["confirm"] is not True):
        raise ValueError("Укажите имя справочника, UUID элемента и подтвердите запись.")
    fields = mcp_data.fields(arguments["fields"], limit=50)
    if any(isinstance(field["value"], dict) for field in fields):
        raise ValueError("Для сложных значений используйте write_infobase_object.")
    return dict(catalog=catalog, item_id=item_id, create=create, fields=fields)


def call_tool(desk, access, name, arguments):
    if name in mcp_debug.SPECS:
        return desk.debugger.call(access, name, arguments)
    if name in mcp_techlog.SPECS:
        if not mcp_groups.common_allowed(access, name):
            raise mcp_access.Denied("Для технологического журнала требуется право группы или супер-токен.")
        return desk.techlog.call(name, arguments)
    if name in mcp_dispatcher.TOOLS:
        return mcp_dispatcher.call(desk, access, name, arguments)
    schema = TOOLS[name]["inputSchema"]
    if (not isinstance(arguments, dict) or not arguments.keys() <= schema["properties"].keys()
            or not set(schema["required"]) <= arguments.keys()):
        raise ValueError("Проверьте аргументы инструмента.")
    if name in mcp_cluster.SPECS:
        return mcp_cluster.call(desk, access, name, arguments)
    if name in ("list_infobases", mcp_access.REGISTRY_TOOL):
        with desk.db() as db:
            rows = db.execute("""SELECT b.id,b.name,b.kind FROM bases b JOIN registry_bases r ON r.base_id=b.id WHERE ? OR (
                b.kind IN ('file','server') AND (? OR b.id IN (SELECT value FROM json_each(?))))
                ORDER BY b.name COLLATE NOCASE,b.id""",
                              (name == mcp_access.REGISTRY_TOOL, access.get("super_access", False),
                               json.dumps(list(access["grants"]))))
            return {"infobases": [dict(row) for row in rows]}
    base_id = arguments["base_id"]
    if not isinstance(base_id, str) or not (access.get("super_access")
                                           or BASIC_RIGHTS[name] in access["grants"].get(base_id, ())):
        raise mcp_access.Denied("Токену не предоставлено право на эту операцию в выбранной базе.")
    if name in mcp_jobs.SPECS:
        return mcp_jobs.call(desk, access, name, arguments, COM_SLOTS)
    if name == "query_infobase":
        limit = arguments.get("limit", 100)
        if type(limit) is not int or not 1 <= limit <= 500:
            raise ValueError("Лимит строк должен быть целым числом от 1 до 500.")
        operation = "mcp_query"
        options = dict(query=read_query(arguments["query"]), limit=limit,
                       parameters=query_parameters(arguments.get("parameters", {})))
    elif name in mcp_data.SPECS:
        operation, options = "mcp_" + name, mcp_data.options(name, arguments)
    elif name in mcp_users.SPECS:
        operation, options = "mcp_" + name, mcp_users.options(name, arguments)
    elif name == "write_catalog_item":
        operation, options = "mcp_write_catalog", catalog_options(arguments)
    else:
        source, prefix = arguments.get("source", ""), arguments.get("prefix", "")
        if any(not isinstance(value, str) or len(value) > 250 for value in (source, prefix)):
            raise ValueError("Укажите имя источника или префикс длиной до 250 символов.")
        if source and (prefix or not re.fullmatch(rf"{IDENTIFIER}\.{IDENTIFIER}", source)):
            raise ValueError("Укажите либо префикс, либо имя в формате ВидОбъекта.Имя.")
        operation, options = "mcp_describe", dict(source=source, prefix=prefix)
    with desk.db() as db:
        row = db.execute("""SELECT b.id,b.kind,b.connection,b.platform,b.user,b.secret FROM bases b
            JOIN mcp_tokens t ON t.digest=? AND t.revoked IS NULL
            WHERE b.id=? AND b.kind IN ('file','server') AND (t.super_access=1 OR EXISTS (
                SELECT 1 FROM json_each(t.grants) g, json_each(g.value) r
                WHERE g.key=b.id AND r.value=?))""",(access["digest"],base_id,BASIC_RIGHTS[name])).fetchone()
    if not row:
        raise mcp_access.Denied("Информационная база недоступна этому клиенту.")
    if not COM_SLOTS.acquire(blocking=False):
        raise ValueError("Оба соединения 1С заняты. Повторите вызов после завершения запросов.")
    try:
        lease = (desk.designer.local_operation(base_id, access)
                 if BASIC_RIGHTS[name] == mcp_access.DATA_WRITE or name in mcp_users.WRITES
                 else nullcontext(dict(row)))
        with lease as base:
            credentials = engine.com_credentials(base)
            if credentials is None:
                raise ValueError("Файл информационной базы 1С не найден.")
            try:
                return com_bridge.call_for_base(base, desk.base_platform(base), operation,
                                       timeout=engine.infobase_com_timeout(base, 45), **credentials, **options)
            except com_bridge.OutcomeUnknown as exc:
                if name not in mcp_data.SPECS:
                    raise
                target = options["source"]
                if "item_id" in options:
                    target += " " + options["item_id"]
                raise com_bridge.OutcomeUnknown(
                    f"Запись не подтверждена. Перед повтором проверьте {target}. {exc}") from exc
    finally:
        COM_SLOTS.release()


def rpc_error(request_id, code, message, status=200, **details):
    error = dict(code=code, message=message)
    if details:
        error["data"] = details
    return status, dict(jsonrpc="2.0", id=request_id, error=error)


def header_name(header):
    if header.startswith("=?base64?") and header.endswith("?="):
        try:
            return base64.b64decode(header[9:-2], validate=True).decode("utf-8")
        except ValueError:
            return None
    return header


def extension_target(name, args, result=None):
    if not isinstance(args,dict) or not isinstance(name,str) or name not in mcp_designer.EXTENSION_TOOLS:
        return ""
    def label(value):
        return re.sub(r"[\x00-\x1f\x7f]", " ", str(value)[:160])
    names = args.get("names", [args.get("name","")])
    target = "Все расширения" if args.get("all_extensions") else ", ".join(
        label(v) for v in names[:100] if isinstance(v,str)) if isinstance(names,list) else ""
    if type(args.get("active")) is bool:
        target = ("Включить · " if args["active"] else "Отключить · ") + target
    if result and result.get("outcomes"):
        states = dict(confirmed="проверено", unknown="неизвестно", mismatch="расхождение",not_started="не начато")
        target += " | " + ", ".join(label(row["name"])+" — "+states[row["status"]]
                                    for row in result["outcomes"])
    return target


PANEL_RIGHTS = {
    **mcp_jobs.RIGHTS, **mcp_cluster.RIGHTS,
    "list_infobase_extensions": mcp_access.CONFIG_READ,
    "check_infobase_extension_applicability": mcp_access.CONFIG_READ,
    "set_infobase_extensions_active": mcp_access.CONFIG_WRITE,
}


def panel_call(desk, data):
    name, args = data.get("name"), data.get("arguments")
    if not isinstance(name, str) or name not in PANEL_RIGHTS or not isinstance(args, dict):
        raise ValueError("Команда недоступна в карточке базы.")
    base_id = args.get("base_id")
    if not isinstance(base_id, str) or not re.fullmatch(r"[a-f0-9]{32}", base_id):
        raise ValueError("Выберите информационную базу.")
    with desk.db() as db:
        row = db.execute("SELECT kind,connection FROM bases WHERE id=?", (base_id,)).fetchone()
    if not row or row["connection"] != data.get("connection") or row["kind"] not in base_kinds(name):
        raise ValueError("Проверьте тип базы и подключение. Обновите карточку.")
    if name in (*mcp_jobs.WRITES, *mcp_cluster.WRITES, "set_infobase_extensions_active") and args.get("confirm") is not True:
        raise ValueError("Подтвердите изменение в выбранной базе.")
    scope = mcp_designer.PanelOperation(id="web", owner="Веб-интерфейс", digest=uuid.uuid4().hex,
        grants={base_id:[PANEL_RIGHTS[name]]}, connection=row["connection"], legacy=None, tools=[name])
    result = invoke_tool(desk, scope, dict(name=name, arguments=args), MODERN, True)
    if "structuredContent" in result:
        return result["structuredContent"]
    raise ValueError(result["content"][0]["text"])


def token_details(desk, identifier):
    with desk.db() as db:
        token = db.execute("SELECT digest FROM mcp_tokens WHERE id=? AND revoked IS NULL", (identifier,)).fetchone()
        if not token:
            raise ValueError("Токен отозван или не найден.")
        access = mcp_access.lookup(db, token[0])
        if access["super_access"]:
            access["base_kinds"] = dict(db.execute("SELECT id,kind FROM bases"))
    try:
        policy = desk.os_management.policy(access)
    except (ValueError, mcp_access.Denied, OSError):
        policy = None
    catalog = tool_catalog()
    effective = [i for i in catalog if available_tool(access, i["name"], policy)]
    by_base = {}
    for key, kind in access["base_kinds"].items():
        scope = dict(access, grants={key:access["grants"].get(key, [])})
        by_base[key] = [i["name"] for i in effective if i.get("base_rights")
                        and (not i["kinds"] or kind in i["kinds"]) and available_tool(scope, i["name"], policy, by_base=True)]
    return dict(bases=by_base, common=[i["name"] for i in effective if not i.get("base_rights")
                                       or i["name"] == mcp_cluster.INFO and mcp_groups.common_allowed(access, i["name"])],
                unavailable=sorted(set(access["tools"] or []) - {i["name"] for i in effective}))


def invoke_tool(desk, access, params, version, modern, *, client=("", "")):
    name = params.get("name")
    os_tool=isinstance(name,str) and name in mcp_os.SPECS
    known = isinstance(name, str) and (name in TOOLS or name in mcp_designer.TOOLS or os_tool)
    args = params.get("arguments", {})
    base_id = args.get("base_id", "") if isinstance(args, dict) else ""
    if not isinstance(base_id, str) or not re.fullmatch(r"[a-f0-9]{32}", base_id):
        base_id = ""
    dispatcher_tool = isinstance(name, str) and name in mcp_dispatcher.TOOLS
    target = mcp_os.audit_target(args) if os_tool else extension_target(name,args)
    if known and isinstance(args,dict):
        if name in mcp_users.SPECS:
            identifier = args.get("user_id")
            if isinstance(identifier,str) and re.fullmatch(r"[a-fA-F0-9-]{36}",identifier):
                target = identifier
        elif name in mcp_designer.GROUPS:
            scope = args.get("extension","Основная конфигурация")
            item = args.get("name",args.get("object",args.get("path","")))
            if all(isinstance(s,str) and re.fullmatch(r"[\w./\\ ]{0,400}",s) for s in (scope,item)):
                target = (scope+" "+item).strip()[:250]
    if known and name in mcp_data.SPECS and isinstance(args, dict):
        source = args.get("source")
        if isinstance(source, str) and re.fullmatch(rf"{IDENTIFIER}\.{IDENTIFIER}", source):
            target = source[:250]
    if dispatcher_tool and isinstance(args, dict):
        identifier = args.get("job_id", args.get("id", ""))
        if isinstance(identifier, str) and re.fullmatch(r"[a-f0-9]{32}", identifier):
            target = identifier
    if known and name in mcp_jobs.SPECS and isinstance(args, dict):
        identifier = args.get("scheduled_job_id", args.get("background_job_id"))
        if isinstance(identifier, str) and re.fullmatch(r"[a-fA-F0-9-]{36}", identifier):
            target = identifier
    if known and (name in mcp_techlog.SPECS or name in mcp_debug.SPECS) and isinstance(args, dict):
        identifier = args.get("session_id")
        if isinstance(identifier, str) and re.fullmatch(r"[a-f0-9]{32}", identifier):
            target = identifier
    if known and name in mcp_cluster.SPECS and isinstance(args, dict):
        target = mcp_cluster.audit_target(args)
    with desk.db() as db:
        event = mcp_access.start_event(db, access, name if known else "unknown_tool", base_id,
                                       target=target, client=client)
    status = "error"
    try:
        if not known:
            return None
        if isinstance(access, mcp_designer.PanelOperation):
            active = access
        else:
            with desk.db() as db:
                active = mcp_access.lookup(db, access["digest"])
        if active is None:
            raise mcp_access.Denied("Доступ по этому токену отозван.")
        if not mcp_access.tool_enabled(active, name, explicit=explicit_tool(name)):
            raise mcp_access.Denied("Токену не предоставлен доступ к этому инструменту MCP.")
        active = mcp_groups.require(active, name, args)
        if base_id:
            with desk.db() as db:
                if db.execute("SELECT 1 FROM archived_bases WHERE id=?",(base_id,)).fetchone():
                    raise mcp_access.Denied("Информационная база недоступна этому клиенту.")
        if os_tool:
            active.update(via_node=access.get("via_node",False), peer_id=access.get("peer_id"),
                          node_active=access.get("node_active"))
            value=desk.os_management.call(active,name,args)
            if active["via_node"] and "http_path" in value:
                value["http_path"] = "/nodes/" + desk.nodes.id + value["http_path"]
        else:
            value = (call_tool(desk, active, name, args) if name in TOOLS
                     else desk.designer.call(active, name, args))
        if name == "set_infobase_extensions_active":
            target = extension_target(name,args,value)
        result = dict(content=[dict(type="text", text=json.dumps(value, ensure_ascii=False))])
        if value.get("ok") is False:
            if any(r["status"]=="unknown" for r in value.get("outcomes",[])):
                status = "uncertain"
            result["isError"] = True
        else:
            status = "success"
        if version != "2025-03-26" or modern:
            result["structuredContent"] = value
        return result
    except mcp_access.Denied as exc:
        status = "denied"
        message = str(exc)
    except com_bridge.OutcomeUnknown as exc:
        status = "uncertain"
        message = str(exc)
    except subprocess.TimeoutExpired:
        message = "Истекло время выполнения операции."
    except BadZipFile:
        message = "Не удалось прочитать архив или пакет обновления."
    except (OSError, sqlite3.Error):
        message = ("Не удалось выполнить операцию ОС." if os_tool else
                   "Не удалось выполнить операцию Диспетчера." if dispatcher_tool else
                   "Не удалось выполнить локальное обращение к базе.")
    except ValueError as exc:
        message = str(exc)
    finally:
        with desk.db() as db:
            if name == "set_infobase_extensions_active":
                db.execute("UPDATE mcp_journal SET target=? WHERE id=?", (target,event))
            mcp_access.finish_event(db, event, status)
    return dict(content=[dict(type="text", text=message)], isError=True)


def dispatch(desk, headers, request, access, *, response_headers=None):
    if (not isinstance(request, dict) or request.get("jsonrpc") != "2.0"
            or not isinstance(request.get("method"), str) or not request["method"]
            or "id" in request and type(request["id"]) not in (int, str)):
        return rpc_error(None, -32600, "Invalid Request", 400)
    request_id, method = request.get("id"), request["method"]
    params = request.get("params", {})
    if not isinstance(params, dict):
        return rpc_error(request_id, -32602, "Invalid params", 400)
    version = headers.get("MCP-Protocol-Version", HANDSHAKE[-1])
    modern = version not in HANDSHAKE or headers.get("Mcp-Method") is not None or (
        isinstance(params.get("_meta"), dict) and PROTOCOL_KEY in params["_meta"])
    if modern:
        metadata = params.get("_meta")
        if (not isinstance(metadata, dict) or not isinstance(metadata.get(PROTOCOL_KEY), str)
                or not isinstance(metadata.get(CAPABILITIES_KEY), dict) or request_id is None):
            return rpc_error(request_id, -32602, "Invalid MCP metadata", 400)
        if (headers.get("MCP-Protocol-Version") != metadata[PROTOCOL_KEY] or headers.get("Mcp-Method") != method
                or method == "tools/call" and header_name(headers.get("Mcp-Name", "")) != params.get("name")):
            return rpc_error(request_id, -32020, "Header mismatch", 400)
        if version != MODERN:
            return rpc_error(request_id, -32022, "Unsupported protocol version", 400,
                             supported=[MODERN, *HANDSHAKE], requested=version)
    client = ("", "")
    if modern:
        client = client_info(metadata.get(CLIENT_KEY))
    elif SESSION_HEADER in headers:
        client = desk.mcp_sessions.find(access, headers[SESSION_HEADER])
        if client is None:
            return rpc_error(request_id, -32001, "Unknown MCP session", 404)
    if request_id is None:
        return (202, None) if method.startswith("notifications/") else rpc_error(None, -32600, "Invalid Request", 400)

    if method == "initialize" and not modern:
        requested = params.get("protocolVersion")
        if not isinstance(requested, str):
            return rpc_error(request_id, -32602, "Invalid protocolVersion")
        result = dict(protocolVersion=requested if requested in HANDSHAKE else HANDSHAKE[0],
                      serverInfo=SERVER, capabilities=CAPABILITIES)
        client = client_info(params.get("clientInfo"))
        if client[0] and response_headers is not None:
            response_headers[SESSION_HEADER] = desk.mcp_sessions.open(access, client)
    elif method == "server/discover" and modern:
        result = dict(resultType="complete", supportedVersions=[MODERN, *HANDSHAKE], capabilities=CAPABILITIES)
    elif method == "ping":
        result = {}
    elif method == "tools/list":
        available = [mcp_groups.service_schema(spec, access) for name, spec in TOOLS.items()
                     if available_tool(access, name, None)]
        for name, spec in mcp_designer.TOOLS.items():
            if not available_tool(access, name, None):
                continue
            entry = tool(name, spec.description, *mcp_designer.schema(spec))
            entry["inputSchema"] = public_schema(entry["inputSchema"])
            if spec.admin or name in ("agent_start", "agent_stop", "infobase_connect", "infobase_disconnect",
                                      "config_dump_to_file", "config_dump_to_xml", "metadata_export"):
                entry["annotations"].update(readOnlyHint=False, destructiveHint=spec.admin)
            available.append(entry)
        if access.get("os_profile") or access.get("super_access"):
            try:
                policy=desk.os_management.policy(access)
            except (mcp_access.Denied,ValueError,OSError):
                pass
            else:
                for name,(_,description,properties) in mcp_os.SPECS.items():
                    if available_tool(access, name, policy):
                        entry=tool(name,description,properties,[k for k,p in properties.items() if "default" not in p])
                        entry["annotations"].update(
                            readOnlyHint=name in mcp_os.READ_ONLY,
                            destructiveHint=name in mcp_scripts.DESTRUCTIVE
                            or name in ("os_file_delete","os_upload_commit","os_service","os_process_stop","v8unpack_stop",mcp_os.PROGRAM_START),
                            openWorldHint=name in ("os_script_run",mcp_os.PROGRAM_START))
                        available.append(mcp_groups.service_schema(entry, access, policy))
        result = dict(tools=available)
    elif method == "tools/call":
        result = invoke_tool(desk, access, params, version, modern, client=client)
        if result is None:
            return rpc_error(request_id, -32602, "Unknown tool")
    else:
        return rpc_error(request_id, -32601, "Method not found", 404 if modern or method == "server/discover" else 200)
    if client[0] and (method == "initialize" or modern and method in ("server/discover", "tools/list")):
        with desk.db() as db:
            mcp_access.remember_client(db, access["id"], client)
    if modern:
        result["_meta"] = {SERVER_KEY: SERVER}
        if method in ("tools/list", "tools/call"):
            result["resultType"] = "complete"
    return 200, dict(jsonrpc="2.0", id=request_id, result=result)


def handle(handler):
    control = getattr(handler.server, "control", handler.server)
    try:
        access = authorize(handler)
        if access is None:
            return
        path=urlsplit(handler.path)
        if match:=FILE_PATH.fullmatch(path.path):
            return handle_file(handler,control,access,match[1],path.query)
        session_ids = handler.headers.get_all(SESSION_HEADER, [])
        if len(session_ids) > 1:
            return handler.answer({"error": "Повтор заголовка сеанса MCP."}, 400)
        if handler.command == "DELETE" and session_ids:
            closed = handler.server.desk.mcp_sessions.find(access, session_ids[0], close=True)
            handler.headers_for(204 if closed else 404, "application/json", None if closed else 0)
            return handler.end_headers()
        if handler.command != "POST":
            handler.headers_for(405, "application/json", 0)
            handler.send_header("Allow", "POST")
            return handler.end_headers()
        if handler.headers.get_content_type() != "application/json":
            return handler.answer({"error": "Ожидается application/json."}, 415)
        sizes = handler.headers.get_all("Content-Length", [])
        if handler.headers.get("Transfer-Encoding") is not None or len(sizes) != 1 or not re.fullmatch(r"[0-9]{1,10}", sizes[0]):
            return handler.answer({"error": "Ожидается Content-Length."}, 400)
        size = int(sizes[0])
        if size > 4 * 1024 * 1024:
            return handler.answer({"error": "Запрос слишком велик."}, 413)
        response_headers = {}
        try:
            body = json.loads(handler.rfile.read(size).decode("utf-8"))
            # Reject escaped lone surrogate characters before passing JSON to COM or echoing IDs.
            json.dumps(body, ensure_ascii=False).encode("utf-8")
        except (ValueError, RecursionError):
            status, response = rpc_error(None, -32700, "Parse error", 400)
        else:
            with control.request_lock:
                gate=getattr(control,"startup_gate",None)
                if gate and gate.is_file():
                    return handler.answer({"error": "Проверяется запуск новой версии диспетчера."},503)
                if handler.server.desk.stopping.is_set():
                    return handler.answer({"error": "Диспетчер завершает работу."}, 503)
                control.active_posts += 1
            try:
                status, response = dispatch(handler.server.desk, handler.headers, body, access,
                                            response_headers=response_headers if getattr(handler, "mcp_sessions", True) else None)
            finally:
                with control.request_lock:
                    control.active_posts -= 1
        if response is not None:
            return handler.answer(response, status, headers=response_headers)
        handler.headers_for(status, "application/json", 0)
        handler.end_headers()
    except (ConnectionAbortedError, ConnectionResetError, BrokenPipeError, TimeoutError):
        pass


def handle_file(handler,control,access,identifier,query):
    desk=handler.server.desk
    method=handler.command
    if method not in ("GET","POST"):
        handler.headers_for(405,"application/json",0)
        handler.send_header("Allow","GET, POST")
        return handler.end_headers()
    with control.request_lock:
        gate=getattr(control,"startup_gate",None)
        if desk.stopping.is_set() or gate and gate.is_file():
            return handler.answer({"error":"Диспетчер временно недоступен."},503)
        control.active_posts+=1
    event=None
    status="error"
    try:
        with desk.db() as db:
            active=mcp_access.lookup(db,access["digest"])
            event=mcp_access.start_event(db,access,"os_transfer_http_"+method.lower(),target=identifier)
        if active is None:
            raise mcp_access.Denied("Доступ отозван.")
        name = "os_upload_chunk" if method == "POST" else "os_download_chunk"
        if not mcp_access.tool_enabled(active, name) or mcp_groups.scoped(active, name) is None:
            raise mcp_access.Denied("Токену не предоставлен доступ к передаче порций файла.")
        active.update(via_node=access.get("via_node",False), peer_id=access.get("peer_id"),
                          node_active=access.get("node_active"))
        policy=desk.os_management.policy(active)
        params=parse_qs(query,strict_parsing=True,max_num_fields=2)
        if not params.keys()<={"offset","size"} or any(len(values)!=1 or not re.fullmatch(r"[0-9]{1,14}",values[0])
                                                      for values in params.values()):
            raise ValueError("Недопустимые параметры порции файла.")
        offset=int(params.get("offset",["0"])[0])
        if method=="POST":
            sizes=handler.headers.get_all("Content-Length",[])
            if (handler.headers.get_content_type()!="application/octet-stream" or len(sizes)!=1
                or not re.fullmatch(r"[0-9]{1,10}",sizes[0]) or handler.headers.get("Transfer-Encoding") is not None
                or "size" in params):
                raise ValueError("Ожидается бинарная порция с Content-Length и позицией offset.")
            size=mcp_files.number(int(sizes[0]),0,mcp_files.HTTP_CHUNK)
            data=handler.rfile.read(size)
            if len(data)!=size:
                raise ValueError("Получена неполная порция.")
            result=desk.os_management.files.upload(active,policy,identifier,offset,data)
            status="success"
            return handler.answer(result)
        size=int(params.get("size",[mcp_files.HTTP_CHUNK])[0])
        data,next_offset,total=desk.os_management.files.download(active,policy,identifier,offset,size,mcp_files.HTTP_CHUNK)
        handler.headers_for(200,"application/octet-stream",len(data))
        handler.send_header("X-Next-Offset",str(next_offset))
        handler.send_header("X-File-Size",str(total))
        handler.end_headers()
        handler.wfile.write(data)
        status="success"
    except mcp_access.Denied as exc:
        status="denied"
        handler.answer({"error":str(exc)},403)
    except (ConnectionAbortedError,ConnectionResetError,BrokenPipeError,TimeoutError):
        pass
    except (OSError,ValueError) as exc:
        handler.answer({"error":str(exc) if isinstance(exc,ValueError) else "Не удалось передать порцию файла."},400)
    finally:
        with control.request_lock:
            control.active_posts-=1
        if event is not None:
            with desk.db() as db:
                mcp_access.finish_event(db,event,status)


def debug_panel(desk, actor, data):
    if not actor["admin"] or actor["peer"]:
        raise ValueError("Доступно только локальному администратору.")
    name, args = data.get("name"), data.get("arguments", {})
    if not isinstance(name, str) or not isinstance(args, dict):
        raise ValueError("Проверьте команду.")
    bid = args.get("base_id", "")
    scope = mcp_designer.PanelOperation(id="web", owner="Веб · " + actor["id"],
        digest="web-" + actor["id"], revision=actor.get("revision"), grants={}, tools=[name], connection=data.get("connection"), legacy=None)
    if name == "debug_services":
        with desk.debugger.lock, desk.db() as db:
            labels = dict(db.execute("SELECT id,name FROM bases"))
            sessions = [dict(base=labels.get(s.bid), host=s.host, port=s.port, stopped=len(s.dap.paused()))
                        for s in desk.debugger.active.values()]
        return dict(items=mcp_cluster.agent_services(), sessions=sessions)
    if name in ("debug_profile","debug_save"):
        if not isinstance(bid,str) or not re.fullmatch("[a-f0-9]{32}",bid):
            raise ValueError("Выберите базу.")
        with desk.db() as db:
            row = db.execute("SELECT * FROM bases WHERE id=? AND kind IN ('file','server') AND id NOT IN "
                             "(SELECT id FROM archived_bases)",(bid,)).fetchone()
        if not row or scope["connection"] != row["connection"]:
            raise ValueError("Обновите карточку базы.")
        if name == "debug_profile":
            return desk.debugger.profile(row)
        if args.get("confirm") is not True or not isinstance(args.get("settings"), dict):
            raise ValueError("Подтвердите настройки.")
        with desk.db() as db:
            event = mcp_access.start_event(db,scope,name,bid)
        state = "error"
        try:
            result = desk.debugger.profile(row, args["settings"])
            state = "success"
            return result
        finally:
            with desk.db() as db:
                mcp_access.finish_event(db,event,state)
    if name not in mcp_debug.SPECS:
        raise ValueError("Неизвестная команда отладки.")
    if isinstance(bid,str) and bid:
        scope["grants"][bid] = [mcp_access.CONFIG_READ]
    # Avoid filling the action journal with periodic read-only refreshes of the dialog.
    if name == "debug_status":
        return desk.debugger.call(scope, name, args)
    result = invoke_tool(desk,scope,dict(name=name, arguments=args), MODERN, True)
    if "structuredContent" not in result:
        raise ValueError(result["content"][0]["text"])
    return result["structuredContent"]
