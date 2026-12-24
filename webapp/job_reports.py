"""Structured diagnostics and live text for journal operations."""
import codecs
from contextlib import contextmanager
from datetime import datetime
from html import escape
import json
import sys
import threading
import time
from time import perf_counter
from uuid import uuid4
import job_control
import work_cleanup


_lock = threading.Lock()
_text_ready = threading.Condition()


def timestamp():
    return datetime.now().astimezone().isoformat(timespec="milliseconds")


def server_times(rows, *fields):
    """Localize timestamps at the offset that applied on the server at each event."""
    for row in rows:
        for field in fields:
            value = row.get(field)
            if value:
                try:
                    row[field] = datetime.fromisoformat(value).astimezone().isoformat()
                except (ValueError, OverflowError, OSError):
                    # Preserve unreadable historical values.
                    continue


def log(folder, text, *, source="Диспетчер", level="ИНФО"):
    now = timestamp()
    lines = "".join(f"{now}  [{level}] [{source}] {line}\n" for line in str(text).splitlines() if line.strip())
    if not lines:
        return
    try:
        with _text_ready, (folder / "operation.txt").open("ab") as stream:
            stream.write(lines.encode("utf-8"))
            stream.flush()
            _text_ready.notify_all()
    except OSError as exc:
        print(f"Не удалось записать текст журнала: {exc}", file=sys.stderr)


def read_log(folder):
    with _text_ready:
        try:
            return (folder / "operation.txt").read_text(encoding="utf-8", errors="replace")
        except FileNotFoundError:
            return ""


def log_chunk(folder, offset):
    with _text_ready:
        try:
            with (folder / "operation.txt").open("rb") as stream:
                first = 0 if stream.seek(0, 2) < offset else offset
                stream.seek(first)
                data = stream.read(65536)
        except FileNotFoundError:
            return offset, "", False
        decoder = codecs.getincrementaldecoder("utf-8")(errors="replace")
        text = decoder.decode(data)
        return first + len(data) - len(decoder.getstate()[0]), text, first != offset


def wait_for_log(timeout):
    with _text_ready:
        _text_ready.wait(timeout)


def event(folder, kind, **data):
    line = json.dumps(dict(kind=kind, at=timestamp(), **data), ensure_ascii=False)
    try:
        with _lock, (folder / "progress.jsonl").open("a", encoding="utf-8") as stream:
            stream.write(line + "\n")
    except OSError as exc:
        print(f"Не удалось записать этап операции: {exc}", file=sys.stderr)


@contextmanager
def step(folder, title, *, method="", code="", step_id=None, **details):
    step_id = step_id or uuid4().hex
    result = {}
    start = perf_counter()
    event(folder, "step", id=step_id, title=title, method=method, code=code, **details)
    source = method or "Диспетчер"
    attempt = f" · попытка {details['attempt']}" if "attempt" in details else ""
    log(folder, title + attempt, source=source, level="НАЧАЛО")
    try:
        yield result
    except job_control.Interrupted as exc:
        result.update(status="interrupted",output=str(exc))
        raise
    except Exception as exc:
        result.setdefault("status", "error")
        result["error_type"] = type(exc).__name__
        raise
    finally:
        result.setdefault("status", "success")
        output_logged = result.pop("output_logged", False)
        seconds = round(perf_counter()-start, 3)
        event(folder, "step_end", id=step_id, duration_seconds=seconds, **result)
        level = {"success": "ГОТОВО", "delivered": "ГОТОВО", "error": "ОШИБКА",
                 "fallback": "РЕЗЕРВ", "interrupted": "ПРЕРВАНО", "warning": "ВНИМАНИЕ"}.get(result["status"], "ИНФО")
        outcome = [f"{title}{attempt} · {seconds:.3f} с"]
        if "exit_code" in result:
            outcome.append(f"код процесса {result['exit_code']}")
        if "platform_result" in result:
            outcome.append(f"результат платформы {result['platform_result']}")
        if "error_type" in result:
            outcome.append(result["error_type"])
        log(folder, " · ".join(outcome), source=source, level=level)
        if result.get("output") and not output_logged:
            log(folder, result["output"], source=source, level=level)


def elapsed(start, end):
    if not start or not end:
        return None
    start_time = datetime.fromisoformat(start).astimezone()
    end_time = datetime.fromisoformat(end).astimezone()
    return max(0, round((end_time-start_time).total_seconds(), 3))


