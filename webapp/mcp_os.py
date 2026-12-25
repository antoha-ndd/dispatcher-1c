"""Token-scoped Windows management over MCP."""
import base64
from collections import deque
from contextlib import closing
import csv
import ctypes
from ctypes import wintypes
import hashlib
import io
import json
import os
from pathlib import Path
import re
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import threading
import time
import uuid

import job_control
import mcp_access
import mcp_groups
import mcp_files as files
import mcp_scripts as scripts
import mcp_v8unpack as v8
import work_cleanup


OS_RIGHTS = ("read","write","replace","delete")
COMMANDS = {
    "identity": ("whoami.exe", (), False),
    "system_info": ("systeminfo.exe",("/FO","CSV","/NH"),False),
    "processes": ("tasklist.exe",("/FO","CSV","/NH"),False),
    "sort_text": ("sort.exe",(),True),
}
PROGRAM_START = "os_program_start"
EVENT_CHANNELS = ("Application","System")
SERVICE = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,127}")
SERVICE_ACTIONS = ("status", "start", "stop", "restart")
BLOCKED_SERVICES = {"dispatcher1c","dispatcher1cssh","sshd","ssh-agent","rpcss","winmgmt",
                    "samss","mpssvc","windefend","eventlog","lanmanserver","schedule"}
OUTPUT_LIMIT = 1024*1024
STRING = {"type":"string"}
INTEGER = {"type":"integer"}
BOOLEAN = {"type":"boolean"}


def system_executable(name):
    return str(Path(os.environ["SystemRoot"])/"System32"/name)


def execute(name, *args, timeout=15):
    result=subprocess.run([system_executable(name),*args],capture_output=True,timeout=timeout,
                          creationflags=subprocess.CREATE_NO_WINDOW)
    if result.returncode:
        raise ValueError(f"{name}, код завершения {result.returncode}.")
    return result.stdout


def text_output(data):
    return data.decode("oem",errors="replace")


def load_profiles(data):
    path=data/"mcp-os.json"
    try:
        with path.open("rb") as stream:
            raw=stream.read(65537)
        if len(raw)>65536:
            raise ValueError("Файл профилей ОС слишком большой.")
        profiles=json.loads(raw)["profiles"]
        if not isinstance(profiles,dict):
            raise ValueError("Проверьте список профилей ОС.")
    except (OSError,ValueError,TypeError,KeyError):
        raise mcp_access.Denied("Профиль ОС недоступен. Проверьте локальный файл mcp-os.json.") from None
    return profiles


def policy_for(data, name):
    if not isinstance(name,str) or not files.TARGET.fullmatch(name):
        raise mcp_access.Denied("Укажите профиль ОС.")
    profile=load_profiles(data).get(name)
    if profile is None:
        raise mcp_access.Denied("Профиль ОС недоступен. Проверьте локальный файл mcp-os.json.")
    return validate_policy(data,profile)


def validate_policy(data, profile):
    if not isinstance(profile,dict):
        raise ValueError("Проверьте профиль ОС.")
    roots={}
    workspace=data/"mcp-os"/"workspaces"
    configured=profile.get("roots",{})
    if not isinstance(configured,dict) or len(configured)>32:
        raise ValueError("Проверьте список каталогов профиля ОС.")
    for alias,options in configured.items():
        if not files.TARGET.fullmatch(alias) or not isinstance(options,dict) or not isinstance(options.get("rights"),list):
            raise ValueError("Проверьте описание каталога.")
        rights=options["rights"]
        if not rights or any(right not in OS_RIGHTS for right in rights) or ("replace" in rights and "write" not in rights):
            raise ValueError("Проверьте права каталога.")
        external=options.get("path")
        if external is not None:
            if not isinstance(external,str) or set(rights)!={"read"}:
                raise ValueError("Внешние каталоги доступны для чтения.")
            directory=Path(external)
            if (not directory.is_absolute() or directory.anchor.startswith("\\\\") or directory==Path(directory.anchor)
                    or ".." in directory.parts or directory.resolve()!=directory
                    or directory.is_relative_to(data) or data.is_relative_to(directory)
                    or directory.is_relative_to(Path(os.environ["SystemRoot"]))
                    or Path(os.environ["SystemRoot"]).is_relative_to(directory)):
                raise ValueError("Внешний каталог должен быть отдельной локальной папкой данных.")
        else:
            directory=workspace/alias
        run_scripts=options.get("run_scripts",False)
        if type(run_scripts) is not bool or run_scripts and "read" not in rights:
            raise ValueError("Для запуска PowerShell разрешите чтение каталога и укажите run_scripts.")
        roots[alias]={"path":directory,"rights":tuple(rights),"run_scripts":run_scripts}
    flags={}
    for flag in ("diagnostics","process_list","nodes","allow_any_program"):
        flags[flag]=profile.get(flag,False)
        if type(flags[flag]) is not bool:
            raise ValueError("Проверьте параметры профиля ОС.")
    commands=profile.get("commands",[])
    if not isinstance(commands,list) or any(not isinstance(cmd,str) or cmd not in COMMANDS for cmd in commands):
        raise ValueError("Проверьте список разрешённых команд.")
    services=profile.get("services",{})
    if not isinstance(services,dict) or len(services)>24:
        raise ValueError("Проверьте список служб.")
    for service,actions in services.items():
        if (not SERVICE.fullmatch(service) or not isinstance(actions,list)
                or not actions or any(action not in SERVICE_ACTIONS for action in actions)
                or service.casefold() in BLOCKED_SERVICES and actions!=["status"]):
            raise ValueError("Проверьте разрешения на управление службами.")
    if not (roots or commands or services or flags["diagnostics"] or flags["process_list"] or flags["allow_any_program"]):
        raise ValueError("Профиль ОС не содержит разрешённых действий.")
    fingerprint=hashlib.sha256(json.dumps(profile,sort_keys=True,ensure_ascii=False).encode()).hexdigest()
    return dict(**flags,roots=roots,commands=commands,services=services,fingerprint=fingerprint)


