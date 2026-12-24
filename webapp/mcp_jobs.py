"""MCP operations on 1C jobs and the event log through COM."""
from datetime import datetime
import re
import uuid

import com_bridge
import engine
import maintenance
import mcp_access
import server_profiles


SCHEDULED = "list_infobase_scheduled_jobs"
BACKGROUND = "list_infobase_background_jobs"
EVENT_LOG = "read_infobase_event_log"
UPDATE = "update_infobase_scheduled_job"
RUN = "run_infobase_scheduled_job"
WRITES = {UPDATE, RUN}
RIGHTS = {SCHEDULED: mcp_access.JOB_READ, BACKGROUND: mcp_access.JOB_READ,
          EVENT_LOG: mcp_access.DATA_READ, UPDATE: mcp_access.SCHEDULE_WRITE, RUN: mcp_access.JOB_RUN}
IDENTIFIER = dict(type="string", format="uuid")
LIMIT = dict(type="integer", minimum=1, maximum=100, default=30)
DATE_FIELDS = {"begin_date": "%Y-%m-%d", "end_date": "%Y-%m-%d"}
TIME_FIELDS = {name: "%H:%M:%S" for name in ("begin_time", "end_time", "completion_time")}
NUMERIC_FIELDS = {
    "repeat_days": (0, 366), "repeat_weeks": (0, 53), "repeat_seconds": (0, 86400),
    "pause_seconds": (0, 86400), "completion_interval": (0, 86400),
    "day_in_month": (-31, 31), "weekday_in_month": (-5, 5),
}
ARRAY_FIELDS = {"weekdays": 7, "months": 12}
LEVELS = ("error", "warning", "information", "note")
SCHEDULE = dict(type="object", minProperties=1, additionalProperties=False, properties={
    **{key: {"type": "string", "format": "date"} for key in DATE_FIELDS},
    **{key: dict(type="string", pattern=r"^\d{2}:\d{2}:\d{2}$") for key in TIME_FIELDS},
    **{key: dict(type="integer", minimum=bounds[0], maximum=bounds[1]) for key, bounds in NUMERIC_FIELDS.items()},
    **{key: dict(type="array", uniqueItems=True, maxItems=upper, items=dict(type="integer", minimum=1, maximum=upper))
       for key, upper in ARRAY_FIELDS.items()},
})
SPECS = {
    SCHEDULED: ("Прочитать экземпляры регламентных заданий 1С, метаданные, флаг и расписание, "
                "последнее фоновое задание и кластерный запрет при доступном RAS.",
                dict(name=dict(type="string", maxLength=128,
                               description="Фрагмент имени экземпляра или метаданных."), limit=LIMIT), ()),
    BACKGROUND: ("Прочитать недавние фоновые задания 1С или состояние запуска по его UUID.",
                 dict(scheduled_job_id=IDENTIFIER, background_job_id=IDENTIFIER, limit=LIMIT), ()),
    EVENT_LOG: ("Прочитать события журнала регистрации 1С. Даты в локальном времени сервера 1С "
                "без смещения, формат YYYY-MM-DDTHH:MM:SS. Период до 31 дня.",
                dict(start=dict(type="string"), end=dict(type="string"),
                     event=dict(type="string", maxLength=128, description="Точное имя события платформы или приложения."),
                     level=dict(type="string", enum=list(LEVELS)), limit=LIMIT), ("start", "end")),
    UPDATE: ("Изменить признак использования и/или указанные поля расписания существующего регламентного задания 1С.",
             dict(scheduled_job_id=IDENTIFIER, enabled=dict(type="boolean"), schedule=SCHEDULE), ("scheduled_job_id",)),
    RUN: ("В серверной базе запустить фоновое выполнение метода указанного регламентного задания 1С "
          "от имени пользователя карточки базы. Возвращает UUID фонового задания.",
          dict(scheduled_job_id=IDENTIFIER), ("scheduled_job_id",)),
}
def parse_date(value, pattern, shape):
    if not isinstance(value, str) or not re.fullmatch(shape, value):
        raise ValueError("Проверьте формат даты или времени.")
    return datetime.strptime(value, pattern)


