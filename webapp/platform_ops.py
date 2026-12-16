"""Discover, download and store Windows platform distributions."""
from datetime import datetime, timezone
from http.client import HTTPException
from concurrent.futures import ThreadPoolExecutor
from html.parser import HTMLParser
from time import monotonic
import json
import os
from pathlib import Path, PurePosixPath
import re
import shutil
import subprocess
import tempfile
import threading
from urllib.error import HTTPError, URLError
from urllib.parse import unquote, urljoin, urlsplit
import urllib.request
import uuid
import zipfile

import releases
import thin_archives
from engine import checked_url, sha as archive_sha


THIN_VERSION = re.compile(r"8(?:\.[0-9]{1,5}){3}")
THIN_ARCHITECTURES = ("x86", "x64")
THIN_FILENAME = re.compile(
    r"setuptc(?P<wide>64)?_(?P<version>8(?:[._][0-9]{1,5}){3})(?P<x64>_x86-64)?"
    r"(?P<extension>\.exe|\.msi|\.zip|\.rar|\.7z|\.tar\.gz)", re.IGNORECASE,
)
THIN_FRESH = "https://1cfresh.com/downloads/platform/"
THIN_MAX_BYTES = 1024**3
THIN_COMMIT_LOCK = threading.Lock()


def thin_client_root(data_root):
    root = data_root / "platform" / "thin-client"
    if not root.resolve().is_relative_to(data_root.resolve()):
        raise ValueError("Каталог тонких клиентов находится вне каталога данных диспетчера.")
    return root


def thin_variant(filename):
    match = THIN_FILENAME.fullmatch(filename)
    if match is None:
        raise ValueError("Выберите дистрибутив тонкого клиента Windows с исходным именем, начинающимся на setuptc.")
    return match["version"].replace("_", "."), ("x64" if match["wide"] or match["x64"] else "x86")


def thin_folder(root, version, architecture):
    if (not isinstance(version, str) or not THIN_VERSION.fullmatch(version)
            or architecture not in THIN_ARCHITECTURES):
        raise ValueError("Укажите полную версию платформы 1С (например, 8.3.27.2074) и разрядность Windows.")
    folder = root / version / architecture
    if not folder.resolve().is_relative_to(root.resolve()):
        raise ValueError("Папка версии находится вне каталога тонких клиентов.")
    return folder


def thin_file(root, version, architecture):
    folder = thin_folder(root, version, architecture)
    preferred = thin_zip_name(version, architecture)
    for path in sorted(folder.glob("*"), key=lambda path: (path.name != preferred, path.suffix.lower() != ".zip", path.name)):
        if (THIN_FILENAME.fullmatch(path.name) and thin_variant(path.name) == (version, architecture)
                and path.resolve().parent == folder.resolve() and path.is_file() and path.stat().st_size):
            return path
    raise FileNotFoundError("Дистрибутив тонкого клиента не найден.")


def thin_zip_name(version, architecture):
    prefix = "setuptc64" if architecture == "x64" else "setuptc"
    return f"{prefix}_{version.replace('.', '_')}.zip"


def commit_thin_zip(staged, folder, version, architecture):
    target = folder / thin_zip_name(version, architecture)
    with THIN_COMMIT_LOCK:
        if target.is_file() and target.resolve().parent == folder.resolve() and verified_thin_zip(target):
            return target, True
        fingerprint=archive_sha(staged)
        staged.replace(target)
        checksum=target.with_suffix(".sha256")
        partial=staged.with_suffix(".sha256")
        partial.write_text(fingerprint,encoding="ascii")
        partial.replace(checksum)
    return target, False


def verified_thin_zip(path):
    checksum=path.with_suffix(".sha256")
    try:
        expected=checksum.read_text(encoding="ascii")
    except FileNotFoundError:
        return thin_archives.ready_zip(path)
    except (OSError,UnicodeError):
        return False
    return expected==archive_sha(path)


def thin_zip(root, version, architecture):
    """Return a normalized ZIP, converting archived downloads from older versions on demand."""
    source = thin_file(root, version, architecture)
    if source.name == thin_zip_name(version, architecture):
        if verified_thin_zip(source):
            return source
        if source.with_suffix(".sha256").exists():
            raise ValueError("ZIP тонкого клиента изменился после сохранения. Загрузите или импортируйте дистрибутив заново.")
    with tempfile.TemporaryDirectory(prefix=".download-", dir=source.parent) as temp:
        staged = Path(temp) / "client.zip"
        thin_archives.repack(source, staged)
        path, _ = commit_thin_zip(staged, source.parent, version, architecture)
        return path