def profile_groups(policy, *, program=True):
    result = {}
    if not program:
        policy = dict(policy, allow_any_program=False)
    for (scope, key), names in mcp_groups.RULES.items():
        if scope != "windows":
            continue
        allowed = [n for n in names if permits(policy, SPECS[n][0]) and
                   (n != "os_service" or mcp_groups.actions(n, {"windows": [key]}, policy))]
        if key == "files.write" and allowed == ["os_transfer_cancel"]:
            continue
        if key == "files.read" and allowed == ["os_transfer_status"]:
            continue
        if allowed:
            result[key] = allowed
    return result


def profile_tools(data):
    try:
        profiles=load_profiles(data)
    except mcp_access.Denied:
        return []
    result=[]
    for name,profile in sorted(profiles.items()):
        if not files.TARGET.fullmatch(name):
            continue
        try:
            policy=validate_policy(data,profile)
        except (ValueError,OSError):
            continue
        result.append(dict(name=name, groups=profile_groups(policy),
                           restricted=profile_groups(policy, program=False),
                           tools=[n for n,(right,_,_) in SPECS.items() if permits(policy,right)]))
    return result


def configure_token(directory, name, owner=None, revoke=False):
    database=(directory/"desk.sqlite3").resolve()
    if not database.is_file():
        raise ValueError("Запустите Диспетчер с выбранным каталогом данных.")
    with closing(sqlite3.connect(database.as_uri()+"?mode=rw",uri=True,timeout=10)) as db, db:
        db.row_factory=sqlite3.Row
        db.execute("BEGIN IMMEDIATE")
        mcp_access.prepare(db)
        if revoke:
            row=db.execute("SELECT id FROM mcp_tokens WHERE id=? AND os_profile<>'' AND revoked IS NULL",(name,)).fetchone()
            if row is None:
                raise ValueError("Токен ОС не найден.")
            mcp_access.revoke(db,name)
            return {"revoked":True}
        policy=policy_for(directory.resolve(),name)
        tools=None
        if policy["allow_any_program"]:
            # Only a newly issued CLI profile can opt in. Keep separate script grants explicit.
            tools=[tool for tool,(right,_,_) in SPECS.items()
                   if tool not in scripts.SPECS and tool not in v8.SPECS and permits(policy,right)]
        issued=mcp_access.issue(db,owner,{},os_profile=name+":"+policy["fingerprint"],tools=tools)
        return dict(**issued,profile=name)


def python_executable():
    current=Path(sys.executable)
    if current.name.lower()=="pythonw.exe":
        current=current.with_name("python.exe")
    return current


def program_path(workspaces, policy, program, root):
    if not program.strip() or any(ch in program for ch in '\0\r\n"'):
        raise ValueError("Укажите программу отдельно от аргументов.")
    if program.casefold()=="python":
        path=python_executable()
    elif Path(program).is_absolute():
        path=Path(program)
    elif root:
        path,_=workspaces.path(policy,root,program,"read")
    else:
        if Path(program).name!=program or ":" in program:
            raise ValueError("Для относительного пути программы укажите root.")
        # Never search the current directory or a token's workspace for a system command.
        dirs=[system_executable(""),*(s for s in os.get_exec_path() if Path(s).is_absolute())]
        found=next((match for folder in dirs if (match:=shutil.which(os.path.join(folder,program)))),None)
        if not found:
            raise ValueError("Программа не найдена. Укажите полный путь на сервере.")
        path=Path(found)
    if not path.is_file():
        raise ValueError("Файл программы или сценария не найден.")
    return path


