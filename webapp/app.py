"""Web console for local 1C maintenance. Requires Python 3.12+ on Windows."""
import argparse
import base64
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager, nullcontext
from dataclasses import dataclass
from datetime import date, datetime, timezone
import hashlib
import hmac
import json
import os
from pathlib import Path
import re
import secrets
import shutil
import socket
import sqlite3
import stat
import sys
from subprocess import TimeoutExpired
import tempfile
import threading
import time
import uuid
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, quote, urlsplit

import com_bridge
import archive_storage
import engine
import job_control
import job_reports
import mcp_access
import mcp_designer
import mcp_os
import mcp_server
import mcp_tunnel
import releases
import release_update
import registry
import server_profiles
import sql_profiles
import startup
import native_backups
import legacy
import maintenance
import platform_ops
import publications
import update_policy
import windows_service
from version import VERSION


STATIC = Path(__file__).parent / "static"


@dataclass
class UpdateOperation:
    job: dict
    policy: dict
    base: dict
    dump: Path | None = None
    previous_pending: sqlite3.Row | None = None
    started: bool = False
APP_DIR = Path(__file__).resolve().parent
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
LABELS["launch"] = "Открытие базы в клиенте"
PATCH_ACTIONS = ("apply_patch","revoke_patch")
FILE_PACKAGE_ACTIONS = ("update","load_cf",*PATCH_ACTIONS)
SCHEDULE_ACTIONS = {
    "backup": "Резервное копирование",
    "send_archives": "Отправка во внешнее хранилище",
    "reindex_db": "Индексирование",
    "repair_db": "Тестирование и исправление",
    "update_latest": "Обновление",
}
REQUEUE_ACTIONS = (*SCHEDULE_ACTIONS,"check","inspect","find","backup_zip","export_cf","auto_update","update_chain",
                   "plan_update","verify_db","download_updates","download_test","maintain_patches","refresh_extensions",
                   "sql_backup","vss_backup","legacy_zip")
RESTORE_NEW = ("restore_new","Восстановить из DT в новые файловые базы")
BATCH_OPTIONS = {
    "send_archives": {"storage_id","archive_mode"},
    "update": {"package_id","prebackup_id"}, "load_cf": {"package_id"}, "apply_patch": {"package_id"},
    "revoke_patch": {"package_id","extension"}, "commit_config": {"prebackup_id"},
    "restore": {"artifact_id"}, "restore_new": {"artifact_id","name","connection"}, "import_backup": {"path"},
}
BASE_ACTION_KINDS = {"legacy_zip":("legacy",),"vss_backup":("file",),"sql_backup":("server",),
                     "send_archives":("file","server","legacy")}
RETENTION = ("retain_count","retain_weeks","retain_months","retain_quarters","retain_years")
UPDATE_ACTIONS = ("update_latest","update","auto_update","update_chain","update_repository","update_rib","load_cf","commit_config")
PACKAGE_CHECK_ACTIONS = (*UPDATE_ACTIONS,*PATCH_ACTIONS,"plan_update","maintain_patches","refresh_extensions")
CONFIG_RESET_ACTIONS = ("update","load_cf","update_repository")
MUTATIONS = ("restore",*UPDATE_ACTIONS,*PATCH_ACTIONS,"maintain_patches","refresh_extensions","reindex_db","repair_db")
CONFIRMED_ACTIONS = (*MUTATIONS,*publications.CHANGES)
RECOVERY_FILES = ("session-recovery.json", "maxdop-recovery.json", "extension-recovery.json", "publication-recovery.json")
CONFIGURATION_REFRESH_INTERVAL = 3600
CHECK_TIMEOUT = 120
MAX_JOB_WORKERS = 16


def now():
    return datetime.now().astimezone().isoformat(timespec="seconds")


def uid():
    return uuid.uuid4().hex


def clean(value, maximum=2048):
    if not isinstance(value, str) or len(value) > maximum or any(ord(c) < 32 for c in value):
        raise ValueError("Недопустимое значение поля.")
    return value.strip()


def allrows(cursor):
    return [dict(row) for row in cursor]


def browse_paths(data):
    value=clean(data.get("path",""))
    kind=data.get("kind","folder")
    if kind not in ("folder","file"):
        raise ValueError("Неизвестный тип пути.")
    if not value:
        roots=os.listdrives() if hasattr(os,"listdrives") else [Path.cwd().anchor]
        return dict(path="",parent="",entries=[dict(name=root,path=root,directory=True) for root in roots])
    directory=Path(value)
    if (not directory.is_absolute() or value.startswith(("\\\\?\\","\\\\.\\"))
        or ":" in str(directory.relative_to(directory.anchor))):
        raise ValueError("Укажите полный путь к каталогу.")
    if directory.is_file():
        directory=directory.parent
    if not directory.is_dir():
        raise ValueError("Каталог не найден или недоступен.")
    entries=[]
    with os.scandir(directory) as children:
        for item in children:
            is_dir=item.is_dir()
            if is_dir or (kind=="file" and item.is_file()):
                entries.append(dict(name=item.name,path=item.path,directory=is_dir))
    entries.sort(key=lambda item:(not item["directory"],item["name"].casefold()))
    return dict(path=str(directory),parent=str(directory.parent) if directory.parent!=directory else "",entries=entries)


def update_ceiling(base,policy):
    permanent=base["max_version"]
    temporary=policy["max_version"]
    return temporary if temporary and (not permanent or engine.within_limit(temporary,permanent)) else permanent


def update_pause_reason(base,policy,action,args):
    if action not in (*UPDATE_ACTIONS,"apply_patch","maintain_patches","refresh_extensions") and not args.get("prepare"):
        return ""
    if policy["paused"] or (policy["paused_to"] and datetime.now()<datetime.fromisoformat(policy["paused_to"])):
        return "Обновление приостановлено в настройках базы."
    if base["pause_until"] and base["pause_until"]>=date.today().isoformat():
        return "Обновление приостановлено в карточке базы по "+base["pause_until"]+" включительно."
    if policy["deadline"] and datetime.now()>=datetime.fromisoformat(policy["deadline"]):
        return "Достигнуто время остановки обновления."
    return ""


