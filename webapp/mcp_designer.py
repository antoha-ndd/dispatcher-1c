"""MCP tools for the Designer agent, scoped to registered infobases."""
from contextlib import contextmanager
from dataclasses import dataclass
import heapq
import json
import os
from pathlib import Path
import re
import shutil
import socket
import subprocess
import sys
import tempfile
import work_cleanup
import threading
import time
import uuid

import designer_code
import code_rag
import designer_metadata
import designer_repository
import designer_roles
from designer_agent import AgentClosed, AgentError, DesignerAgent
import engine
import server_profiles
from mcp_access import CONFIG_READ, CONFIG_WRITE, DATA_READ, DATA_WRITE, Denied, lookup


LEASE_SECONDS = 15 * 60
TEXT = dict(type="string", minLength=1, maxLength=400)
FLAG = dict(type="boolean")
VERSION = dict(type="string", pattern=r"\d+(?:\.\d+){3}")
NAME = dict(type="string", minLength=1, maxLength=128, pattern=designer_code.IDENTIFIER)
TIMEOUT = dict(type="integer", minimum=1, maximum=3600)
LIMIT = dict(type="integer", minimum=1, maximum=500)
OFFSET = dict(type="integer", minimum=0, maximum=1000000)
FORMAT = dict(type="string", enum=["hierarchical", "plain"])
OBJECTS = dict(type="array", maxItems=100, items=TEXT)


@dataclass(frozen=True)
class Tool:
    description: str
    fields: dict
    required: tuple = ()
    base: bool = True
    admin: bool = False


TOOLS = {
    "agent_env_info": Tool("Показать установленные версии платформы и запущенные агенты.", {}, base=False),
    "infobase_create": Tool("Создать файловую ИБ в новой папке, указанной в карточке.", dict(version=VERSION,
                            locale=dict(type="string", pattern=r"[a-z]{2,3}_[A-Z]{2}")), admin=True),
    "agent_start": Tool("Запустить локальный агент Конфигуратора выбранной базы.", dict(version=VERSION,
                        port=dict(type="integer", minimum=1024, maximum=65535), visible=FLAG)),
    "agent_status": Tool("Показать состояние агента и подключения к ИБ.", {}),
    "agent_list": Tool("Перечислить активные агенты доступных баз.", {}, base=False),
    "agent_stop": Tool("Завершить агент Конфигуратора.", dict(graceful=FLAG)),
    "agent_command": Tool("Выполнить одну произвольную команду протокола агента 1С.", dict(
                          command=dict(type="string", minLength=1, maxLength=8000), timeout=TIMEOUT),
                          ("command",), admin=True),
    "agent_help": Tool("Получить встроенную справку агента по группе команд.", dict(
                       mode=dict(type="string", enum=["common", "options", "config", "infobase-tools"]))),
    "agent_files": Tool("Вывести последние файлы рабочего каталога базы.", dict(limit=LIMIT)),
    "cluster_diagnose": Tool("Проверить порты кластера зарегистрированной серверной базы.", {}),
    "infobase_connect": Tool("Подключить Конфигуратор к ИБ с учётными данными из карточки.", dict(timeout=TIMEOUT)),
    "infobase_disconnect": Tool("Отключить Конфигуратор от ИБ, сохранив агент.", dict(timeout=TIMEOUT)),
    "config_dump_to_file": Tool("Выгрузить конфигурацию CF или расширение CFE.", dict(
                               file_name=TEXT, extension=NAME, timeout=TIMEOUT)),
    "config_dump_to_xml": Tool("Выгрузить XML и BSL конфигурации или расширений. Поддерживает обновление выгрузки.",
                              dict(dir_name=TEXT, extension=NAME, all_extensions=FLAG, update=FLAG,
                                   fmt=FORMAT, objects=OBJECTS, timeout=TIMEOUT)),
    "config_load_from_file": Tool("Загрузить конфигурацию CF или расширение CFE из рабочего каталога.",
                                  dict(file_name=TEXT, extension=NAME, timeout=TIMEOUT), ("file_name",), admin=True),
    "config_load_from_xml": Tool("Загрузить XML и BSL из рабочего каталога, в том числе частично.",
                                 dict(dir_name=TEXT, extension=NAME, all_extensions=FLAG, fmt=FORMAT, partial=FLAG,
                                      update_dump_info=FLAG, timeout=TIMEOUT), admin=True),
    "config_update_db": Tool("Применить конфигурацию или расширение к ИБ после выгрузки предоперационного DT.",
                             dict(dynamic=FLAG, server=FLAG, extension=NAME, warnings_as_errors=FLAG,
                                  session_terminate=dict(type="string", enum=["disable", "prompt", "force"]),
                                  timeout=TIMEOUT), admin=True),
    "config_dump_ib": Tool("Выгрузить информационную базу в DT.", dict(file_name=TEXT, timeout=TIMEOUT), admin=True),
    "config_restore_ib": Tool("Заменить ИБ данными из DT после выгрузки предоперационного DT.",
                              dict(file_name=TEXT, timeout=TIMEOUT), ("file_name",), admin=True),
    "extension_create": Tool("Создать пустое расширение конфигурации.", dict(
                             name=NAME, name_prefix=NAME, synonym=TEXT,
                             lang=dict(type="string", pattern=r"[A-Za-z]{2,3}"),
                             purpose=dict(type="string", enum=["customization", "add-on", "patch"])),
                             ("name", "name_prefix"), admin=True),
    "extension_delete": Tool("Удалить указанное расширение или все расширения.", dict(name=NAME,
                             all_extensions=FLAG), admin=True),
    "extension_properties_get": Tool("Прочитать свойства расширений.", dict(name=NAME, all_extensions=FLAG)),
    "extension_properties_set": Tool("Изменить свойства расширения.", dict(
                                     name=NAME, active=FLAG, safe_mode=FLAG, security_profile=TEXT,
                                     scope=dict(type="string", enum=["infobase", "data-separation"])),
                                     ("name",), admin=True),
    "list_infobase_extensions": Tool("Получить список расширений ИБ, их версии, активность и свойства безопасности.",
                                     dict(timeout=TIMEOUT)),
    "set_infobase_extensions_active": Tool("Включить или отключить выбранные расширения ИБ и проверить их состояние.",
                                           dict(names=dict(type="array", minItems=1, maxItems=100, items=NAME),
                                                all_extensions=FLAG, active=FLAG, timeout=TIMEOUT),
                                           ("active",), admin=True),
    "check_infobase_extension_applicability": Tool(
        "Проверить применимость одного или всех расширений ИБ штатной командой Конфигуратора без изменения базы.",
        dict(name=NAME, all_extensions=FLAG, timeout=TIMEOUT)),
    "metadata_export": Tool("Выгрузить исходники основной конфигурации или расширения целиком или по списку объектов.",
                            dict(dir_name=TEXT, objects=OBJECTS, extension=NAME, timeout=TIMEOUT)),
    "metadata_list_modules": Tool("Перечислить BSL-модули выгрузки с путями.", dict(dir_name=TEXT, prefix=TEXT,
                                  offset=OFFSET, limit=LIMIT)),
    "metadata_read_module": Tool("Прочитать BSL-модуль по строкам или по имени процедуры/функции.", dict(
                                 dir_name=TEXT, path=TEXT, symbol=NAME, start_line=dict(type="integer", minimum=1),
                                 limit=LIMIT), ("path",)),
    "metadata_search_code": Tool("Найти текст в BSL-модулях с путями и номерами строк.", dict(
                                 dir_name=TEXT, text=TEXT, prefix=TEXT, offset=OFFSET, limit=LIMIT), ("text",)),
    "metadata_analyze_module": Tool("Показать процедуры, функции, директивы и экспорт BSL-модуля.",
                                    dict(dir_name=TEXT, path=TEXT, offset=OFFSET, limit=LIMIT), ("path",)),
}

