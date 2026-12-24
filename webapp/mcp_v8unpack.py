"""Token-scoped offline 1C conversions. Publish only completed snapshots."""
from importlib.metadata import PackageNotFoundError, version
import json
from pathlib import Path
import stat
import subprocess
import tempfile
import threading
import time

import job_control
import mcp_access
import mcp_files as files
import v8container
import work_cleanup


STRING = {"type": "string"}
CONFIRM = dict(type="boolean", const=True)
WAIT = dict(type="integer", minimum=0, maximum=20, default=5,
            description="Через столько секунд вернуть id для v8unpack_status, если задание ещё выполняется.")
ROOT = dict(type="string", description="Имя рабочего каталога MCP из v8unpack_info.")
PATH = dict(type="string", description="Относительный путь к исходному файлу или папке.")
DEST = dict(type="string", description="Новый путь в том же каталоге. Родительская папка должна существовать.")
OPTIONS = dict(prefix=dict(type="string", default=""), version=dict(type="string", default="", description="Например 80316"),
               descent=dict(type="string", default="", description="Версия наследования, например 3.0.75.100"),
               auto_include=dict(type="boolean", default=False))
CORE = dict(type="string", default="", description="Имя общей папки в индексе.")
BLOCKS = dict(type="array", items=STRING, default=[], maxItems=500, description="Имена блоков, пустой список — все.")
OPERATIONS = {
    "unpack": ("-U", "Извлечь заголовки и данные блоков без распаковки DEFLATE.", dict(blocks=BLOCKS)),
    "pack": ("-PA", "Собрать контейнер из FileHeader и пар .header/.data.", {}),
    "parse": ("-P", "Распаковать блоки и вложенные контейнеры в дерево файлов.", dict(blocks=BLOCKS)),
    "build": ("-B", "Собрать дерево после parse. no_pack отключает сжатие (-N).",
              dict(no_pack=dict(type="boolean", default=False))),
    "deflate": ("-D", "Сжать файл в сырой поток DEFLATE.", {}),
    "inflate": ("-I", "Распаковать сырой поток DEFLATE.", {}),
    "extract": ("Saby -E", "Разобрать CF, CFE, EPF или ERF в исходники JSON и BSL.", OPTIONS),
    "compile": ("Saby -B", "Собрать файл 1С из исходников JSON и BSL.", OPTIONS),
    "index": ("Saby -I", "Сформировать индекс JSON дерева исходников. index задаёт исходный индекс.",
              dict(core=CORE, index=dict(type="string", default=""))),
}
INDEX = dict(type="string", default="", description="Путь к индексу внутри проекта.")
STEPS = {}
for action, (_, _, fields) in OPERATIONS.items():
    props = dict(action=dict(type="string", const=action), path=PATH, destination=DEST, **fields)
    if action in ("extract", "compile"):
        props["index"] = INDEX
    STEPS[action] = dict(type="object", properties=props, required=["action", "path", "destination"],
                         additionalProperties=False)

PROJECTS = {
    "listfile": ("-L", "Выполнить файл команд v8unpack на копии проекта. В строке укажите ключ, вход, "
                 "выход и блоки через точку с запятой. operation задаёт общий режим для строк без ключа.",
                 dict(manifest=STRING, operation=dict(type="string", default="", enum=["", "unpack", "pack",
                      "parse", "build", "deflate", "inflate"]), no_pack=dict(type="boolean", default=False))),
    "batch": ("-L", "Выполнить шаги по порядку на копии папки path. Все пути шагов относительны к ней. "
              "Опубликовать весь проект в destination.", dict(steps=dict(type="array", minItems=1, maxItems=100,
                                                                        items=dict(oneOf=list(STEPS.values()))))),
    "products": ("Saby -EA/-BA/-IA", "Обработать product.json на копии папки path и сохранить проект в destination.",
                 dict(manifest=dict(type="string", default="product.json"), operation=dict(type="string",
                      enum=["extract", "compile", "index"]), product=dict(type="string", default=""), core=CORE)),
}
SPECS = {
    "v8unpack_info": ("read", "Показать режимы v8unpack, версию, каталоги и примеры вызовов.", {}),
    "v8unpack_list": ("read", "Перечислить блоки контейнера 1С без распаковки (-LF).",
                      dict(root=ROOT, path=PATH, offset=dict(type="integer", default=0),
                           limit=dict(type="integer", default=100, minimum=1, maximum=200))),
    "v8unpack_status": ("v8write", "Получить состояние и результат своего задания v8unpack.", dict(id=STRING, wait=WAIT)),
    "v8unpack_stop": ("v8write", "Остановить своё задание v8unpack.", dict(id=STRING, confirm=CONFIRM)),
}
for action, (switch, description, fields) in (OPERATIONS | PROJECTS).items():
    properties = dict(root=ROOT, path=PATH, destination=DEST, confirm=CONFIRM, wait=WAIT,
                      timeout=dict(type="integer", default=1800, minimum=1, maximum=7200), **fields)
    if action in ("extract", "compile", "batch", "products"):
        properties["processes"] = dict(type="integer", minimum=1, maximum=8, default=2)
    SPECS["v8unpack_" + action] = ("v8write", f"{description} ({switch})", properties)