def thin_entry(path, version, architecture):
    info = path.stat()
    return dict(version=version, architecture=architecture, file=path.name, path=str(path), size=info.st_size,
                saved=datetime.fromtimestamp(info.st_mtime, timezone.utc).isoformat(timespec="seconds"),
                url=f"/api/platform/thin-client/{version}/{architecture}/file")


def thin_clients(root):
    entries = []
    for folder in root.iterdir() if root.is_dir() else ():
        if not THIN_VERSION.fullmatch(folder.name) or not folder.is_dir():
            continue
        for arch in THIN_ARCHITECTURES:
            try:
                entries.append(thin_entry(thin_file(root, folder.name, arch), folder.name, arch))
            except (OSError, ValueError):
                continue
    return sorted(entries, key=lambda x: (tuple(map(int, x["version"].split("."))), x["architecture"]), reverse=True)


def thin_url(url):
    address = checked_url(url)
    host = address.hostname
    if (address.port not in (None, 443) or address.fragment
            or not any(host == domain or host.endswith("." + domain) for domain in ("1c.ru", "1cfresh.com"))):
        raise ValueError("Укажите прямую HTTPS-ссылку на дистрибутив с сайта 1С.")
    return address


class ThinClientRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        thin_url(newurl)
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def thin_format_ok(path, filename):
    extension = THIN_FILENAME.fullmatch(filename)["extension"].lower()
    with path.open("rb") as stream:
        signature = stream.read(8)
    signatures = {".exe": b"MZ", ".msi": b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1", ".rar": b"Rar!\x1a\x07",
                  ".7z": b"7z\xbc\xaf\x27\x1c", ".tar.gz": b"\x1f\x8b"}
    return zipfile.is_zipfile(path) if extension == ".zip" else signature.startswith(signatures[extension])


def existing_thin_client(root, version, architecture):
    try:
        return {**thin_entry(thin_zip(root, version, architecture), version, architecture), "cached": True}
    except (FileNotFoundError, ValueError):
        return None


def store_thin_client(root, filename, source, expected_size):
    version, architecture = thin_variant(filename)
    folder = thin_folder(root, version, architecture)
    if expected_size is not None and not 0 < expected_size <= THIN_MAX_BYTES:
        raise ValueError("Недопустимый размер дистрибутива тонкого клиента.")
    folder.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix=".download-", dir=folder) as temp:
        staged = Path(temp) / filename
        size = 0
        with staged.open("xb") as destination:
            while block := source.read(1024 * 1024):
                size += len(block)
                if size > THIN_MAX_BYTES or expected_size is not None and size > expected_size:
                    raise ValueError("Размер дистрибутива превышает ожидаемый.")
                destination.write(block)
        if not size or expected_size is not None and size != expected_size:
            raise ValueError("Дистрибутив загружен не полностью.")
        if not thin_format_ok(staged, filename):
            raise ValueError("Полученный файл не соответствует формату дистрибутива.")
        package = Path(temp) / "client.zip"
        thin_archives.repack(staged, package)
        target, cached = commit_thin_zip(package, folder, version, architecture)
        return {**thin_entry(target, version, architecture), "cached": cached}


class ClientIndex(HTMLParser):
    def __init__(self):
        super().__init__()
        self.links = []

    def handle_starttag(self, tag, attrs):
        if tag == "a":
            href = dict(attrs).get("href")
            if href:
                self.links.append(href)


def index_candidates(source):
    request = urllib.request.Request(source, headers={"User-Agent": releases.DOWNLOAD_USER_AGENT})
    with urllib.request.urlopen(request, timeout=8) as response:
        parser = ClientIndex()
        parser.feed(response.read(4 * 1024 * 1024).decode("utf-8", "replace"))
    result = {}
    for href in parser.links:
        url = urljoin(source, href)
        history = re.fullmatch(r"/packages/1cfresh-client/(8(?:\.\d{1,5}){3})/?", urlsplit(url).path)
        if history and urlsplit(source).hostname == "community.chocolatey.org":
            version = history[1]
            for arch, suffix in (("x86", ""), ("x64", "_x86-64")):
                result[version, arch] = f"{THIN_FRESH}setuptc_{version}{suffix}.exe"
            continue
        try:
            name = PurePosixPath(unquote(thin_url(url).path)).name
            result[thin_variant(name)] = url
        except ValueError:
            continue
    return result