LIVE_METADATA = designer_metadata.specs(Tool)
GROUPS = {}
for group, specs in (("metadata", LIVE_METADATA), ("roles", designer_roles.specs(Tool)),
                     ("repository", designer_repository.tools(Tool)), ("rag", code_rag.specs(Tool))):
    TOOLS.update(specs)
    GROUPS.update(dict.fromkeys(specs, group))

AGENT_TOOLS = ("agent_start", "agent_stop", "agent_status", "agent_list", "agent_env_info",
               "agent_help", "infobase_connect", "infobase_disconnect")
EXTENSION_TOOLS = frozenset(("extension_create", "extension_delete", "extension_properties_get",
                             "extension_properties_set", "list_infobase_extensions",
                             "set_infobase_extensions_active", "check_infobase_extension_applicability"))
READ_TOOLS = ("agent_files", "cluster_diagnose", "config_dump_to_file", "config_dump_to_xml",
              "extension_properties_get", "metadata_export", "metadata_list_modules", "metadata_read_module",
              "metadata_search_code", "metadata_analyze_module", "list_infobase_extensions",
              "check_infobase_extension_applicability", *designer_metadata.READ_TOOLS,
              *designer_roles.READ_TOOLS, *designer_repository.READ_TOOLS, *code_rag.READ_TOOLS)
WRITE_TOOLS = ("config_load_from_file", "config_load_from_xml", "config_update_db",
               "extension_create", "extension_delete", "extension_properties_set", "set_infobase_extensions_active",
               *designer_metadata.WRITE_TOOLS, *designer_roles.WRITE_TOOLS, *designer_repository.WRITE_TOOLS)
CODE_CHANGES = frozenset((*WRITE_TOOLS, "config_restore_ib", "agent_command", "infobase_create")) - {
    "repository_disconnect", "repository_set_label", "repository_commit"}
REQUIRED_RIGHTS = {
    **dict.fromkeys(READ_TOOLS, {CONFIG_READ}),
    **dict.fromkeys(WRITE_TOOLS, {CONFIG_WRITE}),
    code_rag.REBUILD: {CONFIG_READ},
    "config_dump_ib": {CONFIG_READ, DATA_READ},
    "config_restore_ib": {CONFIG_WRITE, DATA_WRITE},
    "infobase_create": {CONFIG_WRITE, DATA_WRITE},
    "agent_command": {CONFIG_WRITE},
}


