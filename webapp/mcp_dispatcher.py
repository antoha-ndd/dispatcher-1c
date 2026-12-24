"""MCP tools for the Dispatcher registry, queue, schedules and settings."""
from dataclasses import dataclass
from datetime import datetime
import hashlib
import json
import scheduler
import os
import re
import stat

import archive_storage
import code_rag
import mcp_access as access
import mcp_files
import mcp_groups
import mcp_scripts
import publications
import registry
import server_profiles
import sql_profiles
import update_policy


IDENTIFIER = r"^[a-f0-9]{32}$"
ID = dict(type="string", pattern=IDENTIFIER)
BASE_IDS = dict(type="array", minItems=1, maxItems=500, uniqueItems=True, items=ID)
CONFIRM = dict(type="boolean", const=True)
CURSOR = dict(type="integer", minimum=1, maximum=2**63 - 1)


def fields(*, strings="", flags="", ids="", numbers="", objects=""):
    return {
        **{key: dict(type="string", maxLength=32767) for key in strings.split()},
        **{key: dict(type="boolean") for key in flags.split()},
        **dict.fromkeys(ids.split(), ID),
        **{key: dict(type="integer") for key in numbers.split()},
        **{key: dict(type="object") for key in objects.split()},
    }


def choice(*values):
    return dict(type="string", enum=list(values))


CARD = fields(strings="name connection")
CARD["registry_group"] = dict(type="string", pattern=r"^(?:[a-f0-9]{32})?$")
CARD["kind"] = choice("file", "server", "web", "legacy")
BASE_SETTINGS = fields(strings="platform user password sql_database sql_profile_id server_id max_version pause_until update_group backup_method",
                       flags="run_bsp after_update_backup force_terminate_sessions", objects="update_policy")
BASE_SETTINGS["rag"] = code_rag.SETTINGS
OPERATION = fields(strings="action extension path", flags="prepare",
                   ids="package_id prebackup_id artifact_id preview_id storage_id", objects="override")
OPERATION["archive_mode"] = choice("latest", "all")
SCHEDULE = dict(
    **fields(strings="name time", flags="windows confirm_windows confirm_destination",
             ids="id storage_id", numbers="retries", objects="package_ids"),
    base_ids=BASE_IDS, actions=dict(type="array", minItems=1, maxItems=20, items=dict(type="string")),
    days=dict(type="array", minItems=1, maxItems=7, items=dict(type="integer", minimum=0, maximum=6)),
    archive_mode=OPERATION["archive_mode"],
)
STORAGE = fields(strings="name url host username folder security auth fingerprint client_public_key password private_key key_passphrase",
                 flags="clear_password", ids="id", numbers="port", objects="retention")
STORAGE["kind"] = choice("sftp", "ftp", "webdav")
GENERAL = fields(strings="release_source backup_root delivery", flags="autostart mssql_compression dt_zip",
                 numbers="job_workers retain_count retain_weeks retain_months retain_quarters retain_years")
PROFILES = {
    "cluster": ("/api/servers", fields(strings="name host agent_host ras_host cluster_user cluster_password",
                                       numbers="cluster_port agent_port ras_port", flags="clear_password")),
    "sql": ("/api/sql-profiles", fields(strings="name kind host username password",
                                       flags="clear_password trust_server_certificate")),
    "publication": ("/api/publication-servers",
                    fields(strings="name kind root conf restart restart_script url platform client_directory client_url")),
}
HOOKS = {
    "publication_suspend": "suspend-publication",
    "publication_resume": "resume-publication",
    "extension_suspend": "suspend-extensions",
    "extension_resume": "resume-extensions",
    "rib_exchange": "rib-exchange",
}
SCRIPT_STAGES = (*HOOKS.values(), "restart-publication-server")


@dataclass(frozen=True)
class Tool:
    group: str
    description: str
    properties: dict
    required: tuple = ()
    rights: tuple = ()
    write: bool = False