def available_client(item):
    key, url = item
    request = urllib.request.Request(url, method="HEAD", headers={"User-Agent": releases.DOWNLOAD_USER_AGENT})
    try:
        with urllib.request.build_opener(ThinClientRedirect).open(request, timeout=6) as response:
            if response.status == 200 and "html" not in response.headers.get("Content-Type", "").lower():
                return key, url
    except (OSError, HTTPException, ValueError):
        pass
    return key, None


_catalog_lock = threading.Lock()
_catalog_time = 0
_catalog_result = {}


def thin_catalog():
    global _catalog_result, _catalog_time
    with _catalog_lock:
        if _catalog_time and monotonic() - _catalog_time < (900 if _catalog_result.get("versions") else 30):
            return _catalog_result
        candidates = {}
        sources = ("https://community.chocolatey.org/packages/1cfresh-client",
                   "https://fresh1.ru/faq/tonkij-klient-1c-fresh/", "https://1cfresh.com/articles/thin")
        versions = {}
        with ThreadPoolExecutor(max_workers=10) as pool:
            jobs = [pool.submit(index_candidates, source) for source in sources]
            for job in jobs:
                try:
                    candidates.update(job.result())
                except (OSError, HTTPException, ValueError):
                    continue
            ordered = sorted(candidates.items(), key=lambda item: tuple(map(int, item[0][0].split("."))), reverse=True)
            for start in range(0, len(ordered), 20):
                for (version, arch), url in pool.map(available_client, ordered[start:start+20]):
                    if url:
                        versions.setdefault(version, {})[arch] = url
                if len(versions) >= 10:
                    break
        if versions:
            _catalog_result = {"versions": [dict(version=v, downloads=d) for v, d in list(versions.items())[:10]]}
        else:
            _catalog_result = {**_catalog_result, "error": "Не удалось подтвердить доступность файлов на сайте 1С."}
        _catalog_time = monotonic()
        return _catalog_result


def download_thin_client(root, version, architecture, url=""):
    thin_folder(root, version, architecture)
    if not url:
        suffix = "_x86-64" if architecture == "x64" else ""
        url = f"{THIN_FRESH}setuptc_{version}{suffix}.exe"
    name = PurePosixPath(unquote(thin_url(url).path)).name
    if thin_variant(name) != (version, architecture):
        raise ValueError("Версия или разрядность файла в ссылке отличается от выбранной.")
    cached = existing_thin_client(root, version, architecture)
    if cached:
        return cached
    request = urllib.request.Request(url, headers={"User-Agent": releases.DOWNLOAD_USER_AGENT})
    try:
        with urllib.request.build_opener(ThinClientRedirect).open(request, timeout=60) as response:
            content_type = response.headers.get("Content-Type", "").lower()
            if response.status != 200 or "html" in content_type or response.headers.get("Content-Range"):
                raise ValueError("Сайт 1С вернул страницу или неполный ответ при скачивании дистрибутива.")
            length = response.headers.get("Content-Length")
            if length is not None and not re.fullmatch(r"[0-9]{1,10}", length):
                raise ValueError("Сайт 1С вернул некорректный размер дистрибутива.")
            return store_thin_client(root, name, response, int(length) if length is not None else None)
    except HTTPError as exc:
        if exc.code in (401, 403, 404):
            raise ValueError(f"Файл недоступен на сайте 1С (HTTP {exc.code}). "
                             "Файл мог быть снят с публикации.") from exc
        raise ValueError(f"Сайт 1С вернул HTTP {exc.code} при скачивании дистрибутива.") from exc
    except (URLError, TimeoutError, HTTPException) as exc:
        raise ValueError("Не удалось завершить скачивание с сайта 1С. Проверьте подключение и повторите.") from exc


def import_thin_client(root, filename):
    path = Path(filename)
    if not path.is_absolute() or not path.is_file():
        raise ValueError("Выберите скачанный файл на диске.")
    version, architecture = thin_variant(path.name)
    cached = existing_thin_client(root, version, architecture)
    if cached:
        return cached
    with path.open("rb") as source:
        return store_thin_client(root, path.name, source, os.fstat(source.fileno()).st_size)


def catalog(data):
    profile=releases.profile(dict(product=data.get("product") or "Accounting",
                                  version=data.get("version") or "3.0.0.0",platform=data.get("platform","")))
    profile["updateType"]="NewPlatform"
    response=releases.request("programs/update/info",profile).get("platformUpdateResponse") or {}
    return {key:response.get(key) for key in ("platformVersion","distributionUin","size","releaseUrl","recommended")}


