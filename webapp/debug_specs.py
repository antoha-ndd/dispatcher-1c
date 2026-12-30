"""Dispatcher debugger tool catalog and grants."""
TYPES = "Client ManagedClient WebClient ComConnector Server ServerEmulation WebService HttpService OData Job JobFileMode".split()
TEXT = dict(type="string", minLength=1, maxLength=400)
ID = dict(TEXT, pattern="[a-f0-9]{32}")
NUM = dict(type="integer", minimum=1, maximum=2147483647)
FLAG = dict(type="boolean")
THREAD = dict(thread_id=NUM)
FRAME = dict(THREAD, frame_id=dict(NUM, minimum=0))
POINT = dict(path=TEXT, line=NUM)
CODE = dict(TEXT, maxLength=4096)
TAGS = dict(type="array", items=dict(TEXT, enum=TYPES), maxItems=len(TYPES))
WAIT = dict(NUM, maximum=25)
SPECS = {}
GROUPS = {
    "read": "Состояние отладки", "control": "Управление отладкой",
    "inspect": "Код, стек и переменные", "evaluate": "Выражения и условия",
    "modify": "Изменение переменных", "admin": "Режим отладки кластера",
}


def spec(action, group, title, fields=None, required="", *, session=True, write=None):
    fields = dict(fields or {})
    required = required.split()
    if group != "admin":
        fields["base_id"] = ID
        required.append("base_id")
    if session:
        fields["session_id"] = ID
        required.append("session_id")
    if write is None:
        write = group not in ("read", "inspect")
    if write:
        fields["confirm"] = dict(FLAG, const=True)
        required.append("confirm")
    SPECS["debug_" + action] = (group, title, fields, required, write)


spec("status", "read", "Состояние отладки и собственный сеанс.", session=False)
spec("diagnose", "read", "Проверить платформу, адаптер и доступность сервера отладки.", session=False)
spec("start", "control", "Проверить и выгрузить конфигурацию, открыть отладчик тестовой базы.", session=False)
spec("stop", "control", "Продолжить выполнение и закрыть отладчик.")
spec("targets", "read", "Получить предметы отладки и подключённые потоки.")
spec("attach", "control", "Подключить выбранный предмет.", dict(target_id=TEXT), "target_id")
spec("detach", "control", "Возобновить и отключить предмет.", dict(target_id=TEXT), "target_id")
spec("auto_attach", "control", "Подключать новые предметы выбранных типов. Пустой список отключает.", dict(types=TAGS), "types")
spec("client", "control", "Открыть тонкий клиент на рабочем столе с разрешённым параметром запуска.")
spec("breakpoint_set", "control", "Установить точку. Для условия требуется также debug_evaluate.", dict(POINT, condition=CODE), "path line")
spec("breakpoint_list", "read", "Список своих точек без текста условий.")
spec("breakpoint_remove", "control", "Удалить точку по модулю и строке.", POINT, "path line")
spec("breakpoint_clear", "control", "Удалить свои точки во всех модулях.")
spec("break_on_error", "control", "Останавливаться при ошибке с необязательным фильтром текста.", dict(enabled=FLAG, text=TEXT), "enabled")
spec("wait", "read", "Ждать остановки до 25 секунд.", dict(timeout=WAIT))
spec("pause", "control", "Остановиться на следующем операторе сеанса отладки.")
for key, title in (("continue", "Продолжить"), ("step_into", "Шаг с заходом"), ("step_over", "Шаг с обходом"), ("step_out", "Выйти из процедуры")):
    spec(key, "control", title + ". При нескольких остановках укажите thread_id.", THREAD)
spec("stack", "inspect", "Получить стек вызовов.", THREAD)
spec("variables", "inspect", "Локальные переменные кадра.", FRAME)
spec("expand", "inspect", "Раскрыть свойства по variablesReference.", dict(reference=NUM, offset=dict(NUM, minimum=0)), "reference")
spec("evaluate", "evaluate", "Вычислить выражение в кадре. Возможны изменения данных.", dict(FRAME, expression=CODE), "expression")
spec("set_variable", "modify", "Присвоить переменной результат выражения. Требуется также debug_evaluate.",
     dict(reference=NUM, name=TEXT, value=CODE), "reference name value")
spec("modules", "inspect", "Модули текущей выгрузки.", dict(search=TEXT, offset=dict(NUM, minimum=0)))
spec("source", "inspect", "Исходный код вокруг строки или выбранного кадра.", dict(FRAME, **POINT))
spec("snapshot", "inspect", "Получить и сохранить снимок остановки до конца сеанса.", dict(FRAME, snapshot_id=ID))
spec("scenario", "control", "Запустить клиент, дождаться точки, сравнить переменную и продолжить. Требуется debug_inspect.",
     dict(POINT, wait_only=dict(FLAG, description="Ожидать внешний запуск вместо открытия тонкого клиента."), variable=TEXT, expected=dict(TEXT, minLength=0), timeout=WAIT), "path line variable expected")
spec("server_status", "admin", "Режим отладки локальной службы агента.", dict(service=TEXT), "service", session=False, write=False)
spec("server_mode", "admin", "Изменить HTTP-отладку с перезапуском всей службы.", dict(service=TEXT, enabled=FLAG, restart= dict(FLAG, const=True)), "service enabled restart", session=False)


def groups():
    for key, title in GROUPS.items():
        names = [" ".join(n for n, s in SPECS.items() if s[0] == key and s[-1] == write) for write in (False, True)]
        yield ("common" if key == "admin" else "bases", "debug_" + key, "Отладка · " + title, *names)