TOOLS = {
    "list_managed_infobases": Tool("registry", "Показать карточки, на которые у токена есть права управления.",
                                    {}, rights=access.MANAGEMENT_PERMISSIONS),
    "register_infobase": Tool("registry", "Добавить карточку базы. При необходимости передайте параметры её подключения.",
                              CARD | BASE_SETTINGS, ("name", "kind", "connection"), write=True),
    "edit_registered_infobase": Tool("registry", "Переименовать, переместить или изменить адрес карточки. "
                                    "При смене адреса права выданных токенов на карточку отзываются.",
                                    dict(base_id=ID, **CARD), ("base_id",), (access.SETTINGS_WRITE,), True),
    "preview_infobase_unregistration": Tool("registry", "Показать карточку и препятствия для снятия с регистрации. "
                                               "Подтверждение удаления доступно в веб-интерфейсе.",
                                               dict(base_id=ID), ("base_id",), (access.SETTINGS_WRITE,)),
    "list_registry_groups": Tool("registry", "Показать группы реестра баз 1С.", {}),
    "manage_registry_groups": Tool("registry", "Создать, переименовать или удалить группу, назначить базы группе, "
                                   "переместить элемент или сортировать реестр. Для assign пустой group_id снимает назначение.",
                                   dict(command=choice("create", "rename", "remove", "assign", "move", "sort"),
                                        **fields(strings="name group_id direction kind", ids="id"),
                                        base_ids=BASE_IDS), ("command",), write=True),
    "list_operation_types": Tool("operations", "Показать операции Диспетчера, поддерживаемые типы баз и правила запуска.",
                                 {}, rights=(access.JOB_READ, access.JOB_RUN, access.SCHEDULE_WRITE)),
    "list_operation_inputs": Tool("operations", "Показать идентификаторы копий выбранной базы и зарегистрированных "
                                  "пакетов обновлений. Для следующих страниц передайте возвращённые курсоры.",
                                  dict(base_id=ID, backups_before=CURSOR, packages_before=CURSOR), ("base_id",),
                                  (access.JOB_READ, access.JOB_RUN)),
    "queue_infobase_operation": Tool("operations", "Поставить операцию выбранной базы в очередь. Возвращает id задания. "
                                    "Для restore_new укажите имя и путь новой базы, а также разрешите register_infobase. "
                                    "Для import_backup требуется разрешение import_infobase_backup.",
                                    dict(base_id=ID, **OPERATION, **fields(strings="name connection")),
                                    ("base_id", "action"), (access.JOB_RUN,), True),
    "queue_infobase_batch": Tool("operations", "Поставить одну операцию для нескольких баз. Возвращает ids заданий. "
                                "base_options содержит параметры по идентификаторам баз, preview_ids — планы обновления. "
                                "Для restore_new и import_backup действуют те же дополнительные разрешения, что при запуске одной базы.",
                                dict(base_ids=BASE_IDS, **OPERATION, **fields(objects="base_options preview_ids")),
                                ("base_ids", "action"), (access.JOB_RUN,), True),
    "import_infobase_backup": Tool("operations", "Поставить в очередь подключение внешней копии DT. "
                                   "Принимает абсолютный путь к файлу, доступному на сервере Диспетчера.",
                                   dict(base_id=ID, **fields(strings="path")), ("base_id", "path"), (access.JOB_RUN,), True),
    "list_infobase_operations": Tool("operations", "Показать историю и состояния операций выбранной базы. "
                                    "Для следующей страницы передайте id последнего задания как before.",
                                    dict(base_id=ID, before=ID, status=choice("active", "failed", "warning")),
                                    ("base_id",), (access.JOB_READ,)),
    "get_operation_status": Tool("operations", "Показать состояние, этапы, мониторинг БСП, результат и дочерние шаги задания по job_id.",
                                 dict(job_id=ID), ("job_id",), (access.JOB_READ,)),
    "control_infobase_operation": Tool("operations", "Отменить ожидающее задание, остановить выполняющееся, "
                                       "повторить задание или доставку. Причина прерывания видна в get_operation_status.",
                                       dict(job_id=ID, command=choice("cancel", "stop", "retry", "retry_delivery")),
                                       ("job_id", "command"), (access.JOB_RUN,), True),
    "list_dispatcher_schedules": Tool("schedules", "Показать расписания. Групповое расписание доступно "
                                     "при наличии права просмотра на каждую входящую в него базу.",
                                     {}, rights=(access.SCHEDULE_READ,)),
    "save_dispatcher_schedule": Tool("schedules", "Создать или изменить расписание. Укажите id для изменения, "
                                     "days от 0 (понедельник) до 6 (воскресенье) и time в формате ЧЧ:ММ. "
                                     "Изменение охватывает все прежние и новые базы. Для Планировщика Windows "
                                     "укажите windows и confirm_windows.",
                                     SCHEDULE,
                                     ("name", "time", "base_ids", "actions", "days"), (access.SCHEDULE_WRITE,), True),
    "change_dispatcher_schedule": Tool("schedules", "Включить, выключить или удалить расписание. "
                                       "Для toggle передайте enabled.",
                                       dict(id=ID, command=choice("toggle", "remove"), enabled=dict(type="boolean")),
                                       ("id", "command"), (access.SCHEDULE_WRITE,), True),
    "list_archive_storages": Tool("storage", "Показать профили архивных хранилищ и политику хранения.", {}),
    "get_archive_sftp_fingerprint": Tool("storage", "Получить отпечаток ключа SFTP-сервера по адресу host и порту port.",
                                         fields(strings="host", numbers="port"), ("host",)),
    "save_archive_storage": Tool("storage", "Создать профиль SFTP, FTP или WebDAV. Для редактирования "
                                 "передайте id и полные параметры профиля. Пароль можно обновить отдельным полем.",
                                 STORAGE, ("name", "kind"), write=True),
    "remove_archive_storage": Tool("storage", "Удалить профиль архивного хранилища.", dict(id=ID), ("id",), write=True),
    "check_archive_storage": Tool("storage", "Проверить сохранённое хранилище записью, чтением и удалением пробного файла.",
                                  dict(id=ID), ("id",), write=True),
    "get_infobase_settings": Tool("base_settings", "Показать настройки карточки, обновления, копирования и публикации.",
                                  dict(base_id=ID), ("base_id",), (access.SETTINGS_READ,)),
    "set_infobase_settings": Tool("base_settings", "Изменить настройки карточки, в том числе подключение к СУБД "
                                  "и правила обновления со сценариями обслуживания.",
                                  dict(base_id=ID, **BASE_SETTINGS), ("base_id",), (access.SETTINGS_WRITE,), True),
    "set_infobase_publication": Tool("base_settings", "Настроить или отвязать публикацию зарегистрированной базы.",
                                     dict(base_id=ID, command=choice("save", "remove"),
                                          **fields(strings="alias template", ids="server_id", flags="clients odata soap http")),
                                     ("base_id", "command"), (access.SETTINGS_WRITE,), True),
    "get_infobase_script_bindings": Tool("maintenance_scripts", "Показать эффективные сценарии обслуживания базы, "
                                         "уровень их назначения и профиль перезапуска веб-сервера.",
                                         dict(base_id=ID), ("base_id",), (access.SETTINGS_READ,)),
    "get_publication_restart_script": Tool("maintenance_scripts", "Прочитать текст или путь сценария перезапуска "
                                           "веб-сервера. Идентификатор профиля возвращает get_dispatcher_settings.",
                                           dict(id=ID), ("id",)),
    "set_publication_restart_script": Tool("maintenance_scripts", "Заменить сценарий перезапуска веб-сервера. "
                                           "Передайте версию из get_publication_restart_script. Пустой source отключает сценарий.",
                                           dict(id=ID, source=dict(type="string", maxLength=32768),
                                                expected_sha256=mcp_scripts.SHA),
                                           ("id", "source", "expected_sha256"), write=True),
    "get_operation_script_log": Tool("maintenance_scripts", "Прочитать последние 24 КиБ вывода сценария "
                                     "обслуживания из задания. Имена этапов возвращает get_operation_status.",
                                     dict(job_id=ID, stage=choice(*SCRIPT_STAGES)), ("job_id", "stage"), (access.JOB_READ,)),
    "get_dispatcher_settings": Tool("settings", "Показать глобальные настройки, правила обновления, "
                                    "профили СУБД, кластеров и веб-серверов.",
                                    {}),
    "set_dispatcher_settings": Tool("settings", "Изменить указанные глобальные настройки Диспетчера.",
                                    GENERAL, write=True),
    "set_dispatcher_backup_policy": Tool("settings", "Выбрать глобальный способ резервного копирования.",
                                         dict(backup_method=choice("dt", "sql")), ("backup_method",), write=True),
    "set_dispatcher_update_policy": Tool("settings", "Изменить правила обновления программы или группы, "
                                         "включая сценарии, выполняемые от имени Диспетчера.",
                                         dict(scope=choice("global", "group"), **fields(strings="owner", objects="values")),
                                         ("scope", "values"), write=True),
    "manage_dispatcher_profile": Tool("settings", "Создать, изменить или удалить общий профиль кластера, "
                                      "СУБД или веб-сервера. Для create/edit передайте полные параметры в settings.",
                                      dict(profile=choice(*PROFILES), command=choice("create", "edit", "remove"),
                                           **fields(ids="id", objects="settings")), ("profile", "command"), write=True),
}
GLOBAL_TOOLS = tuple(name for name, spec in TOOLS.items() if not spec.rights)