def stage(data,root):
    login,password=data.get("login",""),data.get("password","")
    releases.require_login(login,password)
    item=catalog(data)
    release_id=item["distributionUin"]
    if not release_id:
        raise ValueError("Каталог не предложил дистрибутив платформы.")
    if data.get("distributionUin")!=release_id:
        raise ValueError("Предложение каталога изменилось. Повторите проверку платформы.")
    response=releases.request("programs/update/",dict(programVersionUin=None,upgradeSequence=None,
                              platformDistributionUin=release_id,login=login,password=password,additionalParameters=[]))
    url=response.get("platformDistributionUrl","")
    request=releases.official_request(url,login,password)
    name=PurePosixPath(urlsplit(url).path).name
    if not re.fullmatch(r"[A-Za-z0-9._-]{1,120}\.(zip|exe|msi|rar|7z)",name,re.I):
        raise ValueError("Сервис не выдал прямую ссылку на поддерживаемый дистрибутив.")
    folder=root/uuid.uuid4().hex
    folder.mkdir(parents=True)
    target=folder/name
    try:
        with urllib.request.build_opener(releases.NoRedirect).open(request,timeout=120) as src,target.open("xb") as dest:
            if "html" in src.headers.get("Content-Type","").lower():
                raise ValueError("Сервер вернул страницу вместо дистрибутива.")
            shutil.copyfileobj(src,dest,length=1024*1024)
        if not target.stat().st_size or (item["size"] and target.stat().st_size!=int(item["size"])):
            raise ValueError("Не совпал размер загруженного дистрибутива.")
        if target.suffix.lower()==".zip" and zipfile.is_zipfile(target):
            with zipfile.ZipFile(target) as archive:
                installs=[entry for entry in archive.infolist() if PurePosixPath(entry.filename).name.lower()=="setup.exe"]
                if len(installs)==1:
                    install_root=folder/"install"
                    install_root.mkdir()
                    for entry in archive.infolist():
                        relative=PurePosixPath(entry.filename.replace("\\","/"))
                        if relative.is_absolute() or any(
                                part in (".","..") or not re.fullmatch(r"[\w. ()-]+",part) for part in relative.parts):
                            raise ValueError("Небезопасный путь внутри дистрибутива.")
                        path=install_root.joinpath(*relative.parts)
                        if entry.is_dir():
                            path.mkdir(parents=True,exist_ok=True)
                        else:
                            path.parent.mkdir(parents=True,exist_ok=True)
                            with archive.open(entry) as src,path.open("xb") as out:
                                shutil.copyfileobj(src,out,length=1024*1024)
        record=dict(id=folder.name,version=item["platformVersion"],file=name)
        (folder/"distribution.json").write_text(json.dumps(record,ensure_ascii=False),encoding="utf-8")
        return {**record,"path":str(target)}
    except Exception:
        shutil.rmtree(folder)
        raise


def open_installer(root,distribution_id):
    if not re.fullmatch(r"[0-9a-f]{32}",distribution_id):
        raise ValueError("Некорректный идентификатор загрузки.")
    folder=root/distribution_id
    meta=folder/"distribution.json"
    if not meta.is_file():
        raise ValueError("Загрузка отсутствует в журнале дистрибутивов.")
    name=json.loads(meta.read_text(encoding="utf-8"))["file"]
    path=folder/name
    if path.suffix.lower() not in (".exe",".msi"):
        candidates=list((folder/"install").rglob("setup.exe"))
        if len(candidates)!=1:
            raise ValueError("Распакуйте официальный дистрибутив вручную. В комплекте не найден единственный setup.exe.")
        path=candidates[0]
    if not path.resolve().is_relative_to(folder.resolve()):
        raise ValueError("Установщик за пределами каталога загрузки.")
    # Validate trust through Windows, passing the path as data instead of embedding it in PowerShell source.
    powershell=Path(os.environ["SystemRoot"])/"System32/WindowsPowerShell/v1.0/powershell.exe"
    result=subprocess.run([powershell,"-NoProfile","-NonInteractive","-Command",
        "[Console]::InputEncoding = [System.Text.Encoding]::UTF8; "+
        "$s=Get-AuthenticodeSignature -LiteralPath ([Console]::ReadLine()); "+
        "if ($s.Status -ne 'Valid' -or $s.SignerCertificate.Subject -notmatch '(?i)(?<![a-zа-я0-9])1[CС](?![a-zа-я0-9])') {exit 1}"],
        input=str(path)+"\n",text=True,encoding="utf-8",capture_output=True,timeout=30,
        creationflags=subprocess.CREATE_NO_WINDOW)
    if result.returncode:
        raise ValueError("Windows не подтвердила цифровую подпись установщика 1С.")
    meta.touch()
    os.startfile(path,cwd=str(path.parent))