def base_requirements(name):
    if name in AGENT_TOOLS:
        return ({CONFIG_READ}, {CONFIG_WRITE})
    return (REQUIRED_RIGHTS[name],)


def permits(access, name, base_id=None):
    if access.get("super_access"):
        return True
    grants = access["grants"]
    rights = grants.values() if base_id is None else [grants.get(base_id, ())]
    if access["legacy"] is not None:
        return (bool(access["legacy"]) and (not TOOLS[name].admin or access["legacy"] == "admin")
                and any(rights))
    if name == "agent_command" and access.get("tools") is None:
        return False
    return any(needed.issubset(group) for group in rights for needed in base_requirements(name))


def schema(spec):
    fields = dict(spec.fields)
    if spec.base:
        fields["base_id"] = dict(type="string", description="Идентификатор из list_infobases.")
    if spec.admin:
        fields["confirm"] = dict(type="boolean", const=True)
    required = (*spec.required, *(("base_id",) if spec.base else ()), *(("confirm",) if spec.admin else ()))
    return fields, required


def valid(value, rule):
    if rule["type"] == "object":
        properties = rule["properties"]
        return (isinstance(value, dict) and value.keys() <= properties.keys()
                and set(rule.get("required", ())) <= value.keys()
                and all(valid(v, properties[k]) for k,v in value.items()))
    if rule["type"] == "string":
        forbidden = r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]" if rule.get("format")=="bsl" else r"[\x00-\x1f\x7f]"
        return (isinstance(value, str) and rule.get("minLength", 0) <= len(value) <= rule.get("maxLength", 400)
                and not re.search(forbidden, value)
                and ("pattern" not in rule or re.fullmatch(rule["pattern"], value) is not None)
                and ("enum" not in rule or value in rule["enum"]))
    if rule["type"] == "integer":
        return type(value) is int and rule.get("minimum", 0) <= value <= rule.get("maximum", 1000000)
    if rule["type"] == "boolean":
        return type(value) is bool and value is rule.get("const", value)
    return (isinstance(value, list) and rule.get("minItems", 0) <= len(value) <= rule["maxItems"]
            and all(valid(i, rule["items"]) for i in value))


def check_args(spec, args):
    fields, required = schema(spec)
    if not isinstance(args, dict) or args.keys() - fields.keys() or set(required) - args.keys():
        raise ValueError("Проверьте аргументы и подтверждение операции.")
    for key, value in args.items():
        if not valid(value, fields[key]):
            raise ValueError(f"Недопустимый аргумент {key}.")
    if args.get("extension") and args.get("all_extensions"):
        raise ValueError("Выберите одно расширение или все расширения.")


def quoted(value):
    if '"' in value:
        raise ValueError("Параметр команды содержит кавычки.")
    return f'"{value}"' if any(char.isspace() for char in value) else value


def option(key, value):
    return f" --{key}={quoted(value)}" if value else ""


def toggles(args, *flags):
    return "".join(" --" + key.replace("_", "-") for key in flags if args.get(key))


def checked(result):
    if not result["ok"]:
        raise AgentError(result["output"][:3500] or "Конфигуратор сообщил об ошибке.")
    return result


def prepare(db):
    db.execute("CREATE TABLE IF NOT EXISTS designer_reservations (base_id TEXT PRIMARY KEY)")
    db.execute("DELETE FROM designer_reservations")


class PanelOperation(dict):
    """In-process scope of a single authenticated panel request. Never deserialized."""


