"""Read, compare and patch role declarations in a fresh Designer export."""
from collections import defaultdict
import hashlib
import re
import uuid
from xml.dom import minidom
from xml.parsers.expat import ExpatError
from xml.etree import ElementTree as ET

import designer_code
import designer_metadata
from designer_agent import AgentClosed, AgentError


READ_TOOLS = ("role_list", "role_read", "role_analyze")
WRITE_TOOLS = ("role_create", "role_update", "role_delete")
TOOLS = (*READ_TOOLS, *WRITE_TOOLS)
NAME = dict(type="string", pattern=designer_code.IDENTIFIER, minLength=1, maxLength=128)
OBJECT = dict(type="string", minLength=1, maxLength=400, pattern=r"[^\W\d]\w*(?:\.[^\W\d]\w*)+")
FLAG = dict(type="boolean")
OPTIONS = ("setForNewObjects", "setForAttributesByDefault", "independentRightsOfChildObjects")
RIGHT = dict(type="object", additionalProperties=False, required=["object","right","value"],
             properties=dict(object=OBJECT, right=NAME, value=FLAG))
EDIT = dict(rights=dict(type="array", minItems=1, maxItems=500, items=RIGHT,
                        description="Точечные изменения. Например Catalog.Товары, Read, true. Остальные права и RLS сохраняются."),
            comment=dict(type="string", maxLength=1000), **dict.fromkeys(OPTIONS,FLAG))
CHECK = dict(type="string", pattern="[a-f0-9]{64}", description="Поле sha256 из role_read.")
DANGEROUS = {"administration","dataadministration","exclusivemode","externalconnection",
             "configurationextensionsadministration","interactiveopenexternaldataprocessors",
             "interactiveopenexternalreports","deletionmarkclearing","delete","interactivedelete"}


def specs(tool):
    common = dict(extension=NAME, timeout=dict(type="integer", minimum=1, maximum=3600))
    page = dict(offset=dict(type="integer", minimum=0, maximum=1000000),
                limit=dict(type="integer", minimum=1, maximum=500))
    single = dict(common, name=NAME)
    return {
        "role_list": tool("Имена ролей основной конфигурации или расширения.", dict(common, **page)),
        "role_read": tool("Свойства, права и ограничения RLS одной роли, контрольная сумма для правки.",
                          dict(single, **page, object=OBJECT), ("name",)),
        "role_analyze": tool("Сравнить явные права ролей, найти пересечения, рискованные разрешения и различия RLS. "
                             "Без names выгружается вся конфигурация. Не вычисляет права конкретной сессии.",
                             dict(common, **page, names=dict(type="array", minItems=1, maxItems=100, items=NAME),
                                  object=OBJECT, right=NAME, risks_only=FLAG)),
        "role_create": tool("Создать роль с указанными правами в Конфигураторе.", dict(single, **EDIT),
                            ("name",), admin=True),
        "role_update": tool("Изменить перечисленные права, признаки или комментарий существующей роли.",
                            dict(single, **EDIT, expected_sha256=CHECK), ("name","expected_sha256"), admin=True),
        "role_delete": tool("Удалить роль из конфигурации после сверки контрольной суммы.",
                            dict(single, expected_sha256=CHECK), ("name","expected_sha256"), admin=True),
    }


def role_paths(root, name):
    designer_code.relative_path(name)
    return root / "Roles" / (name+".xml"), root / "Roles" / name / "Ext" / "Rights.xml"


def config_names(config):
    return [node.text for node in ET.parse(config).findall("./{*}Configuration/{*}ChildObjects/{*}Role")]


def read(root, name):
    meta, rights = role_paths(root,name)
    if not meta.is_file():
        raise ValueError(f"Роль {name} не найдена.")
    data = meta.read_bytes()
    node = ET.fromstring(data).find("./{*}Role")
    if node is None or node.findtext("./{*}Properties/{*}Name") != name:
        raise ValueError("Укажите точное имя из role_list.")
    content = rights.read_bytes() if rights.is_file() else b""
    tree = ET.fromstring(content) if content else ET.Element("Rights")
    if tree.tag.split("}")[-1] != "Rights":
        raise ValueError("Неизвестный формат прав роли.")
    return dict(name=name, uuid=node.get("uuid"), sha256=hashlib.sha256(data+b"\0"+content).hexdigest(),
                comment=node.findtext("./{*}Properties/{*}Comment","")[:1000],
                **{k:tree.findtext("{*}"+k,"false") in ("true","1") for k in OPTIONS}), tree


