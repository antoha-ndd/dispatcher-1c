"""One operation catalogue shared by the console, scheduler and workers."""
import publications

ACTIONS = [
    ("update_latest", "Обновить"),
    ("check", "Проверка настроек базы"), ("find", "Поиск локальных обновлений"),
    ("backup", "Резервная копия базы"), ("backup_zip", "Архив базы в ZIP"),
    ("send_archives", "Отправить архивы"),
    ("export_cf", "Выгрузка конфигурации в CF"), ("update", "Обновление из CFU или CF"),
    ("restore", "Восстановление из DT"),
    ("inspect", "Версия конфигурации и расширения"),
    ("sql_backup", "Резервная копия средствами СУБД"),
    ("vss_backup", "Снимок файловой базы через VSS"),
    ("auto_update", "Применить подходящий релиз из каталога"),
    ("update_chain", "Обновить по цепочке доступных релизов"),
    ("plan_update", "Показать маршрут обновления"),
    ("download_updates", "Скачать обновления конфигурации из ИТС"),
    ("download_test", "Зарегистрировать ознакомительные поставки"),
    ("update_repository", "Обновить из хранилища конфигурации"),
    ("update_rib", "Применить изменение конфигурации узла РИБ"),
    ("load_cf", "Загрузить полный CF с заменой конфигурации"),
    ("check_support", "Проверить поддержку конфигурации"),
    ("restore_support", "Восстановить полную поддержку"),
    ("compare_config", "Сравнить основную конфигурацию с конфигурацией БД"),
    ("commit_config", "Применить подготовленную конфигурацию БД"),
    ("verify_db", "Тестирование ИБ"),
    ("reindex_db", "Реиндексация ИБ"),
    ("repair_db", "Тестирование и исправление ИБ"),
    ("maintain_patches", "Обслужить исправления EF"),
    ("refresh_extensions", "Обновить расширения из карточки"),
    ("apply_patch", "Установить исправление EF из CFE"),
    ("revoke_patch", "Удалить выбранное исправление EF"),
    ("import_backup", "Подключить внешнюю копию DT"),
    ("legacy_zip","Архив файловой базы 7.7 в ZIP"),
    *publications.ACTIONS,
]
LABELS = dict(ACTIONS)
LABELS.update(verify_archive="Повторная проверка копии",restore_database_new="Восстановление в новую БД")
LABELS["launch"] = "Открытие базы в клиенте"
LABELS["download_archive"] = "Скачивание из внешнего хранилища"
PATCH_ACTIONS = ("apply_patch","revoke_patch")
FULL_CF_ACTIONS = ("load_cf","restore_support")
FILE_PACKAGE_ACTIONS = ("update",*FULL_CF_ACTIONS,*PATCH_ACTIONS)
SCHEDULE_ACTIONS = {
    "backup": "Резервное копирование",
    "send_archives": "Отправка во внешнее хранилище",
    "reindex_db": "Индексирование",
    "repair_db": "Тестирование и исправление",
    "update_latest": "Обновление",
}
REQUEUE_ACTIONS = (*SCHEDULE_ACTIONS,"check","inspect","find","backup_zip","export_cf","auto_update","update_chain",
                   "plan_update","verify_db","check_support","download_updates","download_test","maintain_patches","refresh_extensions",
                   "sql_backup","vss_backup","legacy_zip")
RESTORE_NEW = ("restore_new","Восстановить из DT в новые файловые базы")
BATCH_OPTIONS = {
    "send_archives": {"storage_id","archive_mode"},
    "update": {"package_id","prebackup_id"}, "load_cf": {"package_id"},
    "restore_support": {"package_id"}, "apply_patch": {"package_id"},
    "revoke_patch": {"package_id","extension"}, "commit_config": {"prebackup_id"},
    "restore": {"artifact_id"}, "restore_new": {"artifact_id","name","connection"}, "import_backup": {"path"},
}
BASE_ACTION_KINDS = {"legacy_zip":("legacy",),"vss_backup":("file",),"sql_backup":("server",),
                     "send_archives":("file","server","legacy")}
RETENTION = ("retain_count","retain_weeks","retain_months","retain_quarters","retain_years")
UPDATE_ACTIONS = ("update_latest","update","auto_update","update_chain","update_repository","update_rib","load_cf","commit_config")
PACKAGE_CHECK_ACTIONS = (*UPDATE_ACTIONS,"restore_support",*PATCH_ACTIONS,"plan_update","maintain_patches","refresh_extensions")
CONFIG_RESET_ACTIONS = ("update","load_cf","update_repository")
MUTATIONS = ("restore","restore_support",*UPDATE_ACTIONS,*PATCH_ACTIONS,"maintain_patches","refresh_extensions","reindex_db","repair_db")
CONFIRMED_ACTIONS = (*MUTATIONS,*publications.CHANGES)

NO_SESSION_CHANGES = frozenset({
    "verify_archive", "restore_database_new",
    "launch", "import_backup", "send_archives", "download_archive", "check",
    "inspect", "publication_check", "find", "plan_update", "download_updates", "download_test",
    "check_support", "compare_config",
})
RETRYABLE = frozenset({
    "send_archives", "find", "plan_update", "inspect", "check", "verify_db",
    "download_updates", "download_test", "backup", "backup_zip", "export_cf",
    "check_support", "compare_config",
})


def session_policy(action):
    if action in NO_SESSION_CHANGES or action in ("sql_backup", "legacy_zip", "restore_new"):
        return "none"
    return "backup_method" if action=="backup" else "maintenance"


def catalog():
    return [dict(id=k, label=v, package=k in FILE_PACKAGE_ACTIONS, batch=True,
                 kinds=BASE_ACTION_KINDS.get(k, ("file","server")),
                 mutation=k in CONFIRMED_ACTIONS or k=="restore_new",
                 advanced=k in UPDATE_ACTIONS or k=="plan_update",
                 schedulable=k in SCHEDULE_ACTIONS, group_schedulable=k in SCHEDULE_ACTIONS,
                 schedule_label=SCHEDULE_ACTIONS.get(k), retryable=k in RETRYABLE,
                 session_policy=session_policy(k)) for k,v in (*ACTIONS, RESTORE_NEW)]