def write_bsp_monitor(folder, monitor):
    temporary = folder / "bsp-monitor.partial"
    try:
        with _lock:
            try:
                temporary.write_text(json.dumps(monitor, ensure_ascii=False), encoding="utf-8")
                temporary.replace(folder / "bsp-monitor.json")
            finally:
                work_cleanup.unlink_temporary(temporary)
    except OSError as exc:
        print(f"Не удалось сохранить состояние монитора БСП: {exc}", file=sys.stderr)


def read_bsp_monitor(folder, status):
    try:
        with _lock:
            monitor = json.loads((folder / "bsp-monitor.json").read_text(encoding="utf-8"))
        state = monitor["state"]
        if monitor["live"]:
            max_age = 150 if state == "verifying" else 60
            last_check = datetime.fromisoformat(monitor["checked_at"]).timestamp()
            synchronous = monitor["mode"] in ("client", "com")
            if time.time() - last_check > max_age or (status == "interrupted" and synchronous):
                monitor.update(state="stale", live=False)
    except (KeyError, OSError, TypeError, ValueError):
        return None
    return monitor


def progress(folder, job, delivery_attempt=None):
    context, facts, stages = {}, {}, {}
    started = finished = None
    path = folder / "progress.jsonl"
    with _lock:
        try:
            lines = path.read_text(encoding="utf-8", errors="replace").splitlines()
        except FileNotFoundError:
            lines = []
    for line in lines:
        try:
            record = json.loads(line)
        except json.JSONDecodeError:
            continue
        kind, at = record.pop("kind"), record.pop("at")
        if kind == "start":
            started, context = at, record
        elif kind == "platform":
            context["platform"] = record["platform"]
        elif kind == "finish":
            finished = at
        elif kind == "facts":
            facts.update(record)
        elif kind == "step":
            stages[record["id"]] = dict(**record, started=at, status="running")
        elif kind == "step_end" and record["id"] in stages:
            stages[record["id"]].update(record, finished=at)
    active = job["status"] in ("queued", "running")
    finished = None if active else finished or job["finished"]
    if not active:
        for stage in stages.values():
            delivering = stage["code"] == "delivery" and stage.get("attempt") == delivery_attempt
            if stage["status"] == "running" and not delivering:
                stage["status"] = "interrupted"
    monitor = read_bsp_monitor(folder, job["status"])
    if monitor and monitor["step_id"] in stages:
        stages[monitor["step_id"]]["bsp_monitor"] = monitor
    queue_seconds = None if context.get("trigger") == "import" else elapsed(job["created"], started)
    return dict(context=context, facts=facts, steps=list(stages.values()),
                timing=dict(started=started, finished=finished,
                            queue_seconds=queue_seconds,
                            duration_seconds=elapsed(started, finished)))


STATUSES = {
    "queued": ("В очереди", "wait"), "pending": ("В очереди", "wait"),
    "running": ("Выполняется", "busy"), "sending": ("Передаётся", "busy"),
    "success": ("Готово", "ok"), "delivered": ("Доставлено", "ok"),
    "warning": ("С предупреждением", "wait"), "fallback": ("Резервный способ", "wait"),
    "error": ("Ошибка", "fail"), "interrupted": ("Прервано", "fail"),
    "reviewed": ("Проверено", ""), "cancelled": ("Отменено", ""), "expired": ("Удалено по сроку хранения", ""),
}
BASE_KINDS = {"file": "Файловая 1С 8", "server": "Серверная 1С 8", "legacy": "Файловая 1С 7.7", "web": "Веб-публикация"}
TRIGGERS = {"manual": "Ручной запуск", "batch": "Групповой запуск", "schedule": "Расписание",
            "group_schedule": "Групповое расписание", "retry": "Повтор операции",
            "chain": "Шаг цепочки обновлений", "import": "Подключение внешней копии"}
