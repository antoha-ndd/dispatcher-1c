"""Build the Windows x64 ZIP and optional offline service installer."""
import argparse
import hashlib
import io
import json
import os
import subprocess
import tempfile
from pathlib import Path
from urllib.request import urlopen
import uuid
import xml.etree.ElementTree as ET
import zipfile

from version import VERSION
import cloud


ROOT=Path(__file__).resolve().parent
NOTICES = ("LICENSE.md", "THIRD_PARTY.md")
RUNTIME_SHA256="90905e64a840557d8c1bc4f5b74db3d7ee85e3ffb217611cac1c7813acea4159"
RUNTIME_URL="https://www.python.org/ftp/python/3.14.10/python-3.14.10-embed-amd64.zip"
WEBSOCKETS_WHEEL = "websockets-16.0-py3-none-any.whl"
FILES=("designer_metadata.py","designer_repository.py","designer_roles.py","code_rag.py","mcp_users.py",
       "designer_metadata.md","designer_repository.md","mcp_users.md","mcp_development.md",
       "cluster_admin.py","cluster_commands.py","file_operations.py","server_panel.py","server_windows.py","server_files.py","web_client.py","README.md","version.py","app.py","build_identity.py","operations.py","scheduler.py","restore_targets.py","engine.py","job_control.py","job_reports.py","work_cleanup.py","bsp_monitor.py","com_bridge.py","com_worker.ps1","mcp_server.py","mcp_data.py",
       "mcp_access.py","mcp_groups.py","mcp_cluster.py","mcp_dispatcher.py","mcp_files.py","mcp_jobs.py","mcp_os.py","mcp_scripts.py","mcp_techlog.py","mcp_tunnel.py","mcp_designer.py","designer_agent.py","designer_code.py","agent-requirements.txt","cloud.py","native_backups.py","legacy.py",
       "update_policy.py","config_repositories.py","repository_locks.py","maintenance.py","platform_ops.py","thin_archives.py","publications.py","web_server_config.py","server_profiles.py","sql_profiles.py","registry.py",
       "releases.py","startup.py","launch.py","shadow.ps1","start.cmd","cloud-config.cmd","dispatcher.cmd","cli.py",
       "archive_storage.py","application_schedule.py","release_update.py","windows_service.py","ssh_http_relay.py",
       "server_terminal.py","mcp_v8unpack.py","v8container.py","v8prefix.py","v8worker.py")
AGENT_WHEELS = {
    "v8unpack-1.2.13-py3-none-any.whl": "4977575013c9a68d7a37c5d1efccf14b1fe7c43ed3acd793d30d7f0365a941f4",
    "tqdm-4.70.0-py3-none-any.whl": "7f585706bfddbdebf89daac705b2dfcc16890130727d3197ca62c732b4310953",
    "colorama-0.4.6-py2.py3-none-any.whl": "4f1d9991f5acc0ca119f9d443620b77f9d6b33703e51011c16baf57afb285fc6",
    "paramiko-4.0.0-py3-none-any.whl": "0e20e00ac666503bf0b4eda3b6d833465a2b7aff2e2b3d79a8bba5ef144ee3b9",
    "bcrypt-5.1.0-cp39-abi3-win_amd64.whl": "d9e79c79748f58817e1b74dcf9b6d838b6079e4b6a5065bb8a2dd8dcc4e62629",
    "cffi-2.1.1-cp314-cp314-win_amd64.whl": "3222ba5d678f80a030e6afbcc33dc1ae5cb45facabb61cee2c7016b8432fde48",
    "cryptography-51.0.1-cp311-abi3-win_amd64.whl": "4cff43c6fde29acf0466adca952a9be5832e08fc4486d2e2bc500578b15c4854",
    "invoke-3.0.3-py3-none-any.whl": "f11327165e5cbb89b2ad1d88d3292b5113332c43b8553b494da435d6ec6f5053",
    "pycparser-3.12-py3-none-any.whl": "a076f3f489b39b43ed13563a1dafe42447445bec2e294154ec5c57fcdda4c85e",
    "pynacl-1.6.2-cp38-abi3-win_amd64.whl": "62985f233210dee6548c223301b6c25440852e13d59a8b81490203c3227c5ba0",
    WEBSOCKETS_WHEEL: "1637db62fad1dc833276dded54215f2c7fa46912301a24bd94d45d46a011ceec",
}
SETUP_FILES = ("DispatcherSetup.cs", "PlatformSetup.cs", "DispatcherSetup.manifest",
               "DispatcherInstaller.wxs", "DispatcherInstallChecks.cs")
INSTALLER_UPGRADE_CODE = uuid.UUID("D1202529-96EF-4F8D-AFA6-8C7A2EA78540")


