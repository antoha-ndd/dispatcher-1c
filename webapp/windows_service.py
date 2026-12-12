"""Windows Service management shared by the settings page and native launcher."""
import ctypes
import re
import subprocess


NAME="Dispatcher1C"
PORT=8792


def status(app,service_mode=False,*,port=PORT):
    query=subprocess.run(["sc.exe","query",NAME],capture_output=True,timeout=10,
                         creationflags=subprocess.CREATE_NO_WINDOW)
    state=re.search(rb"(?m)^[^\r\n]*:\s*([1-7])\s+[A-Z_]+\s*$",query.stdout)
    state=int(state[1]) if state else 0
    return dict(installed=query.returncode==0,running=state==4,state=state,port=port,
                can_manage=not service_mode and (app/"Dispatcher1C.exe").is_file() and (app/"runtime"/"pythonw.exe").is_file(),
                service_mode=service_mode)


def manage(app,install,service_mode=False):
    if not status(app,service_mode)["can_manage"]:
        raise ValueError("Управляйте службой из обычной переносимой версии диспетчера.")
    verb="--install-service" if install else "--remove-service"
    execute=ctypes.windll.shell32.ShellExecuteW
    execute.restype=ctypes.c_void_p
    result=execute(None,"runas",str(app/"Dispatcher1C.exe"),verb,str(app),1)
    if not result or result<=32:
        raise ValueError("Windows не запустила управление службой. Подтвердите повышение прав.")
    return {"ok":True,"message":"Подтвердите действие в запросе Windows. Состояние службы можно обновить в настройках."}