class DesignerTools:
    def __init__(self, desk):
        self.desk = desk
        self.agents = {}
        self.locks = {}
        self.lock = threading.Lock()

    def base_lock(self, base_id):
        with self.lock:
            return self.locks.setdefault(base_id, threading.Lock())

    def snapshots(self):
        with self.lock:
            return list(self.agents.items())

    def remove_agent(self, base_id, graceful=True):
        agent = self.agents.get(base_id)
        if agent:
            agent.stop(graceful)
            with self.lock:
                del self.agents[base_id]
        self.release(base_id)

    def reap(self, shutdown=False):
        sessions = self.snapshots()
        if not sessions:
            return
        with self.desk.db() as db:
            active = {agent.owner: lookup(db, agent.owner) for _, agent in sessions}
        for base_id, agent in sessions:
            access = active[agent.owner]
            if not (shutdown or access is None or not permits(access, "agent_start", base_id) or not agent.alive
                    or time.monotonic() - agent.last_used >= LEASE_SECONDS):
                continue
            lock = self.base_lock(base_id)
            if lock.acquire(blocking=shutdown):
                try:
                    if self.agents.get(base_id) is agent:
                        self.remove_agent(base_id)
                finally:
                    lock.release()

    def release(self, base_id):
        with self.desk.db() as db:
            db.execute("DELETE FROM designer_reservations WHERE base_id=?", (base_id,))
        self.desk.wake.set()

    def allowed_base(self, db, base_id, access):
        active = access if isinstance(access, PanelOperation) else lookup(db, access["digest"])
        if active is None or not (active.get("super_access") or base_id in active["grants"]):
            raise Denied("Информационная база недоступна этому клиенту.")
        row = db.execute("SELECT * FROM bases WHERE id=? AND kind IN ('file','server')", (base_id,)).fetchone()
        if not row:
            raise Denied("Информационная база недоступна этому клиенту.")
        if isinstance(access, PanelOperation) and access["connection"] != row["connection"]:
            raise Denied("Подключение базы изменилось. Обновите карточку.")
        return dict(row)

    def reserve(self, base_id, access):
        end = time.monotonic() + 20
        while True:
            with self.desk.db() as db:
                db.execute("BEGIN IMMEDIATE")
                base = self.allowed_base(db, base_id, access)
                if getattr(getattr(self.desk,"debugger",None),"changing",False):
                    raise ValueError("Идёт изменение режима отладки службы 1С.")
                if db.execute("SELECT 1 FROM jobs WHERE base_id=? AND status='running'",
                              (base_id,)).fetchone():
                    raise ValueError("Конфигуратор занят заданием Диспетчера.")
                if base_id in server_profiles.blocked_aliases(db):
                    raise ValueError("Эта ИБ занята через другую карточку реестра.")
                if not db.execute("SELECT 1 FROM designer_reservations WHERE base_id=?", (base_id,)).fetchone():
                    db.execute("INSERT INTO designer_reservations VALUES (?)", (base_id,))
                    return base
            # The caller already holds base_lock. If no agent is running, only background metadata refresh can hold this lease.
            if self.agents.get(base_id) or time.monotonic() >= end or self.desk.stopping.wait(.15):
                raise ValueError("Конфигуратор этой базы уже используется.")

    @contextmanager
    def local_operation(self, base_id, access):
        base = self.reserve(base_id, access)
        try:
            yield base
        finally:
            self.release(base_id)

    def platform(self, base, version=None):
        if version:
            for path in self.desk.platforms:
                if Path(path).parent.parent.name == version:
                    return path
            raise ValueError("Указанная версия платформы 1С не установлена.")
        return base["platform"] or self.desk.default

    def call(self, access, name, args):
        spec = TOOLS[name]
        check_args(spec, args)
        if not permits(access, name, args.get("base_id")):
            raise Denied("Токену не предоставлен доступ к этому инструменту Конфигуратора для выбранной базы.")
        if not spec.base:
            agents = [item.status() for base_id, item in self.snapshots()
                      if permits(access, "agent_status", base_id) and item.owner == access["digest"] and item.alive]
            result = dict(agents=agents)
            if name == "agent_env_info":
                result.update(platforms=[Path(p).parent.parent.name for p in self.desk.platforms],
                              default=Path(self.desk.default).parent.parent.name if self.desk.default else None,
                              python=sys.version.split()[0])
            return result
        base_id = args["base_id"]
        if name in code_rag.TOOLS:
            with self.desk.db() as db:
                self.allowed_base(db, base_id, access)
            return code_rag.call(self.desk, name, args)
        lock = self.base_lock(base_id)
        if not lock.acquire(blocking=False):
            raise ValueError("В этой базе уже выполняется команда Конфигуратора.")
        try:
            try:
                result = self.for_base(base_id, access, name, args)
            except Denied:
                raise
            except (ValueError, OSError, subprocess.TimeoutExpired):
                # A batch failure or a lost confirmation can follow a partial write.
                if name in CODE_CHANGES:
                    self.invalidate_code(base_id)
                raise
            if name in CODE_CHANGES:
                self.invalidate_code(base_id)
            return result
        finally:
            lock.release()

    def invalidate_code(self, base_id):
        with self.desk.db() as db:
            code_rag.invalidate(db, base_id)
        self.desk.wake.set()

    def for_base(self, base_id, access, name, args):
        with self.desk.db() as db:
            base = self.allowed_base(db, base_id, access)
        workspace = self.desk.root / "mcp-designer" / base_id
        agent = self.agents.get(base_id)
        if agent and not agent.alive:
            self.remove_agent(base_id)
            agent = None
        if name == "agent_status":
            return (agent.status() if agent and agent.owner == access["digest"]
                    else dict(base_id=base_id, alive=False, connected=False))
        if agent and agent.owner != access["digest"]:
            with self.desk.db() as db:
                active = lookup(db, agent.owner)
            if active is not None:
                raise Denied("Конфигуратор базы занят другим токеном.")
            self.remove_agent(base_id)
            agent = None
        if name == "agent_stop":
            if agent:
                self.remove_agent(base_id, args.get("graceful", True))
            return dict(stopped=True)
        if name == "agent_start":
            if agent:
                agent.last_used = time.monotonic()
                return agent.status()
            return self.start_agent(base_id, access, workspace, args).status()
        if name == "cluster_diagnose":
            return diagnose_cluster(base)
        if name == "agent_files":
            files = workspace / "0"
            items = heapq.nlargest(args.get("limit", 50), designer_code.walk_files(files),
                                   key=lambda item: item[1].st_mtime)
            return dict(workspace=str(files), files=[dict(path=path.relative_to(files).as_posix(),
                        size=info.st_size, modified=info.st_mtime) for path, info in items])
        if name == "infobase_create":
            with self.local_operation(base_id, access) as base:
                return self.create(base, self.platform(base, args.get("version")), workspace, args.get("locale"))
        if name == "check_infobase_extension_applicability":
            if bool(args.get("name")) == bool(args.get("all_extensions")):
                raise ValueError("Укажите имя расширения или all_extensions=true.")
            if agent:
                if agent.connected:
                    raise ValueError("Перед пакетной проверкой отключитесь от ИБ через infobase_disconnect.")
                return check_extension_applicability(agent.base, agent.platform, workspace, args)
            with self.local_operation(base_id, access) as base:
                return check_extension_applicability(base, self.platform(base), workspace, args)
        if name in ("list_infobase_extensions", "set_infobase_extensions_active"):
            if name == "set_infobase_extensions_active" and bool(args.get("names")) == bool(args.get("all_extensions")):
                raise ValueError("Укажите имена расширений или all_extensions=true.")
            temporary = agent is None
            if temporary:
                agent = self.start_agent(base_id, access, workspace, {})
            try:
                timeout = args.get("timeout", 120)
                if not agent.connected:
                    checked(agent.run("common connect-ib", timeout))
                    agent.connected = True
                if name == "list_infobase_extensions":
                    return dict(items=list(extension_inventory(agent, timeout).values()))
                result = set_extensions_active(agent, args, timeout)
                if not temporary and not agent.alive:
                    self.remove_agent(base_id, graceful=False)
                return result
            except AgentClosed:
                if not temporary:
                    self.remove_agent(base_id, graceful=False)
                raise
            finally:
                if temporary:
                    self.remove_agent(base_id)
        if name in designer_repository.TOOLS:
            return designer_repository.call(self, base_id, access, agent, name, args)
        if name in LIVE_METADATA or name in designer_roles.TOOLS or name == "extension_create":
            temporary = agent is None
            if temporary:
                agent = self.start_agent(base_id, access, workspace, {})
            try:
                if not agent.connected:
                    checked(agent.run("common connect-ib", args.get("timeout",120)))
                    agent.connected = True
                if name == "extension_create":
                    return run_tool(agent,name,args)
                module = designer_metadata if name in LIVE_METADATA else designer_roles
                return module.run(agent,name,args)
            except AgentClosed:
                if not temporary:
                    self.remove_agent(base_id, graceful=False)
                raise
            finally:
                if temporary:
                    self.remove_agent(base_id)
        if name == "metadata_export":
            if not agent:
                with self.local_operation(base_id, access) as base:
                    return self.export_code(base, self.platform(base), workspace, args)
            args = dict(args, fmt="hierarchical")
            if not agent.connected:
                checked(agent.run("common connect-ib", 120))
                agent.connected = True
            return export_xml(agent, args, args.get("timeout", 900))
        if name.startswith("metadata_"):
            return designer_code.inspect_files(workspace / "0", name, args)
        if not agent:
            raise ValueError("Сначала запустите агент этой базы через agent_start.")
        try:
            if name == "config_restore_ib":
                return self.restore(agent, args)
            result = run_tool(agent, name, args)
        except AgentClosed as exc:
            self.remove_agent(base_id, graceful=False)
            if TOOLS[name].admin:
                raise AgentError(f"{exc} Перед повтором проверьте состояние базы и рабочего каталога.") from exc
            raise
        if name in ("config_update_db", "agent_command") and result["ok"]:
            self.desk.forget_configuration(base_id)
        return result

    def start_agent(self, base_id, access, workspace, args):
        base = self.reserve(base_id, access)
        try:
            agent = DesignerAgent(base_id, base, self.platform(base, args.get("version")), workspace, access["digest"])
            with self.lock:
                self.agents[base_id] = agent
            agent.start(port=args.get("port"), visible=args.get("visible", False))
            return agent
        except BaseException:
            self.remove_agent(base_id, graceful=False)
            raise

    def restore(self, agent, args):
        if not agent.connected:
            raise ValueError("Сначала вызовите infobase_connect.")
        _, source = file_argument(agent, args, source=True, suffixes=(".dt",))
        timeout = args.get("timeout", 900)
        backup = backup_before_change(agent, timeout)
        try:
            # AgentMode itself closes SSH during RestoreIB. Use the batch result file to verify completion.
            agent.stop()
            with tempfile.TemporaryDirectory(prefix="restore-", dir=agent.workdir) as stage:
                output = engine.designer(agent.base, agent.platform, ["/RestoreIB", source],
                                         Path(stage), "restore-ib", timeout=timeout)
        except subprocess.TimeoutExpired as exc:
            raise AgentError(f"Восстановление не подтвердило завершение. Предоперационная копия: {backup}.") from exc
        except (ValueError, OSError) as exc:
            raise AgentError(f"{exc} Предоперационная копия: {backup}.") from exc
        finally:
            self.remove_agent(agent.base_id)
        self.desk.forget_configuration(agent.base_id)
        return dict(ok=True, output=output, backup=backup, connected=False, agent_running=False)

    @staticmethod
    def create(base, platform, workspace, locale):
        target = Path(base["connection"])
        if base["kind"] != "file" or target.exists() or not target.parent.is_dir():
            raise ValueError("Укажите в карточке файловую базу в новой папке с существующим родительским каталогом.")
        if not platform:
            raise ValueError("Платформа 1С не найдена.")
        workspace.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(prefix="create-", dir=workspace) as trace, \
                work_cleanup.staging(target.parent) as stage:
            created = Path(stage) / "base"
            created.mkdir()
            engine.create_empty(platform, created, Path(trace) / "create.log", timeout=120, locale=locale)
            created.rename(target)
        return dict(ok=True, path=str(target))

    @staticmethod
    def export_code(base, platform, workspace, args):
        files = workspace / "0"
        files.mkdir(parents=True, exist_ok=True)
        target = designer_code.workspace_path(files, args.get("dir_name", "src"))
        if target.exists():
            raise ValueError("Каталог выгрузки уже существует. Задайте другое значение dir_name.")
        target.parent.mkdir(parents=True, exist_ok=True)
        objects = designer_code.metadata_names(args.get("objects", []))
        with tempfile.TemporaryDirectory(prefix="export-", dir=workspace) as stage:
            folder = Path(stage)
            output = folder / "output"
            output.mkdir()
            argv = ["/DumpConfigToFiles", output]
            if args.get("extension"):
                argv.extend(["-Extension", args["extension"]])
            if objects:
                selected = folder / "selection.txt"
                selected.write_text("\n".join(objects) + "\n", encoding="utf-8-sig")
                argv.extend(["-listFile", selected])
            engine.designer(base, platform, argv, folder, "metadata-export", timeout=args.get("timeout", 900))
            if next(designer_code.walk_files(output), None) is None:
                raise ValueError("Объекты не найдены в выгрузке. Проверьте имена метаданных.")
            output.rename(target)
        return dict(ok=True, dir_name=target.relative_to(files).as_posix(), objects=list(objects))