def program_launch(path, arguments, stdin):
    if len(arguments)>256 or any(not isinstance(arg,str) or "\0" in arg for arg in arguments):
        raise ValueError("Передайте до 256 строковых аргументов без нулевых символов.")
    suffix=path.suffix.lower()
    executable=str(path)
    args=arguments
    if suffix in (".py",".pyw",".pyz"):
        executable=str(python_executable())
        args=["-B","-X","utf8",str(path),*arguments]
    elif suffix==".ps1":
        executable=system_executable(scripts.POWER_SHELL)
        args=["-NoLogo","-NoProfile","-NonInteractive","-File",str(path),*arguments]
    elif suffix in (".vbs",".js",".wsf"):
        executable=system_executable("cscript.exe")
        args=["//NoLogo",str(path),*arguments]
    elif suffix in (".cmd",".bat"):
        # cmd.exe uses its own quoting rules, including expansion inside double quotes.
        values=[str(path),*arguments]
        if any(any(c in value for c in '"%\r\n') for value in values):
            raise ValueError("Для BAT и CMD недопустимы кавычки, знак процента и переводы строк.")
        executable=system_executable("cmd.exe")
        quoted=" ".join('"' + value + '"' for value in values)
        args=f'"{executable}" /d /v:off /s /c "{quoted}"'
    line=args if isinstance(args,str) else subprocess.list2cmdline([executable,*args])
    if len(line.encode("utf-16-le"))//2 > (8191 if isinstance(args,str) else 32766):
        raise ValueError("Слишком длинная командная строка Windows.")
    return executable,args,stdin


class Process:
    def __init__(self, owner, command, timeout, launch, *, env=None, script=None, temporary=None):
        self.owner=owner
        self.command=command
        self.launch=launch
        self.env=env
        self.script=script
        self.temporary=temporary
        self.deadline=time.monotonic()+timeout
        self.state="starting"
        self.error=None
        self.returncode=None
        self.pid=None
        self.finished=None
        self.stdin_open=launch[2]
        self.stop=threading.Event()
        self.done=threading.Event()
        self.lock=threading.Lock()
        self.input=deque()
        self.input_ready=threading.Event()
        self.output={"stdout":bytearray(),"stderr":bytearray()}
        self.offset={"stdout":0,"stderr":0}

    def pump_output(self, stream, pipe):
        while chunk:=pipe.read(16384):
            with self.lock:
                buffer=self.output[stream]
                buffer.extend(chunk)
                excess=len(buffer)-OUTPUT_LIMIT
                if excess>0:
                    del buffer[:excess]
                    self.offset[stream]+=excess

    def pump_input(self, pipe):
        with pipe:
            while not self.done.is_set() and not self.stop.is_set():
                self.input_ready.wait(.25)
                with self.lock:
                    if not self.input:
                        self.input_ready.clear()
                        continue
                    data=self.input.popleft()
                if data is None:
                    return
                try:
                    pipe.write(data)
                    pipe.flush()
                except OSError:
                    return

    def run(self, cwd):
        executable,args,accepts_stdin=self.launch
        try:
            if self.stop.is_set():
                self.state="cancelled"
                return
            if not Path(executable).is_absolute():
                executable=system_executable(executable)
            command_line=args if isinstance(args,str) else [executable,*args]
            with job_control.process_tree(command_line,
                    dict(executable=executable,cwd=cwd,env=self.env,stdin=subprocess.PIPE if accepts_stdin else subprocess.DEVNULL,
                         stdout=subprocess.PIPE,stderr=subprocess.PIPE,bufsize=0,
                         creationflags=subprocess.CREATE_NO_WINDOW),kill_on_close=True) as (proc,kill):
                self.pid=proc.pid
                self.state="running"
                readers=[]
                for name in self.output:
                    thread=threading.Thread(target=self.pump_output,args=(name,getattr(proc,name)),daemon=True)
                    thread.start()
                    readers.append(thread)
                writer=None
                if accepts_stdin:
                    writer=threading.Thread(target=self.pump_input,args=(proc.stdin,),daemon=True)
                    writer.start()
                while proc.poll() is None:
                    timeout=time.monotonic()>=self.deadline
                    if self.stop.wait(.1) or timeout:
                        kill()
                        self.state="timeout" if timeout else "cancelled"
                        break
                self.returncode=proc.wait(timeout=5)
                kill()
                for thread in readers:
                    thread.join(2)
                if self.state=="running":
                    self.state="exited"
                self.done.set()
                if writer:
                    self.input_ready.set()
                    writer.join(2)
        except (OSError,ValueError,subprocess.TimeoutExpired) as exc:
            self.state="error"
            self.error=getattr(exc,"strerror",None) or "Не удалось выполнить команду Windows."
        finally:
            if self.temporary is not None:
                try:
                    self.temporary.unlink(missing_ok=True)
                except OSError:
                    pass  # Startup and periodic cleanup retry after handles close.
            self.finished=time.monotonic()
            self.done.set()

    def status(self):
        result=dict(command=self.command,pid=self.pid,state=self.state,exit_code=self.returncode,
                    complete=self.done.is_set(),stdin_open=self.stdin_open and not self.done.is_set())
        if self.error:
            result["error"]=self.error
        return result

    def send(self,data,close):
        with self.lock:
            if not self.stdin_open or self.done.is_set() or self.stop.is_set():
                raise ValueError("Поток stdin закрыт.")
            if len(self.input)>=8:
                raise ValueError("Входной буфер заполнен. Повторите запрос.")
            if data:
                self.input.append(data)
            if close:
                self.input.append(None)
                self.stdin_open=False
        self.input_ready.set()
        return dict(queued=len(data),closed=bool(close))

    def receive(self,stream,offset,size):
        if stream not in self.output:
            raise ValueError("Выберите stdout или stderr.")
        offset=files.number(offset,0,2**53-1)
        size=files.number(size,1,files.CHUNK)
        with self.lock:
            start=self.offset[stream]
            buffer=self.output[stream]
            if offset>start+len(buffer):
                raise ValueError("Эта позиция вывода ещё недоступна.")
            begin=max(offset,start)
            data=bytes(buffer[begin-start:begin-start+size])
            end=begin+len(data)
            return dict(data=base64.b64encode(data).decode("ascii"),offset=begin,next_offset=end,
                        truncated=offset<start,eof=self.done.is_set() and end==start+len(buffer))

    def script_status(self):
        size=16*1024
        with self.lock:
            outputs={name:dict(text=bytes(data[-size:]).decode("utf-8",errors="replace"),
                               truncated=len(data)>size or self.offset[name]>0)
                     for name,data in self.output.items()}
        return dict(**self.status(), **self.script, **outputs)


