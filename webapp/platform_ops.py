"""Discover and stage Windows project distributions from the official 1C catalog."""
import json
import os
from pathlib import Path, PurePosixPath
import re
import shutil
import subprocess
from urllib.parse import urlsplit
import urllib.request
import uuid
import zipfile

import releases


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
    os.startfile(path,cwd=str(path.parent))