def agent_wheel(filename, digest, supplied):
    if supplied is not None:
        data = (supplied / filename).read_bytes()
    else:
        name, version, *_ = filename.split("-")
        with urlopen(f"https://pypi.org/pypi/{name}/{version}/json", timeout=30) as response:
            info = json.load(response)
        wheel = next(item for item in info["urls"] if item["filename"] == filename)
        with urlopen(wheel["url"], timeout=30) as response:
            data = response.read()
    if hashlib.sha256(data).hexdigest() != digest:
        raise ValueError(f"Контрольная сумма {filename} не совпадает.")
    return zipfile.ZipFile(io.BytesIO(data))


def source_identity(allow_dirty, *, installer=False):
    def git(*args):
        return subprocess.check_output(["git","-C",str(ROOT.parent),*args],encoding="utf-8").strip()

    revision=git("rev-parse","HEAD")
    paths=["webapp/"+name for name in (*FILES,"DispatcherLauncher.cs","DispatcherUpdate.cs","build_release.py")]
    paths.extend(("webapp/static", *NOTICES))
    if installer:
        paths.extend("webapp/"+name for name in SETUP_FILES)
    dirty=bool(git("status","--porcelain","--untracked-files=all","--",*paths))
    if not allow_dirty:
        if dirty or f"v{VERSION}" not in git("tag","--points-at","HEAD").splitlines():
            raise ValueError(f"Для выпуска нужен чистый коммит с тегом v{VERSION}.")
        for path in paths:
            git("ls-files","--error-unmatch",path)
    return {"git_commit":revision,"working_tree":dirty,"release_tag":None if allow_dirty else f"v{VERSION}",
            "launcher_source_sha256":hashlib.sha256((ROOT/"DispatcherLauncher.cs").read_bytes()).hexdigest()}


def compile_windows(path, *arguments):
    compiler=Path(os.environ["SystemRoot"])/"Microsoft.NET/Framework64/v4.0.30319/csc.exe"
    subprocess.run([compiler,"/nologo","/utf8output","/optimize+","/target:winexe","/platform:x64",
                    "/reference:System.ServiceProcess.dll","/reference:System.Windows.Forms.dll",
                    "/reference:System.Management.dll","/reference:Microsoft.CSharp.dll",
                    f"/out:{path}", ROOT/"DispatcherLauncher.cs",ROOT/"DispatcherUpdate.cs", *arguments],check=True,timeout=60)


def launcher_binary():
    with tempfile.TemporaryDirectory(prefix="dispatcher-launcher-") as directory:
        path=Path(directory)/"Dispatcher1C.exe"
        compile_windows(path)
        return path.read_bytes()


def verify_package(archive):
    import app
    with tempfile.TemporaryDirectory(prefix="dispatcher-package-") as directory:
        archive.extractall(directory)
        python = Path(directory)/"runtime"/"python.exe"
        checked = subprocess.run([python, "-B", "-c",
            "import app,json,v8unpack,websockets.asyncio.server,websockets.sync.client;print(json.dumps(app.BUILD))"], cwd=directory,
            capture_output=True, timeout=60, check=False)
        if checked.returncode:
            raise ValueError("Ошибка импорта из дистрибутива. "+checked.stderr.decode(errors="replace")[-1400:])
        if json.loads(checked.stdout) != app.BUILD:
            raise ValueError("Состав приложения или каталог MCP отличается от исходного.")


