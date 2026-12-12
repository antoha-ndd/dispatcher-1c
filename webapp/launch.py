"""Start the local dispatcher once and open its web interface."""
import argparse
import json
import os
from pathlib import Path
import subprocess
import sys
import time
import urllib.request
import webbrowser
from version import VERSION
from release_update import recover_installation


def ready(url):
    try:
        with urllib.request.urlopen(url+"/api/health",timeout=1) as response:
            info=json.load(response)
            if info.get("application")!="dispatcher-1c":
                return False
            if info.get("version")!=VERSION:
                sys.exit("На выбранном порту работает другая версия диспетчера. Завершите её перед запуском новой версии.")
            return True
    except (OSError,ValueError):
        return False


if __name__=="__main__":
    parser=argparse.ArgumentParser()
    parser.add_argument("--background",action="store_true")
    parser.add_argument("--port",type=int,default=8791)
    parser.add_argument("--data",type=Path,default=Path(os.environ["LOCALAPPDATA"])/"Dispatcher1C")
    args=parser.parse_args()
    if not 1<=args.port<=65535:
        parser.error("Неверный порт.")
    recover_installation(Path(__file__).resolve().parent)
    url=f"http://127.0.0.1:{args.port}"
    if not ready(url):
        root=args.data
        root.mkdir(parents=True,exist_ok=True)
        pythonw=Path(sys.executable).with_name("pythonw.exe")
        with (root/"server.log").open("a",encoding="utf-8") as log:
            child=subprocess.Popen([str(pythonw),"-B",str(Path(__file__).with_name("app.py")),
                                    "--data",str(root),"--port",str(args.port)],
                                   stdin=subprocess.DEVNULL,stdout=log,stderr=log,
                                   creationflags=subprocess.CREATE_NO_WINDOW)
        for _ in range(60):
            if ready(url):
                break
            if child.poll() is not None:
                break
            time.sleep(.2)
        if not ready(url):
            sys.exit(f"Сервер не запустился. Журнал: {root / 'server.log'}")
    if not args.background:
        webbrowser.open(url)
