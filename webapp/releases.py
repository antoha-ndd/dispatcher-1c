"""1C update catalog. Credentials are scoped to one explicit download request."""
import base64
from http.client import HTTPException
import json
from pathlib import Path, PurePosixPath
import re
import shutil
import tempfile
from urllib.error import HTTPError
import urllib.request
import uuid
import zipfile
import job_control
import work_cleanup

from engine import checked_url, package_info, within_limit


API = "https://update-api.1c.ru/update-platform/"
DOWNLOAD_USER_AGENT = "1C+Enterprise/8.3"
CATALOG_ERRORS = (OSError, ValueError, HTTPException, zipfile.BadZipFile)
CATALOG_PRODUCTS = {
    "бухгалтерияпредприятия": "Accounting",
    "бухгалтерияпредприятиябазовая": "AccountingBase",
    "бухгалтерияпредприятиякорп": "AccountingCorp",
    "зарплатаиуправлениеперсоналом": "HRM",
    "управлениеторговлей": "Trade",
    "управлениеторговлейбазовая": "TradeBase",
}


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        raise ValueError("Сервис 1С запросил перенаправление. Повторите запрос с актуальным адресом сервиса.")


def request(endpoint, body):
    job_control.check()
    data = json.dumps(body, ensure_ascii=False).encode()
    req = urllib.request.Request(API + endpoint, data=data, headers={"Content-Type": "application/json"})
    try:
        with urllib.request.build_opener(NoRedirect).open(req, timeout=45) as response:
            raw = response.read(4_000_001)
    except HTTPError as exc:
        raise ValueError(f"Запрос к каталогу ИТС ({endpoint}) завершился с HTTP {exc.code}.") from exc
    if len(raw) > 4_000_000:
        raise ValueError("Слишком большой ответ каталога 1С.")
    result = json.loads(raw.decode("utf-8-sig"))
    if not isinstance(result, dict):
        raise ValueError("Неизвестный ответ каталога 1С.")
    if result.get("errorMessage") or result.get("errorName"):
        raise ValueError(str(result.get("errorMessage") or result["errorName"])[:600])
    return result


def catalog_product(metadata_name):
    known=CATALOG_PRODUCTS.get(metadata_name.casefold())
    if known:
        return known
    if re.fullmatch(r"[A-Za-z0-9._-]{1,100}", metadata_name):
        return metadata_name
    raise ValueError(f"Служебное имя конфигурации «{metadata_name}» не определено. Используйте локальные пакеты.")


def configuration_profile(metadata,platform,policy):
    return dict(product=catalog_product(metadata["Name"]),version=metadata["Version"],
                platform=Path(platform).parent.parent.name,current_branch=policy["its_branch"]=="current")


def profile(data):
    product, ver, platform = (data.get(key,"") for key in ("product","version","platform"))
    if not isinstance(product,str) or not re.fullmatch(r"[A-Za-z0-9._-]{1,100}",product):
        raise ValueError("Введите служебное имя конфигурации, например Accounting или HRM.")
    if not all(isinstance(s,str) and re.fullmatch(r"\d{1,5}(?:\.\d{1,5}){2,3}",s) for s in (ver,platform)):
        raise ValueError("Укажите номера версии конфигурации и платформы.")
    target=data.get("target_product","")
    edition=data.get("target_edition","")
    if not isinstance(target,str) or (target and not re.fullmatch(r"[A-Za-z0-9._-]{1,100}",target)):
        raise ValueError("Введите служебное имя целевого продукта.")
    if not isinstance(edition,str) or (edition and not re.fullmatch(r"[0-9]+(?:\.[0-9]+){1,2}",edition)):
        raise ValueError("Введите номер целевой редакции, например 3.0.")
    return dict(programName=product,versionNumber=ver,platformVersion=platform,programNewName=target,
                redactionNumber=edition,updateType="NewProgramOrRedaction" if target or edition else "NewConfigurationAndOrPlatform",
                additionalParameters=[])


def info(params,*,current_branch=False):
    result = request("programs/update/info", params)
    update = result.get("configurationUpdateResponse") or {}
    if not isinstance(update,dict):
        raise ValueError("Сервис вернул неизвестный формат описания релиза.")
    if current_branch:
        versions=[update,*(
            item.get("configurationUpdate",{}) for item in (result.get("additionalReleaseUpdate") or []) if isinstance(item,dict)
        )]
        def number(text):
            return tuple(map(int,text.split("."))) if isinstance(text,str) and re.fullmatch(r"[0-9]+(?:\.[0-9]+)+",text) else ()
        platform=number(params["platformVersion"])
        compatible=[item for item in versions if isinstance(item,dict) and number(item.get("configurationVersion"))
                    and number(item.get("platformVersion",""))<=platform]
        return max(compatible,key=lambda item:number(item["configurationVersion"]),default={})
    return update


