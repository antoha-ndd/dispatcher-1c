"""Fresh, per-call Designer exports and selective XML/BSL changes. Never updates the DB."""
from contextlib import contextmanager
import hashlib
from pathlib import Path
import re
import shutil
import uuid
from xml.dom import minidom
from xml.etree import ElementTree as ET
from xml.parsers.expat import ExpatError

from designer_agent import AgentClosed, AgentError
import designer_code


READ_TOOLS = ("metadata_list_objects", "metadata_read_object", "metadata_get_module")
WRITE_TOOLS = ("metadata_create_object", "metadata_write_module")
GENERATED_TYPES = {
    "CommonModule": "", "Subsystem": "",
    "Catalog": "Object Ref Selection List Manager",
    "Document": "Object Ref Selection List Manager",
    "DocumentJournal": "Selection List Manager",
    "Report": "Object Manager", "DataProcessor": "Object Manager",
    "Enum": "Ref Manager List",
    "InformationRegister": "Record Manager Selection List RecordSet RecordKey RecordManager",
    "AccumulationRegister": "Record Manager Selection List RecordSet RecordKey",
    "Constant": "Manager ValueManager ValueKey",
    "Task": "Object Ref Selection List Manager",
    "ExchangePlan": "Object Ref Selection List Manager",
    "ChartOfAccounts": "Object Ref Selection List Manager ExtDimensionTypes ExtDimensionTypesRow",
    "ChartOfCharacteristicTypes": "Object Ref Selection List Manager Characteristic",
}
SPECIAL_FOLDERS = {"ChartOfAccounts": "ChartsOfAccounts",
                   "ChartOfCharacteristicTypes": "ChartsOfCharacteristicTypes",
                   "ChartOfCalculationTypes": "ChartsOfCalculationTypes", "BusinessProcess": "BusinessProcesses"}
MODULE_FLAGS = ("server", "client_managed_application", "external_connection",
                "client_ordinary_application", "server_call")
CODE = dict(type="string", format="bsl", maxLength=1024 * 1024)
LINE = dict(type="integer", minimum=1, maximum=16 * 1024 * 1024)


def specs(Tool):
    from mcp_designer import FLAG, NAME, TEXT, TIMEOUT, OFFSET, LIMIT
    common = dict(extension=NAME, timeout=TIMEOUT)
    page = dict(offset=OFFSET, limit=LIMIT)
    primitive = dict(type="string", enum=["string", "number", "boolean", "date"])
    field = dict(type="object", additionalProperties=False, required=["name", "type"],
                 properties=dict(name=NAME, type=primitive,
                                 kind=dict(type="string", enum=["Attribute", "Dimension", "Resource"])))
    return {
        "metadata_list_objects": Tool(
            "Список объектов Конфигуратора без предварительной выгрузки. prefix отбирает по имени или Класс.Имя.",
            dict(**common, **page, prefix=TEXT)),
        "metadata_read_object": Tool(
            "Свойства, подчинённые объекты и пути модулей свежей выгрузки. object — Справочник.Товары, "
            "Catalog.Товары, Catalog.Товары.Form.ФормаЭлемента или Configuration. Пагинация дочерних объектов.",
            dict(**common, **page, object=TEXT), ("object",)),
        "metadata_get_module": Tool(
            "Прочитать текущий BSL из Конфигуратора по пути, строкам или процедуре. sha256 всего файла нужен для записи.",
            dict(**common, path=TEXT, start_line=LINE, limit=LIMIT, symbol=NAME), ("path",)),
        "metadata_create_object": Tool(
            "Добавить объект Класс.Имя. Классы: " + ", ".join(GENERATED_TYPES) +
            ". Для CommonModule можно передать code и флаги, для Enum нужны values, "
            "для Constant и ChartOfCharacteristicTypes нужен value_type. "
            "Для справочника, документа, обработки, отчёта и регистров доступны fields. Без обновления БД.",
            dict(**common, object=TEXT, synonym=TEXT, comment=TEXT, code=CODE, value_type=primitive,
                 values=dict(type="array", minItems=1, maxItems=200, items=NAME),
                 fields=dict(type="array", minItems=1, maxItems=200, items=field),
                 **dict.fromkeys(MODULE_FLAGS, FLAG)), ("object",), admin=True),
        "metadata_write_module": Tool(
            "Создать BSL у существующего объекта (create=true) либо заменить по expected_sha256 из metadata_get_module. "
            "start_line и end_line задают заменяемые строки включительно, без них заменяется весь модуль. Без обновления БД.",
            dict(**common, path=TEXT, code=CODE, create=FLAG, start_line=LINE, end_line=LINE,
                 expected_sha256=dict(type="string", pattern="[0-9a-fA-F]{64}")), ("path", "code"), admin=True)
    }