FACTS = {
    "dt_bytes": "Размер выгрузки DT, байт", "dt_zip_bytes": "Размер ZIP, байт",
    "dt_change": "Изменение размера после сжатия DT",
    "configuration": "Конфигурация", "applied_version": "Версия конфигурации БД",
    "configuration_error": "Чтение метаданных конфигурации",
    "main_version": "Версия основной конфигурации",
    "source_version": "Версия БД до перехода", "target_version": "Целевой релиз",
    "its_target": "Целевой релиз по данным ИТС",
    "its_route": "Маршрут по данным ИТС",
    "verified_version": "Подтверждённая версия БД после перехода",
    "bsp_applied_version": "Версия, проверенная при обновлении БСП",
    "bsp_handler_result": "Результат обработчиков БСП", "bsp_confirmation": "Подтверждение получения обновления",
    "package": "Пакет обновления", "package_kind": "Формат пакета", "supplier": "Поставщик",
    "input_file": "Входной файл", "input_sha256": "SHA-256 входного файла",
    "archive_storage": "Внешнее хранилище", "archive_source": "База-источник",
    "archive_file": "Файл копии", "archive_size": "Размер архива, байт",
    "archive_sha256": "SHA-256 архива", "archive_verification": "Проверка архива",
    "prebackup_sha256": "SHA-256 выбранной копии перед обновлением",
    "max_version": "Предел версии", "extension": "Расширение или исправление",
    "catalog_count": "Пакетов в области поиска", "product_count": "Пакетов для конфигурации",
    "eligible_count": "Пакетов после отбора", "compatible_count": "Допустимых переходов",
    "route": "Маршрут обновления", "skipped_update_transitions": "Ранее отклонённые переходы",
    "registered_count": "Зарегистрировано поставок",
    "extensions_count": "Расширений в базе", "rollback": "Автоматический откат",
    "update_mode": "Применение конфигурации БД", "session_policy": "Работа с сеансами",
    "integrity_before": "Проверка базы до обновления", "integrity_after": "Проверка базы после обновления",
    "rollback_policy": "Откат при ошибке",
}


def badge(status):
    label, style = STATUSES.get(status, (status, ""))
    return f'<span class="badge {style}">{escape(label or "—")}</span>'


def formatted_time(value):
    if not value:
        return ""
    parsed = datetime.fromisoformat(value).astimezone()
    offset = parsed.strftime("%z")
    return parsed.strftime("%d.%m.%Y %H:%M:%S") + (f" UTC{offset[:3]}:{offset[3:]}" if offset else "")


def duration(seconds):
    if seconds is None:
        return ""
    if seconds < 1:
        return f"{round(seconds*1000)} мс"
    minutes, seconds = divmod(int(seconds), 60)
    return f"{minutes} мин {seconds:02} с" if minutes else f"{seconds} с"


def sql_backup_fields(facts):
    def size(value):
        for power, unit in ((3,"ГиБ"), (2,"МиБ"), (1,"КиБ")):
            if abs(value) >= 1024**power:
                return f"{value / 1024**power:.2f} {unit}".replace(".", ",")
        return f"{value} байт"

    if "sql_bak_bytes" not in facts:
        return
    if "sql_compressed" in facts:
        yield "Сжатие SQL Server", "включено" if facts["sql_compressed"] else "выключено"
        yield "Объём копии до сжатия", size(facts["sql_backup_bytes"])
        if facts["sql_stored_bytes"] != facts["sql_bak_bytes"]:
            yield "Объём данных в BAK", size(facts["sql_stored_bytes"])
        yield "Коэффициент сжатия", f'{facts["sql_compression_ratio"]:.2f}×'.replace(".", ",")
        percent = f'{facts["sql_saved_percent"]:.2f}'.replace(".", ",")
        yield "Экономия", f'{size(facts["sql_saved_bytes"])} ({percent} %)'
    else:
        yield "Сжатие SQL Server", "нет данных из заголовка BAK"
    yield "Размер файла BAK", size(facts["sql_bak_bytes"])
    yield "Проверка копии", facts["sql_verification"]


def fields(items):
    rows = "".join(f"<div><dt>{escape(label)}</dt><dd>{escape(str(value))}</dd></div>"
                   for label, value in items if value is not None and value != "")
    return f'<dl class="report-fields">{rows}</dl>' if rows else ""


def section(title, content):
    return f'<section class="report-block"><h3>{title}</h3>{content}</section>' if content else ""


BSP_APPLICATION = {
    "unverified": "Прикладной результат не подтверждён",
    "unavailable": "Штатная проверка БСП недоступна",
    "pending": "По данным БСП требуется обновление ИБ",
    "deferred_pending": "Оперативное обновление подтверждено, отложенные обработчики ещё не завершены",
    "deferred_unknown": "Оперативное обновление подтверждено. Статус отложенных обработчиков недоступен",
    "confirmed": "БСП подтверждает завершение обновления ИБ и отложенных обработчиков",
}