READ_ONLY = {"v8unpack_info", "v8unpack_list", "v8unpack_status"}


def validate(step):
    action = step.get("action") if isinstance(step, dict) else None
    if not isinstance(action, str) or action not in OPERATIONS:
        raise ValueError("Неизвестный шаг v8unpack.")
    schema = STEPS[action]["properties"]
    if step.keys() - schema.keys() or not {"path", "destination"} <= step.keys():
        raise ValueError("Проверьте параметры шага v8unpack.")
    for key, value in step.items():
        if type(value) is not {"string": str, "array": list, "boolean": bool}[schema[key]["type"]]:
            raise ValueError("Неверный тип параметра шага v8unpack.")
        if key in ("path", "destination", "index", "core") and (value or key in ("path", "destination")):
            if not files.relative_parts(value):
                raise ValueError("Укажите относительный путь.")
    blocks = step.get("blocks", [])
    if len(blocks) > 500:
        raise ValueError("Укажите не более 500 блоков.")
    for name in blocks:
        v8container.block_name(name)


def snapshot(workspaces, source, target, depth=0):
    job_control.check()
    info = files.inspected(source)
    if stat.S_ISDIR(info.st_mode):
        if depth >= 80:
            raise ValueError("Превышена глубина папок проекта.")
        target.mkdir()
        for item in source.iterdir():
            files.relative_parts(item.name)
            snapshot(workspaces, item, target / item.name, depth+1)
    else:
        workspaces.require_space(target.parent, info.st_size)
        with workspaces.open_file(source, info) as stream, target.open("xb") as out:
            job_control.copy_stream(stream, out)
            workspaces.unchanged(source, stream, files.signature(info))


def summary(result):
    info = files.inspected(result)
    if stat.S_ISREG(info.st_mode):
        with result.open("rb") as stream:
            return dict(directory=False, size=info.st_size, sha256=job_control.digest(stream, "sha256").hexdigest())
    count = size = 0
    for entry in result.rglob("*"):
        job_control.check()
        info = files.inspected(entry)
        if stat.S_ISREG(info.st_mode):
            count += 1
            size += info.st_size
    return dict(directory=True, files=count, size=size)


class Conversion:
    command = "v8unpack"
    script = temporary = finished = None

    def __init__(self, manager, access, args, action, python):
        self.manager = manager
        self.access = access
        self.owner = access["id"]
        self.args = args
        self.action = action
        self.python = python
        self.control = job_control.StopRequest()
        self.stop = self.control.requested
        self.done = threading.Event()
        self.result = dict(state="running")

    def run(self, cwd):
        token = job_control.current.set(self.control)
        try:
            self.result = dict(state="completed", **self.convert(cwd))
        except job_control.Interrupted:
            self.result = dict(state="cancelled")
        except subprocess.TimeoutExpired:
            self.result = dict(state="failed", error="Истекло время выполнения v8unpack.")
        except (ValueError, mcp_access.Denied) as exc:
            self.result = dict(state="failed", error=str(exc)[:1800])
        except Exception as exc:
            self.result = dict(state="failed", error=f"Ошибка v8unpack ({type(exc).__name__}). Проверьте файлы и права.")
        finally:
            job_control.current.reset(token)
            self.finished = time.monotonic()
            self.done.set()

    def convert(self, staging):
        args = self.args
        root = args["root"]
        workspaces = self.manager.files
        policy = self.manager.policy(self.access)
        source, _ = workspaces.path(policy, root, args["path"], "read")
        dest, existing = workspaces.path(policy, root, args["destination"], "write", missing=True)
        if existing or dest.is_relative_to(source):
            raise ValueError("Укажите новый путь вне исходного каталога.")
        request = dict(args, action=self.action)
        with work_cleanup.staging(staging) as stage:
            project = stage / "project"
            (stage / "scratch").mkdir()
            if self.action in PROJECTS:
                if not source.is_dir():
                    raise ValueError("Ожидается папка проекта.")
                snapshot(workspaces, source, project)
                result = project
                request.setdefault("manifest", "product.json")
            else:
                project.mkdir()
                result = project / "out" / dest.name
                request.update(path="input", destination=result.relative_to(project).as_posix())
                snapshot(workspaces, source, project / "input")
                if args.get("index"):
                    index, _ = workspaces.path(policy, root, args["index"], "read")
                    snapshot(workspaces, index, project / "index.json")
                    request["index"] = "index.json"
            worker = Path(__file__).with_name("v8worker.py").resolve()
            with tempfile.TemporaryFile(dir=stage) as log:
                process = job_control.run(
                    [self.python, "-I", "-B", "-X", "utf8", worker], cwd=project, kill_on_close=True,
                    input=json.dumps(request).encode(), stdout=subprocess.DEVNULL, stderr=log,
                    creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0), timeout=args.get("timeout", 1800),
                    on_poll=lambda: workspaces.require_space(stage, 1))
                if process.returncode:
                    log.seek(max(0, log.seek(0, 2) - 2400))
                    error = log.read().decode("utf-8", "replace").replace(str(stage), "<temp>")
                    error = error.replace(str(worker.parent), "<dispatcher>")
                    raise ValueError("v8unpack: " + error.strip()[-1500:])
            details = summary(result)
            with self.manager.desk.db() as db:
                if not mcp_access.lookup(db, self.access["digest"]):
                    raise mcp_access.Denied("Токен отозван.")
            policy = self.manager.policy(self.access)
            with workspaces.lock:
                target, current = workspaces.path(policy, root, args["destination"], "write", missing=True)
                if current or target != dest:
                    raise ValueError("Путь результата занят или изменился.")
                job_control.check()
                result.rename(target)
            return dict(root=root, path=args["destination"], **details)