@contextmanager
def snapshot(agent, args, objects=()):
    """Only private, fresh paths. A caller cannot supply a previous dump for modification."""
    import mcp_designer as designer
    if not agent.connected:
        raise AgentError("Сначала подключитесь к ИБ.")
    folder = ".metadata-" + uuid.uuid4().hex
    root = designer_code.workspace_path(agent.files, folder)
    designer.export_xml(agent, dict(dir_name=folder, extension=args.get("extension"), objects=list(objects)),
                        args.get("timeout", 900))
    try:
        yield root
    finally:
        shutil.rmtree(designer_code.workspace_path(agent.files, folder))


def load(agent, args, root, *, files):
    """--files is essential: --partial alone may still load an entire configuration."""
    import mcp_designer as designer
    if args.get("confirm") is not True:
        raise ValueError("Подтвердите изменение конфигурации.")
    if not agent.connected or root.parent != agent.files or not re.fullmatch(r"\.metadata-[a-f0-9]{32}", root.name):
        raise AgentError("Для загрузки требуется актуальная выгрузка Конфигуратора.")
    selected = []
    for path in files:
        relative = designer_code.relative_path(str(path)).as_posix()
        if (not re.fullmatch(r"[\w/]+\.(xml|bsl)", relative)
                or not designer_code.workspace_path(root, relative).is_file()):
            raise ValueError("Недопустимый или отсутствующий файл изменения метаданных.")
        selected.append(relative)
    if not selected:
        raise ValueError("Список файлов изменения пуст.")
    timeout = args.get("timeout", 900)
    extension = args.get("extension")
    backup = "backups/before-metadata-" + uuid.uuid4().hex + (".cfe" if extension else ".cf")
    designer.run_tool(agent, "config_dump_to_file", dict(extension=extension, file_name=backup, timeout=timeout))
    command = ("config load-config-from-files --format=hierarchical" + designer.option("dir", root.name)
               + designer.option("extension", extension) + designer.option("files", ",".join(selected)))
    try:
        result = designer.checked(agent.run(command, timeout))
    except AgentError as error:
        # A failed load can leave the in-memory Designer configuration in an inconsistent state.
        raise AgentClosed(f"{error} Проверьте конфигурацию. Предоперационная копия: {backup}.") from error
    return dict(ok=True, backup=backup, database_updated=False, output=result.get("output", "")[:3500])


def object_name(value):
    canonical = next(iter(designer_code.metadata_names([value])))
    parts = canonical.split(".")
    if len(parts) == 1 and canonical != "Configuration":
        raise ValueError("Укажите Класс.Имя объекта метаданных или Configuration.")
    if any(len(part) > 128 for part in parts):
        raise ValueError("Имя метаданных длиннее 128 символов.")
    for part in parts:
        designer_code.relative_path(part)
    return canonical