def patch_info(product,version,installed=()):
    return request("patches/getInfo",{
        "programVersionList":[{"programName":product,"versionNumber":version}],
        "installedPatchesList":list(installed),"additionalParameters":[]
    }).get("patchUpdateList") or []


def check(data):
    params = profile(data)
    update = info(params,current_branch=True) if data.get("current_branch") else info(params)
    message = "Сервис вернул сведения о релизе." if update.get("configurationVersion") else "Сервис не предложил релиз для указанных параметров."
    patches = []
    try:
        for item in patch_info(params["programName"],params["versionNumber"]):
            patches.append({key:str(item.get(key,"")) for key in ("name","status","description")})
    except (OSError,ValueError) as exc:
        message += " Каталог исправлений недоступен: " + str(exc)
    return dict(version=update.get("configurationVersion",""),platform=update.get("platformVersion",""),
                sequence_count=len(update.get("upgradeSequence") or []),patches=patches,message=message)


def require_login(login,password):
    if not all(isinstance(v,str) and 0<len(v)<=512 for v in (login,password)) or ":" in login:
        raise ValueError("Для получения дистрибутива введите данные аккаунта 1С:ИТС.")


def official_request(url,login,password):
    host=checked_url(url).hostname.lower()
    if not (host=="1c.ru" or host.endswith(".1c.ru")):
        raise ValueError("Сервис вернул ссылку вне домена 1c.ru.")
    # The 1C file servers require the Enterprise user agent for template downloads.
    req=urllib.request.Request(url,headers={"User-Agent":DOWNLOAD_USER_AGENT})
    if login:
        token=base64.b64encode(f"{login}:{password}".encode()).decode("ascii")
        req.add_unredirected_header("Authorization","Basic "+token)
    return req


def fetch_package(item, login, password, folder):
    with work_cleanup.staging(folder.parent) as stage:
        package = _fetch_package(item, login, password, stage)
        stage.rename(folder)
        return dict(package, path=str((folder / package["name"]).resolve()))


def _fetch_package(item, login, password, folder):
    url = item.get("updateFileUrl","")
    req=official_request(url,login,password)
    name = str(item.get("updateFileName","")).lower()
    if not re.fullmatch(r"[\w .()-]+\.(?:cfu|cf)",name) or str(item.get("updateFileFormat","")).upper()!="ZIP":
        raise ValueError("Сервис предложил неподдерживаемый тип дистрибутива.")
    with tempfile.TemporaryFile(dir=folder) as temp:
        try:
            with urllib.request.build_opener(NoRedirect).open(req,timeout=90) as response:
                job_control.copy_stream(response,temp)
        except HTTPError as exc:
            release=PurePosixPath(str(item.get("templatePath","")).replace("\\","/")).name
            package=f"{name} ({release.replace('_','.')})" if re.fullmatch(r"\d+(?:_\d+){2,3}",release) else name
            raise ValueError(f"Загрузка пакета {package} с {req.host} завершилась с HTTP {exc.code}.") from exc
        expected_size = item.get("size")
        if expected_size and temp.tell()!=int(expected_size):
            raise ValueError("Размер дистрибутива отличается от указанного сервисом.")
        temp.seek(0)
        with zipfile.ZipFile(temp) as archive:
            extracted=set()
            for entry in archive.infolist():
                filename=PurePosixPath(entry.filename.replace("\\","/")).name.lower()
                if entry.is_dir() or filename not in (name,"1cv8.mft","updinfo.txt","readme.txt"):
                    continue
                if filename!=name and entry.file_size>2_000_000:
                    continue
                if filename in extracted:
                    raise ValueError("В дистрибутиве повторяется имя файла.")
                extracted.add(filename)
                with archive.open(entry) as src,(folder/filename).open("xb") as out:
                    job_control.copy_stream(src,out)
    target=folder/name
    expected_hash=item.get("hashSum")
    if not expected_hash or not target.is_file():
        raise ValueError("Нет ожидаемого файла или контрольной суммы поставщика.")
    with target.open("rb") as stream:
        actual=base64.b64encode(job_control.digest(stream,"md5").digest()).decode()
    if actual!=expected_hash:
        raise ValueError("Контрольная сумма пакета не совпала с опубликованной.")
    return package_info(target)


def latest(data):
    params=profile(data)
    return info(params,current_branch=True) if data.get("current_branch") else info(params)


def offered_version(update):
    version=update.get("configurationVersion") or ""
    if version and (not isinstance(version,str) or not within_limit(version,version)):
        raise ValueError("Каталог вернул некорректный номер релиза.")
    return version


def registry_offer(update,current):
    target=offered_version(update)
    if not target or within_limit(target,current):
        return target,0
    sequence=update.get("upgradeSequence")
    if (not isinstance(sequence,list) or not sequence
        or not all(isinstance(step,str) and step.strip() for step in sequence)
        or len(set(sequence))!=len(sequence)):
        return target,None
    return target,len(sequence)


