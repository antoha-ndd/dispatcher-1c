"""Install the pinned rclone transport locally or open its account configuration."""
import hashlib
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import zipfile

RELEASE = "rclone-v1.76.0-windows-amd64"
DIGEST = "8b4fd2737ade4e70c057ef4a49deb7cffe94b0fb9d7587c189d149823f21a1dc"
URL = f"https://downloads.rclone.org/v1.76.0/{RELEASE}.zip"


def executable():
    bundled=Path(__file__).resolve().parent/"tools"/"rclone.exe"
    if bundled.is_file():
        return bundled
    existing = shutil.which("rclone")
    if existing:
        return Path(existing)
    installed=Path(os.environ["LOCALAPPDATA"])/"Dispatcher1C/tools/rclone.exe"
    return installed if installed.is_file() else None


def install():
    existing=executable()
    if existing is not None:
        return existing
    dest = Path(os.environ["LOCALAPPDATA"])/"Dispatcher1C/tools"
    dest.mkdir(parents=True,exist_ok=True)
    exe = dest/"rclone.exe"
    if exe.exists():
        return exe
    with tempfile.TemporaryDirectory(dir=dest) as staging:
        archive = Path(staging)/"rclone.zip"
        curl=Path(os.environ["SystemRoot"])/"System32/curl.exe"
        subprocess.run([str(curl),"--fail","--silent","--show-error","--location","--proto","=https",
                        "--proto-redir","=https","--max-time","240","--retry","2","--output",str(archive),URL],check=True)
        with archive.open("rb") as file:
            if hashlib.file_digest(file,"sha256").hexdigest()!=DIGEST:
                raise ValueError("Контрольная сумма дистрибутива rclone не совпадает.")
        with zipfile.ZipFile(archive) as z:
            for name in ("rclone.exe","README.txt"):
                with z.open(RELEASE+"/"+name) as src,(Path(staging)/name).open("wb") as out:
                    shutil.copyfileobj(src,out)
        (Path(staging)/"README.txt").replace(dest/"rclone-README.txt")
        (Path(staging)/"rclone.exe").replace(exe)
    return exe


if __name__=="__main__":
    binary=install()
    sys.exit(subprocess.call([str(binary),"version" if "--install-only" in sys.argv else "config"]))