def validate(value, schema):
    kind = schema["type"]
    expected = {"string": str, "boolean": bool, "integer": int, "object": dict, "array": list}[kind]
    if type(value) is not expected:
        return False
    if kind == "string":
        return (len(value) <= schema.get("maxLength", 32767)
                and ("enum" not in schema or value in schema["enum"])
                and ("pattern" not in schema or re.fullmatch(schema["pattern"], value) is not None))
    if kind == "integer":
        return schema.get("minimum", -2**63) <= value <= schema.get("maximum", 2**63 - 1)
    if kind == "array":
        return (schema.get("minItems", 0) <= len(value) <= schema["maxItems"]
                and all(validate(item, schema["items"]) for item in value)
                and (not schema.get("uniqueItems") or len(set(value)) == len(value)))
    return "const" not in schema or value is schema["const"]


def check_fields(data, properties, required=()):
    if not isinstance(data, dict) or not data.keys() <= properties.keys() or not set(required) <= data.keys():
        raise ValueError("Проверьте аргументы инструмента MCP.")
    for key, value in data.items():
        if not validate(value, properties[key]):
            raise ValueError(f"Недопустимый аргумент MCP: {key}.")


def permits_base(token, base_id, rights):
    return token.get("super_access") or any(right in token["grants"].get(base_id, ()) for right in rights)