def periods(day):
    month=day.year*12+day.month-1
    return ((day.toordinal()-1)//7,month,month//3,day.year)


def require(db, table, row_id):
    row = db.execute(f"SELECT * FROM {table} WHERE id=?", (clean(row_id, 64),)).fetchone()
    if row is None:
        raise ValueError("Запись больше не доступна. Обновите список.")
    return row


def package_file_present(path):
    try:
        return stat.S_ISREG(path.stat().st_mode)
    except (FileNotFoundError, NotADirectoryError):
        # A disconnected share or drive can also look like a missing file on Windows.
        Path(path.anchor).stat()
        return False


class Desk:
    def __init__(self, root):
        self.root = root.resolve()
        self.root.mkdir(parents=True, exist_ok=True)
        self.database = self.root / "desk.sqlite3"
        self.token = secrets.token_urlsafe(32)
        self.platforms = engine.platforms()
        self.default = engine.default_platform(self.platforms)
        self.wake = threading.Event()
        self.stopping = threading.Event()
        self.delivery_stop = job_control.StopRequest()
        self.service_mode = False
        self.service_port = windows_service.PORT
        self.report_lock = threading.Lock()
        self.stop_lock = threading.Lock()
        self.job_controls = {}
        self.expiry_lock = threading.Lock()
        self.its_registry_lock = threading.Lock()
        self.archive_calendar_day = None
        with self.db() as db:
            db.executescript("""
                CREATE TABLE IF NOT EXISTS bases(id TEXT PRIMARY KEY, name TEXT NOT NULL, kind TEXT,
                    connection TEXT COLLATE NOCASE UNIQUE, platform TEXT, user TEXT, secret BLOB);
                CREATE TABLE IF NOT EXISTS packages(id TEXT PRIMARY KEY, path TEXT COLLATE NOCASE UNIQUE, metadata TEXT);
                CREATE TABLE IF NOT EXISTS jobs(id TEXT PRIMARY KEY,base_id TEXT,base_name TEXT,action TEXT,
                    status TEXT,created TEXT,finished TEXT,message TEXT,args TEXT);
                CREATE TABLE IF NOT EXISTS artifacts(id TEXT PRIMARY KEY,job_id TEXT,base_id TEXT,name TEXT,path TEXT,kind TEXT);
                CREATE INDEX IF NOT EXISTS artifacts_by_job ON artifacts(job_id);
                CREATE INDEX IF NOT EXISTS artifacts_by_base ON artifacts(base_id);
                CREATE TABLE IF NOT EXISTS target_generations(base_id TEXT PRIMARY KEY, generation TEXT NOT NULL);
                CREATE TABLE IF NOT EXISTS artifact_integrity(
                    artifact_id TEXT PRIMARY KEY, generation TEXT NOT NULL, sha256 TEXT NOT NULL, size INTEGER NOT NULL);
                CREATE TABLE IF NOT EXISTS group_schedule_runs(
                    schedule_id TEXT, base_id TEXT, day TEXT, outcome TEXT NOT NULL,
                    PRIMARY KEY(schedule_id,base_id,day));
                CREATE TABLE IF NOT EXISTS configuration_attempts(
                    base_id TEXT PRIMARY KEY, attempted REAL NOT NULL, error TEXT NOT NULL DEFAULT '');
                CREATE TABLE IF NOT EXISTS schedules(id TEXT PRIMARY KEY,base_id TEXT,action TEXT,time TEXT,
                    package_id TEXT, fingerprint TEXT,last_day TEXT,enabled INTEGER);
                CREATE TABLE IF NOT EXISTS settings(key TEXT PRIMARY KEY,value TEXT);
                CREATE TABLE IF NOT EXISTS deliveries(job_id TEXT PRIMARY KEY,path TEXT,destination TEXT,
                    status TEXT,attempts INTEGER,due REAL,created REAL,message TEXT);
                CREATE TABLE IF NOT EXISTS group_schedules(id TEXT PRIMARY KEY, name TEXT NOT NULL, plan TEXT NOT NULL,
                    enabled INTEGER DEFAULT 1, last_day TEXT DEFAULT '');
                CREATE TABLE IF NOT EXISTS patch_ids(base_id TEXT,name TEXT COLLATE NOCASE,ueid TEXT,PRIMARY KEY(base_id,name));
                CREATE TABLE IF NOT EXISTS pending_config(base_id TEXT PRIMARY KEY, applied TEXT NOT NULL, job_id TEXT NOT NULL);
                CREATE TABLE IF NOT EXISTS base_configurations(base_id TEXT PRIMARY KEY,
                    name TEXT NOT NULL DEFAULT '', version TEXT NOT NULL DEFAULT '', checked_at REAL NOT NULL);
                CREATE TABLE IF NOT EXISTS its_registry_releases(
                    config_name TEXT NOT NULL, config_version TEXT NOT NULL, platform TEXT NOT NULL,
                    version TEXT NOT NULL, checked_at TEXT NOT NULL, steps INTEGER,
                    PRIMARY KEY(config_name,config_version,platform));
                CREATE INDEX IF NOT EXISTS job_queue ON jobs(status,created);
                CREATE INDEX IF NOT EXISTS job_by_base ON jobs(base_id);
                CREATE INDEX IF NOT EXISTS job_schedule_order
                    ON jobs(json_extract(args,'$.schedule_run'),json_extract(args,'$.schedule_step'),status)
                    WHERE json_extract(args,'$.schedule_run') IS NOT NULL;
            """)
            if "steps" not in {row[1] for row in db.execute("PRAGMA table_info(its_registry_releases)")}:
                db.execute("ALTER TABLE its_registry_releases ADD COLUMN steps INTEGER")
                db.execute("UPDATE its_registry_releases SET steps=0 WHERE version='' OR version=config_version")
            db.execute("INSERT OR IGNORE INTO settings VALUES ('delivery','')")
            archive_storage.prepare(db)
            publications.prepare(db)
            mcp_access.prepare(db)
            mcp_tunnel.prepare(db)
            db.execute("UPDATE mcp_journal SET finished=?,status='interrupted' WHERE status='running'",
                       (mcp_access.timestamp(),))
            mcp_designer.prepare(db)
            update_policy.prepare(db)
            server_profiles.prepare(db)
            server_profiles.migrate(db)
            update_policy.remove_retired(db)
            db.execute("UPDATE group_schedules SET plan=json_remove(plan,'$.advance') WHERE json_type(plan,'$.advance') IS NOT NULL")
            db.executemany("INSERT OR IGNORE INTO settings VALUES (?,'0')",[(key,) for key in RETENTION])
            db.execute("INSERT OR IGNORE INTO settings VALUES ('job_workers','1')")
            db.execute("CREATE TABLE IF NOT EXISTS expired_files(path TEXT PRIMARY KEY, job_id TEXT)")
            if "origin" not in {r[1] for r in db.execute("PRAGMA table_info(packages)")}:
                db.execute("ALTER TABLE packages ADD COLUMN origin TEXT DEFAULT 'manual'")
                setting=db.execute("SELECT value FROM settings WHERE key='release_source'").fetchone()
                old_source=Path(setting[0] if setting else engine.template_root())
                for item in list(db.execute("SELECT id,path FROM packages")):
                    if Path(item["path"]).is_relative_to(old_source):
                        db.execute("UPDATE packages SET origin='scan' WHERE id=?",(item["id"],))
            if "available" not in {r[1] for r in db.execute("PRAGMA table_info(packages)")}:
                db.execute("ALTER TABLE packages ADD COLUMN available INTEGER NOT NULL DEFAULT 1")
            if "revision" not in {r[1] for r in db.execute("PRAGMA table_info(packages)")}:
                db.execute("ALTER TABLE packages ADD COLUMN revision INTEGER NOT NULL DEFAULT 0")
            columns={r[1] for r in db.execute("PRAGMA table_info(bases)")}
            if "run_bsp" not in columns:
                db.execute("ALTER TABLE bases ADD COLUMN run_bsp INTEGER NOT NULL DEFAULT 0")
            if "force_terminate_sessions" not in columns:
                db.execute("ALTER TABLE bases ADD COLUMN force_terminate_sessions INTEGER NOT NULL DEFAULT 0")
            if db.execute("INSERT OR IGNORE INTO settings VALUES ('maintenance_defaults_v2','1')").rowcount:
                db.execute("UPDATE bases SET run_bsp=1,force_terminate_sessions=1 WHERE kind IN ('file','server')")
            if "update_group" not in columns:
                db.execute("ALTER TABLE bases ADD COLUMN update_group TEXT NOT NULL DEFAULT ''")
            for name in ("max_version","pause_until","after_update_backup"):
                if name not in columns:
                    db.execute(f"ALTER TABLE bases ADD COLUMN {name} "+("INTEGER DEFAULT 0" if name=="after_update_backup" else "TEXT DEFAULT ''"))
            for name in ("sql_kind","sql_host","sql_database","sql_user","sql_share","sql_secret"):
                if name not in columns:
                    db.execute(f"ALTER TABLE bases ADD COLUMN {name} "+("BLOB" if name=="sql_secret" else "TEXT DEFAULT ''"))
            sql_profiles.prepare(db)
            registry.prepare(db)
            db.execute("INSERT OR IGNORE INTO settings VALUES ('release_source',?)", (engine.template_root(),))
            interrupted=[r[0] for r in db.execute("SELECT id FROM jobs WHERE status='running'")]
            db.execute("""UPDATE jobs SET status='cancelled',finished=?,message='Отправка остановлена по запросу.'
                          WHERE status='running' AND action='send_archives' AND json_extract(args,'$.stop_requested')""",(now(),))
            db.execute("""UPDATE jobs SET status='queued',finished=NULL,message='Продолжение отправки после перезапуска.'
                          WHERE status='running' AND action='send_archives'""")
            db.execute("UPDATE jobs SET status='interrupted',finished=?,message=? WHERE status='running'",
                       (now(), "Сервер остановился во время работы. Проверьте состояние базы и завершение процесса 1С."))
            db.execute("UPDATE deliveries SET status='pending' WHERE status='sending'")
            if not db.execute("SELECT 1 FROM settings WHERE key='initial_catalog'").fetchone():
                for package in engine.discover(Path(engine.template_root())):
                    self.save_package(db,package,"scan")
                db.execute("INSERT INTO settings VALUES ('initial_catalog','1')")
        self.designer=mcp_designer.DesignerTools(self)
        self.os_management=mcp_os.OSManager(self)
        self.mcp_tunnel=mcp_tunnel.Tunnel(self)
        self.finish_expiry()
        for job_id in interrupted:
            self.write_report(job_id)

    @contextmanager
    def db(self):
        db = sqlite3.connect(self.database, timeout=30)
        db.row_factory = sqlite3.Row
        try:
            with db:
                yield db
        finally:
            db.close()

    def operation_catalog(self):
        return [dict(id=k,label=v,package=k in FILE_PACKAGE_ACTIONS,batch=True,
                     kinds=BASE_ACTION_KINDS.get(k,("file","server")),
                     mutation=k in CONFIRMED_ACTIONS or k=="restore_new", advanced=k in UPDATE_ACTIONS or k=="plan_update",
                     schedulable=k in SCHEDULE_ACTIONS,group_schedulable=k in SCHEDULE_ACTIONS,
                     schedule_label=SCHEDULE_ACTIONS.get(k))
                for k,v in (*ACTIONS,RESTORE_NEW)]

    def startup_settings(self):
        return dict(service_mode=self.service_mode, autostart=None if self.service_mode else startup.enabled())

    def state(self,*,live=False,include_backups=True):
        with self.db() as db:
            status=dict(
                token=self.token,version=VERSION,
                bases=allrows(db.execute("""SELECT b.id,b.name,kind,connection,b.platform,user,run_bsp,sql_database,sql_profile_id,backup_method,
                                  max_version,pause_until,after_update_backup,force_terminate_sessions,update_group,server_id,p.job_id pending_config,
                                  r.group_id registry_group,
                                  COALESCE(c.name,'') config_name,COALESCE(c.version,'') config_version,
                                  c.checked_at config_checked_at,a.error config_error,
                                  COALESCE(its.version,'') its_release_version,its.checked_at its_release_checked_at,
                                  its.steps its_release_steps,
                                  activity.status active_job_status,
                                  recent.id last_job,recent.status last_status,recent.action last_action,copy.finished last_backup,
                                  transfer.status last_backup_delivery
                                  FROM bases b LEFT JOIN pending_config p ON p.base_id=b.id
                                  JOIN registry_bases r ON r.base_id=b.id
                                  LEFT JOIN registry_groups g ON g.id=r.group_id
                                  LEFT JOIN base_configurations c ON c.base_id=b.id
                                   LEFT JOIN configuration_attempts a ON a.base_id=b.id
                                  LEFT JOIN its_registry_releases its ON its.config_name=c.name
                                    AND its.config_version=c.version AND its.platform=COALESCE(NULLIF(b.platform,''),?)
                                    AND b.kind IN ('file','server')
                                  LEFT JOIN (
                                    SELECT base_id,CASE WHEN MAX(status='running') THEN 'running' ELSE 'queued' END status
                                    FROM jobs WHERE status IN ('queued','running') GROUP BY base_id
                                  ) activity ON activity.base_id=b.id
                                  LEFT JOIN jobs recent ON recent.id=(SELECT j.id FROM jobs j WHERE j.base_id=b.id
                                    ORDER BY j.rowid DESC LIMIT 1)
                                  LEFT JOIN jobs copy ON copy.id=(SELECT j.id FROM jobs j WHERE j.base_id=b.id AND j.status='success'
                                    AND j.action IN ('backup','backup_zip','sql_backup','vss_backup','legacy_zip')
                                    AND EXISTS (SELECT 1 FROM artifacts a WHERE a.job_id=j.id) ORDER BY j.finished DESC LIMIT 1)
                                  LEFT JOIN deliveries transfer ON transfer.job_id=copy.id
                                  ORDER BY g.position IS NULL,g.position,r.position,b.id""",(self.default,))),
                registry_groups=registry.groups(db),
                jobs=allrows(db.execute("""SELECT id,base_id,base_name,action,status,created,finished,message,
                    json_extract(args,'$.stop_requested') stop_requested FROM jobs ORDER BY rowid DESC LIMIT 300""")),
                jobs_total=db.execute("SELECT COUNT(*) FROM jobs").fetchone()[0],
                schedules=allrows(db.execute("SELECT s.*,b.name base_name FROM schedules s JOIN bases b ON b.id=s.base_id ORDER BY time")),
                group_schedules=[{**dict(row),**json.loads(row["plan"])} for row in db.execute("SELECT * FROM group_schedules ORDER BY name")],
                schedule_exceptions=allrows(db.execute("""SELECT r.schedule_id,r.base_id,r.day,r.outcome,b.name base_name
                    FROM group_schedule_runs r JOIN bases b ON b.id=r.base_id
                    WHERE r.outcome IN ('blocked','missed') ORDER BY r.day DESC LIMIT 50""")),
                cloud_problem=bool(db.execute("""SELECT 1 FROM deliveries WHERE status<>'delivered'
                    AND (status='error' OR created<?) LIMIT 1""",(time.time()-48*3600,)).fetchone() or
                    db.execute("""SELECT 1 FROM archive_transfers t JOIN archive_storages s ON s.id=t.storage_id
                        AND s.revision=t.revision WHERE t.status='error' LIMIT 1""").fetchone()),
            )
            if live:
                return status
            settings = dict(db.execute("SELECT key,value FROM settings WHERE key IN ('delivery','release_source','job_workers')"))
            settings["job_workers"]=int(settings["job_workers"])
            settings.update({key:int(value) for key,value in db.execute("SELECT key,value FROM settings WHERE key LIKE 'retain_%'") if key in RETENTION})
            packages = [dict(id=r["id"], **json.loads(r["metadata"])) for r in
                        db.execute("SELECT * FROM packages WHERE available=1 ORDER BY path COLLATE NOCASE")]
            status.update(
                **settings, platform=self.default, platforms=self.platforms, backend="Платформа 1С:Предприятие",
                packages=packages,
                servers=server_profiles.listed(db),
                publications=publications.snapshot(db),
                archive_storages=archive_storage.listed(db),
                sql_profiles=sql_profiles.listed(db),backup_defaults=sql_profiles.defaults(db),
                actions=self.operation_catalog(),
                update_schema=update_policy.SCHEMA,update_defaults=update_policy.effective(db),
                update_policies={f"{r['scope']}:{r['owner']}":update_policy.settings(db,r["scope"],r["owner"])
                                 for r in db.execute("SELECT scope,owner FROM update_policies")},
                **self.startup_settings(),
            )
            if include_backups:
                status["backups"]=self.backup_page(db)["items"]
            return status

    @staticmethod
    def backup_page(db,base_id="",before=None):
        rows=allrows(db.execute("""SELECT a.rowid cursor,a.id,a.base_id,a.kind,j.created || ' · ' || a.name AS name,
                i.sha256 IS NOT NULL verified,COALESCE(i.generation,'')=COALESCE(g.generation,'') current_target
            FROM artifacts a JOIN jobs j ON j.id=a.job_id
            LEFT JOIN artifact_integrity i ON i.artifact_id=a.id
            LEFT JOIN target_generations g ON g.base_id=a.base_id
            WHERE a.kind IN ('dt','pgdump','bak') AND (?='' OR a.base_id=?) AND (? IS NULL OR a.rowid<?)
            ORDER BY a.rowid DESC LIMIT 101""",(base_id,base_id,before,before)))
        return {"items":rows[:100],"next_before":rows[99]["cursor"] if len(rows)>100 else None}

    def history(self,before=None, *, base_id=None, status="", db=None):
        if base_id is not None and not re.fullmatch(r"[a-f0-9]{32}",base_id):
            raise ValueError("Некорректный идентификатор базы.")
        filters = {"active": ("queued","pending","waiting","running"),
                   "failed": ("error","failed","interrupted"), "warning": ("warning",)}
        if status and status not in filters:
            raise ValueError("Неизвестный фильтр состояния.")
        with (self.db() if db is None else nullcontext(db)) as db:
            conditions, params = [], []
            if base_id is not None:
                conditions.append("base_id=?")
                params.append(base_id)
            if status:
                values = filters[status]
                conditions.append("status IN (" + ",".join("?" for _ in values) + ")")
                params.extend(values)
            where = " WHERE " + " AND ".join(conditions) if conditions else ""
            total=None
            if before is None:
                total=db.execute("SELECT COUNT(*) FROM jobs"+where,params).fetchone()[0]
            else:
                cursor_filter=(" AND base_id=?" if base_id is not None else "")
                row=db.execute("SELECT rowid FROM jobs WHERE id=?"+cursor_filter,
                               (before,base_id) if base_id is not None else (before,)).fetchone()
                if row is None:
                    raise ValueError("Исходная запись журнала не найдена.")
                where+=(" AND " if where else " WHERE ")+"rowid<?"
                params.append(row[0])
            jobs=allrows(db.execute("""SELECT id,base_id,base_name,action,status,created,finished,message,
                                    json_extract(args,'$.stop_requested') stop_requested FROM jobs"""
                                    +where+" ORDER BY rowid DESC LIMIT 301",params))
        result={"jobs":jobs[:300],"more":len(jobs)>300}
        if total is not None:
            result["total"]=total
        return result

    def save_base(self, db, data, editing=False):
        name, kind, conn = [clean(data.get(key,"")) for key in ("name","kind","connection")]
        if not name or kind not in ("file","server","legacy","web") or not conn:
            raise ValueError("Заполните имя, тип и расположение базы.")
        if kind in ("file","legacy"):
            path = Path(conn)
            if not path.is_absolute():
                raise ValueError("Путь к файловой базе должен быть абсолютным.")
            conn = str(path.resolve())
        elif kind=="web":
            address=urlsplit(conn)
            if address.scheme not in ("http","https") or not address.hostname or address.username or address.password or "\\" in conn:
                raise ValueError("Введите HTTP- или HTTPS-адрес веб-публикации 1С без учётных данных.")
        elif not re.fullmatch(rf"{server_profiles.HOST}(?::[0-9]{{1,5}})?\\[\w .-]+",conn):
            raise ValueError("Для серверной базы укажите сервер и имя базы через обратную косую черту.")
        platform, user = clean(data.get("platform","")), clean(data.get("user",""),256)
        if platform and platform not in self.platforms:
            raise ValueError("Выберите установленную версию платформы.")
        password = data.get("password","")
        if not isinstance(password,str) or len(password)>512 or "\0" in password:
            raise ValueError("Некорректный пароль.")
        row_id = clean(data["id"],64) if editing else uid()
        old = require(db,"bases",row_id) if editing else None
        server_id = clean(data.get("server_id",old["server_id"] if old else ""),64) if kind=="server" else ""
        if kind=="server":
            server_profiles.bind(db,conn,server_id)
        changing_target=False
        if editing:
            changing_target=kind!=old["kind"] or conn.casefold()!=old["connection"].casefold()
            if changing_target:
                self.check_base_target_change(db,row_id)
                if publications.binding(db,row_id):
                    raise ValueError("Сначала отключите публикацию и отвяжите её настройки от карточки базы.")
                db.execute("DELETE FROM base_configurations WHERE base_id=?",(row_id,))
                db.execute("DELETE FROM configuration_attempts WHERE base_id=?",(row_id,))
                db.execute("INSERT OR REPLACE INTO target_generations VALUES (?,?)",(row_id,uid()))
                mcp_access.remove_base_grants(db,row_id,mcp_server.DISPATCHER_GLOBAL_TOOLS)
                db.execute("DELETE FROM patch_ids WHERE base_id=?",(row_id,))
            elif platform!=old["platform"] or user!=old["user"] or password:
                db.execute("UPDATE base_configurations SET checked_at=0 WHERE base_id=?",(row_id,))
                db.execute("DELETE FROM configuration_attempts WHERE base_id=?",(row_id,))
        existing = db.execute("SELECT id FROM bases WHERE connection=? AND id<>?",(conn,row_id)).fetchone()
        if existing:
            raise ValueError("Эта база уже есть в списке.")
        same_login = old and user==old["user"] and conn.casefold()==old["connection"].casefold()
        secret = engine.protect(password.encode()) if password else (old["secret"] if same_login else b"")
        if not user and password:
            raise ValueError("Введите имя пользователя для этого пароля.")
        db.execute("""INSERT INTO bases(id,name,kind,connection,platform,user,secret,server_id) VALUES (?,?,?,?,?,?,?,?) ON CONFLICT(id) DO UPDATE SET
                   name=excluded.name,kind=excluded.kind,connection=excluded.connection,platform=excluded.platform,
                   user=excluded.user,secret=excluded.secret,server_id=excluded.server_id""",(row_id,name,kind,conn,platform,user,secret,server_id))
        if changing_target and kind=="server":
            # The edit form carries the previous SQL values. Bind SQL again after changing the 1C target.
            backup_method,sql_profile_id,database="dt","",""
        else:
            backup_method,sql_profile_id=sql_profiles.inputs(db,data,old) if kind=="server" else ("","")
            database=clean(data.get("sql_database",old["sql_database"] if old else "") or "",256) if kind=="server" else ""
        if database.startswith("-"):
            raise ValueError("Проверьте имя базы в СУБД.")
        db.execute("UPDATE bases SET backup_method=?,sql_profile_id=?,sql_database=? WHERE id=?",
                   (backup_method,sql_profile_id,database,row_id))
        managed=kind in ("file","server")
        previous_managed=old is not None and old["kind"] in ("file","server")
        bsp=data.get("run_bsp",bool(old["run_bsp"]) if previous_managed else managed)
        if type(bsp) is not bool:
            raise ValueError("Укажите признак запуска обработчиков БСП.")
        db.execute("UPDATE bases SET run_bsp=? WHERE id=?",(bsp and managed,row_id))
        maximum=clean(data.get("max_version",old["max_version"] if old else ""),32)
        until=clean(data.get("pause_until",old["pause_until"] if old else ""),10)
        if maximum and not re.fullmatch(r"\d{1,5}(?:\.\d{1,5}){1,3}",maximum):
            raise ValueError("Предел обновления должен быть номером версии, например 3.0.192.10.")
        if until:
            try:
                if date.fromisoformat(until).isoformat()!=until:
                    raise ValueError()
            except ValueError:
                raise ValueError("Дата приостановки должна иметь формат ГГГГ-ММ-ДД.") from None
        after=data.get("after_update_backup",bool(old["after_update_backup"]) if old else False)
        if type(after) is not bool:
            raise ValueError("Укажите признак создания копии после обновления.")
        force=data.get("force_terminate_sessions",bool(old["force_terminate_sessions"]) if managed and previous_managed else managed)
        if type(force) is not bool or (force and not managed):
            raise ValueError("Завершение сеансов доступно для файловых и серверных баз 1С 8.")
        db.execute("UPDATE bases SET max_version=?,pause_until=?,after_update_backup=?,force_terminate_sessions=? WHERE id=?",
                   (maximum,until,after,force,row_id))
        group=clean(data.get("update_group",old["update_group"] if old else ""),128)
        db.execute("UPDATE bases SET update_group=? WHERE id=?",(group,row_id))
        if "update_policy" in data:
            update_policy.save(db,"base",row_id,data["update_policy"])
        if not old or "registry_group" in data:
            registry.assign(db,[row_id],clean(data.get("registry_group",""),64))
        return row_id

    def save_server(self,db,url,data):
        adding = url=="/api/servers"
        removing = url=="/api/servers/remove"
        old = None if adding else server_profiles.find(db,clean(data.get("id",""),64))
        existing_target = (old["host"],old["cluster_port"]) if old else None
        new_target = None
        if not removing:
            profile_id = server_profiles.save(db,data,old)
            new = server_profiles.find(db,profile_id)
            new_target = (new["host"],new["cluster_port"])
        if old and existing_target!=new_target:
            for base in db.execute("SELECT id,name,connection,server_id FROM bases WHERE kind='server'"):
                if base["server_id"]==old["id"]:
                    raise ValueError(f"Сначала выберите другое подключение к серверу в карточке базы «{base['name']}».")
                if server_profiles.address(base["connection"]) in (existing_target,new_target):
                    self.check_base_idle(db,base["id"])
        if removing:
            db.execute("DELETE FROM servers_1c WHERE id=?",(old["id"],))
            return {"ok":True}
        return {"id":profile_id}

    def set_backup_policy(self,db,data):
        old=sql_profiles.defaults(db)
        if "sql_profile_id" in data:
            raise ValueError("Подключение к СУБД указывается в карточке базы.")
        method=data.get("backup_method",old["backup_method"])
        if method not in ("dt","sql"):
            raise ValueError("Выберите способ резервирования.")
        if method!=old["backup_method"]:
            db.execute("UPDATE settings SET value=? WHERE key='backup_method'",(method,))
        return {"ok":True}

    def manage_sql_profile(self,db,url,data):
        if url=="/api/sql-profiles":
            return {"id":sql_profiles.save(db,data)}
        profile_id=clean(data.get("id",""),64)
        old=sql_profiles.find(db,profile_id)
        if url.endswith("/remove"):
            if db.execute("SELECT 1 FROM bases WHERE kind='server' AND sql_profile_id=?",(profile_id,)).fetchone():
                raise ValueError("Сначала выберите другое подключение к СУБД в карточке базы.")
            db.execute("DELETE FROM sql_profiles WHERE id=?",(profile_id,))
            return {"ok":True}
        return {"id":sql_profiles.save(db,data,old)}

    @staticmethod
    def check_base_idle(db,base_id):
        if db.execute("SELECT 1 FROM designer_reservations WHERE base_id=?",(base_id,)).fetchone():
            raise ValueError("Для этой базы открыт агент или выполняется команда Конфигуратора.")
        if db.execute("SELECT 1 FROM jobs WHERE base_id=? AND status IN ('queued','running','interrupted')",(base_id,)).fetchone():
            raise ValueError("Сначала завершите задания этой базы или проверьте прерванную операцию.")

    def check_base_target_change(self,db,base_id):
        self.check_base_idle(db,base_id)
        if db.execute("SELECT 1 FROM schedules WHERE base_id=?",(base_id,)).fetchone():
            raise ValueError("Сначала снимите расписание этой базы.")
        if any(base_id in json.loads(row[0])["base_ids"] for row in db.execute("SELECT plan FROM group_schedules")):
            raise ValueError("Сначала исключите базу из группового расписания.")
        if db.execute("SELECT 1 FROM pending_config WHERE base_id=?",(base_id,)).fetchone():
            raise ValueError("Сначала примените подготовленную конфигурацию БД или восстановите резервную копию.")

    def save_package(self, db, meta, origin="manual"):
        db.execute("""INSERT INTO packages(id,path,metadata,origin) VALUES(?,?,?,?) ON CONFLICT(path)
                   DO UPDATE SET metadata=excluded.metadata, available=1, revision=packages.revision+1,
                   origin=CASE WHEN excluded.origin='scan'
                   THEN packages.origin ELSE excluded.origin END""",(uid(),meta["path"],json.dumps(meta,ensure_ascii=False),origin))

    def check_packages(self):
        with self.db() as db:
            packages=list(db.execute("SELECT id,path,revision FROM packages"))
        missing=[]
        unverified=0
        for package in packages:
            job_control.check()
            try:
                if not package_file_present(Path(package["path"])):
                    missing.append((package["id"],package["revision"]))
            except OSError:
                unverified+=1
        removed=0
        if missing:
            with self.db() as db:
                # Keep packages registered again while the file system was being checked.
                removed=db.executemany("DELETE FROM packages WHERE id=? AND revision=?",missing).rowcount
        checked=len(packages)-unverified
        message=f"Проверено путей: {checked}. Удалено записей: {removed}."
        if unverified:
            message+=f" Не удалось проверить: {unverified}."
        return dict(checked=checked,removed=removed,unverified=unverified,message=message)

    @staticmethod
    def scheduled_package_args(db,package_id,fingerprint):
        args=dict(package_id=package_id,fingerprint=fingerprint)
        package=db.execute("SELECT path FROM packages WHERE id=?",(package_id,)).fetchone()
        if package is not None:
            args["path"]=package["path"]
        return args

    def import_backup(self,data):
        created=now()
        source=self.external_dt(data.get("path",""))
        with self.db() as db:
            base=require(db,"bases",data.get("base_id",""))
            if base["kind"] not in ("file","server"):
                raise ValueError("Для копии DT выберите файловую или серверную базу версии 8.")
            base_id=base["id"]
            generation=self.target_generation(db,base_id)
        job_id=uid()
        job=dict(id=job_id,base_id=base_id,base_name=base["name"])
        folder=self.root/"jobs"/job_id
        folder.mkdir(parents=True)
        target=None
        try:
            self.report_start(folder,dict(base),None,{"trigger":"import"})
            target=self.publish_backup(job,self.copy_external_dt(source,folder),"imported")
            integrity=self.file_integrity(target)
            artifact_id=uid()
            job_reports.event(folder,"finish")
            with self.db() as db:
                db.execute("BEGIN IMMEDIATE")
                base=require(db,"bases",base_id)
                if self.target_generation(db,base_id)!=generation:
                    raise ValueError("Подключение базы изменилось во время импорта DT.")
                db.execute("INSERT INTO jobs VALUES(?,?,?,?,?,?,?,?,?)",(job_id,base_id,base["name"],"import_backup",
                           "success",created,now(),"Внешняя копия DT сохранена в каталоге диспетчера.","{}"))
                db.execute("INSERT INTO artifacts VALUES(?,?,?,?,?,?)",(artifact_id,job_id,base_id,target.name,str(target),"dt"))
                db.execute("INSERT INTO artifact_integrity VALUES (?,?,?,?)",(artifact_id,generation,*integrity))
        except Exception:
            if target is not None:
                target.unlink(missing_ok=True)
            shutil.rmtree(folder)
            raise
        self.write_report(job_id)
        return {"id":artifact_id}

    @staticmethod
    def external_dt(value):
        source=Path(clean(value))
        if not source.is_absolute() or source.suffix.lower()!=".dt" or not source.is_file():
            raise ValueError("Укажите полный путь к существующему файлу DT.")
        return source

    def copy_external_dt(self,source,folder):
        target=folder/"imported.dt"
        try:
            with job_reports.step(folder,"Копирование и проверка заголовка DT"), source.open("rb") as src,target.open("xb") as dst:
                head=src.read(16)
                if not head.startswith(b"1CIBDmp") or len(head)<16:
                    raise ValueError("Файл не содержит заголовка выгрузки информационной базы 1С.")
                dst.write(head)
                job_control.copy_stream(src,dst)
            with job_reports.step(folder,"Расчёт контрольной суммы сохранённой DT"):
                fingerprint=engine.sha(target)
        except Exception:
            target.unlink(missing_ok=True)
            raise
        job_reports.event(folder,"facts",input_file=source.name,input_sha256=fingerprint)
        self.log(folder,f"Подключена копия {source.name} · {target.stat().st_size} байт · SHA-256 {fingerprint}")
        return target

    @staticmethod
    def target_generation(db,base_id):
        row=db.execute("SELECT generation FROM target_generations WHERE base_id=?",(base_id,)).fetchone()
        return row[0] if row else ""

    @staticmethod
    def file_integrity(path):
        size=path.stat().st_size
        digest=engine.sha(path)
        if path.stat().st_size!=size:
            raise ValueError("Размер архивного файла изменился во время проверки.")
        return digest,size

    def backup_fingerprint(self,db,entry,fingerprint,*,same_target=True):
        saved=db.execute("SELECT generation,sha256,size FROM artifact_integrity WHERE artifact_id=?",
                         (entry["id"],)).fetchone()
        generation=self.target_generation(db,entry["base_id"])
        if same_target and (saved["generation"] if saved else "")!=generation:
            raise ValueError("DT относится к прежнему подключению. Выберите восстановление в новую папку.")
        path=Path(entry["path"])
        actual=fingerprint(path)
        if saved and (saved["sha256"]!=actual or saved["size"]!=path.stat().st_size):
            raise ValueError("Архив не совпадает с контрольной суммой или размером при сохранении.")
        return actual

    def verify_delivery_source(self,job_id,path):
        with self.db() as db:
            saved=db.execute("""SELECT i.sha256,i.size FROM artifacts a JOIN artifact_integrity i
                ON i.artifact_id=a.id WHERE a.job_id=? AND a.path=?""",(job_id,str(path))).fetchone()
        if saved and self.file_integrity(path)!=(saved["sha256"],saved["size"]):
            raise ValueError("Архив изменился после сохранения.")
        return saved["sha256"] if saved else None

    def selection(self,db,data,*,inputs=None,new_target=False):
        action = clean(data.get("action",""),32)
        if action not in dict(ACTIONS):
            raise ValueError("Неизвестная операция.")
        base = require(db,"bases",data.get("base_id",""))
        if base["kind"] not in BASE_ACTION_KINDS.get(action,("file","server")):
            raise ValueError("Эта операция недоступна для данного типа базы.")
        if action in ("backup","sql_backup"):
            method,profile=sql_profiles.effective(db,base)
            if (action=="sql_backup" or method=="sql") and profile is None:
                raise ValueError(f"Выберите подключение к СУБД в карточке базы «{base['name']}».")
        args = {}
        if action=="send_archives":
            args=archive_storage.send_options(db,data)
        checked={} if inputs is None else inputs
        def fingerprint(path):
            if path not in checked:
                checked[path]=engine.sha(path)
            return checked[path]
        if action in CONFIRMED_ACTIONS and data.get("confirm") is not True:
            raise ValueError("Подтвердите изменение выбранной базы.")
        if action in publications.ACTION_IDS:
            entry,profile=publications.selected(db,base["id"],base["name"])
            args["publication_fingerprint"]=publications.fingerprint(entry,profile)
        if action=="revoke_patch" and data.get("extension"):
            extension=clean(data["extension"],128)
            if not re.fullmatch(r"EF_[A-Za-z0-9_]+",extension,re.I):
                raise ValueError("Укажите полное имя исправления EF_…")
            args=dict(extension=extension)
        elif action in FILE_PACKAGE_ACTIONS:
            package = require(db,"packages",data.get("package_id",""))
            path = Path(package["path"])
            meta = engine.package_info(path)
            if (action in PATCH_ACTIONS) != (meta["kind"]=="CFE"):
                raise ValueError("Тип файла не соответствует выбранной операции.")
            if action=="load_cf" and meta["kind"]!="CF":
                raise ValueError("Для полной загрузки укажите файл CF.")
            if action in PATCH_ACTIONS and not re.fullmatch(r"EF_[A-Za-z0-9_]+",path.stem,re.I):
                raise ValueError("Выберите исправление с именем EF_*.cfe.")
            args = dict(package_id=package["id"], path=str(path), fingerprint=fingerprint(path))
        elif action=="restore":
            entry = require(db,"artifacts",data.get("artifact_id",""))
            if entry["kind"]!="dt" or entry["base_id"]!=base["id"]:
                raise ValueError("Выберите выгрузку DT этой базы.")
            args = dict(artifact_id=entry["id"],path=entry["path"],
                        fingerprint=self.backup_fingerprint(db,entry,fingerprint,same_target=not new_target))
        elif action=="import_backup":
            args=dict(path=str(self.external_dt(data.get("path",""))))
        if action in ("update","commit_config") and data.get("prebackup_id"):
            entry=require(db,"artifacts",data["prebackup_id"])
            if entry["kind"]!="dt" or entry["base_id"]!=base["id"]:
                raise ValueError("Выберите резервную копию DT той же базы.")
            args["prebackup_id"]=entry["id"]
            args["prebackup_fingerprint"]=self.backup_fingerprint(db,entry,fingerprint)
        if "override" in data:
            if action not in (*UPDATE_ACTIONS,"plan_update"):
                raise ValueError("Разовые параметры доступны при обновлении или расчёте маршрута.")
            args["override"]=update_policy.validate(data["override"],"run")
        if action=="plan_update" and data.get("prepare") is True:
            args["prepare"]=True
        if action=="update_latest" and data.get("preview_id"):
            preview=require(db,"jobs",data["preview_id"])
            if (preview["base_id"]!=base["id"] or preview["action"]!="plan_update"
                or not json.loads(preview["args"]).get("prepare") or preview["status"] not in ("success","warning")):
                raise ValueError("Сначала подготовьте план обновления этой базы.")
            if "override" in args:
                raise ValueError("Чтобы изменить условия, подготовьте новый план.")
            args.update(preview_id=preview["id"],override=json.loads(preview["args"]).get("override",{}))
        return base,action,args

    def enqueue(self,db,base,action,args,*,skip_duplicate=False,ordered=False):
        if db.execute("SELECT 1 FROM jobs WHERE base_id=? AND status='interrupted'",(base["id"],)).fetchone():
            raise ValueError("Сначала проверьте прерванное задание этой базы.")
        row_id=uid()
        # A chain step belongs to its running parent, so it is not a separate queue entry.
        changed=db.execute("""INSERT INTO jobs SELECT ?,?,?,?,?,?,?,?,? WHERE ? OR NOT EXISTS (
            SELECT 1 FROM jobs WHERE base_id=? AND action=? AND status IN ('queued','running'))""",
            (row_id,base["id"],base["name"],action,"queued",job_reports.timestamp(),None,"В очереди",json.dumps(args),
             bool(args.get("parent_id")) or ordered,base["id"],action)).rowcount
        if changed:
            return row_id
        if not skip_duplicate:
            raise ValueError(f"Операция «{LABELS[action]}» для базы «{base['name']}» уже в очереди или выполняется.")

    def validate_selected_inputs(self,db,base,args):
        if "storage_revision" in args:
            archive_storage.send_profile(db,args)
        if dict(base)!=dict(require(db,"bases",base["id"])):
            raise ValueError(f"Карточка базы «{base['name']}» изменилась во время проверки.")
        if "publication_fingerprint" in args:
            entry,profile=publications.selected(db,base["id"],base["name"])
            if publications.fingerprint(entry,profile)!=args["publication_fingerprint"]:
                raise ValueError("Настройки публикации изменились. Подтвердите операцию заново.")
        for field,table in (("artifact_id","artifacts"),("prebackup_id","artifacts"),("package_id","packages"),
                            ("preview_id","jobs")):
            if field in args:
                require(db,table,args[field])

    def enqueue_restore_new(self,db,base,args,data,trigger):
        target=Path(clean(data.get("connection","")))
        if not target.is_absolute() or target.exists() or not target.parent.is_dir():
            raise ValueError(f"Для «{base['name']}» укажите новую папку внутри существующего каталога.")
        new_base=self.save_base(db,dict(name=data.get("name",""),kind="file",connection=str(target),
                                       platform=base["platform"],user=base["user"]))
        db.execute("UPDATE bases SET secret=? WHERE id=?",(base["secret"],new_base))
        return self.enqueue(db,require(db,"bases",new_base),"restore",
                            dict(args,new_target=True,source_base_id=base["id"],trigger=trigger))

    def enqueue_batch(self,data,*,guard=None):
        ids=data.get("base_ids")
        if not isinstance(ids,list) or not 1<=len(ids)<=500 or any(not isinstance(i,str) for i in ids) or len(set(ids))!=len(ids):
            raise ValueError("Выберите от одной до 500 различных баз.")
        action=clean(data.get("action",""),32)
        if action not in dict(ACTIONS) and action!=RESTORE_NEW[0]:
            raise ValueError("Эта операция недоступна для группового запуска.")
        previews=data.get("preview_ids",{})
        if not isinstance(previews,dict) or (previews and (
            set(previews)!=set(ids) or action!="update_latest" or
            any(not isinstance(value,str) or not value for value in previews.values()))):
            raise ValueError("Подготовьте план для каждой выбранной базы.")
        options=data.get("base_options",{})
        fields=BATCH_OPTIONS.get(action,set())
        if not isinstance(options,dict) or not options.keys()<=set(ids) or any(
                not isinstance(item,dict) or not item.keys()<=fields for item in options.values()):
            raise ValueError("Проверьте параметры операции для выбранных баз.")
        planned=[]
        inputs={}
        if guard:
            with self.db() as db:
                db.execute("BEGIN")
                guard(db,data)
        if action in FILE_PACKAGE_ACTIONS and data.get("confirm") is True:
            self.check_packages()
        with self.db() as db:
            for base_id in ids:
                selection={**data,**options.get(base_id,{}),"base_id":base_id,
                           "action":"restore" if action=="restore_new" else action}
                if previews:
                    selection["preview_id"]=previews[base_id]
                base,operation,args=self.selection(db,selection,inputs=inputs,new_target=action=="restore_new")
                planned.append((base,operation,args,selection))
        jobs=[]
        with self.db() as db:
            db.execute("BEGIN IMMEDIATE")
            if guard:
                guard(db,data)
            for base,operation,args,selection in planned:
                self.validate_selected_inputs(db,base,args)
                if action=="restore_new":
                    jobs.append(self.enqueue_restore_new(db,base,args,selection,"batch"))
                else:
                    jobs.append(self.enqueue(db,base,operation,dict(args,trigger="batch")))
        self.wake.set()
        return {"ids":jobs,"message":f"Заданий поставлено в очередь: {len(jobs)}."}

    def post(self, url, data, *, guard=None):
        tunnel_actions={
            "/api/mcp/tunnel": self.mcp_tunnel.save,
            "/api/mcp/tunnel/key": lambda _: self.mcp_tunnel.make_key(),
            "/api/mcp/tunnel/fingerprint": self.mcp_tunnel.inspect_host,
            "/api/mcp/tunnel/check": self.mcp_tunnel.check,
            "/api/mcp/tunnel/disable": lambda _: self.mcp_tunnel.disable(),
        }
        if url in tunnel_actions:
            try:
                return tunnel_actions[url](data)
            except mcp_tunnel.AgentError as exc:
                raise ValueError(str(exc)) from exc
        if url in ("/api/mcp/tokens","/api/mcp/tokens/revoke"):
            with self.db() as db:
                db.execute("BEGIN IMMEDIATE")
                if url.endswith("/revoke"):
                    mcp_access.revoke(db,clean(data.get("id",""),32))
                    self.wake.set()
                    return {"ok":True}
                return mcp_server.issue_token(self,db,data)
        if url=="/api/jobs/stop":
            return self.stop_job(data,guard=guard)
        if url=="/api/jobs/batch":
            return self.enqueue_batch(data,guard=guard)
        if url=="/api/publications/discover":
            ids=data.get("base_ids")
            if (not isinstance(ids,list) or not 1<=len(ids)<=500 or
                any(not isinstance(value,str) or not re.fullmatch(r"[a-f0-9]{32}",value) for value in ids)
                or len(set(ids))!=len(ids)):
                raise ValueError("Выберите от одной до 500 различных баз.")
            server_id=publications.field(data,"server_id",64)
            with self.db() as db:
                return publications.discover(db,[require(db,"bases",base_id) for base_id in ids],server_id)
        if url=="/api/publications/inventory":
            server_id=publications.field(data,"server_id",64)
            with self.db() as db:
                bases=db.execute("SELECT id,name,kind,connection FROM bases WHERE kind IN ('file','server')").fetchall()
                return publications.publication_inventory(db,bases,server_id)
        if url=="/api/application/check-updates":
            release=release_update.latest(VERSION)
            return {key:release[key] for key in ("current","version","available","link","size")} | {
                "installable":release_update.portable(APP_DIR) and bool(release["archive"]) and not self.service_mode}
        if url=="/api/application/stage-update":
            if data.get("confirm") is not True:
                raise ValueError("Подтвердите установку новой версии диспетчера.")
            if self.service_mode or not release_update.portable(APP_DIR):
                raise ValueError("Установка из GitHub доступна в обычном режиме переносимой сборки.")
            return release_update.stage_release(self.root,VERSION,data.get("version"))
        if url=="/api/application/service":
            return windows_service.status(APP_DIR,self.service_mode,port=self.service_port)
        if url in ("/api/application/service/install","/api/application/service/remove"):
            if data.get("confirm") is not True:
                raise ValueError("Подтвердите изменение службы Windows.")
            return windows_service.manage(APP_DIR,url.endswith("/install"),self.service_mode)
        if url=="/api/archive-storages/fingerprint":
            return archive_storage.inspect_host(data)
        if url=="/api/archive-storages/check":
            with self.db() as db:
                if guard:
                    db.execute("BEGIN")
                    guard(db,data)
                storage_id=clean(data.get("id",""),64)
                profile=archive_storage.find(db,storage_id) if storage_id else None
                if "settings" in data:
                    if not isinstance(data["settings"],dict):
                        raise ValueError("Укажите параметры подключения.")
                    profile=archive_storage.connection_options(data["settings"],profile)
                if profile is None:
                    raise ValueError("Выберите внешнее хранилище.")
            method=archive_storage.PROTOCOLS[profile["kind"]]
            try:
                archive_storage.Transport(profile).check()
            except (OSError,ValueError) as exc:
                return {"checks":[dict(method=method,ok=False,message=str(exc))]}
            return {"checks":[dict(method=method,ok=True,message="Пробный файл записан, прочитан и удалён.")]}
        if url in ("/api/servers/check","/api/sql-profiles/check"):
            cluster=url=="/api/servers/check"
            profiles=server_profiles if cluster else sql_profiles
            profile_id=clean(data.get("id",""),64)
            with self.db() as db:
                profile=profiles.find(db,profile_id) if profile_id or "settings" not in data else None
            if "settings" in data:
                if not isinstance(data["settings"],dict):
                    raise ValueError("Укажите параметры подключения.")
                profile=profiles.connection_settings(data["settings"],profile)
            if cluster:
                return {"checks": maintenance.check_cluster_connection(self.default,server_profiles.profile_access(profile))}
            return {"checks": [native_backups.check_connection(sql_profiles.apply({},profile))]}
        if url=="/api/paths":
            return browse_paths(data)
        if url=="/api/backups/import":
            return self.import_backup(data)
        if url=="/api/releases/refresh-registry":
            return self.refresh_registry_releases()
        if url=="/api/releases/check":
            return releases.check(data)
        if url=="/api/releases/download":
            rows=releases.download(data,self.root/"downloads")
            with self.db() as db:
                for row in rows:
                    self.save_package(db,row,"download")
            return {"count":len(rows)}
        if url=="/api/platform/catalog":
            return platform_ops.catalog(data)
        if url in ("/api/platform/thin-client/download","/api/platform/thin-client/import"):
            root=platform_ops.thin_client_root(self.root)
            if url.endswith("/import"):
                result=platform_ops.import_thin_client(root,clean(data.get("path",""),32767))
            else:
                result=platform_ops.download_thin_client(root,clean(data.get("version",""),32),
                    clean(data.get("architecture",""),8),clean(data.get("url",""),8192))
            return {**result,"message":("Дистрибутив уже сохранён." if result["cached"]
                                       else "Дистрибутив тонкого клиента сохранён.")}
        if url=="/api/platform/download":
            if not data.get("login"):
                with self.db() as db:
                    saved=update_policy.effective(db,secrets=True)
                data={**data,"login":saved["its_login"],"password":saved["its_password"]}
            return platform_ops.stage(data,self.root/"platform")
        if url=="/api/platform/install":
            if data.get("confirm") is not True:
                raise ValueError("Подтвердите запуск установщика 1С.")
            platform_ops.open_installer(self.root/"platform",clean(data.get("id",""),32))
            return {"ok":True}
        if url=="/api/jobs/review":
            with self.db() as db:
                if guard:
                    db.execute("BEGIN")
                    guard(db,data)
                row=require(db,"jobs",data.get("id",""))
                if row["status"]!="interrupted":
                    raise ValueError("Задание не ожидает проверки.")
                base=dict(require(db,"bases",row["base_id"]))
            folder=self.root/"jobs"/row["id"]
            maxdop=folder/"maxdop-recovery.json"
            ras=folder/"session-recovery.json"
            if maxdop.is_file():
                with self.db() as db:
                    base=sql_profiles.apply(base,sql_profiles.effective(db,base)[1])
                maintenance.restore_maxdop(base,maxdop)
            if ras.is_file():
                with self.db() as db:
                    access=server_profiles.access(db,base) if base["kind"]=="server" else None
                maintenance.restore_sessions(base,base["platform"] or self.default,access,ras)
            publication_marker=folder/"publication-recovery.json"
            if publication_marker.is_file():
                maintenance.resume_publication(base,folder,publication_marker)
            extensions=folder/"extension-recovery.json"
            if extensions.is_file():
                maintenance.restore_extensions(base,base["platform"] or self.default,extensions)
            folder.mkdir(parents=True,exist_ok=True)
            if row["action"] not in publications.ACTION_IDS:
                self.read_job_configuration(row,folder)
        if url=="/api/packages/check":
            return self.check_packages()
        if url in ("/api/discover","/api/packages/download","/api/packages"):
            with self.db() as db:
                source=db.execute("SELECT value FROM settings WHERE key='release_source'").fetchone()[0]
                defaults=update_policy.effective(db)
            if url=="/api/discover":
                roots=maintenance.roots(source,defaults,False)
                if not any(root.is_dir() for root in roots):
                    raise ValueError("Каталог шаблонов недоступен. Проверьте настройки.")
                rows=[]
                seen=set()
                for root in roots:
                    for row in engine.discover(root):
                        key=row["path"].casefold()
                        if key not in seen:
                            seen.add(key)
                            rows.append(row)
            elif url=="/api/packages/download":
                rows=[engine.download(clean(data.get("url","")),self.root/"downloads"/uid())]
            else:
                rows=[engine.package_info(Path(clean(data.get("path",""))))]
            with self.db() as db:
                if url=="/api/discover":
                    db.execute("UPDATE packages SET available=0 WHERE origin='scan'")
                for row in rows:
                    self.save_package(db,row,"scan" if url=="/api/discover" else "manual")
                if url=="/api/packages":
                    package=db.execute("SELECT id FROM packages WHERE path=?",(rows[0]["path"],)).fetchone()
                    return {"count":1,"id":package["id"]}
            return {"count":len(rows)}
        if url in ("/api/jobs","/api/schedules","/api/backups/restore-new"):
            if guard:
                with self.db() as db:
                    db.execute("BEGIN")
                    guard(db,data)
            if url=="/api/jobs" and data.get("action") in FILE_PACKAGE_ACTIONS and data.get("confirm") is True:
                self.check_packages()
            # Reading a multi-gigabyte DT or CFU must not hold SQLite's writer lock.
            with self.db() as db:
                selection=data
                if url=="/api/schedules":
                    action=clean(data.get("action",""),32)
                    if action not in SCHEDULE_ACTIONS:
                        raise ValueError("Выберите доступную операцию для расписания.")
                    base=require(db,"bases",data.get("base_id",""))
                    selection={**data,"action":self.scheduled_action(action,base)}
                elif url.endswith("/restore-new"):
                    selection={**data,"action":"restore"}
                base,action,args=self.selection(db,selection,
                                                new_target=url.endswith("/restore-new"))
        with self.db() as db:
            db.execute("BEGIN IMMEDIATE")
            if guard:
                guard(db,data)
            if url=="/api/backups/restore-new":
                self.validate_selected_inputs(db,base,args)
                job_id=self.enqueue_restore_new(db,base,args,data,"manual")
                self.wake.set()
                return {"id":job_id}
            if url in ("/api/bases","/api/bases/edit"):
                return {"id":self.save_base(db,data,url.endswith("edit"))}
            if url in ("/api/publication-servers","/api/publication-servers/edit","/api/publication-servers/remove"):
                if url=="/api/publication-servers":
                    return {"id":publications.save_server(db,data,self.platforms)}
                profile_id=clean(data.get("id",""),64)
                if url.endswith("/remove"):
                    publications.remove_server(db,profile_id)
                    return {"ok":True}
                if not profile_id:
                    raise ValueError("Выберите профиль веб-сервера.")
                return {"id":publications.save_server(db,data,self.platforms,profile_id)}
            if url in ("/api/publications","/api/publications/remove","/api/publications/batch"):
                if url.endswith("/batch"):
                    items=data.get("bases")
                    if not isinstance(items,list) or not 1<=len(items)<=500 or any(not isinstance(item,dict) for item in items):
                        raise ValueError("Выберите от одной до 500 баз для сохранения настроек публикаций.")
                    ids=[clean(item.get("base_id",""),64) for item in items]
                    if len(set(ids))!=len(ids):
                        raise ValueError("Укажите каждую базу один раз.")
                    for item,base_id in zip(items,ids):
                        base=require(db,"bases",base_id)
                        publications.save_binding(db,base,{**data,**item},check_retarget=self.check_base_idle)
                    return {"message":f"Сохранено настроек публикаций: {len(items)}."}
                base=require(db,"bases",data.get("base_id",""))
                if url.endswith("/remove"):
                    self.check_base_idle(db,base["id"])
                    publications.remove_binding(db,base["id"])
                    return {"ok":True}
                publications.save_binding(db,base,data,check_retarget=self.check_base_idle)
                return {"ok":True}
            if url in ("/api/registry/groups","/api/registry/groups/edit"):
                group_id=clean(data.get("id",""),64) if url.endswith("/edit") else ""
                if url.endswith("/edit"):
                    registry.require_group(db,group_id)
                return {"id":registry.save_group(db,clean(data.get("name",""),128),group_id)}
            if url=="/api/registry/groups/remove":
                registry.remove_group(db,clean(data.get("id",""),64))
                return {"ok":True}
            if url=="/api/registry/groups/collapse":
                registry.collapse_group(db,clean(data.get("id",""),64),data.get("collapsed"))
                return {"ok":True}
            if url=="/api/registry/assign":
                registry.assign(db,data.get("base_ids"),clean(data.get("group_id",""),64))
                return {"ok":True}
            if url=="/api/registry/move":
                registry.move(db,data.get("kind"),clean(data.get("id",""),64),data.get("direction"))
                return {"ok":True}
            if url=="/api/registry/sort":
                registry.sort(db,data.get("direction"))
                return {"ok":True}
            if url in ("/api/servers","/api/servers/edit","/api/servers/remove"):
                return self.save_server(db,url,data)
            if url in ("/api/archive-storages","/api/archive-storages/edit"):
                storage_id=clean(data.get("id",""),64) if url.endswith("/edit") else ""
                if url.endswith("/edit") and not storage_id:
                    raise ValueError("Выберите внешнее хранилище.")
                return {"id":archive_storage.save(db,data,storage_id)}
            if url=="/api/archive-storages/remove":
                archive_storage.remove(db,clean(data.get("id",""),64))
                return {"ok":True}
            if url=="/api/backup-policy":
                return self.set_backup_policy(db,data)
            if url in ("/api/sql-profiles","/api/sql-profiles/edit","/api/sql-profiles/remove"):
                return self.manage_sql_profile(db,url,data)
            if url=="/api/update/policy":
                scope=clean(data.get("scope",""),16)
                owner=clean(data.get("owner",""),128)
                if scope=="base":
                    require(db,"bases",owner)
                elif not ((scope=="global" and not owner) or (scope=="group" and owner)):
                    raise ValueError("Выберите программу, группу или базу для настроек.")
                update_policy.save(db,scope,owner,data.get("values"))
                return {"ok":True}
            if url in ("/api/group-schedules","/api/group-schedules/edit"):
                old=legacy=None
                if url.endswith("/edit"):
                    identifier=clean(data.get("id",""),64)
                    old=db.execute("SELECT * FROM group_schedules WHERE id=?",(identifier,)).fetchone()
                    if old is None:
                        legacy=require(db,"schedules",identifier)
                return {"id":self.save_group_schedule(db,data,old,legacy=legacy)}
            if url in ("/api/group-schedules/toggle","/api/schedules/toggle"):
                table="group_schedules" if url.startswith("/api/group-") else "schedules"
                row=require(db,table,data.get("id",""))
                enabled=data.get("enabled")
                if type(enabled) is not bool:
                    raise ValueError("Укажите состояние расписания.")
                if bool(row["enabled"])==enabled:
                    return {"ok":True}
                if table=="group_schedules":
                    plan=json.loads(row["plan"])
                    if plan.get("windows"):
                        startup.windows_schedule(row["id"],plan,enabled)
                    clock=plan["time"]
                else:
                    clock=row["time"]
                current=datetime.now()
                last=max(row["last_day"] or "",current.date().isoformat()) if clock<=current.strftime("%H:%M") else row["last_day"]
                db.execute(f"UPDATE {table} SET enabled=?,last_day=? WHERE id=?",(int(enabled),last,row["id"]))
                return {"ok":True}
            if url=="/api/group-schedules/remove":
                row=require(db,"group_schedules",data.get("id",""))
                if row["enabled"] and json.loads(row["plan"]).get("windows"):
                    startup.windows_schedule(row["id"],{},False)
                db.execute("DELETE FROM group_schedules WHERE id=?",(row["id"],))
                db.execute("DELETE FROM group_schedule_runs WHERE schedule_id=?",(row["id"],))
                return {"ok":True}
            if url=="/api/jobs/requeue":
                item=require(db,"jobs",data.get("id",""))
                if item["status"] not in ("error","warning") or item["action"] not in REQUEUE_ACTIONS:
                    raise ValueError("Для этого задания задайте параметры повторного запуска вручную.")
                args=json.loads(item["args"])
                if item["action"]=="send_archives":
                    archive_storage.send_profile(db,args)
                previous=args if item["action"]=="send_archives" else {}
                base,action,_=self.selection(db,{**previous,**data,"action":item["action"],"base_id":item["base_id"]})
                return {"id":self.enqueue(db,base,action,dict(args,trigger="retry",retry_of=item["id"]))}
            if url=="/api/bases/import-json":
                items=data.get("items")
                if not isinstance(items,list) or not 1<=len(items)<=500:
                    raise ValueError("Ожидается список от 1 до 500 карточек баз.")
                for item in items:
                    if not isinstance(item,dict):
                        raise ValueError("Некорректная запись в файле импорта.")
                    self.save_base(db,item)
                return {"count":len(items)}
            if url=="/api/bases/remove":
                base=require(db,"bases",data.get("id",""))
                self.check_base_target_change(db,base["id"])
                publications.remove_binding(db,base["id"])
                db.execute("DELETE FROM base_configurations WHERE base_id=?",(base["id"],))
                db.execute("DELETE FROM registry_bases WHERE base_id=?",(base["id"],))
                db.execute("DELETE FROM configuration_attempts WHERE base_id=?",(base["id"],))
                db.execute("DELETE FROM target_generations WHERE base_id=?",(base["id"],))
                mcp_access.remove_base_grants(db,base["id"],mcp_server.DISPATCHER_GLOBAL_TOOLS)
                db.execute("DELETE FROM bases WHERE id=?",(base["id"],))
            elif url=="/api/bases/import":
                n=0
                for name,kind,conn in engine.start_list():
                    if db.execute("SELECT 1 FROM bases WHERE connection=?",(conn,)).fetchone():
                        continue
                    try:
                        self.save_base(db,dict(name=name,kind=kind,connection=conn))
                    except ValueError:
                        continue
                    n+=1
                return {"count":n}
            elif url in ("/api/jobs","/api/schedules"):
                self.validate_selected_inputs(db,base,args)
                if url=="/api/jobs":
                    job_id=self.enqueue(db,base,action,dict(args,trigger="manual"))
                    self.wake.set()
                    return {"id":job_id}
                if action=="send_archives":
                    return {"id":self.save_group_schedule(db,{**data,"name":LABELS[action],"actions":[action],
                        "base_ids":[base["id"]],"days":list(range(7))})}
                clock=clean(data.get("time",""),5)
                if (any(key in args for key in ("prepare","preview_id","prebackup_id"))
                    or args.get("override") or not re.fullmatch(r"(?:[01]\d|2[0-3]):[0-5]\d",clock)):
                    raise ValueError("Выберите разрешённую операцию и время в формате ЧЧ:ММ.")
                current=datetime.now()
                last=current.date().isoformat() if clock<=current.strftime("%H:%M") else ""
                db.execute("INSERT INTO schedules VALUES(?,?,?,?,?,?,?,1)",(uid(),base["id"],action,clock,
                           args.get("package_id"),args.get("fingerprint"),last))
            elif url=="/api/schedules/remove":
                item=require(db,"schedules",data.get("id",""))
                db.execute("DELETE FROM schedules WHERE id=?",(item["id"],))
            elif url=="/api/settings":
                if "job_workers" in data:
                    workers=data["job_workers"]
                    if type(workers) is not int or not 1<=workers<=MAX_JOB_WORKERS:
                        raise ValueError(f"Количество потоков должно быть целым числом от 1 до {MAX_JOB_WORKERS}.")
                    db.execute("UPDATE settings SET value=? WHERE key='job_workers'",(str(workers),))
                    self.wake.set()
                for key in RETENTION:
                    if key not in data:
                        continue
                    count=data[key]
                    if type(count) is not int or not 0<=count<=999:
                        raise ValueError("Количество копий должно быть целым числом от 0 до 999.")
                    db.execute("UPDATE settings SET value=? WHERE key=?",(str(count),key))
                src=clean(data.get("release_source","")) or engine.template_root()
                delivery=clean(data.get("delivery",""))
                if not Path(src).is_absolute() or (delivery and not delivery.startswith("rclone:") and not Path(delivery).is_absolute()):
                    raise ValueError("Используйте абсолютный путь к каталогу или назначение rclone.")
                previous=db.execute("SELECT value FROM settings WHERE key='release_source'").fetchone()[0]
                if Path(previous)!=Path(src):
                    db.execute("UPDATE packages SET available=0 WHERE origin='scan'")
                db.executemany("UPDATE settings SET value=? WHERE key=?",[(src,"release_source"),(delivery,"delivery")])
                if not self.service_mode and isinstance(data.get("autostart"),bool) and (data["autostart"] or startup.enabled() is not None):
                    startup.set_enabled(data["autostart"])
            elif url=="/api/delivery/retry":
                job_id=clean(data.get("id",""),64)
                changed=db.execute("UPDATE deliveries SET due=0,status='pending' WHERE job_id=? AND status='error'",
                                   (job_id,)).rowcount
                if not changed:
                    raise ValueError("Для этого задания нет неудачной доставки.")
            elif url=="/api/jobs/cancel":
                item=require(db,"jobs",data.get("id",""))
                if item["status"]=="cancelled":
                    return {"ok":True,"message":item["message"]}
                if item["status"]!="queued":
                    raise ValueError("Отменить можно только задание, которое ещё ожидает запуска.")
                message="Операция отменена до запуска."
                db.execute("UPDATE jobs SET status='cancelled',finished=?,message=? WHERE id=?",
                           (now(),message,item["id"]))
            elif url=="/api/jobs/review":
                item=require(db,"jobs",data.get("id",""))
                if item["status"]!="interrupted":
                    raise ValueError("Задание не ожидает проверки.")
                db.execute("UPDATE jobs SET status='reviewed',message=? WHERE id=?",
                           ("Состояние базы проверено пользователем. Автоматического повтора не было.",item["id"]))
            else:
                raise ValueError("Неизвестная операция.")
        if url=="/api/jobs/review":
            self.write_report(item["id"])
        if url=="/api/jobs/cancel":
            folder=self.root/"jobs"/item["id"]
            folder.mkdir(parents=True,exist_ok=True)
            self.log(folder,message)
            self.write_report(item["id"])
            return {"ok":True,"message":message}
        return {"ok":True}

    def remember_configuration(self,base_id,metadata,folder=None):
        with self.db() as db:
            db.execute("DELETE FROM configuration_attempts WHERE base_id=?",(base_id,))
            db.execute("""INSERT INTO base_configurations(base_id,name,version,checked_at) VALUES (?,?,?,?)
                          ON CONFLICT(base_id) DO UPDATE SET name=excluded.name,version=excluded.version,checked_at=excluded.checked_at""",
                       (base_id,metadata["Name"],metadata["Version"],time.time()))
        if folder is not None:
            job_reports.event(folder,"facts",configuration=metadata["Name"],applied_version=metadata["Version"],
                              supplier=metadata["Vendor"])

    def refresh_registry_releases(self):
        if not self.its_registry_lock.acquire(blocking=False):
            raise ValueError("Чтение релизов ИТС уже выполняется.")
        try:
            with self.db() as db:
                profiles=db.execute("""SELECT COALESCE(c.name,'') config_name, COALESCE(c.version,'') config_version,
                        COALESCE(NULLIF(b.platform,''),?) effective_platform,COUNT(*) base_count
                    FROM bases b LEFT JOIN base_configurations c ON c.base_id=b.id
                    WHERE b.kind IN ('file','server')
                    GROUP BY config_name,config_version,effective_platform""",(self.default,)).fetchall()
            eligible=[p for p in profiles if p["config_name"] and p["config_version"] and p["effective_platform"]]
            counts=dict(found=0,no_offer=0,failed=0,
                        missing=sum(p["base_count"] for p in profiles)-sum(p["base_count"] for p in eligible))
            results=[]
            first_error=""

            def lookup(profile):
                name,version,platform,_=profile
                try:
                    params=releases.configuration_profile({"Name":name,"Version":version},platform,{"its_branch":"current"})
                    target,steps=releases.registry_offer(releases.latest(params),version)
                    return target,steps,""
                except releases.CATALOG_ERRORS as exc:
                    return None,None,str(exc)

            with ThreadPoolExecutor(max_workers=4,thread_name_prefix="dispatcher-its") as pool:
                for profile,(version,steps,error) in zip(eligible,pool.map(lookup,eligible)):
                    if version is None:
                        counts["failed"]+=profile["base_count"]
                        first_error=first_error or error
                        continue
                    counts["found" if version else "no_offer"]+=profile["base_count"]
                    results.append((profile["config_name"],profile["config_version"],profile["effective_platform"],version,now(),steps))
            with self.db() as db:
                db.executemany("""INSERT INTO its_registry_releases(config_name,config_version,platform,version,checked_at,steps)
                    VALUES (?,?,?,?,?,?)
                    ON CONFLICT(config_name,config_version,platform) DO UPDATE SET
                    version=excluded.version,checked_at=excluded.checked_at,steps=excluded.steps""",results)
            return {**counts,"error":first_error}
        finally:
            self.its_registry_lock.release()

    def read_job_configuration(self,job,folder,*,since=None,verify=False,timeout=15,session=None,base=None):
        with self.db() as db:
            base=dict(require(db,"bases",job["base_id"]) if base is None else base)
            cached=db.execute("SELECT checked_at FROM base_configurations WHERE base_id=?",(base["id"],)).fetchone()
        if base["kind"] not in ("file","server") or (since is not None and cached and cached["checked_at"]>=since):
            return None
        if session:
            base.update(session)
        platform=base["platform"] or self.default
        try:
            if not platform or not Path(platform).is_file():
                raise ValueError("Платформа 1С не найдена.")
            if base["kind"]=="file" and not (Path(base["connection"])/"1Cv8.1CD").is_file():
                raise ValueError("Файл 1Cv8.1CD не найден.")
            metadata=engine.applied_configuration(base,platform,folder,"verify-transition" if verify else "read-applied",
                                                  timeout=None if verify else timeout)
        except (OSError,ValueError,TimeoutExpired) as exc:
            if verify:
                raise
            self.log(folder,f"Не удалось прочитать конфигурацию БД и версию: {exc}")
            job_reports.event(folder,"facts",configuration_error=str(exc))
            return None
        self.remember_configuration(base["id"],metadata,folder)
        return metadata

    def forget_configuration(self,base_id):
        with self.db() as db:
            db.execute("DELETE FROM base_configurations WHERE base_id=?",(base_id,))

    def refresh_configuration(self):
        checked_at=time.time()
        with self.db() as db:
            db.execute("BEGIN IMMEDIATE")
            base=db.execute("""SELECT b.* FROM bases b LEFT JOIN base_configurations c ON c.base_id=b.id
                               LEFT JOIN configuration_attempts a ON a.base_id=b.id
                               WHERE b.kind IN ('file','server')
                                 AND (b.platform<>'' OR ?<>'')
                                 AND COALESCE(c.checked_at,0)<?
                                 AND COALESCE(a.attempted,0)<?
                                 AND NOT EXISTS (SELECT 1 FROM jobs j WHERE j.base_id=b.id AND j.status IN ('interrupted','running'))
                                 AND NOT EXISTS (SELECT 1 FROM designer_reservations d WHERE d.base_id=b.id)
                               ORDER BY COALESCE(c.checked_at,0),b.rowid LIMIT 1""",
                            (self.default or "",checked_at-CONFIGURATION_REFRESH_INTERVAL,checked_at-300)).fetchone()
            if base is None:
                return False
            db.execute("INSERT INTO designer_reservations VALUES (?)",(base["id"],))
            db.execute("""INSERT INTO configuration_attempts (base_id,attempted) VALUES (?,?)
                          ON CONFLICT(base_id) DO UPDATE SET attempted=excluded.attempted""",(base["id"],checked_at))
        try:
            if base["kind"]=="file" and not (Path(base["connection"])/"1Cv8.1CD").is_file():
                raise ValueError("Файл 1Cv8.1CD недоступен.")
            with tempfile.TemporaryDirectory(prefix="dispatcher-config-",dir=self.root) as temp:
                metadata=engine.applied_configuration(dict(base),base["platform"] or self.default,Path(temp),"configuration",timeout=15)
            self.remember_configuration(base["id"],metadata)
        except (OSError,ValueError,TimeoutExpired) as exc:
            with self.db() as db:
                db.execute("UPDATE configuration_attempts SET error=? WHERE base_id=? AND attempted=?",
                           (str(exc)[:500],base["id"],checked_at))
        finally:
            self.designer.release(base["id"])
        return True

    def record(self,job,path,kind,*,name=None):
        integrity=self.file_integrity(path) if kind in ("dt","zip","bak","pgdump") else None
        artifact_id=uid()
        with self.db() as db:
            db.execute("INSERT INTO artifacts VALUES(?,?,?,?,?,?)",
                       (artifact_id,job["id"],job["base_id"],name or path.name,str(path),kind))
            if integrity:
                db.execute("INSERT INTO artifact_integrity VALUES (?,?,?,?)",
                           (artifact_id,self.target_generation(db,job["base_id"]),*integrity))
        try:
            size=f" · {path.stat().st_size:,} байт".replace(","," ")
        except OSError:
            size=""
        self.log(self.root/"jobs"/job["id"],f"Сохранён файл {path.name} · {kind.upper()}{size}")

    def publish_backup(self,job,path,purpose):
        relative=engine.backup_location(job["base_name"],job["base_id"],job["id"],purpose,path.suffix[1:])
        target=self.root/"backups"/relative
        target.parent.mkdir(parents=True,exist_ok=True)
        return path.rename(target)

    def record_backup(self,job,path,purpose):
        saved=self.publish_backup(job,path,purpose)
        self.record(job,saved,saved.suffix[1:])
        return saved

    def log(self,folder,text):
        job_reports.log(folder,text)

    def report_start(self,folder,base,platform,args):
        location=base["connection"]
        if base["kind"]=="web":
            address=urlsplit(location)
            location=f"{address.scheme}://{address.netloc}"
        job_reports.event(folder,"start",base_kind=base["kind"],location=location,
                          platform=platform,trigger=args.get("trigger"),schedule=args.get("schedule_name"))
        facts={label:args[key] for key,label in (("fingerprint","input_sha256"),("prebackup_fingerprint","prebackup_sha256"),
                                                ("extension","extension"),("source_version","source_version"))
               if key in args}
        if "path" in args:
            facts["input_file"]=Path(args["path"]).name
        if facts:
            job_reports.event(folder,"facts",**facts)

    def available_packages(self,roots, *, scoped=False, allow_test=False, include_downloads=False, allow_empty=False):
        unique={}
        for root in roots:
            for package in engine.discover(root):
                unique[package["path"].casefold()]=package
        rows=list(unique.values())
        with self.db() as db:
            testing={r["path"].casefold() for r in db.execute("SELECT path FROM packages WHERE origin='test'")}
            if not allow_test:
                rows=[r for r in rows if r["path"].casefold() not in testing]
            for row in rows:
                self.save_package(db,row,"scan")
            known={r["path"].casefold() for r in rows}
            paths=[r["path"] for r in db.execute("SELECT path,origin FROM packages WHERE origin<>'scan'") if
                   (allow_test or r["origin"]!="test") and
                   (not scoped or (include_downloads and r["origin"]=="download") or
                    any(Path(r["path"]).is_relative_to(root) for root in roots))]
        for path in paths:
            if path.casefold() not in known:
                try:
                    rows.append(engine.package_info(Path(path)))
                except (ValueError,OSError):
                    continue
        if not allow_empty and not rows and not any(root.is_dir() for root in roots):
            raise ValueError("Каталог шаблонов недоступен и в диспетчере нет доступных пакетов.")
        return rows

    def run_chain(self,job,base,folder,route,meta,policy,override):
        steps=0
        session={key:base[key] for key in ("permission_code","sessions_prepared") if key in base}
        effective=dict(policy,patch_online=override.get("patch_online",policy["patch_online"]))
        operation=UpdateOperation(job,effective,base.copy())
        try:
            for index,selected in enumerate(route):
                job_control.check()
                if policy["deadline"] and datetime.now()>=datetime.fromisoformat(policy["deadline"]):
                    return "warning",f"Достигнуто время остановки. Подтверждено переходов: {steps}."
                target=selected["version"]
                stamp=engine.sha(Path(selected["path"]))
                if selected.get("approved_sha") and stamp!=selected["approved_sha"]:
                    raise ValueError("Файл подтверждённого плана изменился. Подготовьте новый план.")
                with self.db() as db:
                    package=db.execute("SELECT id FROM packages WHERE path=?",(selected["path"],)).fetchone()
                    if package is None:
                        raise ValueError("Пакет из плана больше не зарегистрирован.")
                    args=dict(path=selected["path"],package_id=package[0],fingerprint=stamp,parent_id=job["id"],override=override,
                              trigger="chain",source_version=meta["Version"],target_version=target,
                              last_step=index==len(route)-1)
                    if selected.get("approved_sha"):
                        args["approved_context"]=self.plan_context(base,base["platform"] or self.default,meta,effective,
                                                                   update_ceiling(base,effective))
                    child_id=self.enqueue(db,base,"update",args)
                    db.execute("UPDATE jobs SET status='running',message='Выполняется шаг цепочки' WHERE id=?",(child_id,))
                    child=dict(require(db,"jobs",child_id))
                self.log(folder,f"Переход {meta['Version']} → {target} · задание {child_id}")
                status,message,verified=self.run_job(child,target_version=target,session=session,update_operation=operation)
                if status!="success":
                    message=f"Подтверждено переходов: {steps}. Цепочка остановлена на {target}. {message}"
                    break
                meta=verified
                steps+=1
            else:
                return "success",f"Подтверждено переходов: {steps}. Версия конфигурации {meta['Version']}."
        except (com_bridge.OutcomeUnknown,job_control.Interrupted):
            raise
        except Exception as exc:
            status,message="error",str(exc)
        if status=="error" and operation.started and effective["rollback"]:
            return self.rollback_update(operation,base,base["platform"] or self.default,folder,message)
        return status,message

    def latest_route(self,folder,rows,meta,platform,policy,maximum):
        target=""
        reason=""
        lookup_failed=False
        if policy["search_online"]:
            try:
                with job_reports.step(folder,"Поиск актуального релиза",method="Каталог 1С:ИТС") as step:
                    update=releases.latest(releases.configuration_profile(meta,platform,policy))
                    target=releases.offered_version(update)
                    step["output"]=target or "Каталог не предложил релиз."
            except releases.CATALOG_ERRORS as exc:
                reason=f"Поиск в ИТС недоступен. Используются локальные пакеты. {exc}"
                lookup_failed=True
            if not reason and not target:
                reason="ИТС не предложил релиз. Используются локальные пакеты."
        else:
            reason="Поиск в ИТС отключён. Используются локальные пакеты."

        current=meta["Version"]
        limit=maximum
        if target:
            job_reports.event(folder,"facts",its_target=target)
            if engine.within_limit(target,current):
                return [],target,"",False
            if not limit or engine.within_limit(target,limit):
                limit=target
        options=dict(sequential=policy["route"]=="sequential",cf_route=policy["cf_route"],enforce_platform=False,
                     package_priority=policy["package_priority"])
        steps=policy["max_steps"] or None
        downloaded=[]
        if target:
            download_errors=[]
            try:
                with job_reports.step(folder,"Получение маршрута ИТС и недостающих пакетов",method="Каталог 1С:ИТС") as step:
                    download_dir=Path(policy["download_dir"]) if policy["download_dir"] else self.root/"downloads"
                    catalog,downloaded=releases.resolve_release(update,policy["its_login"],policy["its_password"],download_dir,
                        local=rows,maximum=limit,on_error=download_errors.append)
                    if download_errors:
                        step.update(status="warning",output="\n".join(download_errors))
            except releases.CATALOG_ERRORS as exc:
                reason=f"Маршрут ИТС недоступен. Используются локальные пакеты. {exc}"
            else:
                with self.db() as db:
                    for row in downloaded:
                        self.save_package(db,row,"download")
                        self.log(folder,f"Скачан {row['kind']} {row['version']} · {row['path']}")
                job_reports.event(folder,"facts",registered_count=len(downloaded))
                allowed=self.eligible_releases([row for row in catalog if row is not None],meta,platform,folder,policy,limit)
                paths={row["path"] for row in allowed}
                route=[]
                previous=meta
                for row in catalog:
                    if row is None or row["path"] not in paths or not engine.compatible(
                            [row],previous,platform,cf_route=policy["cf_route"],enforce_platform=False):
                        break
                    route.append(row)
                    previous={**previous,"Version":row["version"]}
                if route and len(route)==len(catalog) and (limit!=target or previous["Version"]==target):
                    description=" → ".join([current,*(row["version"] for row in route)])
                    self.log(folder,"Маршрут 1С:ИТС · "+description)
                    job_reports.event(folder,"facts",its_route=description)
                    return route[:steps],target,"",lookup_failed
                reason="Маршрут ИТС недоступен целиком. Используется резервный маршрут по доступным пакетам."
        allowed=self.eligible_releases([*rows,*downloaded],meta,platform,folder,policy,limit)
        route=engine.release_chain(allowed,meta,platform,new_paths={row["path"] for row in downloaded},**options)
        return route[:steps],target,reason,lookup_failed

    def finish_latest(self,job,base,folder,route,meta,policy,override,target,reason,lookup_failed):
        current=meta["Version"]
        if target and engine.within_limit(target,current):
            return "success",f"Установлена версия {current}. Релиз по данным ИТС — {target}."
        if reason:
            self.log(folder,reason)
            override={**override,"patch_online":False}
        planned=route[-1]["version"] if route else current
        job_reports.event(folder,"facts",route=" → ".join([current,*(row["version"] for row in route)]))
        result=""
        if target and planned!=target:
            result=f"Целевой релиз ИТС {target} за этот запуск недостижим. "
        if route:
            status,message=self.run_chain(job,base,folder,route,meta,policy,override)
            if status=="success" and result:
                status="warning"
        else:
            status="warning" if result or lookup_failed else "success"
            message=f"Нет допустимых переходов. Установлена версия {current}."
        return status," ".join(part for part in (result.strip(),message,reason) if part)

    def run_latest(self,job,base,platform,folder,rows,meta,policy,override,maximum):
        route,target,reason,lookup_failed=self.latest_route(folder,rows,meta,platform,policy,maximum)
        return self.finish_latest(job,base,folder,route,meta,policy,override,target,reason,lookup_failed)

    @staticmethod
    def plan_context(base,platform,meta,policy,maximum):
        settings={key:policy[key] for key,field in update_policy.DEFINITIONS.items()
                  if field["kind"]!="secret" and key in policy}
        if "server_1c" in policy:
            settings["server_1c"]={key:value for key,value in policy["server_1c"].items() if key!="password"}
        if policy.get("force_terminate_sessions"):
            settings["force_terminate_sessions"]=True
        context=(base["kind"],base["connection"],base["user"],base["run_bsp"],
                 platform,meta,maximum,settings)
        return hashlib.sha256(json.dumps(context,sort_keys=True).encode()).hexdigest()

    def prepare_latest(self,folder,rows,base,platform,meta,policy,maximum):
        route,target,reason,lookup_failed=self.latest_route(folder,rows,meta,platform,policy,maximum)
        steps=[dict(version=row["version"],path=row["path"],approved_sha=engine.sha(Path(row["path"])),
                    platform=maintenance.required_platform(row,policy)) for row in route]
        summary=dict(current=meta["Version"],target=target,route=[step["version"] for step in steps],
                     source=reason or "Маршрут по данным 1С:ИТС.",
                     platform=Path(platform).parent.parent.name,
                     requirements=list(dict.fromkeys(step["platform"] for step in steps if step["platform"])),
                     bsp=policy["bsp_mode"]!="none")
        plan=dict(format=2,context=self.plan_context(base,platform,meta,policy,maximum),steps=steps,target=target,
                  reason=reason,lookup_failed=lookup_failed)
        (folder/"update-plan.json").write_text(json.dumps(plan,ensure_ascii=False),encoding="utf-8")
        job_reports.event(folder,"facts",update_preview=summary)
        if steps:
            return "success","План готов. Изменения в базу не вносились."
        status="warning" if lookup_failed or target and not engine.within_limit(target,meta["Version"]) else "success"
        return status,"Нет доступных переходов для текущей версии."

    def apply_prepared(self,job,base,folder,platform,meta,policy,override,maximum,preview_id):
        try:
            plan=json.loads((self.root/"jobs"/preview_id/"update-plan.json").read_text(encoding="utf-8"))
        except (OSError,ValueError) as exc:
            raise ValueError("План недоступен. Подготовьте новый план обновления.") from exc
        if plan.get("format")!=2:
            raise ValueError("План подготовлен прежней версией диспетчера. Подготовьте новый план обновления.")
        if plan["context"]!=self.plan_context(base,platform,meta,policy,maximum):
            raise ValueError("Версия базы или настройки изменились. Подготовьте новый план обновления.")
        for step in plan["steps"]:
            path=Path(step["path"])
            if not path.is_file() or engine.sha(path)!=step["approved_sha"]:
                raise ValueError("Файл подтверждённого плана изменился. Подготовьте новый план.")
            package=engine.package_info(path)
            if package["version"]!=step["version"] or maintenance.required_platform(package,policy)!=step["platform"]:
                raise ValueError("Сведения о поставке изменились. Подготовьте новый план.")
        if not plan["steps"]:
            raise ValueError("В подтверждённом плане нет переходов.")
        return self.finish_latest(job,base,folder,plan["steps"],meta,policy,override,plan["target"],
                                  plan["reason"],plan["lookup_failed"])

    def eligible_releases(self,rows,meta,platform,folder,policy,maximum):
        log=lambda message:self.log(folder,message)
        catalog_count=len(rows)
        rows=[row for row in rows if row["product"].casefold()==meta["Name"].casefold()
              and (not row["vendor"] or row["vendor"].casefold()==meta["Vendor"].casefold())]
        job_reports.event(folder,"facts",configuration=meta["Name"],applied_version=meta["Version"],
                          supplier=meta["Vendor"],catalog_count=catalog_count,product_count=len(rows),max_version=maximum)
        allowed=[]
        for candidate in rows:
            if maximum and not engine.within_limit(candidate["version"],maximum):
                continue
            try:
                maintenance.check_platform(candidate,policy,platform,log)
            except ValueError as exc:
                log(f"Пропущен {candidate['name']}: {exc}")
                continue
            allowed.append(candidate)
        allowed=maintenance.unique_packages(allowed)
        job_reports.event(folder,"facts",eligible_count=len(allowed))
        return allowed

    def execute(self,job,session=None,update_operation=None):
        folder=self.root/"jobs"/job["id"]
        folder.mkdir(parents=True,exist_ok=True)
        if job["action"]=="send_archives":
            return self.send_archives(job,folder)
        if job["action"] in publications.ACTION_IDS:
            with self.db() as db:
                base=dict(require(db,"bases",job["base_id"]))
                args=json.loads(job["args"])
                self.validate_selected_inputs(db,base,args)
                entry,profile=publications.selected(db,base["id"],base["name"])
            self.report_start(folder,base,profile["platform"],args)
            return publications.execute(self,job["action"],base,entry,profile,folder)
        with self.db() as db:
            args=json.loads(job["args"])
            override=args.get("override",{})
            if update_operation is None:
                base=dict(require(db,"bases",job["base_id"]))
                policy=update_policy.effective(db,base,override,secrets=True)
                backup_method,sql_profile=sql_profiles.effective(db,base)
                base=sql_profiles.apply(base,sql_profile)
            else:
                base=update_operation.base.copy()
                policy=update_operation.policy
                backup_method,sql_profile="dt",None
            platform=(base["platform"] or self.default) if base["kind"] in ("file","server") else ""
            self.report_start(folder,base,platform,args)
            settings=dict(db.execute("SELECT key,value FROM settings"))
            native_backup=(session or {}).get("native_backup",
                job["action"]=="sql_backup" or (job["action"]=="backup" and backup_method=="sql"))
            if update_operation is None and base["kind"]=="server" and (job["action"] in UPDATE_ACTIONS or args.get("prepare")):
                policy["server_1c"]=server_profiles.access(db,base)
            if native_backup and sql_profile is not None and not base["sql_database"]:
                backup_access=server_profiles.access(db,base)
            else:
                backup_access=None
            scoped=("source_dirs" in update_policy.settings(db,"base",base["id"]) or
                    "source_dirs" in update_policy.settings(db,"group",base["update_group"]))
            pending=db.execute("SELECT applied,job_id FROM pending_config WHERE base_id=?",(base["id"],)).fetchone()
        if session:
            base.update(session)
        action=job["action"]
        maximum=update_ceiling(base,policy)
        self.log(folder,f"{LABELS[action]} · {base['name']}")
        if action=="launch":
            return "error","Операция открытия базы больше недоступна."
        if action=="import_backup":
            source=self.external_dt(args["path"])
            self.record_backup(job,self.copy_external_dt(source,folder),"imported")
            return "success","Внешняя копия DT сохранена в каталоге диспетчера."
        if args.get("path") and args.get("fingerprint"):
            self.log(folder,f"Входной файл {Path(args['path']).name} · ожидаемый SHA-256 {args['fingerprint']}")
        if pending and action in (*UPDATE_ACTIONS,"find","plan_update","inspect") and action!="commit_config":
            if not engine.pending_changes(base,platform,folder,"review-current-state"):
                with self.db() as db:
                    db.execute("DELETE FROM pending_config WHERE base_id=?",(base["id"],))
                pending=None
                self.log(folder,"Платформа подтвердила, что подготовленные изменения уже применены к БД.")
        if pending and action in ("update_rib","maintain_patches","refresh_extensions","apply_patch"):
            raise ValueError("Сначала примените подготовленную конфигурацию БД или восстановите резервную копию.")
        if action=="legacy_zip":
            with job_reports.step(folder,"Архивирование и проверка копии базы 7.7",method="ZIP"):
                dump=legacy.archive(Path(base["connection"]),folder)
            dump=self.record_backup(job,dump,"legacy")
            if settings["delivery"]:
                self.queue_delivery(job,dump,settings["delivery"])
            return "success","Создан и проверен архив файловой базы 7.7."
        paused=update_pause_reason(base,policy,action,args)
        if paused:
            return "warning",paused
        if native_backup or action=="vss_backup":
            if native_backup and sql_profile is None:
                raise ValueError("Выберите подключение к СУБД в карточке базы.")
            if backup_access is not None:
                with job_reports.step(folder,"Определение имени базы в СУБД"):
                    base["sql_database"]=maintenance.registered_database(base,platform,backup_access)
            method={"mssql":"Microsoft SQL Server","postgres":"PostgreSQL"}.get(base["sql_kind"],"СУБД") if native_backup else "VSS"
            with job_reports.step(folder,"Создание и проверка резервной копии",method=method):
                dump=(native_backups.database_backup if native_backup else native_backups.shadow_backup)(base,folder)
            dump=self.record_backup(job,dump,"backup" if native_backup else "vss")
            if settings["delivery"]:
                self.queue_delivery(job,dump,settings["delivery"])
            return "success","Создан и проверен "+dump.name
        if action in ("download_updates","download_test"):
            return self.download_releases(action,base,platform,folder,policy)
        if action=="update_latest" and args.get("preview_id"):
            meta=engine.applied_configuration(base,platform,folder,"current-configuration")
            return self.apply_prepared(job,base,folder,platform,meta,policy,override,maximum,args["preview_id"])
        if action in ("find","auto_update","update_chain","plan_update","update_latest"):
            roots=maintenance.roots(settings["release_source"],policy,scoped)
            if policy["allow_test"] and policy["test_source_dir"]:
                roots.append(Path(policy["test_source_dir"]))
            with job_reports.step(folder,"Чтение каталогов обновлений") as step:
                step["output"]="\n".join(map(str,roots))
                rows=self.available_packages(roots,scoped=scoped,allow_test=policy["allow_test"],
                                             include_downloads=action=="update_latest" or args.get("prepare"),
                                             allow_empty=action=="update_latest" or args.get("prepare"))
            if not policy["allow_test"] and policy["test_source_dir"]:
                test_root=Path(policy["test_source_dir"]).resolve()
                rows=[row for row in rows if not Path(row["path"]).is_relative_to(test_root)]
            meta=engine.applied_configuration(base,platform,folder,"current-configuration")
            self.remember_configuration(base["id"],meta,folder)
            if pending:
                self.log(folder,"Маршрут рассчитан от последней применённой конфигурации БД.")
            self.log(folder,f"Конфигурация: {meta['Name']} {meta['Version']} ({meta['Vendor']})")
            if args.get("prepare"):
                return self.prepare_latest(folder,rows,base,platform,meta,policy,maximum)
            if action=="update_latest":
                return self.run_latest(job,base,platform,folder,rows,meta,policy,override,maximum)
            allowed=self.eligible_releases(rows,meta,platform,folder,policy,maximum)
            features=dict(cf_route=policy["cf_route"],enforce_platform=False,package_priority=policy["package_priority"])
            if action in ("update_chain","plan_update"):
                route=engine.release_chain(allowed,meta,platform,sequential=policy["route"]=="sequential",**features)
                if policy["max_steps"]:
                    route=route[:policy["max_steps"]]
                job_reports.event(folder,"facts",route=" → ".join([meta["Version"],*(r["version"] for r in route)]))
                if action=="plan_update":
                    for candidate in route:
                        self.log(folder,candidate["version"]+" · "+candidate["path"])
                    return "success","Маршрут: "+" → ".join([meta["Version"],*(r["version"] for r in route)])
                return self.run_chain(job,base,folder,route,meta,policy,override)
            options=engine.compatible(allowed,meta,platform,**features)
            job_reports.event(folder,"facts",compatible_count=len(options))
            for candidate in options:
                self.log(folder,f"Допустимый переход на {candidate['version']} · {candidate['path']}")
            if not options:
                return "success","В каталоге нет более нового CFU с подтверждённым переходом для этой версии."
            if action=="find":
                return "success",f"Подходящих пакетов: {len(options)}. Доступен переход на {options[0]['version']}."
            preferred=options[0]
            if sum(option["version"]==preferred["version"] and option["kind"]==preferred["kind"] for option in options)>1:
                raise ValueError("Найдено несколько файлов одного релиза. Выберите пакет вручную.")
            action="update"
            args.update(path=preferred["path"],fingerprint=engine.sha(Path(preferred["path"])))
            job_reports.event(folder,"facts",input_sha256=args["fingerprint"],source_version=meta["Version"])
            self.log(folder,f"Выбран релиз {preferred['version']}")
        if not platform or not Path(platform).is_file():
            raise ValueError("Платформа 1С не найдена.")
        self.log(folder,"Платформа "+platform)
        if action=="check":
            if base["kind"]=="file" and not (Path(base["connection"])/"1Cv8.1CD").is_file():
                raise ValueError("Файл 1Cv8.1CD в каталоге базы не найден.")
            if engine.try_com(base,platform,folder,"check-connection","ping",timeout=CHECK_TIMEOUT) is True:
                return "success","COM подключился к базе с сохранёнными параметрами."
            engine.designer(base,platform,["/DumpDBCfgList","-AllExtensions"],folder,"check-connection")
            return "success","Конфигуратор подключился к базе с сохранёнными параметрами."
        if action=="inspect":
            meta=engine.try_com(base,platform,folder,"inspect-applied","metadata",include_pending=True)
            if meta is None:
                main=engine.configuration_from_files(base,platform,folder,"inspect")
                meta=json.loads(pending["applied"]) if pending else engine.applied_configuration(base,platform,folder,"inspect-applied")
                changed=bool(pending) or meta!=main
            else:
                main=None
                changed=meta.pop("Changed")
            self.remember_configuration(base["id"],meta,folder)
            warnings=[]
            if changed:
                try:
                    main=main or engine.configuration_from_files(base,platform,folder,"inspect-main")
                    job_reports.event(folder,"facts",main_version=main["Version"])
                    self.log(folder,f"Версия основной конфигурации {main['Version']} ожидает применения к БД.")
                except ValueError as exc:
                    warnings.append("Основная конфигурация ожидает применения, её версию прочитать не удалось.")
                    self.log(folder,str(exc))
            try:
                names,extensions=maintenance.extension_inventory(base,platform,folder)
                if names is not None:
                    job_reports.event(folder,"facts",extensions_count=len(names))
                self.log(folder,extensions or "Платформа не перечислила расширений.")
            except ValueError as exc:
                warnings.append("Не удалось прочитать список расширений.")
                self.log(folder,str(exc))
            message=f"{meta['Name']} · {meta['Version']} · {meta['Vendor']}"
            return ("warning",message+". "+" ".join(warnings)) if warnings else ("success",message)
        if action=="verify_db":
            maintenance.check_database(base,platform,folder,"refs","verify-database")
            return "success","Штатная проверка логической и ссылочной целостности завершилась."
        if action=="reindex_db":
            maintenance.check_database(base,platform,folder,"reindex","reindex-database")
            return "success","Реиндексация таблиц ИБ завершилась."
        if action=="repair_db":
            dump=engine.make_dump(base,platform,folder,"before-change")
            dump=self.record_backup(job,dump,"before-change")
            if settings["delivery"]:
                self.queue_delivery(job,dump,settings["delivery"])
            try:
                maintenance.check_database(base,platform,folder,"repair","repair-database")
                maintenance.check_database(base,platform,folder,"refs","verify-repair")
            except (ValueError,OSError,TimeoutExpired) as exc:
                return "interrupted",f"Результат исправления не подтверждён. Предоперационная DT сохранена. {exc}"
            return "success","Тестирование и исправление ИБ завершено. Выполнена контрольная проверка."
        tag="before-change" if action in MUTATIONS else "backup"
        if action in MUTATIONS and "path" in args:
            with job_reports.step(folder,"Проверка контрольной суммы входного файла",method="SHA-256"):
                if engine.sha(Path(args["path"]))!=args["fingerprint"]:
                    raise ValueError("Содержимое выбранного файла изменилось. Создайте новое задание.")
        can_bsp=True
        if action in ("update","load_cf"):
            package=engine.package_info(Path(args["path"]))
            job_reports.event(folder,"facts",package=package["name"],package_kind=package["kind"],
                              target_version=package["version"],max_version=maximum)
            if maximum and not engine.within_limit(package["version"],maximum):
                raise ValueError("Версия пакета неизвестна или выше установленного предела.")
            can_bsp=maintenance.check_platform(package,policy,platform,lambda message:self.log(folder,message))
        if action=="restore" and args.get("new_target") and Path(base["connection"]).exists():
            raise ValueError("Папка для новой базы уже существует. Выберите другой путь.")
        if action=="restore" and base["kind"]=="file" and not Path(base["connection"]).exists():
            with engine.staged_input(Path(args["path"]),args["fingerprint"],folder) as source:
                self.forget_configuration(base["id"])
                engine.restore_new(base,platform,source,folder)
            return "success","Новая файловая база создана и восстановлена из DT."
        if args.get("approved_context"):
            applied=engine.applied_configuration(base,platform,folder,"before-version")
            if args["approved_context"]!=self.plan_context(base,platform,applied,policy,maximum):
                raise ValueError("Версия базы или настройки изменились. Подготовьте новый план обновления.")
        if action=="update" and Path(args["path"]).suffix.lower()==".cfu":
            if package["from_versions"]:
                meta=applied if args.get("approved_context") else engine.applied_configuration(base,platform,folder,"before-version")
                job_reports.event(folder,"facts",source_version=meta["Version"],configuration=meta["Name"],supplier=meta["Vendor"])
                if meta["Version"] not in package["from_versions"]:
                    raise ValueError(f"Версия базы {meta['Version']} отсутствует в списке переходов поставки.")
                if package["product"] and meta["Name"].casefold()!=package["product"].casefold():
                    raise ValueError("Конфигурация базы отличается от указанной в манифесте поставки.")
        if action in ("update","load_cf") and update_operation is None:
            args["expected_version"]=package["version"]
        if action in ("update","load_cf","update_repository","update_rib","commit_config"):
            return self.apply_release(job,base,platform,folder,policy,action,args,settings["delivery"],can_bsp,
                                      update_operation=update_operation)
        self.log(folder,"Начата выгрузка "+("конфигурации" if action=="export_cf" else "базы"))
        dump=engine.make_dump(base,platform,folder,tag, "cf" if action=="export_cf" else "dt")
        dump=self.record_backup(job,dump,"config" if action=="export_cf" else tag)
        deliverable=dump
        if action=="backup_zip":
            with job_reports.step(folder,"Сжатие выгрузки и проверка архива",method="ZIP"):
                deliverable=engine.compress_dump(dump)
            self.record(job,deliverable,"zip")
        if settings["delivery"]:
            self.queue_delivery(job,deliverable,settings["delivery"])
            self.log(folder,"Копия поставлена в очередь доставки.")
        if action in ("maintain_patches","refresh_extensions"):
            if action=="maintain_patches":
                self.maintain_patches(base,platform,folder,policy)
            else:
                self.refresh_extensions(base,platform,folder,policy)
            summary="Настроенные действия выполнены."
        elif action=="restore":
            self.log(folder,"Восстановление из выбранной выгрузки")
            with engine.staged_input(Path(args["path"]),args["fingerprint"],folder) as source:
                self.forget_configuration(base["id"])
                engine.designer(base,platform,["/RestoreIB",source],folder,"restore")
            with self.db() as db:
                db.execute("DELETE FROM pending_config WHERE base_id=?",(base["id"],))
            summary="База восстановлена из DT."
        elif action in PATCH_ACTIONS:
            extension=args.get("extension") or Path(args["path"]).stem
            if not re.fullmatch(r"EF_[A-Za-z0-9_]+",extension,re.I):
                raise ValueError("Неизвестное имя исправления.")
            if action=="apply_patch":
                maintenance.extension_update(base,platform,folder,Path(args["path"]),extension,"apply-extension",
                                             fingerprint=args["fingerprint"])
                summary=f"Установлено исправление {extension}."
            else:
                maintenance.extension_remove(base,platform,folder,extension,"remove-extension")
                summary=f"Удалено исправление {extension}."
        else:
            summary=f"Создан {deliverable.name}."
        return "success",summary

    def download_releases(self,action,base,platform,folder,policy):
        if action=="download_test":
            directory=Path(policy["test_source_dir"])
            if not policy["test_source_dir"] or not directory.is_dir():
                raise ValueError("Укажите отдельную папку ознакомительных поставок.")
            rows=[r for r in engine.discover(directory) if r["kind"] in ("CF","CFU")]
            if policy["test_min_version"]:
                rows=[r for r in rows if r["version"] and engine.within_limit(policy["test_min_version"],r["version"])]
            for row in rows:
                row["channel"]="test"
            origin="test"
        else:
            if not policy["search_online"]:
                raise ValueError("Поиск на сайте 1С отключён.")
            data=engine.applied_configuration(base,platform,folder,"download-version")
            self.remember_configuration(base["id"],data,folder)
            profile=dict(**releases.configuration_profile(data,platform,policy),login=policy["its_login"],password=policy["its_password"])
            with job_reports.step(folder,"Поиск и загрузка поставок",method="Каталог 1С:ИТС"):
                rows=releases.download(profile,Path(policy["download_dir"]) if policy["download_dir"] else self.root/"downloads")
            origin="download"
        with self.db() as db:
            for row in rows:
                self.save_package(db,row,origin)
                self.log(folder,f"{row['kind']} · {row['version']} · {row['path']}")
        job_reports.event(folder,"facts",registered_count=len(rows))
        return "success",f"Поставок зарегистрировано: {len(rows)}."

    def maintain_patches(self,base,platform,folder,policy):
        if not (policy["patch_revoke"] or policy["patch_apply"] or policy["patch_online"]):
            raise ValueError("Включите обслуживание EF и укажите источник в настройках обновления.")
        data=engine.applied_configuration(base,platform,folder,"patch-version")
        self.remember_configuration(base["id"],data,folder)
        if policy["patch_revoke"] or policy["patch_apply"]:
            if not policy["patch_dir"]:
                raise ValueError("Укажите папку исправлений EF.")
            maintenance.local_patches(base,platform,folder,policy,data["Name"],data["Version"],
                                      lambda msg:self.log(folder,msg))
        if policy["patch_online"]:
            self.online_patches(base,platform,folder,policy,data)

    def online_patches(self,base,platform,folder,policy,data):
        names={name.casefold():name for name in maintenance.extensions(base,platform,folder)}
        product,version=releases.catalog_product(data["Name"]),data["Version"]
        releases.profile(dict(product=product,version=version,platform=Path(platform).parent.parent.name))
        with self.db() as db:
            known=[r["ueid"] for r in db.execute("SELECT name,ueid FROM patch_ids WHERE base_id=?",(base["id"],))
                   if r["name"].casefold() in names]
        items=releases.patch_info(product,version,known)
        needed=[]
        for item in items:
            name=item.get("name","")
            if not re.fullmatch(r"EF_[A-Za-z0-9_]+",name,re.I):
                continue
            known_name=names.get(name.casefold())
            if item.get("status")=="revocation" and known_name:
                maintenance.extension_remove(base,platform,folder,known_name,"online-revoke-"+known_name)
                self.log(folder,"Снят отозванный патч "+known_name)
            elif item.get("status")=="publish" and not known_name and any(
                row.get("programName")==product and row.get("versionNumber")==version for row in (item.get("applyToVersion") or [])
            ):
                needed.append(item)
        for name,path in releases.download_patches(needed,policy["its_login"],policy["its_password"],folder):
            maintenance.extension_update(base,platform,folder,path,name,"online-"+name)
            match=next(i for i in needed if i["name"]==name)
            with self.db() as db:
                db.execute("INSERT OR REPLACE INTO patch_ids VALUES (?,?,?)",(base["id"],name,match["ueid"]))
            self.log(folder,"Установлен патч 1С "+name)

    @staticmethod
    def scheduled_action(action,base):
        return "legacy_zip" if action=="backup" and base["kind"]=="legacy" else action

    def save_group_schedule(self,db,data,old=None,*,legacy=None):
        name=clean(data.get("name",""),150)
        clock=clean(data.get("time",""),5)
        bases,actions,days=(data.get(key) for key in ("base_ids","actions","days"))
        repeats=data.get("retries",0)
        if not name or not re.fullmatch(r"(?:[01]\d|2[0-3]):[0-5]\d",clock):
            raise ValueError("Укажите название и время группового расписания.")
        if type(repeats) is not int or not 0<=repeats<=3:
            raise ValueError("Укажите число повторов от 0 до 3.")
        if not isinstance(bases,list) or not 1<=len(bases)<=500 or any(not isinstance(i,str) for i in bases):
            raise ValueError("Выберите от одной до 500 баз.")
        if not isinstance(days,list) or not days or any(type(day) is not int or not 0<=day<=6 for day in days):
            raise ValueError("Выберите дни недели.")
        if not isinstance(actions,list) or not 1<=len(actions)<=20 or any(not isinstance(action,str) for action in actions):
            raise ValueError("Выберите доступные групповые операции.")
        previous=json.loads(old["plan"]) if old is not None else {}
        saved_actions=[legacy["action"]] if legacy is not None else previous.get("actions",[])
        if Counter(action for action in actions if action not in SCHEDULE_ACTIONS)-Counter(saved_actions):
            raise ValueError("Выберите операции из списка. Прежние операции можно сохранить или удалить.")
        previous_packages=previous.get("packages",[])
        if legacy is not None and legacy["action"]=="update" and legacy["package_id"]:
            previous_packages=[dict(package_id=legacy["package_id"],fingerprint=legacy["fingerprint"])]
        approved={step["package_id"]:step["fingerprint"] for step in previous_packages if step}
        packages=data.get("package_ids",{})
        if not isinstance(packages,dict) or not packages.keys()<={str(i) for i,a in enumerate(actions) if a=="update"}:
            raise ValueError("Проверьте пакеты обновления в расписании.")
        base_ids=list(dict.fromkeys(bases))
        selected_bases=[require(db,"bases",base_id) for base_id in base_ids]
        inputs={}
        steps=[]
        for index,action in enumerate(actions):
            package_id=packages.get(str(index),"")
            if action=="update" and not isinstance(package_id,str):
                raise ValueError("Выберите пакет для каждого обновления из файла.")
            package=None
            for base in selected_bases:
                _,_,args=self.selection(db,{**data,"action":self.scheduled_action(action,base),"base_id":base["id"],"package_id":package_id},
                                        inputs=inputs)
                if action=="update":
                    package=dict(package_id=args["package_id"],
                                 fingerprint=approved.get(package_id) or args["fingerprint"])
            steps.append(package)
        plan=dict(base_ids=base_ids,actions=actions,days=sorted(set(days)),
                  time=clock,retries=repeats)
        if any(steps):
            plan["packages"]=steps
        if "send_archives" in actions:
            plan.update(archive_storage.send_options(db,data))
        existing=old if old is not None else legacy
        item=existing["id"] if existing is not None else uid()
        enabled=bool(existing["enabled"]) if existing is not None else True
        if data.get("windows") is True:
            if self.service_mode:
                raise ValueError("Служба Windows сама выполняет расписание диспетчера.")
            if self.root!=(Path(os.environ["LOCALAPPDATA"])/"Dispatcher1C").resolve():
                raise ValueError("Планировщик Windows доступен для рабочего профиля диспетчера.")
            if data.get("confirm_windows") is not True:
                raise ValueError("Подтвердите создание задания в Планировщике Windows.")
            plan["windows"]=True
            if enabled:
                startup.windows_schedule(item,plan,True)
        elif enabled and previous.get("windows"):
            startup.windows_schedule(item,{},False)
        current=datetime.now()
        last=current.date().isoformat() if clock<=current.strftime("%H:%M") else ""
        if existing is not None:
            last=max(last,existing["last_day"] or "")
        if old is not None:
            db.execute("""DELETE FROM group_schedule_runs WHERE schedule_id=? AND outcome='blocked'
                AND base_id NOT IN (SELECT value FROM json_each(?))""",(item,json.dumps(plan["base_ids"])))
            db.execute("UPDATE group_schedules SET name=?,plan=?,last_day=? WHERE id=?",
                       (name,json.dumps(plan),last,item))
        else:
            db.execute("""INSERT INTO group_schedules(id,name,plan,last_day,enabled) VALUES (?,?,?,?,?)""",
                       (item,name,json.dumps(plan),last,enabled))
            if legacy is not None:
                db.execute("DELETE FROM schedules WHERE id=?",(item,))
        self.wake.set()
        return item

    def queue_group_schedules(self,db,current):
        today=current.date().isoformat()
        for row in list(db.execute("SELECT * FROM group_schedules WHERE enabled")):
            plan=json.loads(row["plan"])
            clock=plan["time"]
            if current.weekday() not in plan["days"] or row["last_day"]==today or current.strftime("%H:%M")<clock:
                continue
            for base_id in plan["base_ids"]:
                previous=db.execute("""SELECT outcome FROM group_schedule_runs
                    WHERE schedule_id=? AND base_id=? AND day=?""",(row["id"],base_id,today)).fetchone()
                if previous and previous[0]=="scheduled":
                    continue
                base=require(db,"bases",base_id)
                if db.execute("SELECT 1 FROM jobs WHERE base_id=? AND status='interrupted'",(base_id,)).fetchone():
                    db.execute("INSERT OR IGNORE INTO group_schedule_runs VALUES (?,?,?,'blocked')",
                               (row["id"],base_id,today))
                    continue
                ordered=len(plan["actions"])>1
                sequence=uid() if ordered else None
                for index,action in enumerate(plan["actions"]):
                    action=self.scheduled_action(action,base)
                    args={}
                    if action=="send_archives":
                        args={k:plan[k] for k in ("storage_id","storage_revision","archive_mode")}
                    elif action=="update":
                        package=plan["packages"][index]
                        args=self.scheduled_package_args(db,package["package_id"],package["fingerprint"])
                    safe_retries=plan["retries"] if action in ("send_archives","find","plan_update","inspect","check","verify_db","download_updates","download_test","backup","backup_zip","export_cf") else 0
                    order_args=dict(schedule_run=sequence,schedule_step=index) if ordered else {}
                    self.enqueue(db,base,action,dict(group_schedule=row["id"],retries=safe_retries,
                                                     trigger="group_schedule",schedule_name=row["name"],**args,**order_args),
                                 skip_duplicate=True,ordered=ordered)
                db.execute("INSERT OR REPLACE INTO group_schedule_runs VALUES (?,?,?,'scheduled')",
                           (row["id"],base_id,today))
            outstanding=db.execute("""SELECT 1 FROM group_schedule_runs
                WHERE schedule_id=? AND day=? AND outcome='blocked' LIMIT 1""",(row["id"],today)).fetchone()
            if not outstanding:
                db.execute("UPDATE group_schedules SET last_day=? WHERE id=?",(today,row["id"]))

    def refresh_extensions(self,base,platform,folder,policy):
        for index,line in enumerate(policy["extension_files"],1):
            name,delimiter,path=line.partition("=")
            source=Path(path.strip())
            if not delimiter or not source.is_absolute():
                raise ValueError("Формат источника расширения: Имя=C:\\Папка\\Файл.cfe.")
            maintenance.extension_update(base,platform,folder,source,name.strip(),f"application-extension-{index}")
            self.log(folder,"Применено расширение "+name.strip())

    def extra_copy(self,job,base,platform,folder,policy,phase):
        if policy["backup_copy"]!="cf_"+phase:
            return
        path=engine.make_dump(base,platform,folder,"after-"+phase,"cf")
        path=self.record_backup(job,path,"after-"+phase)
        if policy["backup_dir"]:
            engine.deliver(path,policy["backup_dir"],job["id"],relative=engine.backup_relative_path(path,job["id"]))

    def finalize_update(self,job,base,platform,folder,policy):
        if policy["patch_apply"] or policy["patch_revoke"] or policy["patch_online"]:
            self.maintain_patches(base,platform,folder,policy)
        if policy["extension_files"]:
            self.refresh_extensions(base,platform,folder,policy)
        self.extra_copy(job,base,platform,folder,policy,"final")

    def repository_apply(self,base,platform,folder,policy):
        target=policy["repo_path"]
        if not target:
            raise ValueError("Укажите адрес хранилища конфигурации в карточке базы.")
        revisions=policy["repo_revisions"]
        if revisions and not re.fullmatch(r"[1-9]\d*(?:\s*,\s*[1-9]\d*){0,99}",revisions):
            raise ValueError("Ревизии хранилища задаются номерами через запятую.")
        numbers=[int(value) for value in revisions.split(",")] if revisions else [-1]
        if numbers!=sorted(set(numbers)):
            raise ValueError("Укажите уникальные номера ревизий в возрастающем порядке.")
        params=["/ConfigurationRepositoryF",target]
        if policy["repo_user"]:
            params.extend(["/ConfigurationRepositoryN",policy["repo_user"]])
        if policy["repo_password"]:
            params.extend(["/ConfigurationRepositoryP",policy["repo_password"]])
        history=folder/"repository-history.txt"
        engine.designer(base,platform,[*params,"/ConfigurationRepositoryReport",history,"-ReportFormat","txt"],folder,"repository-report")
        for index,rev in enumerate(numbers,1):
            if policy["max_steps"] and index>policy["max_steps"]:
                break
            if policy["deadline"] and datetime.now()>=datetime.fromisoformat(policy["deadline"]):
                raise ValueError("Достигнуто время остановки перед следующей ревизией.")
            cf=folder/f"repository-{index}.cf"
            engine.designer(base,platform,[*params,"/ConfigurationRepositoryDumpCfg",cf,"-v",str(rev)],folder,f"repository-dump-{index}")
            engine.designer(base,platform,["/LoadCfg",cf,*maintenance.update_db_options(policy)],folder,f"repository-apply-{index}")
            self.log(folder,"Применена ревизия "+("последняя" if rev==-1 else str(rev)))

    def backup_before_update(self,operation,base,platform,folder,args,delivery,reset_main,forced_sessions):
        policy=operation.policy
        if not (policy["backup_before"] or policy["rollback"] or args.get("prebackup_id")):
            return
        backup_folder=self.root/"jobs"/operation.job["id"]
        log=lambda message:self.log(folder,message)
        if args.get("prebackup_id") and not (reset_main or forced_sessions):
            if not policy["dynamic"]:
                raise ValueError("Ранее созданная копия применяется только для динамического режима.")
            with self.db() as db:
                source=Path(require(db,"artifacts",args["prebackup_id"])["path"])
            if engine.sha(source)!=args["prebackup_fingerprint"]:
                raise ValueError("Выбранная копия DT изменилась.")
            dump=backup_folder/"before-change.dt"
            with source.open("rb") as src,dump.open("wb") as dst:
                job_control.copy_stream(src,dst)
            if engine.sha(dump)!=args["prebackup_fingerprint"]:
                raise ValueError("Не совпала контрольная сумма копии перед обновлением.")
            log("Использована ранее выбранная DT. Откат вернёт данные на момент создания этой копии.")
        else:
            if reset_main and args.get("prebackup_id"):
                log("Перед возвратом к конфигурации БД создаётся новая DT с текущим состоянием базы.")
            elif forced_sessions and args.get("prebackup_id"):
                log("После завершения сеансов создаётся новая DT для проверки монопольного доступа.")
            dump=engine.make_dump(base,platform,backup_folder,"before-change")
        dump=self.record_backup(operation.job,dump,"before-change")
        if delivery:
            self.queue_delivery(operation.job,dump,delivery)
        operation.dump=dump
        if policy["rollback"]:
            with self.db() as db:
                operation.previous_pending=db.execute("SELECT base_id,applied,job_id FROM pending_config WHERE base_id=?",
                                                      (base["id"],)).fetchone()

    def rollback_update(self,operation,base,platform,folder,error):
        try:
            self.verify_delivery_source(operation.job["id"],operation.dump)
            engine.designer(base,platform,["/RestoreIB",operation.dump],folder,"auto-rollback")
            with self.db() as db:
                if operation.previous_pending is None:
                    db.execute("DELETE FROM pending_config WHERE base_id=?",(base["id"],))
                else:
                    db.execute("INSERT OR REPLACE INTO pending_config VALUES(?,?,?)",operation.previous_pending)
            self.forget_configuration(base["id"])
        except Exception as rollback_error:
            job_reports.event(folder,"facts",rollback="Не удалось подтвердить восстановление DT.")
            return "interrupted",f"Ошибка обновления: {error}. Ошибка отката: {rollback_error}. Проверьте базу и предоперационную копию."
        job_reports.event(folder,"facts",rollback="Предоперационная DT восстановлена.")
        return "error",f"Ошибка обновления: {error}. Восстановление предоперационной DT выполнено."

    def apply_release(self,job,base,platform,folder,policy,action,args,delivery,can_bsp,*,update_operation=None):
        operation=update_operation or UpdateOperation(job,policy,base)
        labels={key:next(item["label"] for item in update_policy.DEFINITIONS[key]["choices"] if item["value"]==policy[key])
                for key in ("session_mode","check_before","check_after")}
        mode=("С проверкой различий перед применением" if policy["modified"]=="review" and action=="update" else
              "Разрешено динамическое обновление" if policy["dynamic"] else "Обычное обновление")
        force=policy["force_terminate_sessions"]
        session_policy="Принудительно завершить сеансы перед обновлением" if force else labels["session_mode"]
        job_reports.event(folder,"facts",update_mode=mode,session_policy=session_policy,
                          integrity_before=labels["check_before"],integrity_after=labels["check_after"],
                          rollback_policy="Включён" if policy["rollback"] else "Выключен")
        if policy["deadline"] and datetime.now()>=datetime.fromisoformat(policy["deadline"]):
            return "warning","Пропущен запуск после установленного времени остановки."
        log=lambda message:self.log(folder,message)
        with (maintenance.publication(base,folder,policy),
              maintenance.session_guard(base,platform,policy,folder,log) as active,
              maintenance.maxdop_guard(base,policy,folder,log)):
            reset_main=(action in CONFIG_RESET_ACTIONS
                        and engine.pending_changes(active,platform,folder,"check-config-state"))
            if not operation.started:
                forced_sessions=active["kind"]=="server" and (force or policy["session_mode"]=="terminate")
                self.backup_before_update(operation,active,platform,folder,args,delivery,reset_main,forced_sessions)
            maintenance.check_database(active,platform,folder,policy["check_before"],"before-integrity")
            if reset_main:
                main=engine.make_dump(active,platform,folder,"main-before-reset","cf")
                main=self.record_backup(job,main,"main-before-reset")
            self.forget_configuration(base["id"])
            operation.started=True
            try:
                if reset_main:
                    engine.designer(active,platform,["/RollbackCfg"],folder,"return-to-db-config")
                    if engine.pending_changes(active,platform,folder,"verify-db-config-reset"):
                        raise ValueError("Платформа по-прежнему видит различия между основной конфигурацией и конфигурацией БД.")
                    with self.db() as db:
                        db.execute("DELETE FROM pending_config WHERE base_id=?",(base["id"],))
                    log(f"Основная конфигурация сохранена в {main.name}. Обновление продолжено от конфигурации БД.")
                if policy["patch_preclear"] and action in ("update","load_cf"):
                    for extension in sorted(maintenance.extensions(active,platform,folder)):
                        maintenance.extension_remove(active,platform,folder,extension,"before-delete-"+extension)
                if action=="update_repository":
                    self.repository_apply(active,platform,folder,policy)
                elif action=="update_rib":
                    if not engine.call_application_procedure(active,platform,folder,"rib-exchange",policy["rib_com_method"]):
                        if not policy["rib_exchange"]:
                            raise ValueError("Укажите доступную COM-процедуру или сценарий получения обмена для узла РИБ.")
                        maintenance.script(policy["rib_exchange"],folder,"rib-exchange",active)
                    engine.designer(active,platform,maintenance.update_db_options(policy),folder,"rib-update")
                elif action=="commit_config":
                    engine.designer(active,platform,maintenance.update_db_options(policy),folder,"commit-config")
                    with self.db() as db:
                        db.execute("DELETE FROM pending_config WHERE base_id=?",(base["id"],))
                else:
                    options=["/LoadCfg" if action=="load_cf" else "/UpdateCfg"]
                    with engine.staged_input(Path(args["path"]),args["fingerprint"],folder) as source:
                        options.append(source)
                        review=policy["modified"]=="review" and action=="update"
                        if not review:
                            options.extend(maintenance.update_db_options(policy))
                        else:
                            prior=engine.applied_configuration(active,platform,folder,"before-review")
                            self.remember_configuration(base["id"],prior,folder)
                            with self.db() as db:
                                db.execute("INSERT OR REPLACE INTO pending_config VALUES(?,?,?)",
                                           (base["id"],json.dumps(prior,ensure_ascii=False),job["id"]))
                        engine.designer(active,platform,options,folder,"update")
                        if review:
                            comparison=folder/"configuration-differences.txt"
                            engine.designer(active,platform,["/CompareCfg","-FirstConfigurationType","MainConfiguration",
                                "-SecondConfigurationType","DBConfiguration","-ReportFormat","txt",
                                "-ReportFile",comparison],folder,"review-config")
                            if comparison.is_file():
                                self.record(job,comparison,"txt")
                            return "interrupted","Основная конфигурация изменена. Проверьте конфликты и подтвердите проверку, затем примените конфигурацию БД отдельным заданием."
                mode=policy["bsp_mode"]
                if can_bsp and mode!="none":
                    if mode in ("client_nowait","client_min") and (active.get("permission_code")
                            or policy["extension_suspend"] or policy["extension_com_names"]):
                        log("Блокировка сеансов будет снята после завершения клиента БСП.")
                        mode="client"
                    with maintenance.application_extensions(active,platform,folder,policy):
                        if engine.call_application_procedure(active,platform,folder,"bsp-update",policy["bsp_com_method"]):
                            log("Прикладная процедура БСП завершилась через COM.")
                        else:
                            if mode=="client":
                                engine.bsp_session(active,platform,folder)
                            else:
                                engine.bsp_session(active,platform,folder,mode,policy["bsp_wait"])
                            if mode in ("client_nowait","client_min") and args.get("parent_id"):
                                return "warning","Клиент запущен. Перед следующим релизом проверьте завершение обработчиков."
                if args.get("expected_version"):
                    verified=engine.applied_configuration(active,platform,folder,"verify-single-release")
                    actual=verified["Version"]
                    expected=args["expected_version"]
                    self.remember_configuration(base["id"],verified,folder)
                    job_reports.event(folder,"facts",expected_version=expected,verified_version=actual)
                    if actual!=expected:
                        raise ValueError(f"Ожидалась версия {expected}, прочитана {actual}.")
                maintenance.check_database(active,platform,folder,policy["check_after"],"after-integrity")
                self.extra_copy(job,active,platform,folder,policy,"step")
                if not args.get("parent_id") or args.get("last_step"):
                    self.finalize_update(job,active,platform,folder,policy)
            except (com_bridge.OutcomeUnknown,job_control.Interrupted):
                raise
            except Exception as exc:
                if update_operation is not None or not policy["rollback"]:
                    raise
                return self.rollback_update(operation,active,platform,folder,exc)
        if action in ("update","load_cf") and update_operation is None and not args.get("expected_version"):
            return "warning","Платформа завершила операцию. В манифесте пакета отсутствует целевая версия для сверки."
        return "success","Конфигурация БД обновлена. Этапы операции записаны в отчёте."

    def queue_delivery(self,job,path,destination):
        with self.db() as db:
            db.execute("INSERT INTO deliveries VALUES(?,?,?,'pending',0,0,?,'В очереди')",
                       (job["id"],str(path),destination,time.time()))

    def owned_backup_path(self,path,job_id):
        if not re.fullmatch(r"[a-f0-9]{32}",job_id):
            return False
        expected=self.root/"jobs"/job_id
        if path.parent==expected and path.name in ("backup.dt","backup.zip","database.pgdump","database.bak"):
            return path.resolve()==path and expected.resolve()==expected
        relative=engine.backup_relative_path(path,job_id)
        return (relative is not None and path==self.root/"backups"/relative
                and re.search(r"_backup_[a-f0-9]{12}\.(dt|zip|pgdump|bak)$",path.name) is not None and path.resolve()==path)

    def prune_backups(self,trigger):
        with self.db() as db:
            db.execute("BEGIN IMMEDIATE")
            limits=dict(db.execute("SELECT key,value FROM settings WHERE key LIKE 'retain_%'"))
            count=int(limits["retain_count"])
            if not count:
                return
            completed=db.execute("""SELECT j.base_id FROM jobs j LEFT JOIN deliveries d ON d.job_id=j.id
                      WHERE j.id=? AND j.action IN ('backup','backup_zip','sql_backup') AND j.status='success'
                      AND (d.job_id IS NULL OR d.status='delivered')
                      AND NOT EXISTS (SELECT 1 FROM archive_transfers t WHERE t.job_id=j.id
                          AND t.status IN ('pending','error','sending'))""",(trigger,)).fetchone()
            if not completed:
                return
            base_id=completed["base_id"]
            if db.execute("""SELECT 1 FROM jobs WHERE base_id=? AND action='send_archives'
                          AND status IN ('queued','running')""",(base_id,)).fetchone():
                return
            protected={json.loads(r[0]).get(key) for r in db.execute(
                       "SELECT args FROM jobs WHERE status IN ('queued','running','interrupted')")
                       for key in ("artifact_id","prebackup_id")}
            generation=self.target_generation(db,base_id)
            retained=0
            kept_periods=set()
            today=periods(date.today())
            for job in list(db.execute("""SELECT j.id,j.created FROM jobs j LEFT JOIN deliveries d ON d.job_id=j.id
                              WHERE j.base_id=? AND j.action IN ('backup','backup_zip','sql_backup') AND j.status='success'
                              AND (d.job_id IS NULL OR d.status='delivered')
                              AND NOT EXISTS (SELECT 1 FROM archive_transfers t WHERE t.job_id=j.id
                                  AND t.status IN ('pending','error','sending')) ORDER BY j.rowid DESC""",(base_id,))):
                files=list(db.execute("""SELECT a.id,a.path,a.kind,COALESCE(i.generation,'') generation
                    FROM artifacts a LEFT JOIN artifact_integrity i ON i.artifact_id=a.id WHERE a.job_id=?""",(job["id"],)))
                if not files or any(f["generation"]!=generation for f in files) or not all(self.owned_backup_path(Path(f["path"]),job["id"]) for f in files):
                    continue
                if not any(f["kind"] in ("dt","bak","pgdump") and Path(f["path"]).is_file()
                           and Path(f["path"]).stat().st_size>0 for f in files):
                    continue
                retained+=1
                by_period=False
                for i,period in enumerate(periods(datetime.fromisoformat(job["created"]).date())):
                    key=RETENTION[i+1]
                    if 0<=today[i]-period<int(limits[key]) and (key,period) not in kept_periods:
                        by_period=True
                        kept_periods.add((key,period))
                if retained<=count or by_period or any(f["id"] in protected for f in files):
                    continue
                db.executemany("INSERT OR IGNORE INTO expired_files VALUES(?,?)",[(f["path"],job["id"]) for f in files])
                db.executemany("DELETE FROM artifact_integrity WHERE artifact_id=?",[(f["id"],) for f in files])
                db.execute("DELETE FROM artifacts WHERE job_id=?",(job["id"],))
        self.finish_expiry()

    def finish_expiry(self):
        with self.expiry_lock:
            with self.db() as db:
                files=list(db.execute("SELECT path,job_id FROM expired_files"))
            removed=set()
            for item in files:
                path=Path(item["path"])
                if not self.owned_backup_path(path,item["job_id"]):
                    continue
                try:
                    path.unlink(missing_ok=True)
                except OSError:
                    continue
                with self.db() as db:
                    db.execute("DELETE FROM expired_files WHERE path=?",(str(path),))
                removed.add(item["job_id"])
            for job_id in removed:
                folder=self.root/"jobs"/job_id
                if folder.is_dir():
                    self.log(folder,"Локальная копия удалена согласно настроенной глубине хранения.")
                    self.write_report(job_id)

    def deliver_one(self):
        with self.db() as db:
            db.execute("BEGIN IMMEDIATE")
            if self.stopping.is_set():
                return False
            row=db.execute("""SELECT * FROM deliveries WHERE status IN ('pending','error') AND due<=?
                              ORDER BY due,created LIMIT 1""",(time.time(),)).fetchone()
            if not row:
                return False
            db.execute("UPDATE deliveries SET status='sending',attempts=attempts+1 WHERE job_id=?",(row["job_id"],))
        folder=self.root/"jobs"/row["job_id"]
        method="rclone" if row["destination"].startswith("rclone:") else "Копирование файла"
        with job_reports.step(folder,"Доставка второй копии",method=method,code="delivery",attempt=row["attempts"]+1) as step:
            try:
                path=Path(row["path"])
                self.verify_delivery_source(row["job_id"],path)
                relative=engine.backup_relative_path(path,row["job_id"])
                message="Доставлено: "+engine.deliver(path,row["destination"],row["job_id"],relative=relative)
                status="delivered"
            except job_control.Interrupted:
                message="Передача продолжится после запуска диспетчера."
                status="pending"
            except Exception as exc:
                message=f"Ошибка доставки: {exc}"
                status="error"
                step.update(status=status,error_type=type(exc).__name__)
            step.update(status=status,output=message)
        with self.db() as db:
            delay=min(3600,60*2**min(6,row["attempts"]))
            db.execute("UPDATE deliveries SET status=?,message=?,due=? WHERE job_id=?",
                       (status,message,time.time()+(0 if status=="pending" else delay),row["job_id"]))
        self.write_report(row["job_id"])
        if status=="delivered":
            self.prune_backups(row["job_id"])
        return True

    def delivery_worker(self):
        token=job_control.current.set(self.delivery_stop)
        try:
            while not self.stopping.is_set():
                try:
                    legacy_sent=self.deliver_one()
                    managed_sent=self.deliver_archive_one()
                    if legacy_sent or managed_sent:
                        continue
                except Exception as exc:
                    print("Ошибка очереди доставки:",exc,flush=True)
                self.stopping.wait(2)
        finally:
            job_control.current.reset(token)

    def send_archives(self,job,folder):
        args=json.loads(job["args"])
        with self.db() as db:
            base=dict(require(db,"bases",job["base_id"]))
            profile=archive_storage.send_profile(db,args)
            files=list(archive_storage.archives(db,[base["id"]],latest=args["archive_mode"]=="latest",profile=profile))
        self.report_start(folder,base,None,args)
        self.log(folder,f"Отправка архивов · {base['name']} → {profile['name']}")
        if not files:
            return "warning","У базы нет готовых файлов архивов для отправки."
        sent=skipped=failed=0
        for row in files:
            if row["transfer_status"] in ("expired","delivered"):
                skipped+=1
                continue
            while True:
                job_control.check()
                with self.db() as db:
                    db.execute("BEGIN IMMEDIATE")
                    item,profile=archive_storage.claim_file(db,args,row)
                if item["status"] not in ("sending","removing"):
                    break
                time.sleep(.25)
            if item["status"] in ("expired","delivered"):
                skipped+=1
                continue
            with job_reports.step(folder,"Отправка "+row["name"],method=archive_storage.PROTOCOLS[profile["kind"]],
                                  code="delivery",attempt=item["attempts"]+1) as step:
                error=""
                try:
                    source=Path(item["path"])
                    digest=self.verify_delivery_source(item["job_id"],source)
                    archive_storage.Transport(profile).upload(source,item["object_key"],expected=digest)
                    step["output"]=profile["name"]+" · SHA-256 подтверждена · "+item["object_key"]
                    sent+=1
                except Exception as exc:
                    error=str(exc) or type(exc).__name__
                    step.update(status="error",output=error,error_type=type(exc).__name__)
                    failed+=1
                    if isinstance(exc,job_control.Interrupted):
                        raise
                finally:
                    with self.db() as db:
                        db.execute("BEGIN IMMEDIATE")
                        archive_storage.finish(db,item,profile,error,datetime.now())
            self.write_report(item["job_id"])
        return "error" if failed else "success",(
            f"{profile['name']} · отправлено и проверено: {sent}, ранее обработано: {skipped}, ошибок: {failed}.")

    def deliver_archive_one(self):
        with self.db() as db:
            db.execute("BEGIN IMMEDIATE")
            if self.stopping.is_set():
                return False
            current=datetime.now()
            if self.archive_calendar_day!=current.date():
                archive_storage.refresh_expiry(db,current)
                self.archive_calendar_day=current.date()
            claimed=archive_storage.claim_expired(db,current.timestamp())
        if not claimed:
            return False
        item,profile=claimed
        folder=self.root/"jobs"/item["job_id"]
        folder.mkdir(parents=True,exist_ok=True)
        with job_reports.step(folder,"Очистка внешнего хранилища",method=archive_storage.PROTOCOLS[profile["kind"]],
                              code="archive-retention") as step:
            error=""
            try:
                archive_storage.Transport(profile).delete(item["object_key"])
                step["output"]=profile["name"]+" · "+item["object_key"]
            except Exception as exc:
                error=str(exc) or type(exc).__name__
                step.update(status="error",output=error,error_type=type(exc).__name__)
            with self.db() as db:
                db.execute("BEGIN IMMEDIATE")
                archive_storage.finish_cleanup(db,item,error,datetime.now())
        self.write_report(item["job_id"])
        return True

    @contextmanager
    def job_sessions(self,job,folder):
        paused=""
        session={}
        action=job["action"]
        with self.db() as db:
            base=dict(require(db,"bases",job["base_id"]))
            if action in ("backup","sql_backup"):
                # Resolve the backup method before acquiring a 1C session lock and keep it for this run.
                session["native_backup"]=action=="sql_backup" or sql_profiles.effective(db,base)[0]=="sql"
            read_only=("find","inspect","plan_update","download_updates","download_test")
            if (session.get("native_backup") or base["kind"] not in ("file","server")
                    or action in ("launch","import_backup","send_archives",*read_only)):
                policy=None
                if job["action"]=="plan_update":
                    options=json.loads(job["args"])
                    paused=update_pause_reason(base,update_policy.effective(db,base,options.get("override",{})),
                                               job["action"],options)
            else:
                args=json.loads(job["args"])
                policy=update_policy.effective(db,base,args.get("override",{}))
                paused=update_pause_reason(base,policy,job["action"],args)
                if job["action"] in publications.ACTION_IDS and policy["session_mode"]=="platform":
                    policy=None
                elif not paused and base["kind"]=="server":
                    policy["server_1c"]=server_profiles.access(db,base)
        if paused:
            yield {"skip_reason":paused}
            return
        if policy is None:
            yield session
            return
        folder.mkdir(parents=True,exist_ok=True)
        platform=base["platform"] or self.default
        if base["kind"]=="server" and not platform:
            raise ValueError("Для блокировки начала сеансов нужна установленная платформа 1С.")
        log=lambda message:self.log(folder,message)
        with maintenance.session_guard(base,platform,policy,folder,log,block_only=True) as active:
            job_control.check()
            if active.get("drain_sessions"):
                active["drain_sessions"](policy,log)
            yield dict(session,permission_code=active.get("permission_code",""),sessions_prepared=True)

    def stop_job(self,data,*,guard=None):
        if data.get("confirm") is not True:
            raise ValueError("Подтвердите принудительную остановку операции.")
        with self.stop_lock:
            with self.db() as db:
                db.execute("BEGIN IMMEDIATE")
                if guard:
                    guard(db,data)
                item=require(db,"jobs",data.get("id",""))
                parent=json.loads(item["args"]).get("parent_id")
                root=require(db,"jobs",parent) if parent else item
                if item["status"]!="running" or root["status"]!="running":
                    raise ValueError("Остановить можно только выполняющуюся операцию.")
                db.execute("""UPDATE jobs SET args=json_set(args,'$.stop_requested',1),message=?
                    WHERE status='running' AND (id=? OR json_extract(args,'$.parent_id')=?)""",
                    ("Запрошена принудительная остановка.",root["id"],root["id"]))
            request=self.job_controls.get(root["id"])
            if request is not None:
                request.requested.set()
        return {"ok":True,"message":"Запрошена остановка. Диспетчер завершает процессы задания."}

    @contextmanager
    def operation_control(self,job):
        inherited=job_control.current.get()
        if inherited is not None:
            yield inherited,True
            return
        request=job_control.StopRequest()
        with self.stop_lock:
            with self.db() as db:
                row=require(db,"jobs",job["id"])
            if json.loads(row["args"]).get("stop_requested"):
                request.requested.set()
            self.job_controls[job["id"]]=request
        token=job_control.current.set(request)
        try:
            yield request,False
        finally:
            job_control.current.reset(token)
            with self.stop_lock:
                self.job_controls.pop(job["id"],None)

    def run_job(self,job,*,target_version="",session=None,update_operation=None):
        started=time.time()
        folder=self.root/"jobs"/job["id"]
        metadata=None
        with self.operation_control(job) as (request,child):
            try:
                job_control.check()
                if update_operation is None and job["action"] in PACKAGE_CHECK_ACTIONS:
                    folder.mkdir(parents=True,exist_ok=True)
                    result=self.check_packages()
                    if result["removed"] or result["unverified"]:
                        self.log(folder,result["message"])
                if job["action"] in FILE_PACKAGE_ACTIONS:
                    args=json.loads(job["args"])
                    if not args.get("extension"):
                        path=args.get("path")
                        if not path:
                            raise ValueError("Пакет обновления удалён из списка. Выберите пакет заново.")
                        if not package_file_present(Path(path)):
                            raise ValueError(f"Файл пакета не найден: {path}")
                guard=self.job_sessions(job,folder) if session is None else nullcontext(session)
                with guard as active:
                    job_control.check()
                    if active.get("skip_reason"):
                        status,message="warning",active["skip_reason"]
                    else:
                        status,message,metadata=self.execute_and_verify(job,folder,started,target_version,active,update_operation)
            except (com_bridge.OutcomeUnknown,job_control.Interrupted) as exc:
                status,message="interrupted",str(exc)
            except Exception as exc:
                status,message="error",str(exc)
            with self.stop_lock:
                pending_recovery=any((folder/name).is_file() for name in RECOVERY_FILES)
                if request.requested.is_set():
                    if status=="error":
                        self.log(folder,message)
                    status="cancelled" if child and not pending_recovery else "interrupted"
                    message="Операция принудительно остановлена. Проверьте состояние базы перед повтором."
                    if job["action"]=="send_archives":
                        status,message="cancelled","Отправка остановлена. Уже проверенные архивы учтены."
                if pending_recovery:
                    status="interrupted"
                    if (folder/"session-recovery.json").is_file():
                        message+=" Снятие блокировки сеансов не подтверждено. Откройте «Проверить состояние»."
                    else:
                        message+=" Требуется восстановить состояние обслуживания базы."
                self.finish_job(job,status,message)
        return status,message,metadata

    def execute_and_verify(self,job,folder,started,target_version,session,update_operation=None):
        metadata=None
        try:
            status,message=self.execute(job,session,update_operation)
            job_control.check()
        except job_control.Interrupted:
            raise
        except com_bridge.OutcomeUnknown as exc:
            status,message="interrupted",str(exc)
        except Exception as exc:
            status,message="error",str(exc)
        # The outer guard still owns the session marker until verification is complete.
        if any((folder/name).is_file() for name in RECOVERY_FILES if name!="session-recovery.json"):
            return "interrupted",message,metadata
        if (status!="interrupted" and folder.is_dir() and not session.get("native_backup")
                and job["action"] not in ("sql_backup","import_backup","send_archives",*publications.ACTION_IDS)):
            verify=bool(target_version and status=="success")
            action=job["action"]
            check=action=="check" and status=="success"
            since=started if action not in MUTATIONS or action in ("update_latest","update_chain") else None
            try:
                if check:
                    metadata=self.read_job_configuration(job,folder,timeout=CHECK_TIMEOUT,session=session)
                else:
                    base=update_operation.base if update_operation is not None else None
                    metadata=self.read_job_configuration(job,folder,since=since,verify=verify,session=session,base=base)
                if verify:
                    version=metadata["Version"]
                    job_reports.event(folder,"facts",verified_version=version)
                    self.log(folder,f"Контроль версии БД · ожидается {target_version} · прочитана {version}")
                    if version!=target_version:
                        status="error" if update_operation is not None and update_operation.policy["rollback"] else "warning"
                        message=f"Платформа завершила операцию. Ожидалась версия {target_version}, прочитана {version}."
            except com_bridge.OutcomeUnknown as exc:
                status,message="interrupted",str(exc)
            except job_control.Interrupted:
                raise
            except Exception as exc:
                if verify:
                    status,message="error",str(exc)
                else:
                    self.log(folder,f"Не удалось сохранить конфигурацию БД и версию: {exc}")
            if check and status=="success" and metadata is None:
                status="warning"
                message+=" Не удалось прочитать конфигурацию базы и её версию."
        return status,message,metadata

    def claim_job(self,active_bases=()):
        current=datetime.now()
        day=current.date().isoformat()
        with self.db() as db:
            db.execute("BEGIN IMMEDIATE")
            if self.stopping.is_set():
                return None
            db.execute("UPDATE group_schedule_runs SET outcome='missed' WHERE day<? AND outcome='blocked'",(day,))
            db.execute("DELETE FROM group_schedule_runs WHERE day<date(?,'-30 days')",(day,))
            self.queue_group_schedules(db,current)
            for sched in list(db.execute("SELECT * FROM schedules WHERE enabled AND last_day<>? AND time<=?",
                                         (day,current.strftime("%H:%M")))):
                base=require(db,"bases",sched["base_id"])
                blocked=db.execute("SELECT 1 FROM jobs WHERE base_id=? AND status='interrupted'",(base["id"],)).fetchone()
                if blocked:
                    continue
                args={}
                if sched["package_id"]:
                    args=self.scheduled_package_args(db,sched["package_id"],sched["fingerprint"])
                self.enqueue(db,base,sched["action"],dict(args,trigger="schedule",schedule_name=sched["time"]),
                             skip_duplicate=True)
                db.execute("UPDATE schedules SET last_day=? WHERE id=?",(day,sched["id"]))
            workers=int(db.execute("SELECT value FROM settings WHERE key='job_workers'").fetchone()[0])
            running=db.execute("""SELECT COUNT(*) FROM jobs WHERE status='running'
                                  AND json_extract(args,'$.parent_id') IS NULL""").fetchone()[0]
            if max(running,len(active_bases))>=workers:
                return None
            row=db.execute("""SELECT * FROM jobs j WHERE status='queued'
                    AND COALESCE(json_extract(args,'$.retry_at'),'')<=? AND NOT EXISTS
                    (SELECT 1 FROM jobs b WHERE b.base_id=j.base_id AND b.status IN ('interrupted','running'))
                    AND NOT EXISTS (SELECT 1 FROM designer_reservations d WHERE d.base_id=j.base_id)
                    AND j.base_id NOT IN (SELECT value FROM json_each(?))
                    AND NOT EXISTS (
                        SELECT 1 FROM jobs previous
                        WHERE json_extract(previous.args,'$.schedule_run') IS NOT NULL
                          AND json_extract(previous.args,'$.schedule_run')=json_extract(j.args,'$.schedule_run')
                          AND json_extract(previous.args,'$.schedule_step')<json_extract(j.args,'$.schedule_step')
                          AND previous.status IN ('queued','running','interrupted'))
                    ORDER BY rowid LIMIT 1""",(current.isoformat(timespec="seconds"),json.dumps(list(active_bases)))).fetchone()
            if not row:
                return None
            job=dict(row)
            db.execute("UPDATE jobs SET status='running',message='Выполняется' WHERE id=?",(job["id"],))
            return job,current

    def tick(self):
        claimed=self.claim_job()
        if not claimed:
            return False
        self.run_queued_job(*claimed)
        return True

    def run_queued_job(self,job,current):
        status,_,_=self.run_job(job)
        if job["action"] in ("backup","backup_zip","sql_backup") and status=="success":
            self.prune_backups(job["id"])

    def finish_job(self,job,status,msg):
        folder=self.root/"jobs"/job["id"]
        if folder.is_dir():
            job_reports.event(folder,"finish")
        retry=None
        retry_at=""
        with self.db() as db:
            db.execute("BEGIN IMMEDIATE")
            db.execute("UPDATE jobs SET status=?,message=?,finished=? WHERE id=?",(status,msg,now(),job["id"]))
            params=json.loads(job["args"])
            if status=="error" and params.get("retries",0):
                base=require(db,"bases",job["base_id"])
                retry_at=datetime.fromtimestamp(time.time()+300).isoformat(timespec="seconds")
                retry=self.enqueue(db,base,job["action"],
                                   dict(params,retries=params["retries"]-1,trigger="retry",retry_of=job["id"],retry_at=retry_at),
                                   skip_duplicate=True,ordered=bool(params.get("schedule_run")))
        if retry and folder.is_dir():
            self.log(folder,f"Повтор назначен на {retry_at}: {retry}")
        if folder.is_dir():
            level={"success":"ГОТОВО","warning":"ВНИМАНИЕ","error":"ОШИБКА","interrupted":"ПРЕРВАНО"}
            job_reports.log(folder,msg,level=level.get(status,"ИНФО"))
        self.write_report(job["id"])

    def worker(self):
        active={}
        with ThreadPoolExecutor(max_workers=MAX_JOB_WORKERS,thread_name_prefix="dispatcher-job") as pool:
            while not self.stopping.is_set():
                self.wake.clear()
                try:
                    for future in [future for future in active if future.done()]:
                        del active[future]
                        error=future.exception()
                        if error:
                            print("Ошибка очереди:",error,flush=True)
                    self.designer.reap()
                    claimed=self.claim_job(active.values())
                    if claimed:
                        job,current=claimed
                        future=pool.submit(self.run_queued_job,job,current)
                        active[future]=job["base_id"]
                        future.add_done_callback(lambda _: self.wake.set())
                        continue
                    if not active and not self.stopping.is_set() and self.refresh_configuration():
                        continue
                except Exception as exc:
                    print("Ошибка очереди:",exc,flush=True)
                self.wake.wait(2)

    def detail(self,job_id,*,include_log=True,db=None):
        with (self.db() if db is None else nullcontext(db)) as db:
            job=dict(require(db,"jobs",job_id))
            job["label"]=LABELS.get(job["action"],job["action"])
            params=json.loads(job.pop("args"))
            job.update({k:params[k] for k in ("package_id","artifact_id","extension","parent_id","prebackup_id",
                       "group_schedule","schedule_step","retry_of","source_base_id","stop_requested") if k in params})
            artifact_rows=allrows(db.execute("SELECT id,name,kind,path FROM artifacts WHERE job_id=? ORDER BY rowid",(job_id,)))
            delivery_rows=allrows(db.execute("SELECT status,message,attempts,path,destination,created,due FROM deliveries WHERE job_id=?",(job_id,)))
            delivery_rows.extend(allrows(archive_storage.report_rows(db,job_id)))
            children=allrows(db.execute("""SELECT id,action,status,created,finished,message,
                       json_extract(args,'$.source_version') source_version,json_extract(args,'$.target_version') target_version
                       FROM jobs
                       WHERE json_extract(args,'$.parent_id')=? ORDER BY rowid""",(job_id,)))
        files=[]
        for item in artifact_rows:
            path=Path(item.pop("path"))
            try:
                size=path.stat().st_size
            except OSError:
                size=None
            files.append(dict(**item,url="/api/artifacts/"+item["id"],size_bytes=size,available=size is not None))
        deliveries=[]
        for item in delivery_rows:
            filename=Path(item.pop("path")).name
            enqueued=item.pop("created")
            created=(datetime.fromtimestamp(enqueued,timezone.utc).astimezone().isoformat(timespec="seconds")
                     if enqueued else None)
            due=item.pop("due")
            retry_at=(datetime.fromtimestamp(due,timezone.utc).astimezone().isoformat(timespec="seconds")
                      if due and item["status"] in ("pending","error") else None)
            deliveries.append(dict(**item,file=filename,created=created,retry_at=retry_at))
        for child in children:
            child["label"]=LABELS.get(child["action"],child["action"])
        folder=self.root/"jobs"/job_id
        delivery_attempt=next((item["attempts"] for item in deliveries if item["status"]=="sending"),None)
        progress=job_reports.progress(folder,job,delivery_attempt)
        trigger=params.get("trigger")
        if not trigger:
            if params.get("parent_id"):
                trigger="chain"
            elif params.get("retry_of"):
                trigger="retry"
            elif params.get("group_schedule"):
                trigger="group_schedule"
            elif job["action"]=="import_backup":
                trigger="import"
        progress["context"].setdefault("trigger",trigger)
        progress["context"].setdefault("schedule",params.get("schedule_name"))
        if "path" in params:
            progress["facts"].setdefault("input_file",Path(params["path"]).name)
            progress["facts"].setdefault("input_sha256",params.get("fingerprint"))
        log=job_reports.read_log(folder) if include_log else ""
        return dict(job=job,log=log,artifacts=files,deliveries=deliveries,children=children,**progress)

    def write_report(self,job_id):
        with self.report_lock:
            folder=self.root/"jobs"/job_id
            folder.mkdir(parents=True,exist_ok=True)
            report=self.detail(job_id)
            temp=folder/"report.partial"
            temp.write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding="utf-8")
            temp.replace(folder/"report.json")