class OSManager:
    def __init__(self,desk):
        self.desk=desk
        self.files=files.Workspaces(desk.root/"mcp-os")
        self.lock=threading.RLock()
        self.processes={}

    def policy(self, access):
        if access.get("super_access"):
            return dict(
                diagnostics=True, process_list=True, nodes=True, allow_any_program=True, commands=list(COMMANDS),
                roots={"super": {"path": self.files.base/"workspaces"/"_super", "rights": OS_RIGHTS, "run_scripts": True}},
                services={"*": SERVICE_ACTIONS},
            )
        identifier=access.get("os_profile","")
        name,_,fingerprint=identifier.partition(":")
        if not name or not fingerprint:
            raise mcp_access.Denied("Токену не предоставлены права ОС.")
        policy=policy_for(self.desk.root,name)
        if policy["fingerprint"]!=fingerprint:
            raise mcp_access.Denied("Профиль ОС изменился. Выпустите новый токен.")
        if access.get("via_node") and not policy["nodes"]:
            raise mcp_access.Denied("Профиль ОС доступен только на сервере Диспетчера.")
        if not mcp_access.tool_enabled(access,PROGRAM_START,explicit=True):
            policy["allow_any_program"]=False
        permissions = access.get("permissions")
        if permissions is not None:
            actions = mcp_groups.actions("os_service", permissions, policy)
            policy["services"] = {name: subset for name, values in policy["services"].items()
                                  if (subset := [a for a in values if a in actions])}
        return policy

    def cleanup_staging(self, current):
        with self.lock:
            scripts={item.temporary for item in self.processes.values() if not item.finished}
        self.files.cleanup_staging(current-work_cleanup.DAY, scripts)

    def reap(self):
        with self.desk.db() as db:
            tokens=list(db.execute("""SELECT id,os_profile,super_access FROM mcp_tokens
                                      WHERE revoked IS NULL AND (os_profile<>'' OR super_access=1)"""))
        allowed=set()
        profiles={}
        for token in tokens:
            if token["super_access"]:
                allowed.add(token["id"])
                continue
            profile=token["os_profile"]
            if profile not in profiles:
                try:
                    self.policy({"os_profile":profile})
                except (mcp_access.Denied,ValueError,OSError):
                    profiles[profile]=False
                else:
                    profiles[profile]=True
            if profiles[profile]:
                allowed.add(token["id"])
        self.files.reap(allowed)
        with self.lock:
            for identifier,process in list(self.processes.items()):
                if process.owner not in allowed:
                    process.stop.set()
                if process.finished and (process.owner not in allowed or time.monotonic()-process.finished>900):
                    del self.processes[identifier]

    def cancel_peer(self, peer):
        self.files.cancel_peer(peer)
        with self.lock:
            for process in self.processes.values():
                if getattr(process, "peer", None) == peer:
                    process.stop.set()

    def close(self):
        self.files.close()
        with self.lock:
            pending=list(self.processes.values())
            for process in pending:
                process.stop.set()
        for process in pending:
            process.done.wait(6)

    def start(self, access, policy, command, timeout=60):
        if command not in policy["commands"]:
            raise mcp_access.Denied("Профиль не разрешает запуск этой команды.")
        timeout=files.number(timeout,1,600)
        process=Process(access["id"],command,timeout,COMMANDS[command])
        identifier=self.start_process(process,self.files.staging(),access)
        return dict(id=identifier,**process.status())

    def start_program(self, access, policy, program, confirm, arguments=None, root="", cwd="", sha256="",
                      stdin=False, timeout=60):
        if confirm is not True:
            raise ValueError("Подтвердите запуск программы с правами учётной записи Диспетчера.")
        timeout=files.number(timeout,1,3600)
        if root:
            directory,_=self.files.path(policy,root,cwd,"read",allow_root=True)
        elif cwd:
            directory=Path(cwd)
            if not directory.is_absolute():
                raise ValueError("Укажите абсолютный рабочий каталог или выберите root.")
        else:
            directory=None
        if directory is not None and not directory.is_dir():
            raise ValueError("Рабочий каталог не найден.")
        path=program_path(self.files,policy,program,root)
        launch=program_launch(path,arguments or [],stdin)
        if sha256:
            if not files.SHA256.fullmatch(sha256):
                raise ValueError("Неверный формат SHA-256.")
            with path.open("rb") as stream:
                if hashlib.file_digest(stream,"sha256").hexdigest()!=sha256.lower():
                    raise ValueError("SHA-256 программы или сценария не совпадает.")
        process=Process(access["id"],PROGRAM_START,timeout,launch)
        identifier=self.start_process(process,directory or path.parent,access)
        return dict(id=identifier,program=str(path),**process.status())

    def start_process(self, process, cwd, access=None):
        with self.lock:
            if access and access.get("peer_id"):
                if not access["node_active"]():
                    raise mcp_access.Denied("Связь прервана.")
                process.peer = access["peer_id"]
            active=[item for item in self.processes.values() if not item.done.is_set()]
            if len(self.processes)>=32:
                expired = next((key for key, item in self.processes.items()
                                if isinstance(item, v8.Conversion) and item.done.is_set()), None)
                if expired:
                    del self.processes[expired]
            if len(self.processes)>=32 or len(active)>=6 or sum(item.owner==process.owner for item in active)>=2:
                raise ValueError("Достигнут лимит процессов MCP.")
            identifier=uuid.uuid4().hex
            self.processes[identifier]=process
            try:
                threading.Thread(target=process.run,args=(cwd,),name="mcp-os-process",daemon=True).start()
            except BaseException:
                del self.processes[identifier]
                raise
        return identifier

    def start_script(self, access, policy, root, path, sha256, confirm, parameters=None, timeout=60):
        timeout=files.number(timeout,1,600)
        parameters=parameters or {}
        filename,data=scripts.run_input(self.files,policy,root,path,sha256,confirm,parameters)
        staging=self.files.staging()
        with tempfile.NamedTemporaryFile(dir=staging,prefix="mcp-",suffix=".ps1",delete=False) as copy:
            temporary=Path(copy.name)
            try:
                copy.write(data)
                copy.close()
                process=Process(access["id"],"powershell_script",timeout,(scripts.POWER_SHELL,scripts.command(scripts.RUN),False),
                                env=scripts.environment(temporary,parameters), temporary=temporary,
                                script=dict(root=root,path=path,sha256=sha256.lower()))
                identifier=self.start_process(process,filename.parent,access)
            except BaseException:
                copy.close()
                temporary.unlink(missing_ok=True)
                raise
        return dict(id=identifier,**process.script_status())

    def script_call(self, access, policy, name, args):
        if name=="os_script_run":
            return self.start_script(access,policy,**args)
        if name in ("os_script_status","os_script_stop"):
            identifier=args["id"]
            with self.lock:
                process=self.processes.get(identifier)
                if not process or process.owner!=access["id"] or getattr(process,"peer",None)!=access.get("peer_id") or process.script is None:
                    raise mcp_access.Denied("Запуск сценария недоступен этому токену.")
            scripts.executable_root(policy,process.script["root"])
            if name=="os_script_stop":
                if args["confirm"] is not True:
                    raise ValueError("Подтвердите остановку сценария.")
                process.stop.set()
            else:
                process.done.wait(files.number(args.get("wait",0),0,20))
            return dict(id=identifier,**process.script_status())
        if name=="os_script_list":
            return self.files.find(policy,pattern="*.ps1",files_only=True,**args)
        if name=="os_script_get":
            return scripts.get(self.files,policy,**args)
        if name=="os_script_validate":
            return scripts.syntax(system_executable(scripts.POWER_SHELL),**args)
        if name=="os_script_save":
            return scripts.save(self.files,access,policy,**args)
        return scripts.delete(self.files,policy,**args)

    def owned_process(self, access, policy, identifier):
        with self.lock:
            process=self.processes.get(identifier) if isinstance(identifier,str) else None
            if not process or process.owner!=access["id"] or getattr(process,"peer",None)!=access.get("peer_id") or not (
                    process.command in policy["commands"] or process.command==PROGRAM_START and policy["allow_any_program"]):
                raise mcp_access.Denied("Процесс недоступен этому токену.")
            return process

    def call(self, access, name, args):
        policy=self.policy(access)
        schema=SPECS[name][2]
        fields=set(schema)
        required={key for key,definition in schema.items() if "default" not in definition}
        if not isinstance(args,dict) or not args.keys()<=fields or not required<=args.keys():
            raise ValueError("Проверьте параметры инструмента.")
        expected={"integer":int,"string":str,"boolean":bool,"object":dict,"array":list}
        if any(type(value) is not expected[schema[key]["type"]] for key,value in args.items()):
            raise ValueError("Недопустимый тип параметра инструмента.")
        right=SPECS[name][0]
        if not permits(policy,right):
            raise mcp_access.Denied("Токену не предоставлено право на этот инструмент.")
        if name=="os_capabilities":
            if access.get("permissions") is not None:
                keys = access["permissions"]["windows"]
                roots = {}
                for alias, entry in policy["roots"].items():
                    rights = [right for right in entry["rights"] if
                              ("files.read" if right == "read" else "files.write") in keys]
                    if rights:
                        roots[alias] = rights
                return dict(roots=roots, commands=policy["commands"] if "processes.write" in keys else [],
                            services=policy["services"], allow_any_program=policy["allow_any_program"],
                            script_roots=[alias for alias,entry in policy["roots"].items()
                                          if entry["run_scripts"] and "scripts.write" in keys])
            return dict(roots={alias:entry["rights"] for alias,entry in policy["roots"].items()},
                        commands=policy["commands"],services=policy["services"],allow_any_program=policy["allow_any_program"],
                        script_roots=[alias for alias,entry in policy["roots"].items() if entry["run_scripts"]])
        if name in v8.SPECS:
            return v8.call(self,access,policy,name,args,python_executable())
        if name in scripts.SPECS:
            return self.script_call(access,policy,name,args)
        if name=="os_status":
            return system_status()
        if name=="os_events":
            return system_events(**args)
        if name=="os_process_list":
            return process_list(**args)
        if name=="os_service":
            return manage_service(policy,**args)
        if name=="os_process_start":
            return self.start(access,policy,**args)
        if name==PROGRAM_START:
            return self.start_program(access,policy,**args)
        if name.startswith("os_process_"):
            process=self.owned_process(access,policy,args["id"])
            if name=="os_process_stop":
                process.stop.set()
            if name=="os_process_wait":
                process.done.wait(files.number(args.get("seconds",5),0,20))
            if name=="os_process_stdin":
                return process.send(files.decode(args.get("data","")),args.get("close",False))
            if name=="os_process_output":
                return process.receive(args["stream"],args.get("offset",0),args.get("size",files.CHUNK))
            return process.status()
        if name in FILE_METHODS:
            function,extra=FILE_METHODS[name]
            return getattr(self.files,function)(policy,**args,**extra)
        if name in ("os_upload_begin","os_download_begin"):
            direction="upload" if name=="os_upload_begin" else "download"
            return self.files.begin(access,policy,direction,**args)
        if name=="os_upload_chunk":
            return self.files.upload(access,policy,args["id"],args["offset"],files.decode(args["data"]))
        if name=="os_download_chunk":
            data,offset,size=self.files.download(access,policy,args["id"],args["offset"],
                                                 args.get("size",files.CHUNK),files.CHUNK)
            return dict(data=base64.b64encode(data).decode("ascii"),next_offset=offset,eof=offset==size)
        return getattr(self.files,TRANSFER_METHODS[name])(access,policy,args["id"])