def module_owner(relative):
    """Derive the export selector from the path; never load a user-supplied path directly."""
    parts = designer_code.relative_path(relative).parts
    if len(parts) < 2 or not re.fullmatch(r"\w*Module\.bsl", parts[-1]):
        raise ValueError("Укажите путь BSL-модуля иерархической выгрузки.")
    if parts[-3:-1] == ("Ext", "Form"):
        owner = parts[:-3]
    elif parts[-2] == "Ext":
        owner = parts[:-2]
    else:
        raise ValueError("Проверьте каталог Ext модуля.")
    if not owner:
        return "Configuration"
    if len(owner) % 2:
        raise ValueError("Проверьте путь объекта модуля.")
    classes = {folder: kind for kind, folder in SPECIAL_FOLDERS.items()}
    full = []
    for folder, name in zip(owner[::2], owner[1::2]):
        if not folder.endswith("s") or not all(re.fullmatch(designer_code.IDENTIFIER, x) for x in (folder, name)):
            raise ValueError("Проверьте класс и имя владельца модуля.")
        full.extend((classes.get(folder, folder[:-1]), name))
    return object_name(".".join(full))


def tag(node):
    return node.tag.rsplit("}", 1)[-1]


def read_xml(path):
    try:
        root = ET.parse(path).getroot()
    except ET.ParseError as exc:
        raise AgentError("Ошибка формата XML метаданных.") from exc
    if tag(root) != "MetaDataObject" or len(root) != 1:
        raise AgentError("Неверный формат объекта метаданных.")
    return root[0]


def describe(node):
    properties = node.find("{*}Properties")
    info = dict(kind=tag(node), name=node.findtext("{*}Properties/{*}Name") or (node.text or "").strip())
    if node.get("uuid"):
        info["uuid"] = node.get("uuid")
    if properties is not None:
        info["properties"] = {tag(child): " ".join(
            text.strip() for text in child.itertext() if text.strip())[:1024] for child in properties}
    if tag(node) == "TabularSection":
        info["fields"] = [dict(name=field.findtext("{*}Properties/{*}Name"),
                               types=[t.text for t in field.findall("{*}Properties/{*}Type/{*}Type")])
                          for field in node.findall("{*}ChildObjects/{*}Attribute")]
    return info


def page(items, args):
    offset, limit = args.get("offset", 0), args.get("limit", 100)
    return dict(items=items[offset:offset+limit], total=len(items),
                next_offset=offset+limit if len(items) > offset+limit else None)


def list_objects(root, args):
    config = read_xml(root / "Configuration.xml")
    prefix = args.get("prefix", "")
    if "." in prefix:
        kind, rest = prefix.split(".", 1)
        prefix = designer_code.OBJECT_TYPES.get(kind.casefold(), kind) + "." + rest
    elif prefix.casefold() in designer_code.OBJECT_TYPES:
        prefix = designer_code.OBJECT_TYPES[prefix.casefold()] + "."
    objects = []
    for child in config.findall("{*}ChildObjects/*"):
        name = (child.text or "").strip()
        full = tag(child) + "." + name
        if any(value.casefold().startswith(prefix.casefold()) for value in (name, full)):
            objects.append(dict(object=full, kind=tag(child), name=name))
    return dict(configuration=config.findtext("{*}Properties/{*}Name"), uuid=config.get("uuid"),
                **page(objects, args))


def read_object(root, obj, args):
    kind, _, name = obj.rpartition(".")
    kind = kind.split(".")[-1]
    matches = []
    for path, _ in designer_code.walk_files(root):
        if path.suffix.casefold() != ".xml" or "Ext" in path.relative_to(root).parts[:-1]:
            continue
        if obj.split(".")[0] == "Configuration":
            if path.name != "Configuration.xml":
                continue
        elif path.stem.casefold() != name.casefold():
            continue
        node = read_xml(path)
        if tag(node).casefold() == (kind or "Configuration").casefold():
            matches.append(node)
    if len(matches) != 1:
        raise AgentError("Выгрузка не содержит однозначного описания запрошенного объекта.")
    node = matches[0]
    modules = [path.relative_to(root).as_posix() for path, _ in designer_code.walk_files(root, modules=True)]
    children = [describe(child) for child in node.findall("{*}ChildObjects/*")]
    return dict(object=obj, **describe(node), modules=modules, **page(children, args))