def extension_inventory(agent, timeout):
    result = checked(agent.run("config extensions properties get --all-extensions", timeout))
    records = [record for record in result.get("records", ())
               if record.get("type") == "extension-properties"
               or (record.get("type") == "success" and isinstance(record.get("body"), list))]
    if not records:
        raise AgentError("Конфигуратор не вернул список расширений.")
    items = {}
    entries = [item for record in records
               for item in ([record] if record["type"] == "extension-properties" else record["body"])]
    for entry in entries:
        row = entry.get("body") if isinstance(entry, dict) and entry.get("type") == "extension-properties" else None
        name = row.get("name") if isinstance(row, dict) else None
        if not isinstance(name, str) or not name or type(row.get("active")) is not bool or name.casefold() in items:
            raise AgentError("Конфигуратор вернул неоднозначные свойства расширения.")
        items[name.casefold()] = dict(name=name, active=row["active"], version=row.get("version"),
                                      purpose=row.get("purpose"), safe_mode=row.get("safe-mode"),
                                      scope=row.get("scope"), security_profile=row.get("security-profile-name"))
    return items


def set_extensions_active(agent, args, timeout):
    before = extension_inventory(agent, timeout)
    desired = args["active"]
    names = args.get("names", ())
    targets = list(before) if args.get("all_extensions") else [name.casefold() for name in names]
    if len(set(targets)) != len(targets):
        raise ValueError("Укажите каждое расширение только один раз.")
    missing = [name for name in names if name.casefold() not in before]
    if missing:
        raise ValueError("В ИБ не найдены расширения: " + ", ".join(missing))

    changed = [key for key in targets if before[key]["active"] != desired]
    attempted = set()
    error = ""
    after = before
    for key in changed:
        attempted.add(key)
        try:
            run_tool(agent, "extension_properties_set",
                     dict(name=before[key]["name"], active=desired, timeout=timeout))
        except (ValueError, OSError, TimeoutError) as exc:
            error = f"Изменение «{before[key]['name']}» не подтверждено. {exc}"
            break
    if attempted:
        try:
            after = extension_inventory(agent, timeout)
        except (ValueError, OSError, TimeoutError) as exc:
            after = {}
            error = f"{error} Не удалось перечитать расширения. {exc}".strip()
    outcomes = []
    for key in targets:
        active = after.get(key, {}).get("active")
        status = ("not_started" if key in changed and key not in attempted else
                  "unknown" if active is None else "confirmed" if active == desired else "mismatch")
        outcomes.append(dict(name=before[key]["name"], status=status, active=active,
                             previous=before[key]["active"], requested=desired))
    result = dict(active=desired, outcomes=outcomes,
                  changed=[r["name"] for r in outcomes if r["status"]=="confirmed" and r["previous"]!=desired],
                  items=[after[key] for key in targets if key in after])
    unexpected = args.get("all_extensions") and any(row["active"]!=desired for row in after.values())
    if error or unexpected or any(r["status"]!="confirmed" for r in outcomes):
        result.update(ok=False, error=(error or "Активность всех расширений не подтверждена.")+
                      " Перед повтором вызовите list_infobase_extensions.")
    return result