def require_bases(token, ids, rights):
    if any(not permits_base(token, base_id, rights) for base_id in ids):
        raise access.Denied("Токену не предоставлено право на эту операцию для каждой указанной базы.")


def current_token(db, token, name):
    active = access.lookup(db, token["digest"])
    if active is None or not access.tool_enabled(active, name, explicit=True):
        raise access.Denied("Доступ к инструменту MCP отозван.")
    return mcp_groups.require(active, name)


def find(db, table, identifier):
    row = db.execute(f"SELECT * FROM {table} WHERE id=?", (identifier,)).fetchone()
    if row is None:
        raise ValueError("Запись не найдена.")
    return row


def schedule(db, identifier):
    row = db.execute("SELECT * FROM group_schedules WHERE id=?", (identifier,)).fetchone()
    if row is not None:
        return "group-schedules", dict(row) | json.loads(row["plan"])
    row = find(db, "schedules", identifier)
    return "schedules", dict(row) | {"base_ids": [row["base_id"]]}


def require_job(db, token, identifier, rights):
    job = find(db, "jobs", identifier)
    args = json.loads(job["args"])
    parent = args.get("parent_id")
    if job["action"] == "restore" and args.get("new_target") and permits_base(token, args.get("source_base_id"), rights):
        return
    ids = [job["base_id"], find(db, "jobs", parent)["base_id"]] if parent else [job["base_id"]]
    require_bases(token, ids, rights)


def read_schedules(db, token, rights):
    items = []
    for table in ("group_schedules", "schedules"):
        for row in db.execute(f"SELECT * FROM {table}"):
            item = dict(row)
            if table == "group_schedules":
                item.update(json.loads(item.pop("plan")))
            else:
                item["base_ids"] = [item["base_id"]]
            if not all(permits_base(token, base_id, rights) for base_id in item["base_ids"]):
                continue
            item["enabled"] = bool(item["enabled"])
            items.append(scheduler.describe(db,item))
    return {"server_now": datetime.now().astimezone().isoformat(timespec="seconds"),
            "schedules": sorted(items, key=lambda item: (item["time"], item.get("name", ""), item["id"]))}