def child(parent, tag_name, value=None, **attrs):
    node = parent.ownerDocument.createElement(tag_name)
    for key, item in attrs.items():
        node.setAttribute(key, item)
    if value is not None:
        node.appendChild(parent.ownerDocument.createTextNode(value))
    parent.appendChild(node)
    return node


def add_type(props, value_type):
    description = child(props, "Type")
    child(description, "v8:Type", "xs:" + {"number": "decimal", "date": "dateTime"}.get(value_type, value_type))
    if value_type == "number":
        qualifiers = child(description, "v8:NumberQualifiers")
        child(qualifiers, "v8:Digits", "15")
        child(qualifiers, "v8:FractionDigits", "2")
        child(qualifiers, "v8:AllowedSign", "Any")
    if value_type == "string":
        qualifiers = child(description, "v8:StringQualifiers")
        child(qualifiers, "v8:Length", "100")
        child(qualifiers, "v8:AllowedLength", "Variable")


def add_fields(parent, members, values):
    for value in values:
        item = child(parent, "EnumValue", uuid=str(uuid.uuid4()))
        child(child(item, "Properties"), "Name", value)
    for kind in ("Dimension", "Resource", "Attribute"):
        for member in members:
            if member.get("kind", "Attribute") != kind:
                continue
            item = child(parent, kind, uuid=str(uuid.uuid4()))
            props = child(item, "Properties")
            child(props, "Name", member["name"])
            add_type(props, member["type"])


def validate_creation(obj, args):
    kind, _, name = obj.partition(".")
    if kind not in GENERATED_TYPES or "." in name or not name:
        raise ValueError("Укажите допустимый класс и имя нового объекта. Классы: " + ", ".join(GENERATED_TYPES))
    if kind != "CommonModule" and any(key in args for key in ("code", *MODULE_FLAGS)):
        raise ValueError("Начальный код и флаги доступны только для CommonModule.")
    if kind == "CommonModule":
        if not any(args.get(key, key == "server") for key in MODULE_FLAGS[:-1]):
            raise ValueError("Выберите хотя бы один контекст общего модуля.")
        if args.get("server_call") and not args.get("server", True):
            raise ValueError("Для вызова сервера требуется серверный контекст.")
    members = args.get("fields", [])
    values = args.get("values", [])
    if bool(values) != (kind == "Enum"):
        raise ValueError("Укажите непустой список values только для перечисления.")
    if ("value_type" in args) != (kind in ("Constant", "ChartOfCharacteristicTypes")):
        raise ValueError("Тип value_type требуется только для константы и плана видов характеристик.")
    if members and kind not in ("Catalog", "Document", "Report", "DataProcessor",
                                "InformationRegister", "AccumulationRegister"):
        raise ValueError("Для этого объекта fields не поддерживается.")
    names = [name.casefold() for name in values] + [m["name"].casefold() for m in members]
    if len(set(names)) != len(names):
        raise ValueError("Повтор имени реквизита или значения перечисления.")
    for member in members:
        if member.get("kind", "Attribute") != "Attribute" and not kind.endswith("Register"):
            raise ValueError("Измерения и ресурсы доступны только для регистров.")
        if kind == "AccumulationRegister" and member.get("kind") == "Resource" and member["type"] != "number":
            raise ValueError("Ресурс регистра накопления должен иметь числовой тип.")
    return kind, name


