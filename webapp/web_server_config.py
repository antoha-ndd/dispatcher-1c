"""Read local Apache and IIS mappings without reconfiguring the web servers."""
from dataclasses import dataclass, field
from glob import glob
import os
from pathlib import Path
import re
import shlex
import subprocess
from urllib.parse import urlsplit
from xml.etree import ElementTree as ET

import engine
import job_control


@dataclass(frozen=True)
class Mount:
    site: str
    virtual: str
    directory: Path
    origins: tuple
    managed: bool = False
    descriptors: tuple = ()


def virtual_path(*parts):
    return "/" + "/".join(part.strip("/") for part in parts if part.strip("/"))


def local_directory(value):
    path = Path(os.path.expandvars(value))
    if not path.is_absolute():
        raise ValueError(f"Физический путь не является абсолютным: {path}")
    return path.resolve()


def origin(scheme, host, port=""):
    if (scheme not in ("http", "https") or not host or host == "*"
            or any(char.isspace() or char in "/\\@?#" for char in host)):
        return ""
    if ":" in host and not host.startswith("["):
        host = f"[{host}]"
    suffix = ":" + port if port and (scheme, port) not in (("http", "80"), ("https", "443")) else ""
    return f"{scheme}://{host}{suffix}"


def iis_mounts(profile):
    executable = Path(os.environ["SystemRoot"]) / "System32/inetsrv/appcmd.exe"
    if not executable.is_file():
        raise ValueError("На компьютере с Диспетчером не найдены инструменты управления IIS (AppCmd).")
    result = job_control.run([str(executable), "list", "config", "/section:system.applicationHost/sites"],
                             capture_output=True, timeout=30, creationflags=subprocess.CREATE_NO_WINDOW)
    if result.returncode:
        raise ValueError("Не удалось прочитать конфигурацию сайтов IIS. Проверьте права Диспетчера.")
    try:
        config = ET.fromstring(result.stdout)
    except ET.ParseError:
        try:
            config = ET.fromstring(result.stdout.decode("mbcs"))
        except (ET.ParseError, UnicodeError, LookupError) as exc:
            raise ValueError("IIS вернул нечитаемую конфигурацию сайтов.") from exc
    sites = list(config.iter("sites"))
    if len(sites) != 1:
        raise ValueError("IIS не вернул раздел сайтов.")
    mounts, errors = [], []
    for site in sites[0].findall("site"):
        name = site.get("name", "")
        origins = []
        for binding in site.findall("bindings/binding"):
            scheme = binding.get("protocol", "")
            if scheme not in ("http", "https"):
                continue
            parts = binding.get("bindingInformation", "").rsplit(":", 2)
            if len(parts) != 3 or not parts[1].isdigit():
                errors.append(f"{name}: в конфигурации есть нечитаемая привязка {scheme.upper()}.")
                continue
            address, port, host = parts
            url = origin(scheme, host or (address if address not in ("*", "0.0.0.0", "[::]") else ""), port)
            if url and url not in origins:
                origins.append(url)
        default = site.get("id") == "1" and name.casefold() == "default web site"
        if default and profile.get("url") and not origins:
            origins.append(profile["url"])
        for app in site.findall("application"):
            for vdir in app.findall("virtualDirectory"):
                virtual = virtual_path(app.get("path", ""), vdir.get("path", ""))
                try:
                    directory = local_directory(vdir.get("physicalPath", ""))
                except (OSError, ValueError) as exc:
                    errors.append(f"{name} · {virtual}: {exc}")
                    continue
                mounts.append(Mount(name, virtual, directory, tuple(origins), default))
    return mounts, errors


VARIABLE = re.compile(r"\$\{([\w-]+)\}")


def config_lines(path):
    pending = ""
    for number, line in enumerate(engine.read_text(path).splitlines(), 1):
        if line.endswith("\\"):
            pending += line[:-1]
            continue
        yield number, (pending + line).strip()
        pending = ""


def arguments(text):
    lexer = shlex.shlex(text, posix=True)
    lexer.whitespace_split = True
    lexer.escape = ""
    return list(lexer)


@dataclass
class ApacheSite:
    addresses: tuple = ()
    name: str = ""
    names: list = field(default_factory=list)
    aliases: list = field(default_factory=list)
    descriptors: dict = field(default_factory=dict)
    document_root: Path | None = None
    tls: bool = False

    def origins(self, fallback):
        origins = []
        for name in (self.name, *self.names):
            if not name or "*" in name or "?" in name:
                continue
            parsed = urlsplit(name if "://" in name else "//" + name)
            ports = [address.rpartition(":")[2] for address in self.addresses if ":" in address]
            ports = [str(parsed.port)] if parsed.port else list(dict.fromkeys(port for port in ports if port.isdecimal()))
            for port in ports or [""]:
                scheme = parsed.scheme or ("https" if self.tls or port == "443" else "http")
                value = origin(scheme, parsed.hostname or "", port)
                if value and value not in origins:
                    origins.append(value)
        return tuple(origins or ([fallback] if fallback and not self.addresses else []))


