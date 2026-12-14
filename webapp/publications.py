"""Manage local 1C web publications through the platform's webinst utility."""
import ctypes
from collections import Counter
from functools import lru_cache
import hashlib
import json
import os
from pathlib import Path
import re
import socket
import subprocess
import threading
import tempfile
from urllib.parse import quote, unquote, urlsplit
import uuid
from xml.etree import ElementTree as ET
from xml.dom import minidom

import engine
import job_control
import job_reports
import maintenance
import platform_ops
import server_profiles
import web_server_config


ACTIONS = (
    ("publication_check", "Проверить публикацию"),
    ("publication_publish", "Опубликовать или обновить публикацию"),
    ("publication_disable", "Отключить публикацию"),
)
ACTION_IDS = tuple(action for action, _ in ACTIONS)
CHANGES = ACTION_IDS[1:]
NAMESPACE = "http://v8.1c.ru/8.2/virtual-resource-system"
POINTS = {f"{{{ns}}}point" for ns in (NAMESPACE, NAMESPACE.replace("/8.2/", "/8.3/"))}
MAX_DESCRIPTOR = 1024 * 1024
WEB_LOCK = threading.Lock()
SLUG = re.compile(r"[A-Za-z0-9][A-Za-z0-9_-]{0,62}")
WINDOWS_DEVICE = re.compile(r"CON|PRN|AUX|NUL|COM[1-9]|LPT[1-9]", re.I)
TRANSLITERATION = str.maketrans(dict(zip(
    "абвгдеёжзийклмнопрстуфхцчшщъыьэюя",
    ("a","b","v","g","d","e","yo","zh","z","i","y","k","l","m","n","o","p","r","s","t","u","f",
     "kh","ts","ch","sh","shch","","y","","e","yu","ya"),
)))
PAIR = re.compile(r'\s*([A-Za-z][A-Za-z0-9_]*)\s*=\s*(?:"((?:[^"]|"")*)"|([^;"]*))\s*(?:;|$)')
ALIAS = re.compile(r'^\s*Alias\s+(?:"([^"]+)"|(\S+))\s+(?:"([^"]+)"|(\S+))', re.I | re.M)
DOCUMENT_ROOT = re.compile(r'^\s*DocumentRoot\s+(?:"([^"]+)"|([^\s#]+))', re.I | re.M)
APACHE_DEFINE = re.compile(r'^\s*Define\s+(\w+)\s+(?:"([^"]+)"|([^\s#]+))', re.I | re.M)
CLIENT_FOLDER = "dispatcher-thin-clients"
CLIENT_FILE = re.compile(r"dispatcher-thin-client-8(?:\.[0-9]{1,5}){3}-(?:x86|x64)\.zip")
CLIENT_ATTRIBUTES = {"x86": ("pubdstwin32", "pubdst32"), "x64": ("pubdstwin64", "pubdst64")}


def prepare(db):
    db.execute("""CREATE TABLE IF NOT EXISTS publication_servers(
        id TEXT PRIMARY KEY, target TEXT NOT NULL UNIQUE, settings TEXT NOT NULL)""")
    db.execute("""CREATE TABLE IF NOT EXISTS publications(
        base_id TEXT PRIMARY KEY, server_id TEXT NOT NULL, alias TEXT NOT NULL COLLATE NOCASE,
        settings TEXT NOT NULL, status TEXT NOT NULL DEFAULT 'unknown', checked TEXT,
        saved_vrd BLOB, UNIQUE(server_id,alias))""")


def field(data, key, limit=2048):
    value = data.get(key, "")
    if not isinstance(value, str) or len(value) > limit or any(ord(char) < 32 for char in value):
        raise ValueError(f"Недопустимое значение поля {key}.")
    return value.strip()


def local_path(value):
    path = Path(value)
    if (not path.is_absolute() or path.drive.startswith("\\") or
            ":" in str(path.relative_to(path.anchor)) or '"' in value):
        raise ValueError("Укажите абсолютный путь на локальном диске веб-сервера.")
    return path.resolve()


def server(db, identifier):
    row = db.execute("SELECT id,target,settings FROM publication_servers WHERE id=?", (identifier,)).fetchone()
    if row is None:
        raise ValueError("Выберите профиль веб-сервера.")
    return dict(id=row["id"], target=row["target"], **json.loads(row["settings"]))