def bsp_monitor_content(monitor):
    if not monitor:
        return ""
    labels = {
        "starting": "Процесс запущен", "observing": "Ожидаются изменения в счётчиках процесса",
        "activity": "Зафиксирована активность процесса", "quiet": "Нет наблюдаемой активности процесса",
        "unavailable": "Счётчики процесса недоступны", "stale": "Замеры монитора устарели",
        "verifying": "Процесс завершился, проверяется состояние БСП", "exited": "Процесс завершился",
        "exit_error": "Процесс завершился с ошибкой", "interrupted": "Процесс остановлен по запросу",
        "exit_unknown": "Исход процесса неизвестен",
    }
    cluster = monitor.get("cluster", {})
    counters = monitor.get("client_counters", {})
    cpu = counters.get("cpu_100ns")
    activity = fields((
        ("Состояние процесса", labels[monitor["state"]]),
        ("Результат по данным БСП", BSP_APPLICATION[monitor["application"]["state"]]),
        ("Процесс", "Внешнее соединение COM" if monitor["mode"] == "com" else "Клиент 1С"),
        ("PID", monitor.get("pid")), ("Последняя проверка монитора", formatted_time(monitor["checked_at"])),
        ("Замер счётчиков процесса", formatted_time(monitor.get("client_checked_at"))),
        ("Изменение счётчиков процесса", formatted_time(monitor.get("last_client_activity_at"))),
        ("Последний вывод клиента", formatted_time(monitor.get("last_client_output_at"))),
        ("Без изменений в процессе", duration(monitor.get("quiet_seconds")) if monitor["live"] and monitor["state"] != "verifying" else ""),
        ("Процессорное время", f"{cpu / 10_000_000:.2f} с" if cpu is not None else None),
        ("Операции чтения / записи", f"{counters['read_operations']} / {counters['write_operations']}"
         if "read_operations" in counters else None),
        ("Размер bsp.log, байт", monitor.get("log_bytes")), ("Код выхода процесса", monitor.get("exit_code")),
        ("Данные RAS", "Недоступны" if cluster.get("state") == "unavailable" else None),
        ("Замер RAS", formatted_time(cluster.get("checked_at"))),
        ("Изменение рабочих счётчиков сеансов базы", formatted_time(monitor.get("last_cluster_activity_at"))),
        ("Сеансы базы", cluster.get("sessions")), ("Сеансы базы с активным вызовом", cluster.get("busy")),
        ("Сеансы базы с блокировками СУБД", cluster.get("blocked_dbms")),
        ("Сеансы базы с блокировками 1С", cluster.get("blocked_1c")),
    ))
    return f'<div><h4>Мониторинг БСП</h4>{activity}</div>'


