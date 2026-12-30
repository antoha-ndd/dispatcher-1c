"""Functional MCP permissions. Tool membership is explicit and frozen on issue."""
from copy import deepcopy

from mcp_access import Denied
import debug_specs


def group(scope, key, title, read="", write=""):
    return dict(scope=scope, key=key, title=title, read=read.split(), write=write.split())


GROUPS = [
    *(group(*row) for row in debug_specs.groups()),
    group("bases", "cards", "Карточки баз", "list_infobases list_managed_infobases preview_infobase_unregistration",
          "edit_registered_infobase"),
    group("bases", "data", "Данные и документы", "query_infobase",
          "write_catalog_item write_infobase_object create_document update_document post_document "
          "unpost_document write_tabular_section write_register_records set_infobase_constant"),
    group("bases", "metadata", "Метаданные и код", "describe_infobase metadata_export metadata_list_modules "
          "metadata_read_module metadata_search_code metadata_analyze_module metadata_list_objects "
          "metadata_read_object metadata_get_module", "metadata_create_object metadata_write_module"),
    group("bases", "rag", "Поиск по коду и индекс RAG", "rag_search rag_status", "rag_reindex"),
    group("bases", "roles", "Роли и права 1С", "role_list role_read role_analyze", "role_create role_update role_delete"),
    group("bases", "users", "Пользователи 1С", "list_infobase_users get_infobase_user",
          "create_infobase_user update_infobase_user set_infobase_user_active set_infobase_user_password delete_infobase_user"),
    group("bases", "extensions", "Расширения", "extension_properties_get list_infobase_extensions "
          "check_infobase_extension_applicability", "extension_create extension_delete extension_properties_set "
          "set_infobase_extensions_active"),
    group("bases", "repository", "Хранилище конфигурации", "repository_version repository_locks",
          "repository_connect repository_disconnect repository_lock repository_unlock repository_commit repository_set_label"),
    group("bases", "config", "Загрузка и выгрузка конфигурации", "config_dump_to_file config_dump_to_xml",
          "config_load_from_file config_load_from_xml config_update_db"),
    group("bases", "dt", "Выгрузка и восстановление ИБ", "config_dump_ib", "config_restore_ib infobase_create"),
    group("bases", "jobs", "Задания 1С", "list_infobase_scheduled_jobs list_infobase_background_jobs",
          "update_infobase_scheduled_job run_infobase_scheduled_job"),
    group("bases", "events", "Журнал регистрации", "read_infobase_event_log"),
    group("bases", "sessions", "Сеансы и блокировки", "list_infobase_sessions get_cluster_infobase_settings",
          "set_infobase_scheduled_jobs_lock set_infobase_sessions_lock terminate_infobase_session"),
    group("bases", "operations", "Операции Диспетчера", "list_operation_types list_operation_inputs "
          "list_infobase_operations get_operation_status",
          "queue_infobase_operation queue_infobase_batch import_infobase_backup control_infobase_operation"),
    group("bases", "schedules", "Расписания Диспетчера", "list_dispatcher_schedules",
          "save_dispatcher_schedule change_dispatcher_schedule"),
    group("bases", "settings", "Настройки базы и публикация", "get_infobase_settings",
          "set_infobase_settings set_infobase_publication"),
    group("bases", "bindings", "Сценарии обслуживания", "get_infobase_script_bindings get_operation_script_log"),
    group("bases", "designer", "Агент Конфигуратора", "agent_env_info agent_status agent_list agent_help "
          "agent_files cluster_diagnose", "agent_start agent_stop infobase_connect infobase_disconnect"),
    group("bases", "command", "Произвольные команды агента", write="agent_command"),
    group("common", "registry", "Весь реестр баз и группы", "list_registered_infobases list_registry_groups",
          "register_infobase manage_registry_groups"),
    group("common", "storage", "Хранилища архивов", "list_archive_storages get_archive_sftp_fingerprint",
          "save_archive_storage remove_archive_storage check_archive_storage"),
    group("common", "publication", "Сценарии перезапуска публикаций", "get_publication_restart_script",
          "set_publication_restart_script"),
    group("common", "dispatcher", "Настройки и профили", "get_dispatcher_settings",
          "set_dispatcher_settings set_dispatcher_backup_policy set_dispatcher_update_policy manage_dispatcher_profile"),
    group("common", "techlog", "Технологический журнал", "techlog_status techlog_read techlog_analyze",
          "techlog_start techlog_stop techlog_cleanup"),
    group("common", "cluster", "Базы и процессы кластеров", "list_cluster_infobases list_cluster_working_processes list_cluster_sessions list_cluster_licenses get_cluster_infobase_settings",
          "turn_off_cluster_working_process"),
    group("common", "agent", "Службы агента 1С", "manage_1c_agent_service", "manage_1c_agent_service"),
    group("windows", "diagnostics", "Профиль и диагностика", "os_capabilities os_status os_events"),
    group("windows", "v8unpack", "v8unpack · Файлы 1С без платформы", "v8unpack_info v8unpack_list",
          "v8unpack_unpack v8unpack_pack v8unpack_parse v8unpack_build v8unpack_inflate v8unpack_deflate "
          "v8unpack_extract v8unpack_compile v8unpack_index v8unpack_batch v8unpack_listfile v8unpack_products "
          "v8unpack_status v8unpack_stop"),
    group("windows", "files", "Файлы и передача", "os_file_list os_file_find os_file_stat os_file_read "
          "os_download_begin os_download_chunk os_transfer_status", "os_file_mkdir os_file_copy os_file_move "
          "os_file_delete os_upload_begin os_upload_chunk os_upload_commit os_transfer_cancel"),
    group("windows", "services", "Службы Windows", "os_service", "os_service"),
    group("windows", "scripts", "Сценарии PowerShell", "os_script_list os_script_get os_script_validate os_script_status",
          "os_script_save os_script_delete os_script_run os_script_stop"),
    group("windows", "processes", "Процессы и команды профиля", "os_process_list os_process_status os_process_wait "
          "os_process_output", "os_process_start os_process_stop os_process_stdin"),
    group("windows", "program", "Запуск любых программ", write="os_program_start"),
]

