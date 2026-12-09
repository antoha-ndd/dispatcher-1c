"""MCP Streamable HTTP endpoint for 1C infobase reads."""
import base64
from contextlib import closing
import hashlib
import hmac
import json
import math
import re
import secrets
import sqlite3
import subprocess
import threading

import com_bridge
import engine
import mcp_designer
from version import VERSION


PATH = "/mcp"
MODERN = "2026-07-28"
HANDSHAKE = ("2025-11-25", "2025-06-18", "2025-03-26")
PROTOCOL_KEY = "io.modelcontextprotocol/protocolVersion"
CAPABILITIES_KEY = "io.modelcontextprotocol/clientCapabilities"
SERVER_KEY = "io.modelcontextprotocol/serverInfo"
SERVER = dict(name="dispatcher-1c", title="Диспетчер 1С", version=VERSION)
CAPABILITIES = {"tools": {}}
IDENTIFIER = r"[^\W\d]\w*"
QUERY_TOKEN = re.compile(r'"(?:[^"]|"")*"|//[^\r\n]*|\w+|[^\s]', re.UNICODE)
COM_SLOTS = threading.BoundedSemaphore(2)


def tool(name, description, properties, required=()):
    return dict(name=name, description=description,
                inputSchema=dict(type="object", properties=properties, required=list(required),
                                 additionalProperties=False),
                annotations=dict(readOnlyHint=True, destructiveHint=False, openWorldHint=False))


BASE_ID = dict(type="string", description="Идентификатор из list_infobases.")
TOOLS = {
    item["name"]: item for item in (
        tool("list_infobases", "Показать файловые и серверные базы 1С, доступные этому клиенту.", {}),
        tool("describe_infobase", "Прочитать конфигурацию и список таблиц 1С через COM. "
             "Укажите source, чтобы получить поля объекта метаданных.",
             dict(base_id=BASE_ID, prefix=dict(type="string", maxLength=250, description="Например, Справочник."),
                  source=dict(type="string", maxLength=250, description="Например, Справочник.Номенклатура.")),
             ("base_id",)),
        tool("query_infobase", "Выполнить один запрос ВЫБРАТЬ (SELECT) на языке запросов 1С через COM.",
             dict(base_id=BASE_ID, query=dict(type="string", maxLength=16000),
                  parameters=dict(type="object", maxProperties=50,
                                  description="Значения параметров &Имя. Ключи задаются без &.",
                                  additionalProperties=dict(type=["string", "boolean", "number"])),
                  limit=dict(type="integer", minimum=1, maximum=500, default=100)),
             ("base_id", "query")),
    )
}


def token_digest(token):
    return hashlib.sha256(token.encode("ascii")).hexdigest()


def configure_token(directory, base_ids, *, revoke=False, designer=""):
    database = (directory / "desk.sqlite3").resolve()
    if not database.is_file():
        raise ValueError("Каталог не инициализирован. Запустите Диспетчер 1С с этим каталогом данных.")
    with closing(sqlite3.connect(database.as_uri() + "?mode=rw", uri=True, timeout=30)) as db, db:
        db.execute("BEGIN IMMEDIATE")
        if revoke:
            db.execute("DELETE FROM settings WHERE key='mcp_access'")
            return {"revoked": True}
        base_ids = list(dict.fromkeys(base_ids))
        for base_id in base_ids:
            if not db.execute("SELECT 1 FROM bases WHERE id=? AND kind IN ('file','server')", (base_id,)).fetchone():
                raise ValueError(f"Файловая или серверная база 1С с идентификатором {base_id} не найдена.")
        token = secrets.token_urlsafe(32)
        settings = json.dumps(dict(digest=token_digest(token), base_ids=base_ids, designer=designer))
        db.execute("INSERT OR REPLACE INTO settings(key,value) VALUES ('mcp_access',?)", (settings,))
        return dict(token=token, base_ids=base_ids, **({"designer": designer} if designer else {}))