class ApacheConfig:
    def __init__(self, path):
        self.path = path.resolve()
        self.root = self.path.parent.parent if self.path.parent.name.casefold() == "conf" else self.path.parent
        self.defines = {}
        self.sites = [ApacheSite()]
        self.site = self.sites[0]
        self.includes = set()
        self.locations = []
        self.directories = []
        self.errors = []

    def location(self, value):
        return (self.root / value).resolve()

    def expand(self, line):
        return VARIABLE.sub(lambda match: self.defines.get(match[1], os.environ.get(match[1], match[0])), line)

    def read(self, path):
        if path in self.includes:
            self.errors.append(f"Циклический Include: {path}")
            return
        self.includes.add(path)
        try:
            for number, raw in config_lines(path):
                if not raw or raw.startswith("#"):
                    continue
                try:
                    self.directive(self.expand(raw), path)
                except (OSError, ValueError) as exc:
                    self.errors.append(f"{path}:{number}: {exc}")
        except (OSError, UnicodeError) as exc:
            self.errors.append(f"{path}: {exc}")
        finally:
            self.includes.remove(path)

    def include(self, value, optional):
        matches = [Path(match) for match in sorted(glob(str(self.root / value)))]
        if not matches and not optional:
            self.errors.append(f"Файл Include не найден: {value}")
        for match in matches:
            paths = sorted(path for path in match.rglob("*") if path.is_file()) if match.is_dir() else [match]
            for path in paths:
                self.read(path.resolve())

    def directive(self, line, source):
        if line.startswith("<"):
            tokens = arguments(line[1:line.rfind(">")])
            if not tokens:
                return
            name, *values = tokens
            if name.casefold() == "virtualhost":
                self.site = ApacheSite(addresses=tuple(values))
                self.sites.append(self.site)
            elif name.casefold() == "/virtualhost":
                self.site = self.sites[0]
            elif name.casefold() == "location":
                self.locations.append(values[0] if values else "")
            elif name.casefold() == "/location" and self.locations:
                self.locations.pop()
            elif name.casefold() == "directory":
                value = values[0] if values else ""
                self.directories.append(self.location(value) if value and not any(c in value for c in "*?") else None)
            elif name.casefold() == "/directory" and self.directories:
                self.directories.pop()
            return
        tokens = arguments(line)
        if not tokens:
            return
        name, *values = tokens
        name = name.casefold()
        if not values:
            return
        if name == "define":
            self.defines[values[0]] = values[1] if len(values) > 1 else ""
        elif name == "undefine":
            self.defines.pop(values[0], None)
        elif name == "serverroot":
            self.root = self.location(values[0])
        elif name in ("include", "includeoptional"):
            self.include(values[0], name == "includeoptional")
        elif name == "servername":
            self.site.name = values[0]
        elif name == "serveralias":
            self.site.names.extend(values)
        elif name == "sslengine":
            self.site.tls = values[0].casefold() == "on"
        elif name == "documentroot":
            self.site.document_root = self.location(values[0])
        elif name == "managedapplicationdescriptor" and self.directories and self.directories[-1] is not None:
            self.site.descriptors[self.directories[-1]] = self.location(values[0])
        elif name == "alias":
            virtual, directory = (values if len(values) == 2 else
                                   (self.locations[-1], values[0]) if self.locations else ("", ""))
            if virtual.startswith("/") and directory:
                managed = source == self.path and not self.site.addresses and not self.locations
                self.site.aliases.append((virtual_path(virtual), self.location(directory), managed))

    def mounts(self, fallback):
        main = self.sites[0]
        for site in self.sites:
            name = site.name or " ".join(site.addresses) or "Основной сайт"
            urls = site.origins(fallback)
            aliases = site.aliases + (main.aliases if site is not main else [])
            descriptors = tuple(({**main.descriptors, **site.descriptors}).items())
            routes = set()
            for virtual, folder, managed in aliases:
                if virtual not in routes:
                    yield Mount(name, virtual, folder, urls, managed and site is main, descriptors)
                    routes.add(virtual)
            root = site.document_root or main.document_root
            if root is not None and "/" not in routes:
                yield Mount(name, "/", root, urls, descriptors=descriptors)


def apache_mounts(profile):
    config = ApacheConfig(Path(profile["conf"]))
    config.read(config.path)
    return list(config.mounts(profile.get("url", ""))), config.errors