def build(runtime, rclone, dest, supplied_wheels=None, *, allow_dirty=False, wix_dir=None):
    identity=source_identity(allow_dirty, installer=wix_dir is not None)
    with runtime.open("rb") as stream:
        if hashlib.file_digest(stream,"sha256").hexdigest()!=RUNTIME_SHA256:
            raise ValueError(f"Используйте оригинальный архив CPython 3.14.10 x64: {RUNTIME_URL}")
    with rclone.open("rb") as stream:
        if hashlib.file_digest(stream,"sha256").hexdigest()!=cloud.DIGEST:
            raise ValueError(f"Используйте закреплённый дистрибутив rclone: {cloud.URL}")
    dest.mkdir(parents=True,exist_ok=True)
    target=dest/f"Dispatcher1C-{VERSION}-win-x64.zip"
    if allow_dirty:
        target=target.with_name(target.stem+"-dev.zip")
    temp=target.with_suffix(".partial")
    manifest={}
    try:
        with zipfile.ZipFile(temp,"w",compression=zipfile.ZIP_DEFLATED) as out,zipfile.ZipFile(runtime) as source:
            def put(name,data):
                entry=zipfile.ZipInfo(name,date_time=(2026,12,8,0,0,0))
                entry.compress_type=zipfile.ZIP_DEFLATED
                out.writestr(entry,data)
                manifest[name]=hashlib.sha256(data).hexdigest()
            put("Dispatcher1C.exe",launcher_binary())
            for name in NOTICES:
                put(name, (ROOT.parent / name).read_bytes())
            for name in FILES:
                data=(ROOT/name).read_bytes()
                if name.endswith(".cmd"):
                    data=data.replace(b"\r\n",b"\n").replace(b"\n",b"\r\n")
                put(name,data)
            for path in sorted((ROOT/"static").iterdir()):
                if path.is_file():
                    put("static/"+path.name,path.read_bytes())
            for name in source.namelist():
                data=source.read(name)
                if name=="python314._pth":
                    data+=b"\r\n..\r\n../agent_vendor\r\n"
                put("runtime/"+name,data)
            for filename, digest in AGENT_WHEELS.items():
                with agent_wheel(filename, digest, supplied_wheels) as wheel:
                    for entry in wheel.infolist():
                        if not entry.is_dir():
                            put("agent_vendor/"+entry.filename,wheel.read(entry))
            with zipfile.ZipFile(rclone) as transport:
                for name in ("rclone.exe","README.txt"):
                    put("tools/"+name,transport.read(cloud.RELEASE+"/"+name))
            put("release-manifest.json",json.dumps(dict(version=VERSION,**identity,files=manifest),
                                                  sort_keys=True,indent=2).encode("utf-8"))
        with zipfile.ZipFile(temp) as archive:
            if archive.testzip() is not None:
                raise ValueError("Ошибка проверки ZIP")
            verify_package(archive)
        temp.replace(target)
    finally:
        temp.unlink(missing_ok=True)
    digest = write_checksum(target)
    print(f"{target}\nSHA-256 {digest}")
    if wix_dir is not None:
        build_installer(target, wix_dir.resolve())
    build_relay(dest, supplied_wheels, allow_dirty)


def write_checksum(target):
    with target.open("rb") as stream:
        digest=hashlib.file_digest(stream,"sha256").hexdigest()
    checksum=target.with_name(target.name+".sha256")
    with tempfile.NamedTemporaryFile(dir=target.parent,prefix=".sha256-",delete=False) as stream:
        pending=Path(stream.name)
        stream.write(f"{digest}  {target.name}\n".encode("ascii"))
    try:
        pending.replace(checksum)
    finally:
        pending.unlink(missing_ok=True)
    return digest


def build_relay(dest, supplied_wheels, allow_dirty):
    suffix = "-dev" if allow_dirty else ""
    target = dest / f"Dispatcher1C-SSH-HTTP-Relay-{VERSION}{suffix}.pyz"
    temp = target.with_suffix(".partial")
    try:
        wheel = WEBSOCKETS_WHEEL
        with (
            agent_wheel(wheel, AGENT_WHEELS[wheel], supplied_wheels) as source,
            zipfile.ZipFile(temp, "w", compression=zipfile.ZIP_DEFLATED) as archive,
        ):
            main = zipfile.ZipInfo("__main__.py", date_time=(2026,12,8,0,0,0))
            archive.writestr(main, (ROOT / "ssh_http_relay.py").read_bytes(), compress_type=zipfile.ZIP_DEFLATED)
            for name in NOTICES:
                archive.writestr(zipfile.ZipInfo(name, date_time=main.date_time),
                                 (ROOT.parent / name).read_bytes(), compress_type=zipfile.ZIP_DEFLATED)
            for entry in source.infolist():
                if not entry.is_dir():
                    archive.writestr(entry, source.read(entry), compress_type=zipfile.ZIP_DEFLATED)
        with zipfile.ZipFile(temp) as archive:
            if archive.testzip() is not None:
                raise ValueError("Ошибка проверки архива HTTP-шлюза.")
        temp.replace(target)
    finally:
        temp.unlink(missing_ok=True)
    print(f"{target}\nSHA-256 {write_checksum(target)}")


def installer_file_list(payload, output):
    wix = ET.Element("Wix", xmlns="http://schemas.microsoft.com/wix/2006/wi")
    fragment = ET.SubElement(wix, "Fragment")
    group = ET.SubElement(fragment, "ComponentGroup", Id="DispatcherFiles")
    directories = {payload: ET.SubElement(fragment, "DirectoryRef", Id="INSTALLFOLDER")}
    for path in sorted(payload.rglob("*")):
        relative = path.relative_to(payload)
        identifier = hashlib.sha256(relative.as_posix().encode()).hexdigest()[:32]
        if path.is_dir():
            directories[path] = ET.SubElement(
                directories[path.parent], "Directory", Id="Dir_" + identifier, Name=path.name)
        elif relative.as_posix() != "Dispatcher1C.exe":
            component = "Comp_" + identifier
            entry = ET.SubElement(directories[path.parent], "Component", Id=component, Guid="*", Win64="yes")
            ET.SubElement(entry, "File", Id="File_" + identifier, KeyPath="yes", Source=str(path))
            ET.SubElement(group, "ComponentRef", Id=component)
    ET.ElementTree(wix).write(output, encoding="utf-8", xml_declaration=True)