def content(report, *, journal=False):
    job, timing, context = (report[key] for key in ("job", "timing", "context"))
    operation = f'<div class="row-meta">{badge(job["status"])}<strong>{escape(job["label"])}</strong></div>'
    summary = f'<p class="report-result">{escape(job["message"])}</p>' if job["message"] else ""
    step = ""
    if "schedule_step" in job:
        step = str(job["schedule_step"] + 1)
        if job.get("schedule_steps"):
            step += f' из {job["schedule_steps"]}'
    metrics = fields((
        ("База", job["base_name"]), ("Тип базы", BASE_KINDS.get(context.get("base_kind"))),
        ("Расположение", context.get("location")), ("Платформа", context.get("platform")),
        ("Способ запуска", TRIGGERS.get(context.get("trigger"))),
        ("Расписание", context.get("schedule")), ("Шаг расписания", step),
        ("Задание создано", formatted_time(job["created"])),
        ("Повтор назначен на", formatted_time(job.get("retry_at"))),
        ("Начало выполнения", formatted_time(timing["started"])),
        ("Завершение", formatted_time(timing["finished"])),
        ("Ожидание в очереди", duration(timing["queue_seconds"])),
        ("Время выполнения", duration(timing["duration_seconds"])),
        ("Идентификатор задания", job["id"]),
    ))
    facts = fields([(label, report["facts"].get(key)) for key, label in FACTS.items()]
                   + list(sql_backup_fields(report["facts"])))

    def job_link(job_id, label):
        job_id = escape(job_id, quote=True)
        action = f' data-cmd="report" data-id="{job_id}"' if journal else ""
        return f'<a href="/api/jobs/{job_id}/report.html"{action}>{escape(label)}</a>'

    related = []
    for key, label in (("parent_id", "Цепочка обновлений"), ("retry_of", "Предыдущая попытка"),
                       ("cancelled_by", "Шаг, остановивший выполнение")):
        if job.get(key):
            related.append(f"<li>{job_link(job[key], label)}</li>")
    for child in report["children"]:
        versions = " → ".join(filter(None, (child["source_version"], child["target_version"])))
        link = job_link(child["id"], versions or child["label"])
        message = f'<p>{escape(child["message"])}</p>' if child["message"] else ""
        related.append(f'<li>{badge(child["status"])} {link}'
                       f' <span class="sub">{formatted_time(child["created"])}</span>{message}'
                       f'{bsp_monitor_content(child.get("bsp_monitor"))}</li>')

    stages = []
    for stage in report["steps"]:
        method = " · ".join(filter(None, (stage["method"], stage["code"])))
        times = " · ".join(filter(None, (formatted_time(stage["started"]), duration(stage.get("duration_seconds")))))
        diagnostics = fields((
            ("Код процесса", stage.get("exit_code")), ("Результат платформы", stage.get("platform_result")),
            ("Попытка", stage.get("attempt")), ("Тип ошибки", stage.get("error_type")),
        ))
        diagnostics += bsp_monitor_content(stage.get("bsp_monitor"))
        if stage.get("output"):
            diagnostics += f'<pre class="log">{escape(stage["output"])}</pre>'
        if diagnostics and stage["status"] != "running":
            key = escape(stage["id"])
            diagnostics = (f'<details data-report-section="{key}"><summary id="step-{key}">'
                           f'Диагностика этапа</summary>{diagnostics}</details>')
        stages.append(f'<li><div class="row-meta">{badge(stage["status"])} <strong>{escape(stage["title"])}</strong></div>'
                      f'<div class="sub">{escape(method)}</div><div class="sub">{escape(times)}</div>{diagnostics}</li>')

    files = []
    for file in report["artifacts"]:
        size = file.get("size_bytes")
        kind = "DT в ZIP" if file.get("kind")=="dt_zip" else file.get("kind", "").upper()
        metadata = " · ".join(filter(None, (kind, f'{size:,} байт'.replace(",", " ") if size is not None else "")))
        label = escape(file["name"])
        if file.get("available", True):
            label = f'<a href="{escape(file["url"])}" download>{label}</a>'
        else:
            metadata = f"{metadata} · Файл недоступен" if metadata else "Файл недоступен"
        files.append(f'<li>{label} <span class="sub">{escape(metadata)}</span></li>')

    deliveries = []
    for item in report["deliveries"]:
        details = fields((("Файл", item.get("file")), ("Назначение", item.get("destination")),
                          ("Поставлена в очередь", formatted_time(item.get("created"))),
                          ("Попыток", item["attempts"]), ("Следующая попытка", formatted_time(item.get("retry_at")))))
        deliveries.append(f'{badge(item["status"])}<p>{escape(item["message"])}</p>{details}')
    log = ""
    if not journal and report["log"]:
        log = section("Текстовый журнал", f'<pre class="log" tabindex="0">{escape(report["log"])}</pre>')
    return (operation + summary + metrics + section("Параметры и результаты", facts) +
            section("Связанные задания", f'<ul class="report-list">{"".join(related)}</ul>' if related else "") +
            section("Этапы выполнения", f'<ol class="report-steps">{"".join(stages)}</ol>' if stages else "") +
            section("Файлы операции", f'<ul class="report-list">{"".join(files)}</ul>' if files else "") +
            section("Доставка второй копии", "".join(deliveries)) + log)


def document(report):
    job = report["job"]
    title = escape(f'{job["label"]} · {job["base_name"]}')
    return ('<!doctype html><html lang="ru"><head><meta charset="utf-8">'
            '<meta name="viewport" content="width=device-width, initial-scale=1">'
            f'<title>{title}</title><link rel="stylesheet" href="/static/style.css"></head>'
            f'<body><main class="report-document"><h1>{title}</h1>{content(report)}</main></body></html>')