def profile_settings(data, platforms):
    name, kind, url, platform = (field(data, key) for key in ("name", "kind", "url", "platform"))
    address = urlsplit(url)
    if not name or kind not in ("iis","apache24","apache22"):
        raise ValueError("Укажите название профиля и выберите IIS или Apache.")
    if url and (address.scheme not in ("http", "https")
            or not address.hostname or address.username is not None or address.password is not None
            or address.path not in ("", "/") or address.query or address.fragment or "\\" in url
            or any(char.isspace() for char in url) or address.port == 0):
        raise ValueError("Некорректный базовый HTTP(S)-адрес.")
    if platform not in platforms:
        raise ValueError("Выберите установленную платформу 1С для веб-сервера.")
    root = local_path(field(data, "root"))
    if root == root.parent:
        raise ValueError("Укажите отдельную папку публикаций, а не корень диска.")
    conf = str(local_path(field(data, "conf"))) if kind != "iis" else ""
    restart = field(data, "restart")
    if restart:
        restart = str(local_path(restart))
        if Path(restart).suffix.lower() != ".ps1":
            raise ValueError("Укажите локальный сценарий перезапуска PowerShell (.ps1).")
    restart_script = data.get("restart_script", "")
    if not isinstance(restart_script, str) or len(restart_script) > 32768 or "\x00" in restart_script:
        raise ValueError("Недопустимый текст сценария перезапуска.")
    if "restart_script" in data:
        restart = ""
    client_directory, client_url = (field(data, key) for key in ("client_directory", "client_url"))
    if client_directory:
        if not client_url:
            raise ValueError("Для отдельной папки раздачи укажите её HTTP(S)-адрес.")
        client_directory = str(local_path(client_directory))
    if client_url:
        target_url = urlsplit(client_url)
        if (target_url.scheme not in ("http", "https") or not target_url.hostname
                or target_url.username is not None or target_url.password is not None
                or target_url.query or target_url.fragment or "\\" in client_url
                or any(char.isspace() for char in client_url) or target_url.port == 0):
            raise ValueError("Укажите публичный HTTP(S)-адрес папки с дистрибутивами.")
    target = "iis" if kind == "iis" else "apache:" + conf.casefold()
    return target, dict(name=name, kind=kind, url=url.rstrip("/"), platform=platform, root=str(root),
                        conf=conf, restart=restart, restart_script=restart_script, client_directory=client_directory, client_url=client_url.rstrip("/"))


def save_server(db, data, platforms, identifier=""):
    target, settings = profile_settings(data, platforms)
    if db.execute("SELECT 1 FROM publication_servers WHERE target=? AND id<>?", (target, identifier)).fetchone():
        raise ValueError("Для этого экземпляра веб-сервера уже есть профиль.")
    if identifier:
        old = server(db, identifier)
        for key in ("url", "client_directory", "client_url"):
            if key not in data:
                settings[key] = old.get(key, "")
        if (old["target"] != target or old["root"].casefold() != settings["root"].casefold()
                or old["kind"] != settings["kind"]):
            if db.execute("SELECT 1 FROM publications WHERE server_id=?", (identifier,)).fetchone():
                raise ValueError("Сначала отвяжите настройки публикаций от этого профиля.")
    row_id = identifier or uuid.uuid4().hex
    db.execute("""INSERT INTO publication_servers VALUES(?,?,?) ON CONFLICT(id) DO UPDATE SET
               target=excluded.target,settings=excluded.settings""", (row_id, target, json.dumps(settings)))
    return row_id


def remove_server(db, identifier):
    server(db, identifier)
    if db.execute("SELECT 1 FROM publications WHERE server_id=?", (identifier,)).fetchone():
        raise ValueError("Сначала отвяжите настройки публикаций от этого профиля.")
    db.execute("DELETE FROM publication_servers WHERE id=?", (identifier,))


def binding(db, base_id):
    row = db.execute("""SELECT base_id,server_id,alias,settings,status,checked FROM publications WHERE base_id=?""",
                     (base_id,)).fetchone()
    if row is None:
        return None
    entry = dict(row)
    settings = json.loads(entry.pop("settings"))
    return {**entry, **settings}


def default_alias(base):
    source = (base["connection"].partition("\\")[2] if base["kind"] == "server"
              else Path(base["connection"]).name)
    if source.isascii() and SLUG.fullmatch(source) and not WINDOWS_DEVICE.fullmatch(source):
        return source
    alias = re.sub(r"[^a-z0-9_-]+", "-", source.casefold().translate(TRANSLITERATION)).strip("-_")[:63]
    if WINDOWS_DEVICE.fullmatch(alias):
        alias = "base-" + alias
    return alias or "base-" + base["id"][:12]


def destination(profile, alias):
    if not isinstance(alias, str) or not SLUG.fullmatch(alias):
        raise ValueError("Укажите имя публикации латиницей. Допустимы цифры, дефис и подчёркивание.")
    # Windows device names are invalid even when placed inside a publication root.
    if WINDOWS_DEVICE.fullmatch(alias):
        raise ValueError("Имя публикации зарезервировано Windows.")
    root = Path(profile["root"]).resolve()
    folder = root / alias
    if folder.resolve() != folder:
        raise ValueError("Папка публикации перенаправлена в другой каталог.")
    return folder