def download(data, root):
    login,password=data.get("login",""),data.get("password","")
    require_login(login,password)
    return download_release(latest(data),login,password,root)


def download_release(update, login, password, root):
    _,downloaded=resolve_release(update,login,password,root)
    return downloaded


def resolve_release(update, login, password, root, *, local=(), maximum="", on_error=None):
    require_login(login,password)
    if not update.get("programVersionUin") or not update.get("upgradeSequence"):
        raise ValueError("Сервис не предложил последовательность загрузки.")
    release=request("programs/update/",dict(programVersionUin=update["programVersionUin"],
                    upgradeSequence=update["upgradeSequence"],platformDistributionUin="",
                    login=login,password=password,additionalParameters=[]))
    items=release.get("configurationUpdateDataList") or []
    if not isinstance(items,list) or not items or any(not isinstance(item,dict) for item in items):
        raise ValueError("Сервис не предоставил файлы для данного аккаунта и версии.")
    session=None
    route=[]
    downloaded=[]
    try:
        for n,item in enumerate(items,1):
            release=PurePosixPath(str(item.get("templatePath","")).replace("\\","/")).name
            version=release.replace("_",".") if re.fullmatch(r"\d+(?:_\d+){2,3}",release) else ""
            if version and maximum and not within_limit(version,maximum):
                continue
            kind=PurePosixPath(str(item.get("updateFileName",""))).suffix.lstrip(".").upper()
            cached=next((row for row in local if row["version"]==version and row["kind"]==kind
                         and package_matches(row,item.get("hashSum"))),None)
            if cached is not None:
                route.append(cached)
                continue
            if session is None:
                session=root/uuid.uuid4().hex
                session.mkdir(parents=True)
            folder=session/str(n)
            try:
                package=fetch_package(item,login,password,folder)
            except CATALOG_ERRORS as exc:
                if on_error is None:
                    raise
                on_error(str(exc))
                route.append(None)
            else:
                downloaded.append(package)
                route.append(package)
        if session is not None and not downloaded:
            session.rmdir()
        return route,downloaded
    except Exception:
        # This randomly named directory contains only this request's staged downloads.
        if session is not None and session.is_dir():
            shutil.rmtree(session)
        raise


def package_matches(package, expected_hash):
    if not expected_hash:
        return False
    try:
        with Path(package["path"]).open("rb") as stream:
            actual=base64.b64encode(job_control.digest(stream,"md5").digest()).decode()
    except OSError:
        return False
    return actual==expected_hash


def download_patches(items,login,password,folder):
    if not items:
        return []
    require_login(login,password)
    uuids={str(uuid.UUID(item["ueid"])):item["name"] for item in items}
    response=request("patches/getFiles",dict(patchUinList=list(uuids),login=login,password=password,additionalParameters=[]))
    result=[]
    for row in response.get("patchDistributionDataList") or []:
        key=str(uuid.UUID(row["patchUeid"]))
        name=uuids.get(key,"")
        if not re.fullmatch(r"EF_[A-Za-z0-9_]+",name,re.I):
            continue
        blob=folder/(name+".zip")
        output=folder/(name+".cfe")
        req=official_request(row["patchFileUrl"],login,password)
        try:
            with urllib.request.build_opener(NoRedirect).open(req,timeout=90) as src,blob.open("xb") as dest:
                job_control.copy_stream(src,dest)
            if row.get("size") and blob.stat().st_size!=int(row["size"]):
                raise ValueError("Размер исправления отличается от указанного поставщиком.")
            with blob.open("rb") as stream:
                archive_hash=base64.b64encode(job_control.digest(stream,"md5").digest()).decode()
            with zipfile.ZipFile(blob) as z:
                files=[member for member in z.infolist() if not member.is_dir() and PurePosixPath(member.filename).name.lower()==output.name.lower()]
                if len(files)!=1 or files[0].file_size>512*1024*1024:
                    raise ValueError("Поставка исправления не содержит единственный ожидаемый CFE.")
                with z.open(files[0]) as src,output.open("xb") as dest:
                    job_control.copy_stream(src,dest)
            with output.open("rb") as stream:
                cfe_hash=base64.b64encode(job_control.digest(stream,"md5").digest()).decode()
            if row.get("hashSum") not in (archive_hash,cfe_hash):
                raise ValueError("Контрольная сумма исправления не совпала.")
        except Exception:
            output.unlink(missing_ok=True)
            raise
        finally:
            blob.unlink(missing_ok=True)
        result.append((name,output))
    if len(result)!=len(uuids):
        raise ValueError("Сервис 1С вернул не все запрошенные исправления.")
    return result
