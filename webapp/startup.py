from datetime import datetime
import os
import re
import subprocess
import sys
from pathlib import Path
import tempfile
import winreg
from xml.etree import ElementTree as ET

KEY = r"Software\Microsoft\Windows\CurrentVersion\Run"
VALUE = "Dispatcher1CWeb"


def command():
    return subprocess.list2cmdline([str(Path(sys.executable).with_name("pythonw.exe")), "-B",
                                    str(Path(__file__).resolve().with_name("launch.py")), "--background"])


def current():
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, KEY) as key:
            return winreg.QueryValueEx(key, VALUE)[0]
    except FileNotFoundError:
        return None


def set_enabled(enabled):
    existing=current()
    if existing is not None and existing!=command():
        raise ValueError("Это имя автозапуска уже занято другой установкой.")
    if bool(existing)==enabled:
        return
    with winreg.CreateKeyEx(winreg.HKEY_CURRENT_USER, KEY, 0, winreg.KEY_SET_VALUE) as key:
        if enabled:
            winreg.SetValueEx(key,VALUE,0,winreg.REG_SZ,command())
        else:
            winreg.DeleteValue(key,VALUE)


def enabled():
    try:
        return current()==command()
    except PermissionError:
        return None


def windows_schedule(name,plan,install):
    if not re.fullmatch(r"[a-f0-9]{32}",name):
        raise ValueError("Некорректный идентификатор расписания.")
    scheduler=Path(os.environ["SystemRoot"])/"System32/schtasks.exe"
    task="Dispatcher1C-"+name
    options=dict(stdin=subprocess.DEVNULL,capture_output=True,timeout=30,creationflags=subprocess.CREATE_NO_WINDOW)
    if install is False:
        found=subprocess.run([scheduler,"/Query","/TN",task],**options)
        if found.returncode!=0:
            return
        result=subprocess.run([scheduler,"/Delete","/TN",task,"/F"],**options)
    else:
        user=subprocess.check_output([Path(os.environ["SystemRoot"])/"System32/whoami.exe","/user","/fo","csv","/nh"],
                                     timeout=12,creationflags=subprocess.CREATE_NO_WINDOW).decode("ascii",errors="replace")
        sid=re.search(r"\bS-[0-9]+(?:-[0-9]+)+\b",user)
        if not sid:
            raise ValueError("Windows не сообщила идентификатор текущего пользователя.")
        root=ET.Element("Task",attrib={"version":"1.3","xmlns":"http://schemas.microsoft.com/windows/2004/02/mit/task"})
        trigger=ET.SubElement(ET.SubElement(root,"Triggers"),"CalendarTrigger")
        ET.SubElement(trigger,"StartBoundary").text=datetime.combine(datetime.now().date(),datetime.strptime(plan["time"],"%H:%M").time()).strftime("%Y-%m-%dT%H:%M:%S")
        ET.SubElement(trigger,"Enabled").text="true"
        calendar=ET.SubElement(trigger,"ScheduleByWeek")
        ET.SubElement(calendar,"WeeksInterval").text="1"
        weekdays=ET.SubElement(calendar,"DaysOfWeek")
        for day in plan["days"]:
            ET.SubElement(weekdays,("Monday","Tuesday","Wednesday","Thursday","Friday","Saturday","Sunday")[day])
        principal=ET.SubElement(ET.SubElement(root,"Principals"),"Principal",attrib={"id":"Owner"})
        ET.SubElement(principal,"UserId").text=sid[0]
        ET.SubElement(principal,"LogonType").text="InteractiveToken"
        ET.SubElement(principal,"RunLevel").text="LeastPrivilege"
        settings=ET.SubElement(root,"Settings")
        for tag,value in (("MultipleInstancesPolicy","IgnoreNew"),("DisallowStartIfOnBatteries","false"),
                          ("StopIfGoingOnBatteries","false"),("StartWhenAvailable","true"),("ExecutionTimeLimit","PT2M")):
            ET.SubElement(settings,tag).text=value
        execute=ET.SubElement(ET.SubElement(root,"Actions",attrib={"Context":"Owner"}),"Exec")
        ET.SubElement(execute,"Command").text=str(Path(sys.executable).with_name("pythonw.exe"))
        ET.SubElement(execute,"Arguments").text=subprocess.list2cmdline(
            ["-B",str(Path(__file__).resolve().with_name("launch.py")),"--background"])
        with tempfile.TemporaryDirectory(prefix="dispatcher-windows-task-") as directory:
            xml=Path(directory)/"schedule.xml"
            ET.ElementTree(root).write(xml,encoding="utf-16",xml_declaration=True)
            result=subprocess.run([scheduler,"/Create","/TN",task,"/XML",xml,"/F"],**options)
    if result.returncode:
        payload=result.stderr or result.stdout
        reason=payload.decode("oem",errors="replace").strip()
        raise ValueError("Планировщик Windows отклонил изменение. "+reason[-900:])