def authorize(handler):
    if len(handler.headers.get_all("Host", [])) != 1:
        handler.answer({"error": "Недопустимый заголовок Host."}, 403)
        return None
    origin = handler.headers.get_all("Origin", [])
    if origin and origin != ["http://" + handler.headers["Host"]]:
        handler.answer({"error": "Origin не разрешён."}, 403)
        return None
    headers = handler.headers.get_all("Authorization", [])
    if len(headers) == 1 and (match := re.fullmatch(r"Bearer ([a-zA-Z0-9_-]{43})", headers[0], re.IGNORECASE)):
        with handler.server.desk.db() as db:
            row = db.execute("SELECT value FROM settings WHERE key='mcp_access'").fetchone()
        if row:
            settings = json.loads(row[0])
            if hmac.compare_digest(token_digest(match[1]), settings["digest"]):
                return settings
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
    if not isinstance(values, dict) or len(values) > 50:
        raise ValueError("Передайте до 50 именованных параметров.")
    result = []
    seen = set()
    for name, value in values.items():
        if not re.fullmatch(IDENTIFIER, name) or len(name) > 128 or name.casefold() in seen:
            raise ValueError("Недопустимое или повторяющееся имя параметра запроса.")
        if (type(value) not in (str, bool, int, float)
                or isinstance(value, str) and len(value) > 16000
                or type(value) is int and not -(2**53 - 1) <= value <= 2**53 - 1
                or type(value) is float and not math.isfinite(value)):
            raise ValueError("Параметры запроса принимают строки, логические значения и конечные числа.")
        seen.add(name.casefold())
        result.append(dict(name=name, value=value))
    return result


def call_tool(desk, base_ids, name, arguments):
    schema = TOOLS[name]["inputSchema"]
    if (not isinstance(arguments, dict) or not arguments.keys() <= schema["properties"].keys()
            or not set(schema["required"]) <= arguments.keys()):
        raise ValueError("Проверьте аргументы инструмента.")
    if name == "list_infobases":
        with desk.db() as db:
            rows = db.execute("""SELECT id,name,kind FROM bases
                WHERE id IN (SELECT value FROM json_each(?)) AND kind IN ('file','server')
                ORDER BY name COLLATE NOCASE,id""", (json.dumps(base_ids),))
            return {"infobases": [dict(row) for row in rows]}
    base_id = arguments["base_id"]
    if not isinstance(base_id, str) or base_id not in base_ids:
        raise ValueError("Информационная база недоступна этому клиенту.")
    if name == "query_infobase":
        limit = arguments.get("limit", 100)
        if type(limit) is not int or not 1 <= limit <= 500:
            raise ValueError("Лимит строк должен быть целым числом от 1 до 500.")
        operation = "mcp_query"
        options = dict(query=read_query(arguments["query"]), limit=limit,
                       parameters=query_parameters(arguments.get("parameters", {})))
    else:
        source, prefix = arguments.get("source", ""), arguments.get("prefix", "")
        if any(not isinstance(value, str) or len(value) > 250 for value in (source, prefix)):
            raise ValueError("Укажите имя источника или префикс длиной до 250 символов.")
        if source and (prefix or not re.fullmatch(rf"{IDENTIFIER}\.{IDENTIFIER}", source)):
            raise ValueError("Укажите либо префикс, либо имя в формате ВидОбъекта.Имя.")
        operation, options = "mcp_describe", dict(source=source, prefix=prefix)
    with desk.db() as db:
        row = db.execute("""SELECT kind,connection,platform,user,secret FROM bases
            WHERE id=? AND kind IN ('file','server')""", (base_id,)).fetchone()
    if not row:
        raise ValueError("Информационная база недоступна этому клиенту.")
    if not COM_SLOTS.acquire(blocking=False):
        raise ValueError("Оба соединения 1С заняты. Повторите вызов после завершения запросов.")
    try:
        credentials = engine.com_credentials(dict(row))
        if credentials is None:
            raise ValueError("Файл информационной базы 1С не найден.")
        return com_bridge.call(row["platform"] or desk.default, operation, timeout=45, **credentials, **options)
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