def create_files(root, kind, name, args):
    config = root / "Configuration.xml"
    try:
        doc = minidom.parse(str(config))
        children = doc.getElementsByTagName("Configuration")[0].getElementsByTagName("ChildObjects")[0]
    except (ExpatError, IndexError) as exc:
        raise AgentError("Нет корректного описания конфигурации для добавления объекта.") from exc
    if any(node.firstChild and node.firstChild.nodeValue.casefold() == name.casefold()
           for node in children.getElementsByTagName(kind)):
        raise ValueError("Объект с таким именем уже существует.")
    child(children, kind, name)
    # Retain version and namespace prefixes (also used in QName text) from this exact platform.
    template = doc.documentElement.cloneNode(False)
    ident = str(uuid.uuid4())
    item = child(template, kind, uuid=ident)
    if GENERATED_TYPES[kind]:
        info = child(item, "InternalInfo")
        for category in GENERATED_TYPES[kind].split():
            gen = child(info, "xr:GeneratedType", category=category, name=kind + category + "." + name)
            child(gen, "xr:TypeId", str(uuid.uuid4()))
            child(gen, "xr:ValueId", str(uuid.uuid4()))
        if kind == "ExchangePlan":
            child(info, "xr:ThisNode", str(uuid.uuid4()))
    props = child(item, "Properties")
    child(props, "Name", name)
    if args.get("synonym"):
        synonym = child(child(props, "Synonym"), "v8:item")
        child(synonym, "v8:lang", "ru")
        child(synonym, "v8:content", args["synonym"])
    if args.get("comment"):
        child(props, "Comment", args["comment"])
    if "value_type" in args:
        add_type(props, args["value_type"])
    if kind == "ChartOfAccounts":
        child(props, "CodeMask", "@@@")
    if kind == "CommonModule":
        for key in MODULE_FLAGS:
            child(props, key.title().replace("_", ""), str(args.get(key, key == "server")).lower())
    elif kind != "Constant":
        add_fields(child(item, "ChildObjects"), args.get("fields", []), args.get("values", []))
    folder = SPECIAL_FOLDERS.get(kind, kind + "s")
    xml = designer_code.workspace_path(root, f"{folder}/{name}.xml")
    xml.parent.mkdir(parents=True, exist_ok=True)
    with xml.open("x", encoding="utf-8-sig") as file:
        file.write('<?xml version="1.0" encoding="UTF-8"?>\n' + template.toxml())
    config.write_text(doc.toxml(encoding="UTF-8").decode("utf-8"), encoding="utf-8-sig")
    files = [Path("Configuration.xml"), xml.relative_to(root)]
    if "code" in args:
        module = xml.with_suffix("") / "Ext" / "Module.bsl"
        write_source(module, args["code"])
        files.append(module.relative_to(root))
    return ident, files


def write_source(path, value):
    if not value.strip() or "\0" in value or value.startswith("\ufeff"):
        raise ValueError("Укажите непустой текст модуля без BOM и нулевых символов.")
    data = value.replace("\r\n", "\n").replace("\r", "\n").replace("\n", "\r\n").encode("utf-8-sig")
    if len(data) > 16 * 1024 * 1024:
        raise ValueError("Итоговый модуль больше 16 МБ.")
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)


def digest(path):
    if path.stat().st_size > 16 * 1024 * 1024:
        raise ValueError("Модуль больше 16 МБ.")
    return hashlib.sha256(path.read_bytes()).hexdigest()


def validate_module_target(root, relative):
    path = Path(relative)
    owner = path.parent.parent
    if path.parent.name == "Form":
        owner = owner.parent
        allowed = {"Module"}
    elif not owner.parts:
        allowed = {"ManagedApplicationModule", "OrdinaryApplicationModule", "SessionModule", "ExternalConnectionModule"}
    elif owner.parent.name in ("CommonModules", "CommonCommands", "Commands", "WebServices",
                               "HTTPServices", "IntegrationServices", "WebSocketClients"):
        allowed = {"Module"}
    elif owner.parent.name.endswith("Registers"):
        allowed = {"ManagerModule", "RecordSetModule"}
    else:
        allowed = {"ManagerModule", "ObjectModule", "ValueManagerModule"}
    descriptor = owner.with_suffix(".xml") if owner.parts else Path("Configuration.xml")
    if path.stem not in allowed or not designer_code.workspace_path(root, descriptor.as_posix()).is_file():
        raise ValueError("Проверьте вид модуля и наличие его владельца в конфигурации.")