def process_list(limit=100, after_pid=0):
    limit=files.number(limit,1,300)
    after_pid=files.number(after_pid,0,2**32-1)
    rows=[]
    for row in csv.reader(io.StringIO(text_output(execute("tasklist.exe","/FO","CSV","/NH")))):
        if len(row)>=5 and row[1].isdigit() and int(row[1])>after_pid:
            rows.append(dict(name=row[0],pid=int(row[1]),session=row[2],memory=row[4]))
    rows.sort(key=lambda row:row["pid"])
    return dict(processes=rows[:limit],next_after_pid=rows[limit-1]["pid"] if len(rows)>limit else None)


class MemoryStatus(ctypes.Structure):
    _fields_=[("length",wintypes.DWORD),("percent",wintypes.DWORD)]+[
        (name,ctypes.c_ulonglong) for name in ("total","available","page","page_available","virtual","virtual_available","extended")]


def system_status():
    kernel=ctypes.WinDLL("kernel32",use_last_error=True)
    stats=MemoryStatus()
    stats.length=ctypes.sizeof(stats)
    if not kernel.GlobalMemoryStatusEx(ctypes.byref(stats)):
        raise ctypes.WinError(ctypes.get_last_error())
    def times():
        idle,system,user=(ctypes.c_ulonglong() for _ in range(3))
        if not kernel.GetSystemTimes(ctypes.byref(idle),ctypes.byref(system),ctypes.byref(user)):
            raise ctypes.WinError(ctypes.get_last_error())
        return idle.value,system.value+user.value
    idle,total=times()
    time.sleep(.25)
    end_idle,end_total=times()
    busy=100*(1-(end_idle-idle)/max(1,end_total-total))
    disks=[]
    mask=kernel.GetLogicalDrives()
    for index in range(26):
        if mask & (1<<index):
            root=chr(65+index)+":\\"
            if kernel.GetDriveTypeW(ctypes.c_wchar_p(root))==3:
                try:
                    capacity=shutil.disk_usage(root)
                    disks.append(dict(drive=root,total=capacity.total,free=capacity.free))
                except OSError:
                    continue
    return dict(computer=os.environ.get("COMPUTERNAME",""),cpu_percent=round(max(0,min(100,busy)),1),
                memory_total=stats.total,memory_available=stats.available,disks=disks)


