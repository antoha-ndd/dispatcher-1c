"""Build a Windows x64 distribution from the official embeddable Python ZIP."""
import argparse
import hashlib
import io
import json
import os
import subprocess
import tempfile
from pathlib import Path
from urllib.request import urlopen
import zipfile

from version import VERSION
import cloud


ROOT=Path(__file__).resolve().parent
RUNTIME_SHA256="90905e64a840557d8c1bc4f5b74db3d7ee85e3ffb217611cac1c7813acea4159"
RUNTIME_URL="https://www.python.org/ftp/python/3.14.10/python-3.14.10-embed-amd64.zip"
FILES=("README.md","version.py","app.py","engine.py","job_control.py","job_reports.py","com_bridge.py","com_worker.ps1","mcp_server.py",
       "mcp_access.py","mcp_dispatcher.py","mcp_files.py","mcp_os.py","mcp_scripts.py","mcp_tunnel.py","mcp_designer.py","designer_agent.py","designer_code.py","agent-requirements.txt","cloud.py","native_backups.py","legacy.py",
       "update_policy.py","maintenance.py","platform_ops.py","thin_archives.py","publications.py","web_server_config.py","server_profiles.py","sql_profiles.py","registry.py",
       "releases.py","startup.py","launch.py","shadow.ps1","start.cmd","cloud-config.cmd","dispatcher.cmd","cli.py",
       "archive_storage.py","release_update.py","windows_service.py")
AGENT_WHEELS = {
    "paramiko-4.0.0-py3-none-any.whl": "0e20e00ac666503bf0b4eda3b6d833465a2b7aff2e2b3d79a8bba5ef144ee3b9",
    "bcrypt-5.1.0-cp39-abi3-win_amd64.whl": "d9e79c79748f58817e1b74dcf9b6d838b6079e4b6a5065bb8a2dd8dcc4e62629",
    "cffi-2.1.1-cp314-cp314-win_amd64.whl": "3222ba5d678f80a030e6afbcc33dc1ae5cb45facabb61cee2c7016b8432fde48",
    "cryptography-51.0.1-cp311-abi3-win_amd64.whl": "4cff43c6fde29acf0466adca952a9be5832e08fc4486d2e2bc500578b15c4854",
    "invoke-3.0.3-py3-none-any.whl": "f11327165e5cbb89b2ad1d88d3292b5113332c43b8553b494da435d6ec6f5053",
    "pycparser-3.12-py3-none-any.whl": "a076f3f489b39b43ed13563a1dafe42447445bec2e294154ec5c57fcdda4c85e",
    "pynacl-1.6.2-cp38-abi3-win_amd64.whl": "62985f233210dee6548c223301b6c25440852e13d59a8b81490203c3227c5ba0",
}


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


def source_identity(allow_dirty):
    def git(*args):
        return subprocess.check_output(["git","-C",str(ROOT.parent),*args],encoding="utf-8").strip()

    revision=git("rev-parse","HEAD")
    paths=["webapp/"+name for name in (*FILES,"DispatcherLauncher.cs","build_release.py")]
    paths.append("webapp/static")
    dirty=bool(git("status","--porcelain","--untracked-files=all","--",*paths))
    if not allow_dirty:
        if dirty or f"v{VERSION}" not in git("tag","--points-at","HEAD").splitlines():
            raise ValueError(f"Для выпуска нужен чистый коммит с тегом v{VERSION}.")
        for path in paths:
            git("ls-files","--error-unmatch",path)
    return {"git_commit":revision,"working_tree":dirty,"release_tag":None if allow_dirty else f"v{VERSION}",
            "launcher_source_sha256":hashlib.sha256((ROOT/"DispatcherLauncher.cs").read_bytes()).hexdigest()}


def launcher_binary():
    compiler=Path(os.environ["SystemRoot"])/"Microsoft.NET/Framework64/v4.0.30319/csc.exe"
    with tempfile.TemporaryDirectory(prefix="dispatcher-launcher-") as directory:
        path=Path(directory)/"Dispatcher1C.exe"
        subprocess.run([compiler,"/nologo","/optimize+","/target:winexe","/platform:x64",
                        "/reference:System.ServiceProcess.dll","/reference:System.Windows.Forms.dll",
                        f"/out:{path}",ROOT/"DispatcherLauncher.cs"],check=True,timeout=60)
        return path.read_bytes()


def build(runtime, rclone, dest, supplied_wheels=None, *, allow_dirty=False):
    identity=source_identity(allow_dirty)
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
        temp.replace(target)
    finally:
        temp.unlink(missing_ok=True)
    with target.open("rb") as stream:
        digest=hashlib.file_digest(stream,"sha256").hexdigest()
    checksum=target.with_name(target.name+".sha256")
    with tempfile.NamedTemporaryFile(dir=dest,prefix=".sha256-",delete=False) as stream:
        pending=Path(stream.name)
        stream.write(f"{digest}  {target.name}\n".encode("ascii"))
    try:
        pending.replace(checksum)
    finally:
        pending.unlink(missing_ok=True)
    print(f"{target}\nSHA-256 {digest}")


if __name__=="__main__":
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--runtime",required=True,type=Path,help=RUNTIME_URL)
    parser.add_argument("--rclone",required=True,type=Path,help=cloud.URL)
    parser.add_argument("--agent-wheels",type=Path,help="Локальная папка закреплённых колёс агента Конфигуратора, иначе загрузка с PyPI")
    parser.add_argument("--output",type=Path,default=ROOT.parent/"release")
    parser.add_argument("--allow-dirty",action="store_true",help="Собрать локальный ZIP с суффиксом -dev.")
    args=parser.parse_args()
    build(args.runtime,args.rclone,args.output,args.agent_wheels,allow_dirty=args.allow_dirty)