class LocalServer(ThreadingHTTPServer):
    allow_reuse_address=False
    daemon_threads=False
    startup_gate=None

    def server_bind(self):
        self.socket.setsockopt(socket.SOL_SOCKET,socket.SO_EXCLUSIVEADDRUSE,1)
        super().server_bind()


class Handler(BaseHTTPRequestHandler):
    server_version="Dispatcher1C"
    timeout=60

    def log_request(self,code="-",size="-"):
        quiet=urlsplit(self.path).path in ("/api/state","/api/health","/api/mcp") or self.path.endswith("/log")
        if not quiet or code!=200:
            super().log_request(code,size)

    def check_host(self):
        if self.headers.get("Host") not in self.server.hosts:
            self.send_error(403)
            return False
        return True

    def headers_for(self,status,mime,size=None):
        self.send_response(status)
        self.send_header("Content-Type",mime)
        if size is not None:
            self.send_header("Content-Length",str(size))
        self.send_header("Cache-Control","no-store")
        self.send_header("X-Content-Type-Options","nosniff")
        self.send_header("Referrer-Policy","same-origin")
        self.send_header("Content-Security-Policy","default-src 'self'; style-src 'self' 'unsafe-inline'; img-src 'self' data:; frame-ancestors 'none'; form-action 'self'; base-uri 'none'")

    def answer(self,obj,status=200):
        data=json.dumps(obj,ensure_ascii=False).encode()
        self.headers_for(status,"application/json; charset=utf-8",len(data))
        self.end_headers()
        self.wfile.write(data)

    def live_log(self,desk,job_id):
        with desk.db() as db:
            require(db,"jobs",job_id)
        cursor=self.headers.get("Last-Event-ID","")
        offset=int(cursor) if re.fullmatch(r"[0-9]{1,18}",cursor) else 0
        folder=desk.root/"jobs"/job_id
        self.close_connection=True
        self.headers_for(200,"text/event-stream; charset=utf-8")
        self.send_header("Connection","close")
        self.end_headers()
        self.wfile.write(b"retry: 1000\n\n")
        heartbeat=time.monotonic()+3
        while not desk.stopping.is_set():
            offset,text,reset=job_reports.log_chunk(folder,offset)
            if text or reset:
                data=json.dumps(dict(text=text,reset=reset),ensure_ascii=False)
                self.wfile.write(f"id: {offset}\ndata: {data}\n\n".encode("utf-8"))
                heartbeat=time.monotonic()+3
            else:
                if time.monotonic()>=heartbeat:
                    self.wfile.write(b": heartbeat\n\n")
                    heartbeat=time.monotonic()+3
                job_reports.wait_for_log(.2)

    def do_GET(self):
        if not self.check_host():
            return
        address=urlsplit(self.path)
        url=address.path
        if mcp_server.is_path(url):
            return mcp_server.handle(self)
        desk=self.server.desk
        try:
            if url=="/api/health":
                return self.answer({"application":"dispatcher-1c","version":VERSION})
            if url=="/api/state":
                return self.answer(desk.state(live=address.query=="view=live",include_backups=False))
            if url=="/api/backups":
                query=parse_qs(address.query,keep_blank_values=True)
                base_id=query.get("base_id",[""])[0]
                before=query.get("before",[""])[0]
                if (base_id and not re.fullmatch(r"[a-f0-9]{32}",base_id) or
                        before and (not re.fullmatch(r"[1-9][0-9]{0,18}",before) or int(before)>2**63-1)):
                    raise ValueError("Некорректная позиция списка копий.")
                with desk.db() as db:
                    return self.answer(desk.backup_page(db,base_id,int(before) if before else None))
            if url=="/api/platform/thin-client/catalog":
                return self.answer(platform_ops.thin_catalog())
            if url=="/api/platform/thin-client":
                root=platform_ops.thin_client_root(desk.root)
                return self.answer(dict(directory=str(root),clients=platform_ops.thin_clients(root)))
            if url in ("/api/mcp","/api/mcp/tunnel"):
                if not hmac.compare_digest(self.headers.get("X-CSRF","").encode("utf-8"),desk.token.encode("ascii")):
                    return self.answer({"error":"Обновите страницу для подтверждения запроса."},403)
                if url=="/api/mcp/tunnel":
                    return self.answer(desk.mcp_tunnel.snapshot())
                before=parse_qs(address.query,keep_blank_values=True).get("before",[None])[0]
                with desk.db() as db:
                    snapshot=mcp_access.snapshot(db,before)
                return self.answer(dict(**snapshot, tool_catalog=mcp_server.tool_catalog(),
                                        os_profiles=mcp_os.profile_tools(desk.root)))
            history=re.fullmatch(r"/api/history(?:/before/([a-f0-9]{32}))?",url)
            if history:
                query=parse_qs(address.query,keep_blank_values=True)
                return self.answer(desk.history(history[1],base_id=query.get("base_id",[None])[0],
                                                status=query.get("status",[""])[0]))
            stream=re.fullmatch(r"/api/jobs/([a-f0-9]{32})/log",url)
            if stream:
                return self.live_log(desk,stream[1])
            rep=re.fullmatch(r"/api/jobs/([a-f0-9]{32})/report\.(html|json)",url)
            if rep:
                report=desk.detail(rep[1])
                if rep[2]=="json":
                    return self.answer(report)
                body=job_reports.document(report).encode()
                self.headers_for(200,"text/html; charset=utf-8",len(body))
                self.end_headers()
                self.wfile.write(body)
                return
            if re.fullmatch(r"/api/jobs/[a-f0-9]{32}",url):
                journal=address.query=="view=journal"
                status=address.query=="view=status"
                report=desk.detail(url.rsplit("/",1)[1],include_log=not (journal or status))
                if status:
                    return self.answer(dict(job=report["job"],facts=report["facts"]))
                if journal:
                    return self.answer(dict(job=report["job"],deliveries=report["deliveries"],
                                            content=job_reports.content(report,journal=True)))
                return self.answer(report)
            artifact=re.fullmatch(r"/api/artifacts/([a-f0-9]{32})",url)
            thin_client=re.fullmatch(r"/api/platform/thin-client/([0-9.]{1,24})/(x86|x64)/file",url)
            if artifact or thin_client:
                if thin_client:
                    file=platform_ops.thin_zip(platform_ops.thin_client_root(desk.root),*thin_client.groups())
                else:
                    with desk.db() as db:
                        file=Path(require(db,"artifacts",artifact[1])["path"])
                with file.open("rb") as stream:
                    self.headers_for(200,"application/octet-stream",os.fstat(stream.fileno()).st_size)
                    if re.fullmatch(r"[A-Za-z0-9._ -]+",file.name):
                        disposition=f'attachment; filename="{file.name}"'
                    else:
                        disposition="attachment; filename*=UTF-8''"+quote(file.name,safe="")
                    self.send_header("Content-Disposition",disposition)
                    self.end_headers()
                    shutil.copyfileobj(stream,self.wfile)
                return
            files={"/":("index.html","text/html"),"/static/app.js":("app.js","text/javascript"),"/static/style.css":("style.css","text/css")}
            files.update({"/app.js":files["/static/app.js"],"/style.css":files["/static/style.css"]})
            files.update({"/update-settings.js":("update-settings.js","text/javascript"),
                          "/update-settings.css":("update-settings.css","text/css")})
            files["/mcp-tunnel.js"]=("mcp-tunnel.js","text/javascript")
            if url not in files:
                return self.answer({"error":"Не найдено."},404)
            name,mime=files[url]
            body=(STATIC/name).read_bytes()
            self.headers_for(200,mime+"; charset=utf-8",len(body))
            self.end_headers()
            self.wfile.write(body)
        except (ValueError,FileNotFoundError) as exc:
            self.answer({"error":str(exc)},404)
        except (ConnectionAbortedError,ConnectionResetError,BrokenPipeError):
            pass

    def do_POST(self):
        if not self.check_host():
            return
        if mcp_server.is_path(urlsplit(self.path).path):
            return mcp_server.handle(self)
        control=getattr(self.server,"control",self.server)
        desk=control.desk
        if control.startup_gate and control.startup_gate.is_file():
            return self.answer({"error":"Проверяется запуск новой версии диспетчера."},503)
        if not hmac.compare_digest(self.headers.get("X-CSRF","").encode("utf-8"),desk.token.encode("ascii")):
            return self.answer({"error":"Обновите страницу для подтверждения запроса."},403)
        if self.headers.get_content_type()!="application/json":
            return self.answer({"error":"Ожидается JSON."},415)
        try:
            size=int(self.headers.get("Content-Length","0"))
            if size<0 or size>65536:
                return self.answer({"error":"Запрос слишком велик."},413)
            data=json.loads(self.rfile.read(size))
            if not isinstance(data,dict):
                raise ValueError("Ожидается объект JSON.")
            path=urlsplit(self.path).path
            with control.request_lock:
                if desk.stopping.is_set():
                    return self.answer({"error":"Диспетчер завершает работу."},503)
                if path=="/api/application/install-update":
                    if data.get("confirm") is not True or desk.service_mode:
                        raise ValueError("Подтвердите установку в обычном режиме диспетчера.")
                    with desk.db() as db:
                        db.execute("BEGIN IMMEDIATE")
                        if (control.active_posts or db.execute("SELECT 1 FROM jobs WHERE status='running' LIMIT 1").fetchone()
                            or db.execute("SELECT 1 FROM deliveries WHERE status='sending' LIMIT 1").fetchone()
                            or archive_storage.active(db)):
                            raise ValueError("Дождитесь завершения выполняющихся операций и передач.")
                        _,info=release_update.metadata(desk.root,data.get("id"))
                        if release_update.version_key(info["version"])<=release_update.version_key(VERSION):
                            raise ValueError("Выбранная версия уже установлена или устарела.")
                        result=release_update.launch_installer(desk.root,data["id"],APP_DIR,control.server_port)
                        desk.stopping.set()
                        desk.wake.set()
                    threading.Thread(target=control.shutdown,daemon=True).start()
                    return self.answer({"ok":True,**result})
                if path=="/api/stop":
                    if data.get("confirm") is not True:
                        raise ValueError("Подтвердите остановку диспетчера.")
                    with desk.db() as db:
                        db.execute("BEGIN IMMEDIATE")
                        if control.active_posts or db.execute("SELECT 1 FROM jobs WHERE status IN ('queued','running') LIMIT 1").fetchone() or db.execute("SELECT 1 FROM deliveries WHERE status='sending' LIMIT 1").fetchone() or archive_storage.active(db):
                            raise ValueError("Сейчас выполняется запрос или есть активные задания. Дождитесь завершения.")
                        desk.stopping.set()
                        desk.wake.set()
                    threading.Thread(target=control.shutdown,daemon=True).start()
                    return self.answer({"ok":True})
                control.active_posts+=1
            try:
                self.answer(desk.post(path,data))
            finally:
                with control.request_lock:
                    control.active_posts-=1
        except (ValueError,KeyError,OSError,sqlite3.Error,engine.zipfile.BadZipFile) as exc:
            self.answer({"error":str(exc)},400)

    def do_DELETE(self):
        if not self.check_host():
            return
        if mcp_server.is_path(urlsplit(self.path).path):
            return mcp_server.handle(self)
        self.send_error(501)


