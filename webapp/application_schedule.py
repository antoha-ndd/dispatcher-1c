"""One bounded maintenance window per selected local calendar day."""
from datetime import datetime, timedelta
import json
import re
import shutil
import sqlite3
import sys
import threading
import uuid

import archive_storage
import release_update
from version import VERSION


KEY = "application_schedule"
DEFAULT = dict(enabled=False, time="03:00", days=list(range(7)))


def read(db):
    row = db.execute("SELECT value FROM settings WHERE key=?", (KEY,)).fetchone()
    return json.loads(row[0]) if row else DEFAULT.copy()


def write(db, data):
    db.execute("INSERT OR REPLACE INTO settings(key,value) VALUES (?,?)", (KEY, json.dumps(data)))


def configure(desk, app, data):
    enabled, clock, days = (data.get(key) for key in ("enabled", "time", "days"))
    if type(enabled) is not bool or not isinstance(clock, str) or not re.fullmatch(
            r"(?:[01][0-9]|2[0-3]):[0-5][0-9]", clock):
        raise ValueError("Укажите время обновления в формате ЧЧ:ММ.")
    if (not isinstance(days, list) or not 1 <= len(days) <= 7
            or any(type(day) is not int or not 0 <= day <= 6 for day in days)
            or len(set(days)) != len(days)):
        raise ValueError("Выберите дни недели для проверки обновлений.")
    if enabled:
        if not release_update.portable(app):
            raise ValueError("Автообновление доступно в сборке Windows x64.")
        if desk.service_mode:
            if release_update.managed_service(desk.root):
                release_update.update_task("/Query")
            else:
                release_update.verify_service(app)
    with desk.db() as db:
        db.execute("BEGIN IMMEDIATE")
        old = read(db)
        settings = dict(enabled=enabled, time=clock, days=sorted(days))
        if any(old[key] != value for key, value in settings.items()):
            if old.pop("waiting", None):
                old.update(message="Ожидание отменено при изменении расписания.")
            old.update(settings, revision=uuid.uuid4().hex,
                       since=datetime.now().isoformat(timespec="minutes"))
            write(db, old)
    return dict(message="Расписание обновлений сохранено." if enabled else "Автообновление выключено.")


def window(config, now):
    if not config["enabled"]:
        return None
    hour, minute = map(int, config["time"].split(":"))
    start = now.replace(hour=hour, minute=minute, second=0, microsecond=0)
    if start > now:
        start -= timedelta(days=1)
    key = start.isoformat(timespec="minutes")
    if (start.weekday() in config["days"] and now-start < timedelta(hours=1)
            and key >= config.get("since", "") and config.get("finished") != key):
        return key
    return None


def snapshot(db, root):
    config = read(db)
    if config.get("waiting") and not window(config, datetime.now()):
        config["message"] = "Окно обновления завершилось, пока сервер был занят."
    if config.get("stage"):
        try:
            report = release_update.update_report(root,config["stage"])
            if report:
                config["message"] = ("Установлена версия " + report["version"] + "." if report["ok"]
                                     else "Ошибка установки. " + report["error"])
        except (OSError, ValueError, KeyError, TypeError, AttributeError):
            pass
    return {key: config.get(key) for key in ("enabled", "time", "days", "checked", "message")}


def busy(control, db):
    desk = control.desk
    if (control.active_posts or desk.stopping.is_set()
            or db.execute("SELECT 1 FROM jobs WHERE status IN ('queued','running') LIMIT 1").fetchone()
            or db.execute("SELECT 1 FROM deliveries WHERE status='sending' LIMIT 1").fetchone()
            or archive_storage.active(db)):
        return True
    with desk.server_panel.lock:
        if any(s.process and not s.process.done.is_set() for s in desk.server_panel.sessions.values()):
            return True
    manager = desk.os_management
    with manager.lock:
        if any(not p.done.is_set() for p in manager.processes.values()):
            return True
    with manager.files.lock:
        return bool(manager.files.transfers)


def tick(control, app, clock=datetime.now):
    desk = control.desk
    with desk.db() as db:
        config = read(db)
    slot = window(config, clock())
    if not slot:
        return
    revision = config.get("revision")

    def current(db):
        latest = read(db)
        return latest.get("revision") == revision and window(latest, clock()) == slot

    def record(db, message, *, done=False, stage=None):
        config.pop("waiting", None)
        if message == waiting:
            config["waiting"] = slot
        config.update(message=message, checked=clock().strftime("%d.%m.%Y %H:%M"), stage=stage)
        if done:
            config["finished"] = slot
        write(db, config)

    waiting = "Сервер занят. Установка возможна в течение часа с начала окна."
    unused = None
    try:
        # Never retain the request or database lock during a network operation.
        with control.request_lock, desk.db() as db:
            db.execute("BEGIN IMMEDIATE")
            if not current(db):
                return
            if busy(control, db):
                if config.get("message") != waiting or config.get("waiting") != slot:
                    record(db, waiting)
                return
            record(db, "Проверяем стабильный выпуск на GitHub…")
        msi = desk.service_mode and release_update.managed_service(desk.root)
        release = release_update.latest(VERSION,msi=msi)
        if not release["available"]:
            with desk.db() as db:
                db.execute("BEGIN IMMEDIATE")
                if current(db):
                    record(db, "Новых версий нет. На GitHub опубликована " + release["version"] + ".", done=True)
            return
        if not release_update.portable(app):
            raise ValueError("Для автоматической установки нужна сборка Windows x64.")
        with desk.staging_lock:
            with desk.db() as db:
                db.execute("BEGIN IMMEDIATE")
                if desk.stopping.is_set() or not current(db):
                    return
                record(db, "Загружаем и проверяем версию " + release["version"] + "…")
            package = release_update.stage_release(desk.root, VERSION, release["version"],msi=msi)
        unused = desk.root/"application-updates"/package["id"]
        with control.request_lock, desk.staging_lock, desk.db() as db:
            db.execute("BEGIN IMMEDIATE")
            if not current(db) or desk.stopping.is_set():
                return
            if busy(control, db):
                record(db, waiting)
                return
            release_update.launch_installer(desk.root, package["id"], app, control.server_port,
                                            service=desk.service_mode)
            unused = None
            desk.stopping.set()
            desk.wake.set()
            threading.Thread(target=control.shutdown, daemon=True).start()
            record(db, "Запущена установка версии " + package["version"] + ".", done=True, stage=package["id"])
    except Exception as exc:
        with desk.db() as db:
            db.execute("BEGIN IMMEDIATE")
            if current(db):
                record(db, "Ошибка автообновления. " + str(exc)[:400], done=True)
    finally:
        if unused is not None:
            shutil.rmtree(unused, ignore_errors=True)


def worker(control, app):
    while not control.desk.stopping.is_set():
        try:
            tick(control, app)
        except (OSError, sqlite3.Error, ValueError, KeyError) as exc:
            print(f"Не удалось проверить расписание обновлений: {exc}", file=sys.stderr, flush=True)
        control.desk.stopping.wait(30)