def build_installer(package, wix_dir):
    target=package.with_name(package.stem+"-Setup.exe")
    msi=target.with_suffix(".msi")
    tools = tuple(wix_dir / name for name in ("candle.exe", "light.exe", "WixUIExtension.dll", "WixUtilExtension.dll"))
    if not all(path.is_file() for path in tools):
        raise ValueError("Для --installer укажите папку бинарников WiX Toolset 3.14 через --wix-dir.")
    candle, light, ui, util = tools
    with tempfile.TemporaryDirectory(dir=target.parent, prefix=".dispatcher-setup-") as directory:
        stage=Path(directory).resolve()
        payload=stage/"payload"
        with zipfile.ZipFile(package) as archive:
            archive.extractall(payload)
        checks=stage/"DispatcherInstallChecks.exe"
        compile_windows(checks,"/main:DispatcherInstallChecks","/reference:System.Web.Extensions.dll",
                        ROOT/"DispatcherInstallChecks.cs")
        files=stage/"DispatcherFiles.wxs"
        installer_file_list(payload, files)
        product_code=uuid.uuid5(INSTALLER_UPGRADE_CODE, VERSION)
        subprocess.run([candle,"-nologo","-arch","x64","-ext",util,
                        f"-dVersion={VERSION}", f"-dProductCode={product_code}",
                        f"-dUpgradeCode={INSTALLER_UPGRADE_CODE}",
                        f"-dPayload={payload}", f"-dChecks={checks}",
                        ROOT/"DispatcherInstaller.wxs", files], cwd=stage, check=True, timeout=100)
        database=stage/msi.name
        subprocess.run([light,"-nologo","-cultures:ru-ru","-ext",ui,"-ext",util,
                        "-out",database,stage/"DispatcherInstaller.wixobj",stage/"DispatcherFiles.wixobj"],
                       cwd=stage, check=True, timeout=180)
        with database.open("rb") as stream:
            digest=hashlib.file_digest(stream, "sha256").hexdigest()
        payload_digest=stage/"payload.sha256"
        payload_digest.write_text(digest, encoding="ascii")
        version_file=stage/"AssemblyVersion.cs"
        version_file.write_text(
            "using System.Reflection;\n"
            '[assembly: AssemblyTitle("Dispatcher 1C Setup")]\n'
            '[assembly: AssemblyProduct("Dispatcher 1C")]\n'
            f'[assembly: AssemblyFileVersion("{VERSION}.0")]\n',
            encoding="ascii")
        candidate=stage/target.name
        compile_windows(candidate,"/main:DispatcherSetup",f"/win32manifest:{ROOT/'DispatcherSetup.manifest'}",
                        f"/resource:{database},DispatcherInstaller.msi",
                        f"/resource:{payload_digest},DispatcherInstaller.msi.sha256",
                        ROOT/"DispatcherSetup.cs", ROOT/"PlatformSetup.cs", version_file)
        subprocess.run([candidate.resolve(),"--verify"], check=True, timeout=100)
        candidate.replace(target)
        database.replace(msi)
    print(f"{target}\nSHA-256 {write_checksum(target)}")
    print(f"{msi}\nSHA-256 {write_checksum(msi)}")


if __name__=="__main__":
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--runtime",required=True,type=Path,help=RUNTIME_URL)
    parser.add_argument("--rclone",required=True,type=Path,help=cloud.URL)
    parser.add_argument("--agent-wheels",type=Path,help="Локальная папка закреплённых колёс агента Конфигуратора, иначе загрузка с PyPI")
    parser.add_argument("--output",type=Path,default=ROOT.parent/"release")
    parser.add_argument("--allow-dirty",action="store_true",help="Собрать локальный выпуск с суффиксом -dev.")
    parser.add_argument("--installer",action="store_true",help="Дополнительно собрать MSI и автономный Setup.exe.")
    parser.add_argument("--wix-dir",type=Path,help="Папка бинарников WiX Toolset 3.14 для --installer.")
    args=parser.parse_args()
    if args.installer and args.wix_dir is None:
        parser.error("--installer требует --wix-dir")
    build(args.runtime,args.rclone,args.output,args.agent_wheels,allow_dirty=args.allow_dirty,
          wix_dir=args.wix_dir if args.installer else None)