def dispatch(desk, headers, request, access):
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
    elif request_id is None:
        return (202, None) if method.startswith("notifications/") else rpc_error(None, -32600, "Invalid Request", 400)

    if method == "initialize" and not modern:
        requested = params.get("protocolVersion")
        if not isinstance(requested, str):
            return rpc_error(request_id, -32602, "Invalid protocolVersion")
        result = dict(protocolVersion=requested if requested in HANDSHAKE else HANDSHAKE[0],
                      serverInfo=SERVER, capabilities=CAPABILITIES)
    elif method == "server/discover" and modern:
        result = dict(resultType="complete", supportedVersions=[MODERN, *HANDSHAKE], capabilities=CAPABILITIES)
    elif method == "ping":
        result = {}
    elif method == "tools/list":
        available = list(TOOLS.values())
        if access.get("designer"):
            for name, spec in mcp_designer.TOOLS.items():
                if spec.admin and access["designer"] != "admin":
                    continue
                entry = tool(name, spec.description, *mcp_designer.schema(spec))
                if spec.admin or name in ("agent_start", "agent_stop", "infobase_connect", "infobase_disconnect",
                                          "config_dump_to_file", "config_dump_to_xml", "metadata_export"):
                    entry["annotations"].update(readOnlyHint=False, destructiveHint=spec.admin)
                available.append(entry)
        result = dict(tools=available)
    elif method == "tools/call":
        name = params.get("name")
        if not isinstance(name, str) or (name not in TOOLS and name not in mcp_designer.TOOLS):
            return rpc_error(request_id, -32602, "Unknown tool")
        try:
            args = params.get("arguments", {})
            value = call_tool(desk, access["base_ids"], name, args) if name in TOOLS else desk.designer.call(access, name, args)
            result = dict(content=[dict(type="text", text=json.dumps(value, ensure_ascii=False))])
            if value.get("ok") is False:
                result["isError"] = True
            if version != "2025-03-26" or modern:
                result["structuredContent"] = value
        except subprocess.TimeoutExpired:
            result = dict(content=[dict(type="text", text="Истекло время ожидания Конфигуратора.")], isError=True)
        except (OSError, sqlite3.Error):
            result = dict(content=[dict(type="text", text="Не удалось прочитать настройки подключения к базе.")],
                          isError=True)
        except ValueError as exc:
            result = dict(content=[dict(type="text", text=str(exc))], isError=True)
    else:
        return rpc_error(request_id, -32601, "Method not found", 404 if modern or method == "server/discover" else 200)
    if modern:
        result["_meta"] = {SERVER_KEY: SERVER}
        if method in ("tools/list", "tools/call"):
            result["resultType"] = "complete"
    return 200, dict(jsonrpc="2.0", id=request_id, result=result)


def handle(handler):
    try:
        access = authorize(handler)
        if access is None:
            return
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
        if size > 65536:
            return handler.answer({"error": "Запрос слишком велик."}, 413)
        try:
            body = json.loads(handler.rfile.read(size).decode("utf-8"))
            # Reject escaped lone surrogate characters before passing JSON to COM or echoing IDs.
            json.dumps(body, ensure_ascii=False).encode("utf-8")
        except (ValueError, RecursionError):
            status, response = rpc_error(None, -32700, "Parse error", 400)
        else:
            with handler.server.request_lock:
                if handler.server.desk.stopping.is_set():
                    return handler.answer({"error": "Диспетчер завершает работу."}, 503)
                handler.server.active_posts += 1
            try:
                status, response = dispatch(handler.server.desk, handler.headers, body, access)
            finally:
                with handler.server.request_lock:
                    handler.server.active_posts -= 1
        if response is not None:
            return handler.answer(response, status)
        handler.headers_for(status, "application/json", 0)
        handler.end_headers()
    except (ConnectionAbortedError, ConnectionResetError, BrokenPipeError, TimeoutError):
        pass