def check_extension_applicability(base, platform, workspace, args):
    name = args.get("name")
    argv = ["/CheckCanApplyConfigurationExtensions"]
    if name:
        argv.extend(["-Extension", name])
    workspace.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="extension-check-", dir=workspace) as trace:
        try:
            output = engine.designer(base, platform, argv, Path(trace), "extension-applicability",
                                     timeout=args.get("timeout", 120), full_output=True)
            applicable = True
        except engine.DesignerFailure as exc:
            # Missing results, login failures and timeouts are not applicability verdicts.
            if not (re.fullmatch(r"[1-9]\d*", exc.result) and re.search(
                    r"(?:расширени[ея]|extension).{0,180}(?:не может быть применено|неприменимо|cannot be applied)"
                    r"|(?:невозможно применить|ошибк[аи] применимости) расширени"
                    r"|значение контролируемого свойства[^\n]+не совпадает со значением в расширяемой конфигурации",
                    exc.output, re.I)):
                raise
            output, applicable = exc.output, False
    return dict(ok=applicable, applicable=applicable, name=name, all_extensions=name is None, output=output[:8000],
                truncated=len(output) > 8000)


def diagnose_cluster(base):
    if base["kind"] != "server":
        raise ValueError("Диагностика кластера доступна для серверной базы.")
    endpoint = base["connection"].split("\\", 1)[0]
    host, _, configured = endpoint.partition(":")
    ports = {1540: "ragent", 1541: "rmngr", 1542: "rphost", 1545: "ras"}
    if configured:
        ports[int(configured)] = "registered"
    local = host.casefold() in ("localhost", "127.0.0.1", os.environ.get("COMPUTERNAME", "").casefold())
    listeners = {}
    if local:
        data = subprocess.run([str(Path(os.environ["SystemRoot"]) / "System32/netstat.exe"), "-ano", "-p", "tcp"],
                              capture_output=True, timeout=15, creationflags=subprocess.CREATE_NO_WINDOW).stdout
        for line in data.splitlines():
            fields = line.split()
            if len(fields) >= 5 and fields[0] == b"TCP" and fields[2].rsplit(b":", 1)[-1] == b"0":
                port, pid = fields[1].rsplit(b":", 1)[-1], fields[-1]
                if port.isdigit() and pid.isdigit():
                    listeners.setdefault(int(port), set()).add(int(pid))
    result = []
    for port, service in ports.items():
        try:
            with socket.create_connection((host, port), timeout=1.5):
                reachable = True
        except OSError:
            reachable = False
        result.append(dict(port=port, service=service, reachable=reachable, pids=sorted(listeners.get(port, ()))))
    workers = []
    if local:
        data = subprocess.run([str(Path(os.environ["SystemRoot"]) / "System32/tasklist.exe"),
                               "/FI", "IMAGENAME eq rphost.exe", "/FO", "CSV", "/NH"],
                              capture_output=True, timeout=15, creationflags=subprocess.CREATE_NO_WINDOW).stdout
        pids = {int(pid) for pid in re.findall(rb'"rphost\.exe","(\d+)"', data, re.I)}
        workers = [dict(port=port, pids=sorted(items & pids)) for port, items in sorted(listeners.items()) if items & pids]
    return dict(host=host, ports=result, rphost=workers, local_processes=local)