def validate_schedule(values):
    if not isinstance(values, dict) or not values or not values.keys() <= SCHEDULE["properties"].keys():
        raise ValueError("Передайте поддерживаемые поля расписания.")
    for key, value in values.items():
        if key in DATE_FIELDS:
            parse_date(value, DATE_FIELDS[key], r"\d{4}-\d{2}-\d{2}")
        elif key in TIME_FIELDS:
            parse_date(value, TIME_FIELDS[key], r"\d{2}:\d{2}:\d{2}")
        elif key in NUMERIC_FIELDS:
            lower, upper = NUMERIC_FIELDS[key]
            if type(value) is not int or not lower <= value <= upper:
                raise ValueError(f"Недопустимое значение поля {key}.")
        else:
            upper = ARRAY_FIELDS[key]
            if (not isinstance(value, list) or len(value) > upper
                    or any(type(item) is not int or not 1 <= item <= upper for item in value)
                    or len(value) != len(set(value))):
                raise ValueError(f"Проверьте значения поля {key}.")


def options(name, arguments):
    request = {key: value for key, value in arguments.items() if key not in ("base_id", "confirm")}
    if name in WRITES and arguments.get("confirm") is not True:
        raise ValueError("Подтвердите операцию с регламентным заданием.")
    for key in ("scheduled_job_id", "background_job_id"):
        if key in request:
            value = request[key]
            if (not isinstance(value, str)
                    or not re.fullmatch(r"[a-fA-F0-9]{8}(?:-[a-fA-F0-9]{4}){3}-[a-fA-F0-9]{12}", value)
                    or not uuid.UUID(value).int):
                raise ValueError(f"Передайте UUID в поле {key}.")
            request[key] = value.lower()
    if name not in WRITES:
        limit = request.setdefault("limit", 30)
        if type(limit) is not int or not 1 <= limit <= 100:
            raise ValueError("Лимит должен быть целым числом от 1 до 100.")
    if name == SCHEDULED:
        search = request.setdefault("name", "")
        if not isinstance(search, str) or len(search) > 128:
            raise ValueError("Укажите строку поиска длиной до 128 символов.")
    elif name == BACKGROUND and {"scheduled_job_id", "background_job_id"} <= request.keys():
        raise ValueError("Укажите UUID либо регламентного, либо фонового задания.")
    elif name == EVENT_LOG:
        pattern = r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}"
        start, end = (parse_date(request[key], "%Y-%m-%dT%H:%M:%S", pattern) for key in ("start", "end"))
        if start > end or (end - start).total_seconds() > 31 * 86400:
            raise ValueError("Укажите период журнала продолжительностью до 31 дня.")
        if "level" in request and request["level"] not in LEVELS:
            raise ValueError("Неизвестный уровень журнала регистрации.")
        if "event" in request and (not isinstance(request["event"], str) or not 1 <= len(request["event"]) <= 128):
            raise ValueError("Укажите имя события длиной от 1 до 128 символов.")
    elif name == UPDATE:
        if "enabled" not in request and "schedule" not in request:
            raise ValueError("Укажите флаг использования и/или поля расписания.")
        if "enabled" in request and type(request["enabled"]) is not bool:
            raise ValueError("Флаг использования должен быть логическим значением.")
        if "schedule" in request:
            validate_schedule(request["schedule"])
    return request


def cluster_setting(desk, base, platform):
    if base["kind"] == "file":
        return None, None
    try:
        with desk.db() as db:
            access = maintenance.session_ras_access(base, server_profiles.access(db, base))
        cluster, infobase = maintenance.cluster_target(base, platform, access)
        result = maintenance.rac(platform, access, "infobase", "info", cluster, infobase, timeout=6, base=base)
        flag = result[0].get("scheduled-jobs-deny") if len(result) == 1 else None
        if flag in ("on", "off"):
            return flag == "on", None
        return None, "RAS не вернул признак блокировки регламентных заданий."
    except (OSError, ValueError):
        return None, "Не удалось прочитать признак блокировки регламентных заданий через RAS."


def call(desk, access, name, arguments, slots):
    request = options(name, arguments)
    if not slots.acquire(blocking=False):
        raise ValueError("Оба соединения 1С заняты. Повторите вызов после завершения запросов.")
    try:
        with desk.designer.local_operation(arguments["base_id"], access) as base:
            if name == RUN and base["kind"] == "file":
                raise ValueError("Для ручного запуска через COM требуется серверная база 1С.")
            platform = desk.base_platform(base)
            credentials = engine.com_credentials(base)
            if credentials is None:
                raise ValueError("Файл информационной базы 1С не найден.")
            result = com_bridge.call_for_base(base, platform, name, timeout=engine.infobase_com_timeout(base, 45),
                                     **credentials, **request)
            if name == SCHEDULED:
                flag, warning = cluster_setting(desk, base, base["platform"] or platform)
                result["cluster_scheduled_jobs_denied"] = flag
                if warning:
                    result["cluster_warning"] = warning
            return result
    finally:
        slots.release()