def declarations(tree, args):
    for obj in tree.findall("{*}object"):
        target = obj.findtext("{*}name","")
        if "object" in args and args["object"].casefold()!=target.casefold():
            continue
        for right in obj.findall("{*}right"):
            key = right.findtext("{*}name","")
            if "right" in args and args["right"].casefold()!=key.casefold():
                continue
            restricted = [child for child in right if child.tag.split("}")[-1] not in ("name","value")]
            yield target, key, right.findtext("{*}value") in ("true","1"), restricted


def page(items, args):
    offset, limit = args.get("offset",0),args.get("limit",100)
    result = []
    for i, item in enumerate(items):
        if i >= offset:
            if len(result) == limit:
                return dict(items=result,next_offset=i)
            result.append(item)
    return dict(items=result,next_offset=None)


def details(root, args):
    info, tree = read(root, args["name"])
    def rows():
        for target, key, value, restrictions in declarations(tree,args):
            rls = "\n".join(ET.tostring(child, encoding="unicode") for child in restrictions)
            yield dict(object=target, right=key, value=value, restricted=bool(restrictions),
                       rls=rls[:3000], truncated=len(rls)>3000)
    return dict(info, **page(rows(),args))


def analyze(root, names, args):
    groups = defaultdict(lambda:dict(granted=[], restricted=[], denied=[]))
    auto, counts = [], {}
    for name in names:
        info, tree = read(root,name)
        if info["setForNewObjects"]:
            auto.append(name)
        counts[name] = 0
        for target,key,value,rls in declarations(tree,args):
            counts[name] += int(value)
            group = groups[target,key]
            group["denied" if not value else "restricted" if rls else "granted"].append(name)
    def rows():
        for (target,key),group in sorted(groups.items()):
            granted, limited = group["granted"], group["restricted"]
            flags = []
            if granted or limited:
                if key.casefold() in DANGEROUS:
                    flags.append("sensitive")
                if granted and limited:
                    flags.append("unrestricted_alongside_rls")
                if group["denied"]:
                    flags.append("different_values")
                if len(granted)+len(limited)>1:
                    flags.append("overlap")
            if not args.get("risks_only") or flags:
                yield dict(object=target,right=key,flags=flags,
                           **{k:v[:100] for k,v in group.items()},
                           truncated=any(len(v)>100 for v in group.values()))
    return dict(scope="explicit_declarations",roles=len(names),set_for_new_objects=auto,
                grants_by_role=counts, **page(rows(),args))


def children(parent, tag):
    return [node for node in parent.childNodes if node.nodeType==node.ELEMENT_NODE and node.localName==tag]


def content(node):
    return "".join(child.data for child in node.childNodes if child.nodeType==child.TEXT_NODE)


def field(parent, tag, value=None):
    nodes = children(parent, tag)
    if not nodes:
        if value is None:
            raise ValueError(f"В XML отсутствует элемент {tag}.")
        nodes = [parent.appendChild(parent.ownerDocument.createElement(tag))]
    node = nodes[0]
    if value is not None:
        for old in list(node.childNodes):
            node.removeChild(old)
        node.appendChild(parent.ownerDocument.createTextNode(value))
    return node


def named(parent, tag, name):
    for node in children(parent,tag):
        if content(field(node,"name")).casefold()==name.casefold():
            return node
    node = parent.appendChild(parent.ownerDocument.createElement(tag))
    field(node,"name",name)
    return node


def write_xml(doc, path):
    path.parent.mkdir(parents=True,exist_ok=True)
    path.write_bytes(doc.toxml(encoding="UTF-8"))