def check_binding_folder(db, profile, alias, base_id):
    folder = destination(profile, alias)
    for row in db.execute("SELECT connection FROM bases WHERE kind IN ('file','legacy')"):
        path = Path(row["connection"]).resolve()
        if path.is_relative_to(folder) or folder.is_relative_to(path):
            raise ValueError("Папка публикации не должна пересекаться с каталогом файловой базы.")
    for row in db.execute("""SELECT p.alias,s.settings FROM publications p
                             JOIN publication_servers s ON s.id=p.server_id WHERE p.base_id<>?""", (base_id,)):
        other = destination(json.loads(row["settings"]), row["alias"])
        if folder.is_relative_to(other) or other.is_relative_to(folder):
            raise ValueError("Эта папка пересекается с каталогом другой публикации.")
    return folder


def configurable_target(db, entry):
    if entry is None:
        return
    profile = server(db, entry["server_id"])
    folder = destination(profile, entry["alias"])
    if entry["status"] == "published" or (entry["status"] != "disabled" and (folder / "default.vrd").exists()):
        raise ValueError("Сначала отключите публикацию базы и проверьте её состояние.")


def save_binding(db, base, data, *, check_retarget):
    if base["kind"] not in ("file", "server"):
        raise ValueError("Публикации настраиваются для файловых и серверных баз 1С 8.")
    old = binding(db, base["id"])
    profile = server(db, field(data, "server_id", 64))
    alias = field(data, "alias", 63) or (old["alias"] if old and old["server_id"] == profile["id"] else default_alias(base))
    check_binding_folder(db, profile, alias, base["id"])
    template = field(data, "template")
    if template:
        template = str(local_path(template))
        read_descriptor(Path(template))
    settings = {"template": template}
    for key, default in (("clients", True), ("odata", False), ("soap", False), ("http", False)):
        value = data.get(key, default)
        if type(value) is not bool:
            raise ValueError("Проверьте параметры доступа публикации.")
        settings[key] = value
    retarget = old and (old["server_id"] != profile["id"] or old["alias"].casefold() != alias.casefold())
    if retarget:
        check_retarget(db, base["id"])
        configurable_target(db, old)
        db.execute("DELETE FROM publications WHERE base_id=?", (base["id"],))
    if db.execute("SELECT 1 FROM publications WHERE server_id=? AND alias=? AND base_id<>?",
                  (profile["id"], alias, base["id"])).fetchone():
        raise ValueError("Имя публикации уже занято на этом веб-сервере.")
    db.execute("""INSERT INTO publications(base_id,server_id,alias,settings) VALUES(?,?,?,?)
                  ON CONFLICT(base_id) DO UPDATE SET settings=excluded.settings""",
               (base["id"], profile["id"], alias, json.dumps(settings)))


def remove_binding(db, base_id):
    configurable_target(db, binding(db, base_id))
    db.execute("DELETE FROM publications WHERE base_id=?", (base_id,))


def snapshot(db):
    profiles = {row["id"]: dict(id=row["id"], **json.loads(row["settings"]))
                for row in db.execute("SELECT id,settings FROM publication_servers ORDER BY rowid")}
    entries = {}
    for row in db.execute("""SELECT p.base_id,p.server_id,p.alias,p.settings,p.status,p.checked
                             FROM publications p JOIN registry_bases r ON r.base_id=p.base_id"""):
        entry = dict(row)
        entry.update(json.loads(entry.pop("settings")))
        profile = profiles.get(entry["server_id"])
        if profile:
            entries[entry["base_id"]] = {**entry, "url": profile["url"] + "/" + entry["alias"] + "/" if profile.get("url") else "",
                                         "directory": str(Path(profile["root"]) / entry["alias"])}
    aliases = {row["id"]: default_alias(row)
               for row in db.execute("""SELECT b.id,b.kind,b.connection FROM bases b JOIN registry_bases r ON r.base_id=b.id
                                       WHERE b.kind IN ('file','server')""")}
    return dict(servers=list(profiles.values()), bases=entries, aliases=aliases)


def selected(db, base_id, name):
    entry = binding(db, base_id)
    if entry is None:
        raise ValueError(f"Настройте публикацию в карточке базы «{name}».")
    profile = server(db, entry["server_id"])
    check_binding_folder(db, profile, entry["alias"], base_id)
    return entry, profile


def fingerprint(entry, profile):
    settings = {key: value for key, value in entry.items() if key not in ("status", "checked")}
    return hashlib.sha256(json.dumps((settings, profile), sort_keys=True).encode()).hexdigest()


def connection_string(base):
    def parameter(key, value):
        return key + '="' + value.replace('"', '""') + '";'
    if base["kind"] == "file":
        return parameter("File", base["connection"])
    host, name = base["connection"].split("\\", 1)
    return parameter("Srvr", host) + parameter("Ref", name)


def parsed_connection(text):
    values = {}
    end = 0
    for match in PAIR.finditer(text):
        if match.start() != end:
            return {}
        key, quoted, value = match.groups()
        key = key.casefold()
        if key in values:
            return {}
        values[key] = (quoted.replace('""', '"') if quoted is not None else value.strip()).casefold()
        end = match.end()
    return values if not text[end:].strip() else {}