def system_events(channel, limit=25, minutes=60, level=0):
    if channel not in EVENT_CHANNELS:
        raise ValueError("Разрешены журналы Application и System.")
    limit=files.number(limit,1,100)
    minutes=files.number(minutes,1,10080)
    level=files.number(level,0,5)
    query=f"TimeCreated[timediff(@SystemTime) <= {minutes*60000}]"
    if level:
        query+=f" and Level={level}"
    output=execute("wevtutil.exe","qe",channel,"/rd:true",f"/c:{limit}",f"/q:*[System[{query}]]","/f:xml","/e:Events","/uni:true")
    import xml.etree.ElementTree as xml
    from io import BytesIO
    data=xml.parse(BytesIO(output)).getroot() if output.strip() else None
    rows=[]
    ns={"e":"http://schemas.microsoft.com/win/2004/08/events/event"}
    for record in (() if data is None else data):
        system=record.find("e:System",ns)
        if system is None:
            continue
        provider=system.find("e:Provider",ns)
        created=system.find("e:TimeCreated",ns)
        rows.append(dict(id=system.findtext("e:EventID",None,ns),level=system.findtext("e:Level",None,ns),
                         record=system.findtext("e:EventRecordID",None,ns),
                         provider=provider.get("Name") if provider is not None else None,
                         at=created.get("SystemTime") if created is not None else None))
    return dict(events=rows)