def base_settings(db, base_id):
    row = db.execute("""SELECT b.id,b.name,b.kind,b.connection,b.platform,b.user,length(b.secret)>0 has_password,
                      b.run_bsp,b.sql_database,b.sql_profile_id,b.backup_method,b.max_version,b.pause_until,
                      b.after_update_backup,b.force_terminate_sessions,b.update_group,b.server_id,r.group_id registry_group
                      FROM bases b JOIN registry_bases r ON r.base_id=b.id WHERE b.id=?""", (base_id,)).fetchone()
    if row is None:
        raise ValueError("Карточка базы не найдена.")
    result = dict(row)
    if result["kind"] in ("file", "server"):
        result["rag"] = code_rag.settings(db,base_id)
    for key in ("run_bsp", "after_update_backup", "force_terminate_sessions", "has_password"):
        result[key] = bool(result[key])
    return dict(base=result, update_policy=update_policy.settings(db, "base", base_id),
                update_effective=update_policy.effective(db, row), publication=publications.binding(db, base_id))


def global_settings(desk, db):
    settings = db.execute("SELECT key,value FROM settings WHERE key IN (SELECT value FROM json_each(?))",
                          (json.dumps(list(GENERAL)),))
    core = {key: int(value) if GENERAL[key]["type"] == "integer" else value for key, value in settings}
    core["mssql_compression"] = core.get("mssql_compression") == "1"
    core["dt_zip"] = core.get("dt_zip") == "1"
    profiles = publications.snapshot(db)["servers"]
    for profile in profiles:
        profile["has_restart_script"] = bool(profile.pop("restart_script", ""))
    return dict(settings=core | desk.startup_settings(), backup_defaults=sql_profiles.defaults(db),
                update_policy=update_policy.settings(db, "global"),
                update_groups={row[0]: update_policy.settings(db, "group", row[0])
                               for row in db.execute("SELECT owner FROM update_policies WHERE scope='group'")},
                update_effective=update_policy.effective(db), update_schema=update_policy.SCHEMA,
                servers=server_profiles.listed(db), sql_profiles=sql_profiles.listed(db),
                publication_servers=profiles, platform=desk.default, platforms=desk.platforms)


def operation_inputs(desk, db, args):
    backups = desk.backup_page(db, args["base_id"], args.get("backups_before"))
    rows = db.execute("""SELECT rowid cursor,id,metadata FROM packages WHERE available=1
                         AND (? IS NULL OR rowid<?) ORDER BY rowid DESC LIMIT 101""",
                      (args.get("packages_before"), args.get("packages_before"))).fetchall()
    packages = []
    for row in rows[:100]:
        metadata = json.loads(row["metadata"])
        packages.append(dict(id=row["id"], **{key: metadata[key] for key in
                             ("name", "kind", "product", "version", "from_versions") if key in metadata}))
    return dict(backups=backups, packages=packages, next_packages_before=rows[99]["cursor"] if len(rows) > 100 else None)


def restart_script(profile):
    source, path = profile.get("restart_script", ""), profile.get("restart", "")
    revision = hashlib.sha256(json.dumps([source, path], ensure_ascii=False).encode("utf-8")).hexdigest()
    return dict(id=profile["id"], name=profile["name"], kind=profile["kind"],
                source=source, path=path, sha256=revision)


def script_bindings(db, base_id):
    base = find(db, "bases", base_id)
    layers = {"global": update_policy.settings(db, "global"),
              "group": update_policy.settings(db, "group", base["update_group"]) if base["update_group"] else {},
              "base": update_policy.settings(db, "base", base_id)}
    effective = update_policy.effective(db, base)
    hooks = []
    for key, stage in HOOKS.items():
        scope = next((scope for scope in ("base", "group", "global") if key in layers[scope]), None)
        hooks.append(dict(setting=key, stage=stage, path=effective[key], scope=scope))
    binding = publications.binding(db, base_id)
    web_server = None
    if binding:
        profile = restart_script(publications.server(db, binding["server_id"]))
        web_server = dict(id=profile["id"], name=profile["name"], kind=profile["kind"],
                          mode="inline" if profile["source"] else "file" if profile["path"] else "disabled")
    return dict(base_id=base_id, update_group=base["update_group"], hooks=hooks, web_server=web_server,
                rib_com_method=effective["rib_com_method"],
                context_variable="DISPATCHER_CONTEXT", rib_permission_variable="DISPATCHER_PERMISSION_CODE")


