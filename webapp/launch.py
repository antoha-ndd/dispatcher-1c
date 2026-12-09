"""Start the local dispatcher once and open its web interface."""
import json
import os
from pathlib import Path
import subprocess
import sys
import time
import urllib.request
import webbrowser
from version import VERSION


URL = "http://127.0.0.1:8791"


def ready():
    try:
        with urllib.request.urlopen(URL+"/api/health",timeout=1) as response:
            info=json.load(response)
            if info.get("application")!="dispatcher-1c":
                return False
            if info.get("version")!=VERSION:
                sys.exit("На порту 8791 работает другая версия диспетчера. Завершите её перед запуском новой версии.")
            return True
    except (OSError,ValueError):
        return False


if __name__=="__main__":
    if not ready():
        root=Path(os.environ["LOCALAPPDATA"])/"Dispatcher1C"
        root.mkdir(parents=True,exist_ok=True)
        pythonw=Path(sys.executable).with_name("pythonw.exe")
        with (root/"server.log").open("a",encoding="utf-8") as log:
            child=subprocess.Popen([str(pythonw),"-B",str(Path(__file__).with_name("app.py"))],
                                   stdin=subprocess.DEVNULL,stdout=log,stderr=log,
                                   creationflags=subprocess.CREATE_NO_WINDOW)
        for _ in range(60):
            if ready():
                break
            if child.poll() is not None:
                break
            time.sleep(.2)
        if not ready():
            sys.exit(f"Сервер не запустился. Журнал: {root / 'server.log'}")
    if "--background" not in sys.argv:
        webbrowser.open(URL)