@lru_cache(maxsize=1)
def local_cluster_hosts():
    name = socket.gethostname()
    hosts = {"localhost", "127.0.0.1", "[::1]", name.casefold()}
    try:
        hosts.update(row[4][0] for row in socket.getaddrinfo(name, None, family=socket.AF_INET))
    except OSError:
        pass
    return hosts


def connection_target(text):
    values = parsed_connection(text)
    keys = {"file", "srvr", "ref"} & values.keys()
    if keys == {"file"} and values["file"]:
        return ("file", os.path.normpath(values["file"]))
    if keys == {"srvr", "ref"} and values["ref"]:
        try:
            host, port = server_profiles.endpoint(values["srvr"].removeprefix("tcp://"), server_profiles.CLUSTER_PORT)
        except ValueError:
            return None
        host = host.rstrip(".")
        return ("server", "localhost" if host in local_cluster_hosts() else host, port, values["ref"])
    return None


def descriptor(data):
    if len(data) > MAX_DESCRIPTOR or re.search(br"<!\s*(?:DOCTYPE|ENTITY)\b", data.replace(b"\x00", b""), re.I):
        raise ValueError("Недопустимое содержимое файла VRD.")
    try:
        point = ET.fromstring(data)
    except ET.ParseError as exc:
        raise ValueError("Файл VRD содержит некорректный XML.") from exc
    if point.tag not in POINTS:
        raise ValueError("В файле VRD не найдено описание публикации 1С.")
    return point


def read_descriptor(path):
    if path.suffix.lower() != ".vrd":
        raise ValueError("Укажите файл шаблона публикации в формате VRD.")
    with path.open("rb") as stream:
        data = stream.read(MAX_DESCRIPTOR + 1)
    return data, descriptor(data)


def matching_descriptor(path, entry, base):
    if path.is_symlink() or path.resolve().parent != path.parent.resolve():
        raise ValueError("Файл default.vrd находится вне папки публикации.")
    raw, point = read_descriptor(path)
    expected = connection_target(connection_string(base))
    if (point.get("base", "").strip("/").casefold() != entry["alias"].casefold()
            or expected is None or connection_target(point.get("ib", "")) != expected):
        raise ValueError("Файл default.vrd относится к другой базе или другому имени публикации.")
    return raw


def new_descriptor(entry, base):
    def flag(name):
        return "true" if entry[name] else "false"
    point = ET.Element("point", {"xmlns": NAMESPACE, "base": "/" + entry["alias"],
                                "ib": connection_string(base), "enable": flag("clients"),
                                "enableStandardOData": flag("odata")})
    ET.SubElement(point, "ws", {"pointEnableCommon": flag("soap"), "publishExtensionsByDefault": "true"})
    ET.SubElement(point, "httpServices", {"publishByDefault": flag("http"), "publishExtensionsByDefault": "true"})
    return ET.tostring(point, encoding="utf-8", xml_declaration=True)


def iis_registrations(alias=None):
    executable = Path(os.environ["SystemRoot"]) / "System32/inetsrv/appcmd.exe"
    if not executable.is_file():
        raise ValueError("На компьютере с Диспетчером не найдены инструменты управления IIS (AppCmd).")
    def query(*args):
        result = job_control.run([str(executable), *args], capture_output=True, timeout=30,
                                 creationflags=subprocess.CREATE_NO_WINDOW)
        if result.returncode:
            raise ValueError("Не удалось прочитать конфигурацию IIS. Проверьте права Диспетчера и оснастку IIS.")
        return result.stdout
    def objects(kind, *filters):
        try:
            root = ET.fromstring(query("list", kind, *filters, "/xml"))
        except ET.ParseError as exc:
            raise ValueError("IIS вернул нечитаемый список объектов.") from exc
        if root.tag != "appcmd" or any(item.tag != kind.upper() or not item.get(kind.upper() + ".NAME") for item in root):
            raise ValueError("IIS вернул неизвестный формат списка объектов.")
        return list(root)
    sites = objects("site", "/id:1")
    if len(sites) != 1 or sites[0].get("SITE.NAME", "").casefold() != "default web site":
        raise ValueError("Для публикации через webinst требуется сайт IIS Default Web Site с ID 1.")
    prefix = sites[0].get("SITE.NAME") + "/"
    registrations = []
    for item in objects("vdir"):
        name = item.get("VDIR.NAME")
        if not name.casefold().startswith(prefix.casefold()):
            continue
        virtual = name[len(prefix):].rstrip("/")
        if (alias is not None and virtual.casefold() != alias.casefold()
                or alias is None and not SLUG.fullmatch(virtual)):
            continue
        raw = query("list", "vdir", name, "/text:physicalPath")
        encoding = "utf-16" if raw.startswith((b"\xff\xfe", b"\xfe\xff")) else "mbcs"
        path = raw.decode(encoding).strip()
        if not path or len(path.splitlines()) != 1:
            raise ValueError("IIS не сообщил физический путь существующей публикации.")
        registrations.append((virtual, path))
    return registrations