def manage_service(policy, name, action="status", confirm=False, *, wait_for_state=False):
    services=policy["services"]
    allowed=services.get(name,())
    if "*" in services:
        allowed=()
        if SERVICE.fullmatch(name):
            allowed=("status",) if name.casefold() in BLOCKED_SERVICES else services["*"]
    if action not in allowed:
        raise mcp_access.Denied("Профиль не разрешает это действие со службой.")
    if action!="status" and confirm is not True:
        raise ValueError("Подтвердите изменение состояния службы.")

    def state():
        raw=text_output(execute("sc.exe","query",name))
        numbers=re.findall(r"^\s*[^:\r\n]+:\s*(\d+)\s+(\S+)",raw,re.M)
        return int(numbers[1][0]) if len(numbers)>=2 else None

    def wait(expected):
        for _ in range(60):
            if state()==expected:
                return
            time.sleep(.25)
        raise ValueError("Служба не достигла ожидаемого состояния за 15 секунд.")

    if wait_for_state and action!="status":
        pending=state()
        if pending in (2,3):
            wait(4 if pending==2 else 1)
    if action in ("stop","restart") and state()!=1:
        execute("sc.exe","stop",name)
        if wait_for_state or action=="restart":
            wait(1)
    if action in ("start","restart") and state()!=4:
        execute("sc.exe","start",name)
        if wait_for_state:
            wait(4)
    return dict(name=name,state=state())


def optional(field, value):
    return {**field,"default":value}