class TunnelHandler(BaseHTTPRequestHandler):
    server_version=Handler.server_version
    timeout=Handler.timeout
    headers_for=Handler.headers_for
    answer=Handler.answer

    def request_mcp(self):
        if not mcp_server.is_path(urlsplit(self.path).path):
            return self.answer({"error":"Не найдено."},404)
        return mcp_server.handle(self)

    do_GET=request_mcp
    do_POST=request_mcp
    do_DELETE=request_mcp

    def log_request(self,code="-",size="-"):
        # The MCP journal records authorized operations and their results.
        pass


class TunnelServer(LocalServer):
    daemon_threads=True


class PanelTunnelHandler(Handler):
    def check_host(self):
        hosts=self.headers.get_all("Host",[])
        if len(hosts)!=1 or not hosts[0].strip():
            self.send_error(403)
            return False
        if mcp_server.is_path(urlsplit(self.path).path):
            self.send_error(404)
            return False
        access=self.server.panel_access
        expected=access.authorization
        if expected is None:
            if mcp_tunnel.panel_host_allowed(hosts[0].strip(),access.host):
                return True
            self.send_error(403)
            return False
        authorization=self.headers.get_all("Authorization",[])
        if len(authorization)==1 and hmac.compare_digest(authorization[0].encode("utf-8"),expected):
            return True
        self.headers_for(401,"text/plain",0)
        self.send_header("WWW-Authenticate",'Basic realm="Dispatcher1C SSH"')
        self.end_headers()
        return False