def iis_paths(alias):
    return [path for _, path in iis_registrations(alias)]


def apache_registrations(profile):
    conf = Path(profile["conf"])
    if not conf.is_file():
        raise ValueError("Файл конфигурации Apache не найден.")
    config = engine.read_text(conf)
    defines = {match[1]: match[2] or match[3] for match in APACHE_DEFINE.finditer(config)}
    return [((match[1] or match[2]).rstrip("/").removeprefix("/"),
             re.sub(r"\$\{(\w+)\}", lambda token: defines.get(token[1], token[0]), match[3] or match[4]))
            for match in ALIAS.finditer(config) if (match[1] or match[2]).startswith("/")]


def registered_path(profile, alias):
    if profile["kind"] == "iis":
        paths = iis_paths(alias)
    else:
        paths = [path for name, path in apache_registrations(profile) if name.casefold() == alias.casefold()]
    if len(paths) > 1:
        raise ValueError("В веб-сервере найдено несколько регистраций с этим именем публикации.")
    if paths:
        return local_path(os.path.expandvars(paths[0]))


def descriptor_settings(point):
    namespace = point.tag.split("}", 1)[0] + "}"
    soap = point.find(namespace + "ws")
    http = point.find(namespace + "httpServices")
    odata = point.find(namespace + "standardOdata")
    if odata is None:
        odata = point.find(namespace + "standardOData")

    def enabled(node, attribute, default=False):
        return node is not None and node.get(attribute, str(default)).casefold() in ("true", "1")

    soap_enabled = enabled(soap, "enable", True)
    return dict(clients=enabled(point, "enable", True),
                odata=enabled(odata, "enable", True) if odata is not None else enabled(point, "enableStandardOData"),
                soap=soap_enabled and enabled(soap, "pointEnableCommon", True),
                http=enabled(http, "publishByDefault"),
                soap_extensions=soap_enabled and enabled(soap, "publishExtensionsByDefault"),
                http_extensions=enabled(http, "publishExtensionsByDefault"))


def publication_inventory(db, bases, server_id):
    profiles = ([server(db, server_id)] if server_id else
                [dict(id=row["id"], **json.loads(row["settings"]))
                 for row in db.execute("SELECT id,settings FROM publication_servers ORDER BY rowid")])
    targets = {}
    errors = []
    for base in bases:
        target = connection_target(connection_string(base))
        if target is not None:
            targets.setdefault(target, []).append(dict(id=base["id"], name=base["name"]))
    found = []
    for profile in profiles:
        try:
            items, problems = (web_server_config.iis_mounts(profile) if profile["kind"] == "iis"
                               else web_server_config.apache_mounts(profile))
            aliases = Counter(name.casefold() for name, _ in apache_registrations(profile)) if profile["kind"] != "iis" else None
        except (OSError, ValueError, subprocess.TimeoutExpired) as exc:
            errors.append(f"{profile['name']}: {exc}")
            continue
        errors.extend(f"{profile['name']}: {error}" for error in problems)
        paths = {mount.directory for mount in items}
        roots = {path for path in paths if not paths.intersection(path.parents)}
        default_files = {}
        descriptors = {}
        for root in sorted(roots):
            if not root.is_dir():
                errors.append(f"{profile['name']}: каталог публикаций недоступен: {root}")
                continue
            for folder, directories, filenames in os.walk(root, onerror=lambda exc: errors.append(f"{profile['name']}: {exc}")):
                directory = Path(folder)
                directories[:] = [name for name in directories
                                  if not (directory / name).is_symlink() and not (directory / name).is_junction()]
                for name in filenames:
                    if name.casefold() != "default.vrd":
                        continue
                    default_files[directory] = directory / name

        per_site = {}
        for mount in items:
            per_site.setdefault((mount.site, mount.origins), []).append(mount)
        for site_mounts in per_site.values():
            routes = {}
            for mount in sorted(site_mounts, key=lambda item: len(item.virtual), reverse=True):
                routes.setdefault(mount.virtual.casefold(), mount)
            for mount in routes.values():
                candidates = default_files | dict(mount.descriptors)
                for folder, file in candidates.items():
                    if not folder.is_relative_to(mount.directory):
                        continue
                    relative = folder.relative_to(mount.directory)
                    virtual = web_server_config.virtual_path(mount.virtual, *relative.parts)
                    path = virtual.casefold()
                    if any(path == candidate or path.startswith(candidate.rstrip("/") + "/")
                           for candidate in routes if candidate != mount.virtual.casefold() and len(candidate) > len(mount.virtual)):
                        continue
                    if file not in descriptors:
                        try:
                            if file.is_symlink():
                                raise ValueError("Файл VRD перенаправлен.")
                            _, point = read_descriptor(file)
                            target = connection_target(point.get("ib", ""))
                            descriptors[file] = (point, target) if target is not None else None
                        except (OSError, ValueError) as exc:
                            descriptors[file] = None
                            errors.append(f"{profile['name']} · {file}: {exc}")
                    if descriptors[file] is None:
                        continue
                    point, target = descriptors[file]
                    if unquote(point.get("base", "")).strip("/").casefold() != virtual.strip("/").casefold():
                        continue
                    alias = virtual.strip("/")
                    url_path = quote(virtual.rstrip("/") + "/", safe="/")
                    manageable = False
                    if (mount.managed and not relative.parts and SLUG.fullmatch(alias) and file==folder/"default.vrd"
                            and (aliases is None or aliases[alias.casefold()] == 1)):
                        try:
                            manageable = destination(profile, alias) == folder
                        except ValueError:
                            pass
                    reference = (target[1] if target[0] == "file" else
                                 f"{target[1]}:{target[2]}\\{target[3]}")
                    found.append(dict(server_id=profile["id"], server=profile["name"], site=mount.site,
                        alias=alias, virtual=virtual, directory=str(folder), descriptor=str(file),
                        urls=[origin+url_path for origin in mount.origins],
                        url=mount.origins[0]+url_path if mount.origins else "", status="published",
                        manageable=manageable, base=reference, bases=targets.get(target, []),
                        **descriptor_settings(point)))
    found.sort(key=lambda item: (item["server"].casefold(), item["site"].casefold(), item["virtual"].casefold()))
    return dict(publications=found, errors=list(dict.fromkeys(errors)))