ROOT_PATH=dict(root=STRING,path=STRING)
TRANSFER_ID=dict(id=STRING)
BASE64_READ=dict(offset=optional(INTEGER,0),size=optional(INTEGER,files.CHUNK))
SPECS={
    **scripts.SPECS,
    **v8.SPECS,
    "os_capabilities": ("any","Показать разрешённые каталоги, команды и службы.",{}),
    "os_status": ("diagnostics","Прочитать загрузку ЦП, память и место на дисках.",{}),
    "os_events": ("diagnostics","Прочитать события Windows из Application или System.",dict(
        channel=STRING,limit=optional(INTEGER,25),minutes=optional(INTEGER,60),level=optional(INTEGER,0))),
    "os_process_list": ("process_list","Прочитать список процессов Windows.",dict(
        limit=optional(INTEGER,100),after_pid=optional(INTEGER,0))),
    "os_process_start": ("commands","Запустить команду из профиля.",dict(command=STRING,timeout=optional(INTEGER,60))),
    PROGRAM_START: ("allow_any_program","Запустить произвольную программу или сценарий с правами учётной записи "
                    "Диспетчера, включая доступ за пределами каталогов MCP. Возвращает id для os_process_*.",dict(
        program=dict(type="string",description="Путь к файлу, имя программы из PATH или python для встроенного Python."),
        arguments=dict(type="array",items=STRING,maxItems=256,default=[],description="Аргументы по одному, без внешних кавычек."),
        root=dict(type="string",default="",description="Каталог MCP для относительных путей program и cwd."),
        cwd=dict(type="string",default="",description="Рабочая папка. По умолчанию root или папка программы."),
        sha256=dict(type="string",default="",pattern="^(?:[a-fA-F0-9]{64})?$",description="Сверить файл program перед запуском."),
        stdin=optional(BOOLEAN,False),timeout=dict(type="integer",minimum=1,maximum=3600,default=60),
        confirm=dict(type="boolean",const=True))),
    "os_process_status": ("process_control","Прочитать состояние запущенной команды.",TRANSFER_ID),
    "os_process_wait": ("process_control","Подождать завершения команды до 20 секунд.",dict(id=STRING,seconds=optional(INTEGER,5))),
    "os_process_stop": ("process_control","Остановить запущенную команду с дочерними процессами.",TRANSFER_ID),
    "os_process_stdin": ("process_control","Передать Base64 в stdin или закрыть поток.",dict(
        id=STRING,data=optional(STRING,""),close=optional(BOOLEAN,False))),
    "os_process_output": ("process_control","Прочитать stdout или stderr в Base64 с позиции.",dict(
        id=STRING,stream=STRING,**BASE64_READ)),
    "os_service": ("services","Прочитать или изменить состояние разрешённой службы.",dict(
        name=STRING,action=optional(STRING,"status"),confirm=optional(BOOLEAN,False))),
    "os_file_list": ("read","Прочитать содержимое каталога.",dict(root=STRING,path=optional(STRING,""),
        limit=optional(INTEGER,100),after=optional(STRING,""))),
    "os_file_find": ("read","Найти имена файлов и папок по маске.",dict(root=STRING,pattern=STRING,
        path=optional(STRING,""),limit=optional(INTEGER,100))),
    "os_file_stat": ("read","Прочитать свойства файла и при необходимости SHA-256.",dict(**ROOT_PATH,sha256=optional(BOOLEAN,False))),
    "os_file_read": ("read","Прочитать порцию содержимого файла в Base64.",dict(**ROOT_PATH,**BASE64_READ)),
    "os_file_mkdir": ("write","Создать каталог внутри рабочего каталога.",ROOT_PATH),
    "os_file_copy": ("write","Скопировать файл внутри рабочего каталога.",dict(**ROOT_PATH,destination=STRING)),
    "os_file_move": ("delete","Переместить или переименовать файл внутри рабочего каталога.",dict(**ROOT_PATH,destination=STRING)),
    "os_file_delete": ("delete","Удалить файл или пустой каталог с подтверждением.",dict(**ROOT_PATH,confirm=BOOLEAN)),
    "os_upload_begin": ("write","Начать загрузку и получить адрес передачи.",dict(root=STRING,relative=STRING,
        size=INTEGER,sha256=STRING,replace=optional(BOOLEAN,False),confirm=optional(BOOLEAN,False))),
    "os_upload_chunk": ("write","Передать порцию Base64 по указанной позиции.",dict(id=STRING,offset=INTEGER,data=STRING)),
    "os_upload_commit": ("write","Проверить SHA-256 и опубликовать завершённый файл.",TRANSFER_ID),
    "os_download_begin": ("read","Начать скачивание файла и получить адрес, размер и SHA-256.",dict(root=STRING,relative=STRING)),
    "os_download_chunk": ("read","Скачать порцию файла в Base64.",dict(id=STRING,offset=INTEGER,size=optional(INTEGER,files.CHUNK))),
    "os_transfer_status": ("files","Прочитать состояние передачи.",TRANSFER_ID),
    "os_transfer_cancel": ("files","Отменить передачу.",TRANSFER_ID),
}
FILE_METHODS={
    "os_file_list":("list",{}),"os_file_find":("find",{}),"os_file_stat":("info",{}),"os_file_read":("read",{}),
    "os_file_mkdir":("mkdir",{}),"os_file_delete":("delete",{}),
    "os_file_copy":("copy_or_move",{"move":False}),"os_file_move":("copy_or_move",{"move":True}),
}
TRANSFER_METHODS={"os_transfer_status":"status","os_transfer_cancel":"cancel","os_upload_commit":"commit"}
READ_ONLY={"os_capabilities","os_status","os_events","os_process_list","os_process_status","os_process_wait",
           "os_process_output","os_file_list","os_file_find","os_file_stat","os_file_read","os_download_begin",
           "os_download_chunk","os_transfer_status",*scripts.READ_ONLY,*v8.READ_ONLY}


def permits(policy, right):
    if right=="v8write":
        return any({"read","write"}.issubset(root["rights"]) for root in policy["roots"].values())
    if right=="process_control":
        return bool(policy["commands"] or policy["allow_any_program"])
    if right=="any":
        return True
    if right=="files":
        return bool(policy["roots"])
    if right=="script_run":
        return any(root.get("run_scripts") for root in policy["roots"].values())
    if right in OS_RIGHTS:
        return any(right in root["rights"] for root in policy["roots"].values())
    return bool(policy[right])


def audit_target(arguments):
    if not isinstance(arguments,dict):
        return ""
    target=" / ".join(value for key in ("root","path","destination","relative","command","program","name","id")
                      if isinstance((value:=arguments.get(key)),str))[:300]
    return re.sub(r"[\x00-\x1f\x7f]"," ",target)