def file_argument(agent, args, default=None, *, source=False, suffixes=()):
    value = args.get("file_name", default)
    target = designer_code.workspace_path(agent.files, value)
    if suffixes and target.suffix.casefold() not in suffixes:
        raise ValueError("Укажите файл нужного формата: " + ", ".join(suffixes))
    if source and not target.is_file():
        raise ValueError("Файл отсутствует в рабочем каталоге базы.")
    if not source:
        if target.exists():
            raise ValueError("Файл уже существует. Задайте другое имя.")
        target.parent.mkdir(parents=True, exist_ok=True)
    return value.replace("\\", "/"), target


def export_xml(agent, args, timeout):
    target = designer_code.workspace_path(agent.files, args.get("dir_name", "src"))
    if target.exists() and not args.get("update"):
        raise ValueError("Каталог выгрузки уже существует. Укажите новое имя или update=true.")
    if args.get("update") and not target.is_dir():
        raise ValueError("Каталог выгрузки для обновления не найден.")
    folder_name = target.relative_to(agent.files).as_posix()
    target.parent.mkdir(parents=True, exist_ok=True)
    objects = designer_code.metadata_names(args.get("objects", []))
    if objects and args.get("all_extensions"):
        raise ValueError("Для выборочной выгрузки выберите основную конфигурацию или одно расширение.")
    # Keep a failed full export away from the destination path.
    stage = ".export-" + uuid.uuid4().hex if not args.get("update") else folder_name
    stage_path = designer_code.workspace_path(agent.files, stage)
    selection = agent.files / (".selection-" + uuid.uuid4().hex + ".txt")
    command = ("config dump-config-to-files" + option("dir", stage) + option("format", args.get("fmt", "hierarchical"))
               + option("extension", args.get("extension")) + toggles(args, "all_extensions", "update"))
    try:
        if objects:
            selection.write_text("\n".join(objects) + "\n", encoding="utf-8-sig")
            command += option("list-file", selection.name)
        result = checked(agent.run(command, timeout))
        if not stage_path.is_dir() or (objects and next(designer_code.walk_files(stage_path), None) is None):
            raise AgentError("Конфигуратор не создал запрошенную выгрузку.")
        if not args.get("update"):
            stage_path.rename(target)
        return dict(result, dir_name=folder_name, objects=list(objects))
    finally:
        selection.unlink(missing_ok=True)
        if not args.get("update") and stage_path.is_dir():
            shutil.rmtree(designer_code.workspace_path(agent.files, stage))