def discover(db, bases, server_id):
    results = {base["id"]: [] for base in bases}
    if any(base["kind"] not in ("file", "server") for base in bases):
        raise ValueError("Веб-публикации доступны для серверных и файловых баз 1С 8.")
    inventory = publication_inventory(db, bases, server_id)
    for entry in inventory["publications"]:
        for base in entry["bases"]:
            results[base["id"]].append(entry)
    return dict(bases=results, errors=inventory["errors"])


def inspect(profile, entry, base):
    folder = destination(profile, entry["alias"])
    registered = registered_path(profile, entry["alias"])
    file = folder / "default.vrd"
    if registered is not None and registered != folder:
        raise ValueError("Имя занято веб-публикацией в другой папке.")
    existing = matching_descriptor(file, entry, base) if file.exists() else None
    if registered is not None and existing is None:
        raise ValueError("Регистрация существует, но принадлежность публикации базе не подтверждена файлом default.vrd.")
    return registered is not None, existing


def webinst(profile, action, entry, template, folder):
    exe = Path(profile["platform"]).with_name("webinst.exe")
    if not exe.is_file():
        raise ValueError("Установите компонент 1С «Модули расширения веб-сервера» для выбранной платформы.")
    if os.name == "nt" and not ctypes.windll.shell32.IsUserAnAdmin():
        raise ValueError("Запустите Диспетчер с правами администратора локального веб-сервера.")
    args = [str(exe), action, "-" + profile["kind"]]
    if action=="-delete":
        args.extend(("-wsdir",entry["alias"]))
    args.extend(("-descriptor",str(template)))
    if action == "-publish" or profile["kind"] != "iis":
        args.extend(("-dir", str(destination(profile, entry["alias"]))))
    if profile["conf"]:
        args.extend(("-confpath", profile["conf"]))
    with job_reports.step(folder, "Выполнение операции публикации", method="webinst", code=action) as step:
        result = job_control.run(args, cwd=folder, stdin=subprocess.DEVNULL, capture_output=True, timeout=120,
                                 creationflags=subprocess.CREATE_NO_WINDOW)
        step["exit_code"] = result.returncode
        # The input descriptor and command output can contain an existing publication's credentials.
        if result.returncode:
            raise ValueError(f"Утилита webinst завершилась с кодом {result.returncode}. Проверьте настройки веб-сервера.")


def publish_descriptor(entry, base, current, previous):
    if entry["template"]:
        data, _ = read_descriptor(Path(entry["template"]))
        with minidom.parseString(data) as document:
            point = document.documentElement
            point.setAttribute("base", "/" + entry["alias"])
            point.setAttribute("ib", connection_string(base))
            current = document.toxml(encoding="utf-8")
    payload = current or previous or new_descriptor(entry, base)
    settings = descriptor_settings(descriptor(payload))
    if settings["soap_extensions"] and settings["http_extensions"]:
        return payload
    with minidom.parseString(payload) as document:
        point = document.documentElement
        for element, main_flag in (("ws", "pointEnableCommon"), ("httpServices", "publishByDefault")):
            node = next((child for child in point.childNodes
                         if child.namespaceURI == point.namespaceURI and child.localName == element), None)
            if node is None:
                name = f"{point.prefix}:{element}" if point.prefix else element
                node = point.appendChild(document.createElementNS(point.namespaceURI, name))
                node.setAttribute(main_flag, "false")
            elif element == "ws" and node.getAttribute("enable").casefold() in ("false", "0"):
                node.setAttribute("enable", "true")
                node.setAttribute(main_flag, "false")
                for child in node.childNodes:
                    if child.namespaceURI == point.namespaceURI and child.localName == "point":
                        child.setAttribute("enable", "false")
            node.setAttribute("publishExtensionsByDefault", "true")
        return document.toxml(encoding="utf-8")