def edit_module(path, args):
    code = args["code"]
    if args.get("create"):
        if any(key in args for key in ("expected_sha256", "start_line", "end_line")):
            raise ValueError("При создании модуля хеш и диапазон не задаются.")
        if path.exists():
            raise ValueError("Такой модуль уже существует.")
    else:
        if not path.is_file():
            raise ValueError("Модуль не найден. Для создания передайте create=true.")
        if digest(path) != args.get("expected_sha256", "").lower():
            raise ValueError("Хеш не указан или модуль изменился. Получите sha256 через metadata_get_module.")
        if "start_line" in args or "end_line" in args:
            lines = path.read_text(encoding="utf-8-sig").splitlines(keepends=True)
            start, end = args.get("start_line", 0), args.get("end_line", 0)
            if not 1 <= start <= end <= len(lines):
                raise ValueError("Укажите обе границы существующего диапазона строк.")
            if code and not code.endswith(("\n", "\r")) and lines[end-1].endswith(("\n", "\r")):
                code += "\n"
            code = "".join(lines[:start-1]) + code + "".join(lines[end:])
    write_source(path, code)


def run(agent, name, args):
    if name not in READ_TOOLS + WRITE_TOOLS:
        raise ValueError("Неизвестный инструмент метаданных.")
    if name in WRITE_TOOLS and args.get("confirm") is not True:
        raise ValueError("Подтвердите изменение конфигурации.")
    if name == "metadata_list_objects":
        with snapshot(agent, args, ["Configuration"]) as root:
            return list_objects(root, args)
    if name == "metadata_read_object":
        obj = object_name(args["object"])
        with snapshot(agent, args, [obj]) as root:
            return read_object(root, obj, args)
    if name == "metadata_create_object":
        obj = object_name(args["object"])
        kind, object_id = validate_creation(obj, args)
        with snapshot(agent, args, ["Configuration"]) as root:
            ident, files = create_files(root, kind, object_id, args)
            result = load(agent, args, root, files=files)
            expected = digest(root / files[-1]) if "code" in args else None
    else:
        path = designer_code.relative_path(args["path"]).as_posix()
        obj = module_owner(path)
        with snapshot(agent, args, [obj]) as root:
            module = designer_code.workspace_path(root, path)
            if name == "metadata_get_module":
                data = designer_code.inspect_files(agent.files, "metadata_read_module", dict(args, dir_name=root.name))
                return dict(data, sha256=digest(module), object=obj)
            if args.get("create"):
                validate_module_target(root, path)
            edit_module(module, args)
            expected = digest(module)
            files = [Path(path)]
            result = load(agent, args, root, files=files)
    try:
        with snapshot(agent, args, [obj]) as root:
            if name == "metadata_create_object":
                current = read_object(root, obj, args)
                if current.get("uuid") != ident:
                    raise AgentError("UUID созданного объекта не подтверждён.")
                result.update(uuid=ident, modules=current["modules"])
            if expected:
                actual = designer_code.workspace_path(root, files[-1].as_posix())
                if not actual.is_file() or digest(actual) != expected:
                    raise AgentError("Содержимое модуля не совпало при повторной выгрузке.")
                result.update(path=files[-1].as_posix(), sha256=expected)
    except (ValueError, OSError) as exc:
        error = AgentClosed if isinstance(exc, AgentClosed) else AgentError
        raise error(f"Загрузка выполнена, но результат не подтверждён: {exc} "
                    f"Проверьте состояние перед повтором. Копия: {result['backup']}.") from exc
    return dict(result, object=obj, verified=True)