def dump_file(agent, command, filename, target, timeout):
    staged = agent.files / (".writing-" + uuid.uuid4().hex + target.suffix)
    relative = staged.relative_to(agent.files).as_posix()
    try:
        result = checked(agent.run(command + option("file", relative), timeout))
        if not staged.is_file() or staged.stat().st_size == 0:
            raise AgentError("Конфигуратор не создал файл выгрузки.")
        staged.rename(target)
        return dict(result, file=filename, size=target.stat().st_size)
    finally:
        staged.unlink(missing_ok=True)


def backup_before_change(agent, timeout):
    name, target = file_argument(agent, {}, agent_backup_name(agent, "before-change"), suffixes=(".dt",))
    dump_file(agent, "infobase-tools dump-ib", name, target, timeout)
    return name


def agent_backup_name(agent, purpose):
    relative = engine.backup_location(agent.base["name"], agent.base_id, uuid.uuid4().hex, purpose, "dt")
    return (Path("backups") / relative).as_posix()


def run_tool(agent, name, args):
    timeout = args.get("timeout", 900 if name.startswith("config_") else 120)
    extension = option("extension", args.get("extension"))
    if name == "agent_help":
        return checked(agent.run(("help " + args.get("mode", "")).strip(), timeout))
    if name == "agent_command":
        command = args["command"].strip()
        if not command:
            raise ValueError("Введите команду агента.")
        result = agent.run(command, timeout)
        if result["ok"] and command.casefold().startswith("common disconnect-ib"):
            agent.connected = False
        elif result["ok"] and command.casefold().startswith("common connect-ib"):
            agent.connected = True
        return result
    if name in ("infobase_connect", "infobase_disconnect"):
        connect = name == "infobase_connect"
        if connect == agent.connected:
            return dict(ok=True, connected=connect)
        result = checked(agent.run("common " + ("connect-ib" if connect else "disconnect-ib"), timeout))
        agent.connected = connect
        return dict(result, connected=connect)
    if not agent.connected:
        raise ValueError("Сначала вызовите infobase_connect.")
    if name == "config_dump_to_xml":
        return export_xml(agent, args, timeout)
    if name in ("config_dump_to_file", "config_load_from_file"):
        load = name == "config_load_from_file"
        suffix = ".cfe" if extension else ".cf"
        filename, target = file_argument(agent, args, "config" + suffix, source=load, suffixes=(suffix,))
        if load:
            return checked(agent.run("config load-cfg" + option("file", filename) + extension, timeout))
        return dump_file(agent, "config dump-cfg" + extension, filename, target, timeout)
    if name == "config_load_from_xml":
        folder = args.get("dir_name", "src")
        if not designer_code.workspace_path(agent.files, folder).is_dir():
            raise ValueError("Каталог выгрузки не найден.")
        command = ("config load-config-from-files" + option("dir", folder.replace("\\", "/")) + extension
                   + option("format", args.get("fmt", "hierarchical"))
                   + toggles(args, "all_extensions", "partial", "update_dump_info").replace(
                       "--update-dump-info", "--update-config-dump-info"))
        return checked(agent.run(command, timeout))
    if name == "config_dump_ib":
        default = None if "file_name" in args else agent_backup_name(agent, "backup")
        filename, target = file_argument(agent, args, default, suffixes=(".dt",))
        return dump_file(agent, "infobase-tools dump-ib", filename, target, timeout)
    if name == "config_update_db":
        command = ("config update-db-cfg" + (" --dynamic-enable" if args.get("dynamic", True) else " --dynamic-disable")
                   + extension + option("session-terminate", args.get("session_terminate", "disable"))
                   + toggles(args, "server", "warnings_as_errors"))
        backup_name = backup_before_change(agent, timeout)
        try:
            result = checked(agent.run(command, timeout))
        except AgentError as exc:
            raise type(exc)(f"{exc} Предоперационная копия: {backup_name}.") from exc
        return dict(result, backup=backup_name)
    if name == "extension_create":
        synonym = args.get("synonym", args["name"]).replace("'", "''")
        command = ("config extensions create" + option("extension", args["name"]) + option("name-prefix", args["name_prefix"])
                   + option("purpose", args.get("purpose", "customization"))
                   + option("synonym", f"{args.get('lang', 'ru')} = '{synonym}'"))
    elif name in ("extension_delete", "extension_properties_get"):
        if bool(args.get("name")) == bool(args.get("all_extensions")):
            raise ValueError("Укажите одно расширение или all_extensions=true.")
        command = ("config extensions " + ("delete" if name == "extension_delete" else "properties get")
                   + option("extension", args.get("name")) + toggles(args, "all_extensions"))
    elif name == "extension_properties_set":
        command = "config extensions properties set" + option("extension", args["name"])
        requested = "".join(option(key.replace("_", "-"), "yes" if args[key] else "no")
                            for key in ("active", "safe_mode") if key in args)
        requested += option("security-profile-name", args.get("security_profile")) + option("scope", args.get("scope"))
        if not requested:
            raise ValueError("Укажите хотя бы одно изменяемое свойство.")
        command += requested
    else:
        raise ValueError("Неизвестная команда Конфигуратора.")
    return checked(agent.run(command, timeout))