@contextmanager
def tunnel_listener(control,origins,panel_access=None):
    handler=TunnelHandler if origins is not None else PanelTunnelHandler
    with TunnelServer((mcp_tunnel.LOOPBACK,0),handler) as server:
        server.control=control
        server.desk=control.desk
        if origins is not None:
            server.mcp_origins=origins
        else:
            server.panel_access=panel_access
        worker=threading.Thread(target=server.serve_forever,args=(.15,),daemon=True)
        worker.start()
        try:
            yield server.server_address
        finally:
            server.shutdown()
            worker.join()


def main():
    parser=argparse.ArgumentParser()
    parser.add_argument("--port",type=int,default=8791)
    parser.add_argument("--data",type=Path,default=Path(os.environ["LOCALAPPDATA"])/"Dispatcher1C")
    parser.add_argument("--service-stop-file",type=Path)
    parser.add_argument("--startup-gate",type=Path)
    parser.add_argument("--installer-pid",type=int)
    args=parser.parse_args()
    if not 1<=args.port<=65535:
        parser.error("Неверный порт")
    if args.startup_gate is None:
        release_update.recover_installation(APP_DIR)
    # One worker per data directory, including across alternate ports.
    import msvcrt
    args.data.mkdir(parents=True,exist_ok=True)
    if sys.stdout is None or sys.stderr is None:
        log = (args.data/"server.log").open("a",encoding="utf-8",buffering=1)
        if sys.stdout is None:
            sys.stdout = log
        if sys.stderr is None:
            sys.stderr = log
    with (args.data/"server.lock").open("a+b") as lock:
        lock.seek(0)
        try:
            msvcrt.locking(lock.fileno(),msvcrt.LK_NBLCK,1)
        except OSError:
            parser.exit(1,"Этот каталог данных уже обслуживает другой процесс.\n")
        with LocalServer(("127.0.0.1",args.port),Handler) as server:
            server.desk=Desk(args.data)
            server.desk.os_management.files.cleanup_staging()
            server.desk.service_mode=args.service_stop_file is not None
            if server.desk.service_mode:
                server.desk.service_port=args.port
            server.startup_gate=args.startup_gate
            server.hosts={f"127.0.0.1:{args.port}",f"localhost:{args.port}"}
            server.active_posts=0
            server.request_lock=threading.Lock()
            def start_worker(fn):
                while args.startup_gate and args.startup_gate.is_file():
                    if server.desk.stopping.wait(.2):
                        return
                fn()
            def service_control():
                while not server.desk.stopping.wait(.4):
                    if args.service_stop_file.is_file():
                        with server.desk.db() as db:
                            db.execute("BEGIN IMMEDIATE")
                            server.desk.stopping.set()
                            server.desk.wake.set()
                        server.shutdown()
                        return
            def tunnel_worker():
                server.desk.mcp_tunnel.run(
                    lambda origins: tunnel_listener(server,origins),
                    lambda access: tunnel_listener(server,None,access))

            def os_worker():
                while not server.desk.stopping.wait(10):
                    try:
                        server.desk.os_management.reap()
                    except (OSError, sqlite3.Error):
                        print("Не удалось очистить ресурсы MCP ОС.",file=sys.stderr,flush=True)

            workers=[threading.Thread(target=start_worker,args=(fn,),daemon=True)
                     for fn in (server.desk.worker,server.desk.delivery_worker,tunnel_worker,os_worker)]
            for worker in workers:
                worker.start()
            if args.service_stop_file:
                threading.Thread(target=service_control,daemon=True).start()
            if args.startup_gate and args.installer_pid:
                def watch_installer():
                    try:
                        release_update.wait_exit(args.installer_pid,seconds=50)
                    except (OSError,TimeoutError):
                        pass
                    if args.startup_gate.exists():
                        journal=args.startup_gate.parent/release_update.UPDATE_JOURNAL
                        try:
                            committed=json.loads(journal.read_text(encoding="utf-8"))["phase"]=="committed"
                        except (OSError,ValueError,KeyError):
                            committed=False
                        if committed:
                            args.startup_gate.unlink(missing_ok=True)
                        else:
                            server.desk.stopping.set()
                            server.shutdown()
                threading.Thread(target=watch_installer,daemon=True).start()
            print(f"http://127.0.0.1:{args.port}",flush=True)
            try:
                server.serve_forever()
            finally:
                server.desk.stopping.set()
                server.desk.mcp_tunnel.close()
                server.desk.delivery_stop.requested.set()
                server.desk.wake.set()
                server.desk.designer.reap(shutdown=True)
                for worker in workers:
                    worker.join()
                server.desk.os_management.close()


if __name__=="__main__":
    main()