def script_log(desk, job_id, stage):
    path = desk.root / "jobs" / job_id / (stage + ".log")
    try:
        st = mcp_files.inspected(path)
    except FileNotFoundError:
        return {"available": False}
    if not stat.S_ISREG(st.st_mode):
        raise ValueError("Ожидается обычный файл журнала сценария.")
    with path.open("rb") as stream:
        opened = os.fstat(stream.fileno())
        if not os.path.samestat(st, opened) or opened.st_nlink != 1:
            raise ValueError("Файл журнала изменился. Повторите вызов.")
        size = opened.st_size
        offset = max(size - 24 * 1024, 0)
        stream.seek(offset)
        data = stream.read(24 * 1024)
    return dict(available=True, stage=stage, size=size, truncated=bool(offset),
                text=mcp_scripts.decode_output(data))


def read(desk, token, name, spec, args):
    with desk.db() as db:
        db.execute("BEGIN")
        active = current_token(db, token, name)
        if "base_id" in args:
            require_bases(active, [args["base_id"]], spec.rights)
        if name == "list_managed_infobases":
            rows = db.execute("""SELECT b.id,b.name,b.kind FROM bases b JOIN registry_bases r ON r.base_id=b.id
                                 ORDER BY b.name COLLATE NOCASE,b.id""")
            return {"infobases": [dict(row) for row in rows if permits_base(active, row["id"], spec.rights)]}
        if name == "preview_infobase_unregistration":
            return desk.base_removal_preview(db,args["base_id"])
        if name == "list_registry_groups":
            return {"groups": registry.groups(db)}
        if name == "list_operation_types":
            return {"actions": desk.operation_catalog()}
        if name == "list_operation_inputs":
            find(db, "bases", args["base_id"])
            return operation_inputs(desk, db, args)
        if name == "list_infobase_operations":
            return desk.history(args.get("before"), base_id=args["base_id"], status=args.get("status", ""), db=db)
        if name == "get_operation_status":
            require_job(db, active, args["job_id"], spec.rights)
            report = desk.detail(args["job_id"], include_log=False, db=db)
            return {key: report[key] for key in ("job", "facts", "steps", "timing", "children", "artifacts", "deliveries")}
        if name == "list_dispatcher_schedules":
            return read_schedules(db, active, spec.rights)
        if name == "list_archive_storages":
            return {"storages": archive_storage.listed(db)}
        if name == "get_infobase_settings":
            return base_settings(db, args["base_id"])
        if name == "get_infobase_script_bindings":
            return script_bindings(db, args["base_id"])
        if name == "get_publication_restart_script":
            return restart_script(publications.server(db, args["id"]))
        if name == "get_operation_script_log":
            require_job(db, active, args["job_id"], spec.rights)
            return script_log(desk, args["job_id"], args["stage"])
        if name == "get_dispatcher_settings":
            return global_settings(desk, db)
    if name == "get_archive_sftp_fingerprint":
        return archive_storage.inspect_host(args)
    raise ValueError("Неизвестный инструмент управления Диспетчером.")


def registry_change(desk, args, guard):
    command = args.pop("command")
    suffix, required = {
        "create": ("groups", ("name",)), "rename": ("groups/edit", ("id", "name")),
        "remove": ("groups/remove", ("id",)), "assign": ("assign", ("base_ids",)),
        "move": ("move", ("kind", "id", "direction")), "sort": ("sort", ("direction",)),
    }[command]
    check_fields(args, TOOLS["manage_registry_groups"].properties, required)
    return desk.post("/api/registry/" + suffix, args, guard=guard)


def profile_change(desk, args, guard):
    command = args["command"]
    prefix, fields = PROFILES[args["profile"]]
    settings = args.get("settings", {})
    if command != "remove":
        check_fields(settings, fields, ("name",))
    if command != "create" and "id" not in args:
        raise ValueError("Укажите идентификатор профиля.")
    suffix = {"create": "", "edit": "/edit", "remove": "/remove"}[command]
    return desk.post(prefix + suffix, settings | {"id": args.get("id", "")}, guard=guard)