def static_client_location(profile):
    if profile.get("client_directory"):
        return Path(profile["client_directory"]), profile["client_url"]
    if profile["kind"] == "iis":
        root = registered_path(profile, "")
    else:
        config = engine.read_text(Path(profile["conf"]))
        defines = {match[1]: match[2] or match[3] for match in APACHE_DEFINE.finditer(config)}
        paths = {re.sub(r"\$\{(\w+)\}", lambda match: defines.get(match[1], match[0]), match[1] or match[2])
                 for match in DOCUMENT_ROOT.finditer(config)}
        root = local_path(next(iter(paths))) if len(paths) == 1 else None
    if root is None or not root.is_dir():
        raise ValueError("Не удалось определить статический каталог сайта по конфигурации веб-сервера.")
    folder = root / CLIENT_FOLDER
    if folder.resolve() != folder:
        raise ValueError("Папка раздачи тонких клиентов перенаправлена в другой каталог.")
    url = profile.get("client_url") or (profile.get("url", "") + "/" + CLIENT_FOLDER)
    return folder, url


def stage_client_zip(source, directory, version, architecture):
    directory.mkdir(parents=True, exist_ok=True)
    target = directory / f"dispatcher-thin-client-{version}-{architecture}.zip"
    if target.is_symlink() or target.resolve().parent != directory.resolve():
        raise ValueError("Файл раздачи перенаправлен за пределы статического каталога.")
    info = source.stat()
    if target.is_file():
        current = target.stat()
        if current.st_size == info.st_size and engine.sha(target)==engine.sha(source):
            return target.name
    with tempfile.TemporaryDirectory(prefix=".client-", dir=directory) as temp:
        staged = Path(temp) / target.name
        with source.open("rb") as incoming, staged.open("xb") as outgoing:
            job_control.copy_stream(incoming, outgoing)
            if outgoing.tell() != info.st_size:
                raise ValueError("Размер скопированного ZIP не совпадает с исходным.")
        os.utime(staged, ns=(info.st_atime_ns, info.st_mtime_ns))
        if engine.sha(staged)!=engine.sha(source):
            raise ValueError("Контрольная сумма ZIP раздачи не совпала с исходным файлом.")
        staged.replace(target)
    return target.name


def thin_client_links(data_root, profile):
    version = Path(profile["platform"]).parent.parent.name
    links, notes, packages, missing = {}, [], {}, []
    root = platform_ops.thin_client_root(data_root)
    for architecture in platform_ops.THIN_ARCHITECTURES:
        try:
            packages[architecture] = platform_ops.thin_zip(root, version, architecture)
        except FileNotFoundError:
            missing.append(architecture)
        except (OSError, ValueError, subprocess.TimeoutExpired) as exc:
            notes.append(f"Не удалось подготовить ZIP тонкого клиента {version} {architecture}. {exc}")
    if missing:
        notes.append(f"В хранилище нет ZIP тонкого клиента {version} для Windows {', '.join(missing)}.")
    if packages:
        try:
            directory, url = static_client_location(profile)
        except (OSError, ValueError, subprocess.TimeoutExpired) as exc:
            notes.append(f"Не удалось определить место раздачи ZIP. {exc}")
            return links, notes
        for architecture, source in packages.items():
            try:
                name = stage_client_zip(source, directory, version, architecture)
                links[architecture] = url + "/" + name
            except (OSError, ValueError) as exc:
                notes.append(f"Не удалось разместить ZIP тонкого клиента {architecture}. {exc}")
    return links, notes


def managed_client_link(value):
    return bool(value and CLIENT_FILE.fullmatch(value.rsplit("/", 1)[-1]))


def descriptor_with_clients(payload, links):
    point = descriptor(payload)
    updates = {}
    for architecture, (modern, legacy) in CLIENT_ATTRIBUTES.items():
        if architecture in links:
            updates[modern] = links[architecture]
            if legacy in point.attrib:
                updates[legacy] = links[architecture]
        else:
            for name in (modern, legacy):
                if managed_client_link(point.get(name)):
                    updates[name] = None
    if all(point.get(name) == value for name, value in updates.items()):
        return payload
    with minidom.parseString(payload) as document:
        point = document.documentElement
        for name, value in updates.items():
            if value is None:
                point.removeAttribute(name)
            else:
                point.setAttribute(name, value)
        return document.toxml(encoding="utf-8")


def observed(desk, base_id, status):
    with desk.db() as db:
        db.execute("UPDATE publications SET status=?,checked=? WHERE base_id=?",
                   (status, job_reports.timestamp(), base_id))