RULES = {(g["scope"], g["key"] + "." + mode): names
         for g in GROUPS for mode in ("read", "write") if (names := g[mode])}
MEMBERSHIP = {}
for (scope, key), names in RULES.items():
    for name in names:
        MEMBERSHIP.setdefault(name, {}).setdefault(scope, set()).add(key)

SERVICES = {"os_service": ("status", "start", "stop", "restart"),
            "manage_1c_agent_service": ("list", "status", "start", "stop", "restart")}


def service_title(name, base_id):
    # Cluster settings can be read through either the common or per-base permission.
    groups = [g for g in GROUPS if name in g["read"] or name in g["write"]]
    if not groups:
        return "Другие инструменты"
    preferred = "bases" if base_id else "common"
    return next((g["title"] for g in groups if g["scope"] == preferred), groups[0]["title"])


def mode_of(action):
    return "read" if action in ("list", "status") else "write"


def actions(name, permissions, policy=None):
    (scope, keys), = MEMBERSHIP[name].items()
    allowed = {key.split(".")[1] for key in keys.intersection(permissions[scope])}
    return [action for action in SERVICES[name] if mode_of(action) in allowed
            and (name != "os_service" or policy is None or any(action in a for a in policy["services"].values()))]


def service_schema(entry, access, policy=None):
    name = entry["name"]
    permissions = access.get("permissions")
    if name not in SERVICES or permissions is None:
        return entry
    entry = deepcopy(entry)
    allowed = actions(name, permissions, policy)
    schema = entry["inputSchema"]
    action = schema["properties"]["action"]
    action["enum"] = allowed
    if "default" in action and action["default"] not in allowed:
        del action["default"]
        schema["required"].append("action")
    write = any(mode_of(value) == "write" for value in allowed)
    entry["annotations"].update(readOnlyHint=not write, destructiveHint=write)
    if not write:
        schema["properties"].pop("confirm", None)
    return entry


def common_allowed(access, name):
    if access.get("super_access"):
        return True
    permissions = access.get("permissions")
    return (permissions is not None and name in access["tools"]
            and bool(MEMBERSHIP.get(name, {}).get("common", set()).intersection(permissions["common"])))


def scoped(access, name, *, by_base=False):
    """Filter before checking legacy rights, including indirect job/schedule targets."""
    permissions = access.get("permissions")
    if permissions is None:
        return access
    scopes = MEMBERSHIP.get(name, {})
    if not by_base and any(keys.intersection(permissions[scope]) for scope, keys in scopes.items() if scope != "bases"):
        return access
    keys = scopes.get("bases")
    if not keys:
        return None
    grants = {k: v for k, v in access["grants"].items() if keys.intersection(permissions["bases"].get(k, ()))}
    return dict(access, grants=grants) if grants else None


def require(access, name, args=None):
    by_base = isinstance(args, dict) and "base_id" in args and "bases" in MEMBERSHIP.get(name, {})
    filtered = scoped(access, name, by_base=by_base)
    if filtered is None:
        raise Denied("Группа инструментов не разрешена токену.")
    if name in SERVICES and access.get("permissions") is not None and isinstance(args, dict):
        if args.get("action", "status") not in actions(name, access["permissions"]):
            raise Denied("Токену не предоставлено право на это действие со службой.")
    return filtered


def expand(permissions, kinds, catalog, windows):
    """Validate all selections, derive minimum legacy rights and snapshot tool names."""
    if not isinstance(permissions, dict) or permissions.keys() - {"bases", "common", "windows"}:
        raise ValueError("Проверьте разделы прав MCP.")
    grants, tools = {}, set()
    normalized = dict(bases={}, common=[], windows=[]) | permissions
    bases = normalized["bases"]
    if not isinstance(bases, dict) or len(bases) > 500 or bases.keys() - kinds.keys():
        raise ValueError("Проверьте список баз MCP.")
    entries = {item["name"]: item for item in catalog}

    def add(scope, keys, base=None):
        if (not isinstance(keys, list) or not all(isinstance(k, str) for k in keys)
                or len(set(keys)) != len(keys) or (base is not None and not keys)):
            raise ValueError("Проверьте список прав MCP.")
        for key in keys:
            names = RULES.get((scope, key), ())
            if scope == "windows":
                names = windows.get(key, ())
            if base is not None:
                names = [n for n in names if not entries[n]["kinds"] or kinds[base] in entries[n]["kinds"]]
                for n in names:
                    grants.setdefault(base, set()).update(entries[n]["base_rights"][0])
            if not names:
                raise ValueError("Право недоступно для выбранной базы, раздела или профиля ОС.")
            tools.update(names)

    for base, keys in bases.items():
        add("bases", keys, base)
    add("common", normalized["common"])
    add("windows", normalized["windows"])
    if not tools:
        raise ValueError("Выберите хотя бы одно право MCP.")
    return normalized, {k: sorted(v) for k, v in grants.items()}, sorted(tools)