def call(manager, access, policy, name, args, python):
    workspaces = manager.files
    action = name.removeprefix("v8unpack_")
    wait = files.number(args.get("wait", 5), 0, 20)
    if action == "info":
        try:
            installed = version("v8unpack")
        except PackageNotFoundError:
            installed = None
        return dict(version=installed, container_compatibility="e8tools 3.0.43",
                    roots=[k for k, v in policy["roots"].items() if "read" in v["rights"]],
                    bat_example='@echo off\r\nif /i "%~1"=="P" goto pack\r\n'
                                'v8unpack.exe -parse "%~2" "%~2.src"\r\nexit /b %errorlevel%\r\n'
                                ':pack\r\nv8unpack.exe -build "%~2.src" "%~2.new.cf"\r\n',
                    listfile_example="-U;a.cf;raw\n-I;raw/version.data;version\n-PA;raw;b.cf",
                    modes={k: v[0] for k, v in (OPERATIONS | PROJECTS).items()},
                    examples=[dict(tool="v8unpack_"+op, path=p, destination=d, confirm=True)
                              for op, p, d in (("parse", "a.cf", "tree"), ("build", "tree", "b.cf"),
                                               ("extract", "a.epf", "src"), ("compile", "src", "b.epf"))])
    if action == "list":
        path, info = workspaces.path(policy, args["root"], args["path"], "read")
        offset = files.number(args.get("offset", 0), 0, v8container.MAX_ENTRIES)
        limit = files.number(args.get("limit", 100), 1, 200)
        with workspaces.open_file(path, info) as stream:
            reader = v8container.Reader(stream)
            names = []
            total = 0
            for block, _, _ in reader.entries():
                if offset <= total < offset + limit:
                    names.append(block)
                total += 1
            workspaces.unchanged(path, stream, files.signature(info))
        return dict(blocks=names, total=total, bits=64 if reader.base else 32,
                    next_offset=offset+limit if total > offset+limit else None)
    if action != "status" and args.get("confirm") is not True:
        raise ValueError("Требуется confirm=true.")
    if action in ("status", "stop"):
        identifier = args["id"]
        with manager.lock:
            job = manager.processes.get(identifier)
            if not isinstance(job, Conversion) or job.owner != access["id"]:
                raise mcp_access.Denied("Задание v8unpack недоступно этому токену.")
            if action == "stop":
                job.stop.set()
    else:
        files.number(args.get("timeout", 1800), 1, 7200)
        files.number(args.get("processes", 2), 1, 8)
        if action == "batch":
            if not 1 <= len(args["steps"]) <= 100:
                raise ValueError("Укажите от 1 до 100 шагов.")
            for step in args["steps"]:
                validate(step)
        elif action in ("products", "listfile"):
            if args.get("operation", "") not in PROJECTS[action][2]["operation"]["enum"]:
                raise ValueError("Выберите допустимый режим пакетной обработки.")
            files.relative_parts(args.get("manifest", "product.json"))
            files.relative_parts(args.get("core", ""))
        else:
            validate(dict(action=action, **{k: v for k, v in args.items()
                                          if k not in ("root", "wait", "timeout", "processes", "confirm")}))
        workspaces.root(policy, args["root"], "read")
        workspaces.root(policy, args["root"], "write")
        job = Conversion(manager, access, args, action, python)
        identifier = manager.start_process(job, workspaces.staging())
    job.done.wait(wait)
    return dict(id=identifier, ok=job.result["state"] != "failed", **job.result)