def execute(desk, action, base, entry, profile, folder):
    while not WEB_LOCK.acquire(timeout=.2):
        job_control.check()
    try:
        job_control.check()
        return operate(desk, action, base, entry, profile, folder)
    finally:
        WEB_LOCK.release()


def operate(desk, action, base, entry, profile, folder):
    base_id = base["id"]
    directory = destination(profile, entry["alias"])
    path = "/" + entry["alias"] + "/"
    url = profile["url"] + path if profile.get("url") else ""
    desk.log(folder, f"{profile['name']} · {url or path} · {directory}")
    try:
        active, current = inspect(profile, entry, base)
    except (ValueError, OSError):
        observed(desk, base_id, "unknown")
        raise
    status = "published" if active else "disabled"
    if action == "publication_check":
        observed(desk, base_id, status)
        return "success", "Публикация зарегистрирована." if active else "Публикация не зарегистрирована."
    if action == "publication_disable" and not active:
        observed(desk, base_id, status)
        return "success", "Публикация уже отключена."

    desired = action == "publication_publish"
    if desired and base["kind"] == "file" and not (Path(base["connection"]) / "1Cv8.1CD").is_file():
        raise ValueError("Файл 1Cv8.1CD не найден. Проверьте доступ к файловой базе.")
    if profile["restart"] and not Path(profile["restart"]).is_file():
        raise ValueError("Не найден сценарий перезапуска, заданный в профиле веб-сервера.")
    with desk.db() as db:
        row = db.execute("SELECT saved_vrd FROM publications WHERE base_id=?", (base_id,)).fetchone()
        previous = engine.protect(row[0], decrypt=True) if desired and not current and row[0] else None
        if current:
            db.execute("UPDATE publications SET saved_vrd=? WHERE base_id=?", (engine.protect(current), base_id))
    if desired and current is None and directory.is_dir():
        allowed = {"web.config"} if previous else set()
        if any(path.name.casefold() not in allowed or not path.is_file() for path in directory.iterdir()):
            raise ValueError("Для новой публикации выберите пустую папку. В указанной папке уже есть файлы.")
    notes = []
    links = {}
    payload = current
    if desired:
        payload = publish_descriptor(entry, base, current, previous)
        links, notes = thin_client_links(desk.root, profile)
        payload = descriptor_with_clients(payload, links)
        for architecture, link in links.items():
            desk.log(folder, f"Дистрибутив Windows {architecture} · {link}")
        for note in notes:
            desk.log(folder, note)
        directory.mkdir(parents=True, exist_ok=True)
    observed(desk, base_id, "unknown")
    if desired:
        with tempfile.TemporaryDirectory(prefix="publication-", dir=desk.root) as temp:
            template = Path(temp) / "settings.vrd"
            template.write_bytes(payload)
            webinst(profile,"-publish",entry,template,folder)
    else:
        # webinst checks that the descriptor belongs to the published directory during deletion.
        deployed=directory/"default.vrd"
        if matching_descriptor(deployed,entry,base)!=current:
            raise ValueError("Дескриптор публикации изменился перед отключением.")
        webinst(profile,"-delete",entry,deployed,folder)
    active, published_vrd = inspect(profile, entry, base)
    if active != desired:
        raise ValueError("Веб-сервер не подтвердил ожидаемое состояние публикации. Проверьте его конфигурацию.")
    status = "published" if active else "disabled"
    observed(desk, base_id, status)
    if desired:
        installed_settings = descriptor_settings(descriptor(published_vrd))
        if not (installed_settings["soap_extensions"] and installed_settings["http_extensions"]):
            notes.append("Веб-сервер не подтвердил публикацию веб- и HTTP-сервисов расширений.")
    if links:
        installed = descriptor(published_vrd)
        if any(installed.get(CLIENT_ATTRIBUTES[arch][0]) != link for arch, link in links.items()):
            notes.append("Созданный файл VRD не содержит часть подготовленных ссылок на ZIP тонкого клиента.")
    message = "Публикация зарегистрирована." if active else "Публикация отключена."
    if profile.get("restart_script") or profile["restart"]:
        try:
            with tempfile.TemporaryDirectory(dir=folder) as temp:
                script = profile["restart"]
                if profile.get("restart_script"):
                    script = Path(temp) / "restart.ps1"
                    script.write_text(profile["restart_script"], encoding="utf-8-sig")
                maintenance.script(script, folder, "restart-publication-server", base,
                                   {"publication": {"url": url, "directory": str(directory), "action": action,
                                                    "conf": profile["conf"]}})
        except (OSError, ValueError, subprocess.TimeoutExpired) as exc:
            notes.append(f"Веб-сервер не подтвердил перезапуск. {exc}")
    elif profile["kind"] != "iis":
        notes.append("Перезагрузите конфигурацию Apache, чтобы применить изменение.")
    return ("warning" if notes else "success"), " ".join((message, *notes))