def patch(root, operation, args):
    name = args["name"]
    meta, rights = role_paths(root,name)
    config_path = root / "Configuration.xml"
    create = operation=="role_create"
    if not create and read(root,name)[0]["sha256"] != args["expected_sha256"]:
        raise ValueError("Роль изменилась. Повторите role_read перед правкой.")
    if operation=="role_update" and not args.keys() & EDIT.keys():
        raise ValueError("Укажите изменения роли.")
    files = []
    if create or operation=="role_delete":
        config = minidom.parse(str(config_path))
        obj = field(config.documentElement,"Configuration")
        collection = field(obj,"ChildObjects")
        existing = [node for node in children(collection,"Role") if content(node).casefold()==name.casefold()]
        if create:
            if existing:
                raise ValueError("Роль уже существует.")
            tag = collection.appendChild(config.createElement("Role"))
            tag.appendChild(config.createTextNode(name))
        else:
            if len(existing)!=1:
                raise ValueError("Удаляемая роль отсутствует в конфигурации.")
            if any(content(n).casefold()==("role."+name).casefold()
                   for node in children(field(obj,"Properties"),"DefaultRoles")
                   for n in node.getElementsByTagName("*")):
                raise ValueError("Сначала исключите роль из списка основных ролей конфигурации.")
            collection.removeChild(existing[0])
        write_xml(config,config_path)
        files.append("Configuration.xml")
        if not create:
            return files
    if create:
        doc = minidom.Document()
        md = doc.appendChild(doc.createElement("MetaDataObject"))
        for k,v in config.documentElement.attributes.items():
            md.setAttribute(k,v)
        role = md.appendChild(doc.createElement("Role"))
        role.setAttribute("uuid",str(uuid.uuid4()))
        props = role.appendChild(doc.createElement("Properties"))
        field(props,"Name",name)
        field(props,"Synonym","")
    else:
        doc = minidom.parse(str(meta))
        props = field(field(doc.documentElement,"Role"),"Properties")
    if create or "comment" in args:
        field(props,"Comment",args.get("comment",""))
        write_xml(doc,meta)
        files.append(meta.relative_to(root).as_posix())
    if create or "rights" in args or any(key in args for key in OPTIONS):
        if not create and rights.exists():
            rd = minidom.parse(str(rights))
        else:
            rd = minidom.parseString('<Rights xmlns="http://v8.1c.ru/8.2/roles"/>')
            rd.documentElement.setAttribute("version",doc.documentElement.getAttribute("version"))
            for key in OPTIONS:
                field(rd.documentElement,key,"true" if key=="setForAttributesByDefault" else "false")
        for key in OPTIONS:
            if key in args:
                field(rd.documentElement,key,str(args[key]).lower())
        seen = set()
        for change in args.get("rights",[]):
            key = change["object"].casefold(),change["right"].casefold()
            if key in seen:
                raise ValueError("Одна пара объект/право указана дважды.")
            seen.add(key)
            obj = named(rd.documentElement,"object",change["object"])
            item = named(obj,"right",change["right"])
            field(item,"value",str(change["value"]).lower())
        write_xml(rd,rights)
        files.append(rights.relative_to(root).as_posix())
    return files


def run(agent, name, args):
    selected = args.get("names",[])
    if len({s.casefold() for s in selected})!=len(selected):
        raise ValueError("Повторяющиеся имена ролей.")
    if name=="role_analyze":
        objects = ["Role."+s for s in selected]
    else:
        objects = ["Configuration"] if name in ("role_create","role_list","role_delete") else []
        if name in ("role_update","role_read","role_delete"):
            objects.append("Role."+args["name"])
    try:
        with designer_metadata.snapshot(agent,args,objects) as root:
            if name=="role_list":
                return page(config_names(root/"Configuration.xml"),args)
            if name=="role_read":
                return details(root,args)
            if name=="role_analyze":
                return analyze(root,selected or config_names(root/"Configuration.xml"),args)
            files = patch(root,name,args)
            result = designer_metadata.load(agent,args,root,files=files)
        try:
            if name=="role_delete":
                with designer_metadata.snapshot(agent,args,["Configuration"]) as root:
                    if args["name"] in config_names(root/"Configuration.xml"):
                        raise ValueError("Роль осталась в конфигурации.")
            else:
                with designer_metadata.snapshot(agent,args,["Role."+args["name"]]) as root:
                    info, tree = read(root,args["name"])
                    if any(info[k]!=args[k] for k in (*OPTIONS,"comment") if k in args):
                        raise ValueError("Свойства роли не совпали с запросом.")
                    actual = {(o.casefold(),r.casefold()):v for o,r,v,_ in declarations(tree,{})}
                    for change in args.get("rights",[]):
                        key = change["object"].casefold(),change["right"].casefold()
                        if actual.get(key,False)!=change["value"]:
                            raise ValueError("Права роли не совпали с запросом.")
                    result.update(sha256=info["sha256"],uuid=info["uuid"])
        except (ValueError,OSError,ET.ParseError) as exc:
            error = AgentClosed if isinstance(exc,AgentClosed) else AgentError
            raise error(f"Изменение не подтверждено. Проверьте роль перед повтором. "
                        f"Копия: {result['backup']}. {exc}") from exc
        return dict(result,name=args["name"],database_updated=False,verified=True)
    except (ET.ParseError, ExpatError, IndexError) as exc:
        raise ValueError("Некорректная выгрузка ролей Конфигуратора.") from exc