def write(desk, token, name, spec, args):
    def guard(db, data):
        active = current_token(db, token, name)
        ids = [args["base_id"]] if "base_id" in args else []
        if "job_id" in args:
            require_job(db, active, args["job_id"], spec.rights)
        if name in ("save_dispatcher_schedule", "change_dispatcher_schedule") and "id" in args:
            kind, previous = schedule(db, args["id"])
            if name == "change_dispatcher_schedule" and kind != data["schedule_kind"]:
                raise ValueError("Тип расписания изменился. Получите его повторно.")
            ids.extend(previous["base_ids"])
        ids.extend(args.get("base_ids", ()))
        if spec.rights:
            require_bases(active, ids, spec.rights)
        for base_id in ids:
            desk.require_active_base(db,base_id)
        if name in ("queue_infobase_operation", "queue_infobase_batch"):
            extra_tool = {"restore_new": "register_infobase", "import_backup": "import_infobase_backup"}.get(args["action"])
            if extra_tool:
                current_token(db, token, extra_tool)
        if name in ("edit_registered_infobase", "set_infobase_settings"):
            if len(args) == 1:
                raise ValueError("Укажите изменяемые поля карточки.")
            old = find(db, "bases", args["base_id"])
            data.update({key: old[key] for key in ("name", "kind", "connection", "platform", "user") if key not in data})
        if name == "set_dispatcher_settings":
            for key, value in db.execute("SELECT key,value FROM settings WHERE key IN ('release_source','delivery')"):
                data.setdefault(key, value)
        if (name == "manage_dispatcher_profile" and args["profile"] == "publication" and args["command"] == "edit"
                and "restart" not in data and "restart_script" not in data):
            old = publications.server(db, args["id"])
            if old.get("restart_script"):
                data["restart_script"] = old["restart_script"]
            else:
                data["restart"] = old.get("restart", "")
        if name == "set_publication_restart_script":
            old = publications.server(db, args["id"])
            if restart_script(old)["sha256"] != args["expected_sha256"].lower():
                raise ValueError("Сценарий изменился. Получите его текущую версию.")
            data.update(old | {"restart_script": args["source"]})

    data = args | {"confirm": True}
    if name == "manage_registry_groups":
        return registry_change(desk, dict(args), guard)
    if name == "manage_dispatcher_profile":
        return profile_change(desk, args, guard)
    if name in ("edit_registered_infobase", "set_infobase_settings"):
        data["id"] = data.pop("base_id")
    if name == "queue_infobase_operation":
        url = "/api/backups/restore-new" if args["action"] == "restore_new" else "/api/jobs"
        return desk.post(url, data, guard=guard)
    if name == "queue_infobase_batch":
        return desk.post("/api/jobs/batch", data, guard=guard)
    if name == "import_infobase_backup":
        return desk.post("/api/jobs", data | {"action": "import_backup"}, guard=guard)
    if name == "control_infobase_operation":
        url = {"cancel": "/api/jobs/cancel", "stop": "/api/jobs/stop", "retry": "/api/jobs/requeue",
               "retry_delivery": "/api/delivery/retry"}[args["command"]]
        return desk.post(url, {"id": args["job_id"], "confirm": True}, guard=guard)
    if name == "change_dispatcher_schedule":
        with desk.db() as db:
            db.execute("BEGIN")
            active = current_token(db, token, name)
            kind, previous = schedule(db, args["id"])
            require_bases(active, previous["base_ids"], spec.rights)
        return desk.post(f"/api/{kind}/{args['command']}", data | {"schedule_kind": kind}, guard=guard)
    if name == "set_infobase_publication":
        url = "/api/publications/remove" if args["command"] == "remove" else "/api/publications"
        return desk.post(url, data, guard=guard)
    url = {
        "register_infobase": "/api/bases",
        "edit_registered_infobase": "/api/bases/edit",
        "save_dispatcher_schedule": "/api/group-schedules/edit" if "id" in args else "/api/group-schedules",
        "save_archive_storage": "/api/archive-storages/edit" if "id" in args else "/api/archive-storages",
        "remove_archive_storage": "/api/archive-storages/remove",
        "check_archive_storage": "/api/archive-storages/check",
        "set_infobase_settings": "/api/bases/edit",
        "set_dispatcher_settings": "/api/settings",
        "set_dispatcher_backup_policy": "/api/backup-policy",
        "set_dispatcher_update_policy": "/api/update/policy",
        "set_publication_restart_script": "/api/publication-servers/edit",
    }[name]
    result = desk.post(url, data, guard=guard)
    if name == "check_archive_storage":
        result["ok"] = all(check["ok"] for check in result["checks"])
    return result


def call(desk, token, name, arguments):
    spec = TOOLS[name]
    if spec.write:
        check_fields(arguments, spec.properties | {"confirm": CONFIRM}, (*spec.required, "confirm"))
        args = {key: value for key, value in arguments.items() if key != "confirm"}
        return write(desk, token, name, spec, args)
    check_fields(arguments, spec.properties, spec.required)
    return read(desk, token, name, spec, arguments)
