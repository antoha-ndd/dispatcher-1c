"""Web console for local 1C maintenance. Requires Python 3.12+ on Windows."""
import argparse
import base64
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager, nullcontext
from dataclasses import dataclass
from datetime import date, datetime, timezone
from functools import partial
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

import operations
import scheduler
import restore_targets
from operations import (ACTIONS, LABELS, PATCH_ACTIONS, FULL_CF_ACTIONS, FILE_PACKAGE_ACTIONS, SCHEDULE_ACTIONS, REQUEUE_ACTIONS, RESTORE_NEW, BATCH_OPTIONS, BASE_ACTION_KINDS,
                        RETENTION, UPDATE_ACTIONS, PACKAGE_CHECK_ACTIONS, CONFIG_RESET_ACTIONS, MUTATIONS, CONFIRMED_ACTIONS)
import com_bridge
import archive_storage
import engine
import job_control
import job_reports
import mcp_access
import code_rag
import mcp_designer
import mcp_debug
import mcp_os
import server_panel
import mcp_techlog
import mcp_server
import nodes
import accounts
import mcp_groups
import build_identity

BUILD = build_identity.describe(mcp_server.tool_catalog())

import releases
import release_update
import application_schedule
import registry
import server_profiles
import cluster_admin
import cluster_monitor
import cluster_watch
import backup_center
import ibcmd_export
import rac_io
import sql_profiles
import startup
import native_backups
import legacy
import maintenance
import platform_ops
import publications
import web_client
import update_policy
import config_repositories
import windows_service
import work_cleanup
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

RECOVERY_FILES = ("session-recovery.json", "maxdop-recovery.json", "extension-recovery.json", "publication-recovery.json")
CONFIGURATION_REFRESH_INTERVAL = 3600
CHECK_TIMEOUT = 120
MAX_JOB_WORKERS = 16
JOB_SUMMARY = """SELECT id,base_id,base_name,action,status,created,finished,message,
    json_extract(args,'$.started') started,
    json_extract(args,'$.parent_id') parent_id,
    json_extract(args,'$.source_version') source_version,
    json_extract(args,'$.target_version') target_version,
    json_extract(args,'$.run_id') run_id,
    json_extract(args,'$.schedule_run') schedule_run,
    json_extract(args,'$.schedule_name') schedule_name,
    json_extract(args,'$.retry_of') retry_of,
    json_extract(args,'$.stop_requested') stop_requested,
    json_extract(args,'$.schedule_step') schedule_step,
    json_extract(args,'$.schedule_steps') schedule_steps,
    json_extract(args,'$.retry_at') retry_at,
    json_extract(args,'$.cancelled_by') cancelled_by FROM jobs"""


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


def browse_backup_paths(data, root):
    """List DT files under the configured root without granting general filesystem browsing."""
    root = root.absolute()
    value = clean(data.get("path", ""), 32767)
    directory = Path(value) if value else root
    error = "Выберите папку в основном каталоге резервных копий."
    if not directory.is_relative_to(root):
        raise ValueError(error)
    current = root
    for part in directory.relative_to(root).parts:
        if part != part.rstrip(" .") or ":" in part:
            raise ValueError(error)
        current /= part
        if current.is_symlink() or current.is_junction():
            raise ValueError(error)
    if not directory.resolve().is_relative_to(root.resolve()):
        raise ValueError(error)
    if directory == root and not root.exists():
        return dict(path=str(root), parent="", entries=[])
    if directory != root and directory.suffix.lower() == ".dt" and directory.is_file():
        directory = directory.parent
    if not directory.is_dir():
        raise ValueError("Каталог не найден или недоступен.")
    entries = []
    for child in directory.iterdir():
        if child.is_symlink() or child.is_junction():
            continue
        folder = child.is_dir()
        if folder or (child.suffix.lower() == ".dt" and child.is_file()):
            entries.append(dict(name=child.name, path=str(child), directory=folder))
    entries.sort(key=lambda item: (not item["directory"], item["name"].casefold()))
    return dict(path=str(directory), parent=str(directory.parent) if directory != root else "", entries=entries)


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
        self.archive_choices = secrets.token_bytes(32)
        self.platforms = engine.platforms()
        self.default = engine.default_platform(self.platforms)
        self.wake = threading.Event()
        self.stopping = threading.Event()
        self.mcp_sessions = mcp_server.ClientSessions()
        self.watch = cluster_watch.Collector(self)
        self.delivery_stop = job_control.StopRequest()
        self.service_mode = False
        self.service_port = windows_service.PORT
        self.report_lock = threading.Lock()
        self.staging_lock = threading.Lock()
        self.stop_lock = threading.Lock()
        self.job_controls = {}
        self.archive_progress = {}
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
                CREATE TABLE IF NOT EXISTS interrupted_checks (
                    job_id TEXT PRIMARY KEY, original_message TEXT NOT NULL, preparation_failed INTEGER NOT NULL,
                    assessment TEXT, reviewed_by TEXT, reviewed_at TEXT);
                CREATE TABLE IF NOT EXISTS archived_bases (
                    id TEXT PRIMARY KEY, name TEXT NOT NULL, connection TEXT NOT NULL,
                    archived_at TEXT NOT NULL, snapshot TEXT NOT NULL);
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
                CREATE INDEX IF NOT EXISTS job_schedule_history ON jobs(json_extract(args,'$.group_schedule'));
                CREATE INDEX IF NOT EXISTS job_launch ON jobs(json_extract(args,'$.run_id'));
                CREATE INDEX IF NOT EXISTS job_schedule_order
                    ON jobs(json_extract(args,'$.schedule_run'),json_extract(args,'$.schedule_step'),status)
                    WHERE json_extract(args,'$.schedule_run') IS NOT NULL;
                -- With status fixed, the next key is rowid, the FIFO order used by claim_job.
                CREATE INDEX IF NOT EXISTS job_ready_order ON jobs(status) WHERE status='queued';
                CREATE INDEX IF NOT EXISTS job_blocked_base ON jobs(base_id) WHERE status IN ('interrupted','running');
                CREATE INDEX IF NOT EXISTS job_pending_retry ON jobs(base_id,status)
                    WHERE status='queued' AND json_extract(args,'$.retry_at') IS NOT NULL;
            """)
            if "steps" not in {row[1] for row in db.execute("PRAGMA table_info(its_registry_releases)")}:
                db.execute("ALTER TABLE its_registry_releases ADD COLUMN steps INTEGER")
                db.execute("UPDATE its_registry_releases SET steps=0 WHERE version='' OR version=config_version")
            # Keep existing DT consumers on their original format during upgrades.
            db.execute("""INSERT OR IGNORE INTO settings(key,value)
                          SELECT 'dt_zip',CASE WHEN EXISTS(SELECT 1 FROM settings) THEN '0' ELSE '1' END""")
            db.execute("INSERT OR IGNORE INTO settings VALUES ('delivery','')")
            db.execute("INSERT OR IGNORE INTO settings VALUES ('backup_root','')")
            db.execute("INSERT OR IGNORE INTO settings VALUES ('mssql_compression','1')")
            archive_storage.prepare(db)
            publications.prepare(db)
            mcp_access.prepare(db)
            nodes.prepare(db)
            accounts.prepare(db)
            db.execute("""UPDATE mcp_tokens SET tools=(SELECT json_group_array(name) FROM (
                SELECT DISTINCT CASE value WHEN 'unregister_infobase' THEN 'preview_infobase_unregistration'
                    ELSE value END name FROM json_each(mcp_tokens.tools)))
                WHERE EXISTS(SELECT 1 FROM json_each(mcp_tokens.tools) WHERE value='unregister_infobase')""")
            db.execute("UPDATE mcp_journal SET finished=?,status='interrupted' WHERE status='running'",
                       (mcp_access.timestamp(),))
            mcp_designer.prepare(db)
            mcp_debug.prepare(db)
            code_rag.prepare(db)
            update_policy.prepare(db)
            config_repositories.prepare(db)
            server_profiles.prepare(db)
            cluster_admin.prepare(db)
            cluster_monitor.prepare(db)
            cluster_watch.prepare(db)
            backup_center.prepare(db)
            server_profiles.migrate(db)
            update_policy.remove_retired(db)
            db.execute("UPDATE group_schedules SET plan=json_remove(plan,'$.advance') WHERE json_type(plan,'$.advance') IS NOT NULL")
            db.executemany("INSERT OR IGNORE INTO settings VALUES (?,'0')",[(key,) for key in RETENTION])
            db.execute("INSERT OR IGNORE INTO settings VALUES ('job_workers','1')")
            db.execute("CREATE TABLE IF NOT EXISTS expired_files(path TEXT PRIMARY KEY, job_id TEXT)")
            # Only newly created automatic update snapshots participate. Never infer
            # ownership of old restore points from a file name or modification date.
            db.execute("""CREATE TABLE IF NOT EXISTS update_snapshots(
                artifact_id TEXT PRIMARY KEY, job_id TEXT, path TEXT, size INTEGER, sha256 TEXT)""")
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
            db.execute("""UPDATE jobs SET status='cancelled',finished=?,message='Скачивание остановлено по запросу.'
                          WHERE status='running' AND action='download_archive' AND json_extract(args,'$.stop_requested')""",(now(),))
            db.execute("""UPDATE jobs SET status='queued',finished=NULL,message='Повтор скачивания после перезапуска.'
                          WHERE status='running' AND action='download_archive'""")
            db.execute("UPDATE jobs SET status='interrupted',finished=?,message=? WHERE status='running'",
                       (now(), "Сервер остановился во время работы. Операция прервана."))
            restore_targets.prepare(db)
            db.execute("UPDATE group_schedule_runs SET outcome='missed' WHERE outcome='blocked'")
            cancelled=self.recover_schedule_runs(db)
            self.restore_future_group_schedules(db,datetime.now())
            db.execute("UPDATE deliveries SET status='pending' WHERE status='sending'")
            if not db.execute("SELECT 1 FROM settings WHERE key='initial_catalog'").fetchone():
                for package in engine.discover(Path(engine.template_root())):
                    self.save_package(db,package,"scan")
                db.execute("INSERT INTO settings VALUES ('initial_catalog','1')")
        self.designer=mcp_designer.DesignerTools(self)
        self.debugger=mcp_debug.Debugger(self)
        self.rag_cleanup_at=0
        self.os_management=mcp_os.OSManager(self)
        self.server_panel=server_panel.Panel(self.root)
        self.accounts=accounts.Accounts(self)
        self.nodes=nodes.Nodes(self)
        self.techlog=mcp_techlog.TechLog(self)
        self.finish_expiry()
        jobs_root = self.root / "jobs"
        for job_id in interrupted+cancelled:
            if work_cleanup.IDENTIFIER.fullmatch(job_id) and work_cleanup.local_directory(jobs_root):
                for staging in work_cleanup.directories(jobs_root / job_id, work_cleanup.REMOTE_INPUT):
                    work_cleanup.remove_old(staging, time.time(), directory=True)
            self.write_report(job_id)

    def cleanup_work_files(self, current, *, startup=False):
        work_cleanup.sweep_platform_temp(self.root, current)
        self.finish_expiry()
        with self.db() as db:
            busy = {row[0] for row in db.execute("SELECT base_id FROM designer_reservations")}
        try:
            work_cleanup.sweep_profile(self.root, current, busy, startup=startup)
            self.os_management.cleanup_staging(current)
        except (OSError, ValueError) as exc:
            print(f"Не удалось проверить временные файлы профиля: {exc}", file=sys.stderr, flush=True)
        if self.staging_lock.acquire(blocking=False):
            try:
                self.cleanup_installers(current)
            finally:
                self.staging_lock.release()
        jobs_root = self.root / "jobs"
        with self.db() as db:
            protected = work_cleanup.protect_under(jobs_root, (row[0] for row in db.execute("""
                SELECT path FROM artifacts UNION ALL SELECT path FROM packages
                UNION ALL SELECT path FROM deliveries UNION ALL SELECT path FROM archive_transfers
                UNION ALL SELECT json_extract(args,'$.path') FROM jobs WHERE status IN ('queued','running','interrupted')
            """)))
            rows = {row["id"]: row for row in db.execute("""
                SELECT j.id,j.finished FROM jobs j WHERE j.finished IS NOT NULL
                    AND j.status IN ('success','warning','error','interrupted','cancelled','reviewed')
                    AND NOT EXISTS (SELECT 1 FROM jobs parent
                        WHERE parent.id=json_extract(j.args,'$.parent_id') AND parent.status IN ('queued','running'))
            """)}
        for folder in work_cleanup.directories(jobs_root, work_cleanup.IDENTIFIER):
            if self.stopping.is_set():
                break
            row = rows.get(folder.name)
            finished = work_cleanup.timestamp(row["finished"]) if row else None
            if finished is None or finished > current - work_cleanup.TEMP_AGE:
                continue
            try:
                self.cleanup_job_files(folder, current, finished, protected)
            except OSError as exc:
                print(f"Не удалось очистить рабочие файлы задания {folder.name}: {exc}",file=sys.stderr,flush=True)
        if not self.stopping.is_set():
            self.techlog.expire_captures(current)
            work_cleanup.sweep_staging(self.root, current)

    def verified_duplicates(self, folder, current, protected):
        # A sharing violation can leave the working dump beside a registered archive.
        # Never infer redundancy from a filename or a successful job status alone.
        names = {"backup.dt":("backup",), "before-change.dt":("before-change",),
                 "imported.dt":("imported",), "database.pgdump":("backup","before-change"),
                 "snapshot.zip":("vss",), "legacy.zip":("legacy",)}
        sources = [p for p in folder.iterdir() if p.name in names and p not in protected]
        if not sources or any((folder / name).exists() for name in RECOVERY_FILES):
            return
        with self.db() as db:
            copies = list(db.execute("""SELECT a.id,a.path,a.kind,i.sha256,i.size FROM artifacts a
                JOIN artifact_integrity i ON i.artifact_id=a.id WHERE a.job_id=?""", (folder.name,)))
        for source in sources:
            original = work_cleanup.signature(source)
            if not original or not original[2] or original[3] / 1e9 > current - work_cleanup.TEMP_AGE:
                continue
            for copy in copies:
                target = Path(copy["path"])
                packed = copy["kind"] == "dt_zip" and source.suffix == ".dt"
                if (not engine.backup_relative_path(target, folder.name)
                        or not any(target.stem.endswith(f"_{purpose}_{folder.name[:12]}") for purpose in names[source.name])
                        or (not packed and copy["kind"] != source.suffix[1:])):
                    continue
                saved = work_cleanup.signature(target)
                if not saved or saved[2] != copy["size"] or engine.sha(target) != copy["sha256"]:
                    continue
                if packed:
                    if not work_cleanup.matches_dump(source, target):
                        continue
                elif engine.sha(source) != copy["sha256"]:
                    continue
                yield source, original, target, saved, copy["id"]
                break

    def cleanup_job_files(self, folder, current, finished, protected):
        # Read large archives without holding SQLite or blocking report writers.
        try:
            duplicates = list(self.verified_duplicates(folder, current, protected))
        except (OSError, ValueError, engine.zipfile.BadZipFile):
            duplicates = []
        # Report writers acquire this lock before opening SQLite.
        with self.report_lock, self.db() as db:
            db.execute("BEGIN IMMEDIATE")
            job_id = folder.name
            if any((folder / name).exists() for name in RECOVERY_FILES):
                return
            monitor = job_reports.read_bsp_monitor(folder, None)
            if monitor and monitor["live"]:
                return
            if db.execute("""SELECT 1 FROM deliveries WHERE job_id=? AND status IN ('pending','error','sending')
                UNION ALL SELECT 1 FROM archive_transfers WHERE job_id=? AND status IN ('pending','error','sending','removing')
                LIMIT 1""",(job_id,job_id)).fetchone():
                return
            plan = folder / "update-plan.json"
            keep_plan = plan.exists() and db.execute("""SELECT 1 FROM jobs WHERE status IN ('queued','running')
                AND json_extract(args,'$.preview_id')=? LIMIT 1""",(job_id,)).fetchone() is not None
            for source, original, target, saved, artifact_id in duplicates:
                if (db.execute("SELECT 1 FROM artifacts WHERE id=? AND job_id=? AND path=?",
                               (artifact_id,job_id,str(target))).fetchone()
                        and not db.execute("""SELECT 1 FROM artifacts WHERE path=? COLLATE NOCASE
                            UNION ALL SELECT 1 FROM packages WHERE path=?
                            UNION ALL SELECT 1 FROM jobs WHERE status IN ('queued','running','interrupted')
                              AND json_extract(args,'$.path')=? COLLATE NOCASE""", (str(source),)*3).fetchone()
                        and work_cleanup.signature(target) == saved and work_cleanup.signature(source) == original):
                    work_cleanup.remove_old(source, current - work_cleanup.TEMP_AGE)
            work_cleanup.job_files(folder, current, finished, protected, keep_plan=keep_plan)

    def cleanup_installers(self, current):
        install_pointer = APP_DIR / release_update.UPDATE_POINTER
        try:
            pending_update = Path(install_pointer.read_text(encoding="utf-8"))
        except FileNotFoundError:
            pending_update = None
        except (OSError, UnicodeError):
            # Keep staging files when recovery state cannot be verified.
            return
        for folder in work_cleanup.directories(self.root / "application-updates", work_cleanup.IDENTIFIER):
            if self.stopping.is_set():
                return
            if folder == pending_update:
                continue
            lockfile = folder / "install.lock"
            if lockfile.exists():
                lock = work_cleanup.local_stat(lockfile)
                if lock is None or not stat.S_ISREG(lock.st_mode):
                    continue
                try:
                    with release_update.installation_lock(lockfile):
                        pass
                except (OSError, ValueError):
                    continue
            stamp = work_cleanup.local_stat(folder / "ready.json")
            if stamp is None or stamp.st_mtime <= current - work_cleanup.APPLICATION_STAGE_AGE:
                work_cleanup.remove_old(folder, current - work_cleanup.APPLICATION_STAGE_AGE, directory=True)
        for folder in work_cleanup.directories(self.root / "platform", work_cleanup.IDENTIFIER):
            if self.stopping.is_set():
                return
            stamp = work_cleanup.local_stat(folder / "distribution.json")
            if stamp is None or stamp.st_mtime <= current - work_cleanup.PLATFORM_STAGE_AGE:
                work_cleanup.remove_old(folder, current - work_cleanup.PLATFORM_STAGE_AGE, directory=True)

    def cleanup_worker(self):
        startup = True
        while not self.stopping.is_set():
            try:
                self.cleanup_work_files(time.time(), startup=startup)
                startup = False
            except (OSError, sqlite3.Error, ValueError, RuntimeError) as exc:
                print(f"Не удалось очистить рабочий каталог: {exc}", file=sys.stderr, flush=True)
            self.stopping.wait(work_cleanup.CHECK_INTERVAL)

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
        return operations.catalog()

    def startup_settings(self):
        return dict(service_mode=self.service_mode, autostart=None if self.service_mode else startup.enabled())

    def state(self,*,live=False,include_backups=True):
        current=datetime.now().astimezone()
        with self.db() as db:
            delivery_problems=[row[0] for row in db.execute("""
                SELECT job_id FROM deliveries
                WHERE status='error' OR (status IN ('pending','sending') AND created<?)
                UNION
                SELECT t.job_id FROM archive_transfers t JOIN archive_storages s ON s.id=t.storage_id
                    AND s.revision=t.revision WHERE t.status='error'
                ORDER BY job_id""",(current.timestamp()-48*3600,))]
            status=dict(
                token=self.token,version=VERSION,build=BUILD,server_now=current.isoformat(timespec="seconds"),
                server_weekday=current.weekday(),
                bases=allrows(db.execute("""SELECT b.id,b.name,kind,connection,b.platform,user,run_bsp,sql_database,sql_profile_id,backup_method,
                                  max_version,pause_until,after_update_backup,force_terminate_sessions,update_group,server_id,p.job_id pending_config,
                                  r.group_id registry_group,
                                  COALESCE(c.name,'') config_name,COALESCE(c.version,'') config_version,
                                  c.checked_at config_checked_at,a.error config_error,
                                  COALESCE(its.version,'') its_release_version,its.checked_at its_release_checked_at,
                                  its.steps its_release_steps,
                                  activity.status active_job_status,
                                  json_extract(transition.args,'$.source_version') update_from_version,
                                  json_extract(transition.args,'$.target_version') update_to_version,
                                  recent.id last_job,recent.status last_status,recent.action last_action,recent.message last_message,copy.finished last_backup,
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
                                  LEFT JOIN jobs transition ON transition.id=(SELECT j.id FROM jobs j WHERE j.base_id=b.id
                                    AND j.status='running' AND json_extract(j.args,'$.source_version')<>''
                                    AND json_extract(j.args,'$.target_version')<>'' ORDER BY j.rowid DESC LIMIT 1)
                                  LEFT JOIN jobs recent ON recent.id=(SELECT j.id FROM jobs j WHERE j.base_id=b.id
                                    AND json_extract(j.args,'$.cancelled_by') IS NULL
                                    ORDER BY j.rowid DESC LIMIT 1)
                                  LEFT JOIN jobs copy ON copy.id=(SELECT j.id FROM jobs j WHERE j.base_id=b.id AND j.status='success'
                                    AND j.action IN ('backup','backup_zip','sql_backup','vss_backup','legacy_zip')
                                    AND EXISTS (SELECT 1 FROM artifacts a WHERE a.job_id=j.id)
                                    ORDER BY julianday(j.finished) DESC,j.rowid DESC LIMIT 1)
                                  LEFT JOIN deliveries transfer ON transfer.job_id=copy.id
                                  ORDER BY g.position IS NULL,g.position,r.position,b.id""",(self.default,))),
                registry_groups=registry.groups(db),
                archived_bases=allrows(db.execute(
                    "SELECT id,name,connection,archived_at FROM archived_bases ORDER BY archived_at DESC,id")),
                jobs=allrows(db.execute(JOB_SUMMARY+" ORDER BY rowid DESC LIMIT 300")),
                jobs_total=db.execute("SELECT COUNT(*) FROM jobs").fetchone()[0],
                schedules=allrows(db.execute("SELECT s.*,b.name base_name FROM schedules s JOIN bases b ON b.id=s.base_id ORDER BY time")),
                group_schedules=[{**dict(row),**json.loads(row["plan"])} for row in db.execute("""
                    SELECT s.*,s.last_day=? AND EXISTS(
                        SELECT 1 FROM group_schedule_runs r WHERE r.schedule_id=s.id AND r.day=s.last_day AND r.outcome='scheduled'
                    ) dispatched_today FROM group_schedules s ORDER BY s.name
                    """,(current.date().isoformat(),))],
                schedule_exceptions=allrows(db.execute("""SELECT r.schedule_id,r.base_id,r.day,r.outcome,b.name base_name
                    FROM group_schedule_runs r JOIN bases b ON b.id=r.base_id
                    WHERE r.outcome='missed' ORDER BY r.day DESC LIMIT 50""")),
                cloud_problem=bool(delivery_problems),delivery_problems=delivery_problems,
            )
            for schedule in status["group_schedules"]+status["schedules"]:
                scheduler.describe(db,schedule,current)
                # A schedule can outlive the 300 jobs sent to the browser. Resolve the last
                # dispatch by identity, not by its editable name or planned time.
                last=db.execute("""SELECT id,status,created,json_extract(args,'$.run_id') run_id,
                    json_extract(args,'$.retry_of') retry_of FROM jobs
                    WHERE json_extract(args,'$.group_schedule')=? ORDER BY rowid DESC LIMIT 1""",
                    (schedule["id"],)).fetchone()
                if last:
                    batch=[dict(last)]
                    if last["run_id"]:
                        batch=allrows(db.execute("""SELECT id,status,created,json_extract(args,'$.retry_of') retry_of FROM jobs
                            WHERE json_extract(args,'$.run_id')=? AND json_extract(args,'$.parent_id') IS NULL
                            ORDER BY rowid DESC""",(last["run_id"],)))
                    job_reports.server_times(batch,"created")
                    schedule["last_jobs"]=batch
            status["creating_targets"]=dict(db.execute("SELECT base_id,job_id FROM restore_targets"))
            status["duplicate_targets"]=server_profiles.aliases(db)
            rag={r["base_id"]:code_rag.public(r) for r in db.execute("SELECT * FROM code_rag")}
            for card in status["bases"]:
                card["rag"]=rag.get(card["id"],code_rag.public(None))
            self.attach_archive_progress(status["jobs"])
            status["application_schedule"]=application_schedule.snapshot(db,self.root)
            if live:
                return status
            settings = dict(db.execute("SELECT key,value FROM settings WHERE key IN ('backup_root','delivery','release_source','job_workers','mssql_compression','dt_zip')"))
            settings["dt_zip"]=settings["dt_zip"]=="1"
            settings["mssql_compression"]=settings["mssql_compression"]=="1"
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
                extension_repositories=config_repositories.snapshot(db),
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
        rows=allrows(db.execute("""SELECT a.rowid cursor,a.id,a.base_id,a.kind,j.created,a.name AS file_name,
                i.sha256 IS NOT NULL verified,COALESCE(i.generation,'')=COALESCE(g.generation,'') current_target
            FROM artifacts a JOIN jobs j ON j.id=a.job_id
            LEFT JOIN artifact_integrity i ON i.artifact_id=a.id
            LEFT JOIN target_generations g ON g.base_id=a.base_id
            WHERE a.kind IN ('dt','dt_zip','pgdump','bak') AND j.action<>'download_archive'
                  AND (?='' OR a.base_id=?) AND (? IS NULL OR a.rowid<?)
            ORDER BY a.rowid DESC LIMIT 101""",(base_id,base_id,before,before)))
        items=rows[:100]
        job_reports.server_times(items,"created")
        for item in items:
            item["name"]=f'{item["created"]} · {item["file_name"]}'
        return {"items":items,"next_before":rows[99]["cursor"] if len(rows)>100 else None}

    def cancellation_preview(self, identifier):
        with self.db() as db:
            job=require(db,"jobs",identifier)
            if job["status"]!="queued":
                raise ValueError("Задание уже вышло из очереди. Обновите журнал.")
            args=json.loads(job["args"])
            actions=[job["action"]]
            if args.get("schedule_run"):
                actions.extend(row[0] for row in db.execute("""SELECT action FROM jobs WHERE
                    status='queued' AND base_id=? AND json_extract(args,'$.schedule_run')=?
                    AND json_extract(args,'$.schedule_step')>? ORDER BY json_extract(args,'$.schedule_step')""",
                    (job["base_id"],args["schedule_run"],args["schedule_step"])))
            return dict(id=identifier,base_name=job["base_name"],actions=actions)

    def history(self,before=None, *, base_id=None, status="", db=None, action="", search="", since="", until=""):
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
            if action:
                conditions.append("action=?")
                params.append(clean(action,64))
            if search:
                db.create_function("matches_job",3,lambda name,key,msg: needle in
                                   " ".join((name or "",LABELS.get(key,key),msg or "")).casefold())
                needle=clean(search,200).strip().casefold()
                conditions.append("matches_job(base_name,action,message)")
            for day,op in ((since,">="),(until,"<=")):
                if day:
                    conditions.append("date(created,'localtime')"+op+"?")
                    params.append(date.fromisoformat(day).isoformat())
            if since and until and since>until:
                raise ValueError("Дата начала позже даты окончания.")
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
            jobs=allrows(db.execute(JOB_SUMMARY+where+" ORDER BY rowid DESC LIMIT 301",params))
        entries=jobs[:300]
        job_reports.server_times(entries,"created","started","finished","retry_at")
        self.attach_archive_progress(entries)
        result={"jobs":entries,"more":len(jobs)>300}
        if total is not None:
            result["total"]=total
        return result

    def attach_archive_progress(self,jobs):
        for job in jobs:
            if job["status"]=="running":
                progress=self.archive_progress.get(job["id"])
                if progress is not None:
                    job["transfer_progress"]=progress.snapshot()

    def base_platform(self,base,folder=None):
        if base["kind"]=="server":
            base["_switch_platform"]=partial(self.switch_platform,folder=folder)
        return base["platform"] or self.default

    def switch_platform(self,base,required,*,folder):
        def find(paths):
            return next((p for p in paths if Path(p).parent.parent.name==required
                         and Path(p).is_file() and Path(p).with_name("comcntr.dll").is_file()),None)

        selected=find(self.platforms)
        if not selected:
            # A matching build may have been installed after the service started.
            installed=engine.platforms()
            selected=find(installed)
            if not selected:
                raise com_bridge.Unavailable(f"Серверу нужна платформа 1С {required}. "
                                             "Эта версия с компонентом COM не найдена.")
            self.platforms=installed
        previous=base["platform"] or self.default
        with self.db() as db:
            db.execute("BEGIN IMMEDIATE")
            current=self.require_active_base(db,base["id"])
            if (current["kind"]!="server" or current["connection"]!=base["connection"]
                    or current["platform"] not in (base["platform"],selected)):
                raise com_bridge.OperationError("Настройки подключения изменились. Повторите операцию.")
            if current["platform"]!=selected:
                db.execute("UPDATE bases SET platform=? WHERE id=?",(selected,base["id"]))
                code_rag.forget(db,base["id"])
                db.execute("UPDATE base_configurations SET checked_at=0 WHERE base_id=?",(base["id"],))
                # Preserve the active background attempt and its retry interval.
                db.execute("DELETE FROM configuration_attempts WHERE base_id=? AND error<>''",(base["id"],))
        base["platform"]=selected
        if folder is not None:
            self.log(folder,f"COM · В карточке базы выбрана платформа {required} вместо "
                            f"{Path(previous).parent.parent.name}. Повторяем подключение.")
            job_reports.event(folder,"platform",platform=selected)
        return selected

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
        old = self.require_active_base(db,row_id) if editing else None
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
                db.execute("DELETE FROM restore_targets WHERE base_id=?",(row_id,))
                db.execute("INSERT OR REPLACE INTO target_generations VALUES (?,?)",(row_id,uid()))
                mcp_access.remove_base_grants(db,row_id,mcp_server.DISPATCHER_GLOBAL_TOOLS)
                db.execute("DELETE FROM patch_ids WHERE base_id=?",(row_id,))
            elif platform!=old["platform"] or user!=old["user"] or password:
                code_rag.forget(db,row_id)
                db.execute("UPDATE base_configurations SET checked_at=0 WHERE base_id=?",(row_id,))
                db.execute("DELETE FROM configuration_attempts WHERE base_id=?",(row_id,))
        existing = db.execute("SELECT id FROM bases WHERE connection=? AND id<>?",(conn,row_id)).fetchone()
        if kind=="server" and (not old or changing_target):
            key=server_profiles.target_key(conn)
            for entry in db.execute("SELECT connection FROM bases WHERE kind='server' AND id<>?",(row_id,)):
                if server_profiles.target_key(entry["connection"])==key:
                    raise ValueError("Эта база уже есть в списке. Проверьте адрес и порт кластера.")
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
        if "rag" in data and not managed:
            raise ValueError("Индекс BSL доступен только для баз 1С 8.")
        if changing_target or "rag" in data:
            code_rag.save(db,row_id,data.get("rag",{}),reset=changing_target)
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
        if "repositories" in data:
            if not managed:
                raise ValueError("Хранилища доступны для баз 1С 8.")
            config_repositories.save(db,row_id,data["repositories"])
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
        if db.execute("SELECT 1 FROM jobs WHERE base_id=? AND status IN ('queued','running')",(base_id,)).fetchone():
            raise ValueError("Сначала завершите задания этой базы.")

    @staticmethod
    def require_active_base(db,base_id):
        if db.execute("SELECT 1 FROM archived_bases WHERE id=?",(base_id,)).fetchone():
            raise ValueError("Карточка находится в архиве реестра.")
        return require(db,"bases",base_id)

    def base_removal_preview(self,db,base_id):
        base=self.require_active_base(db,base_id)
        jobs=allrows(db.execute("""SELECT id,action,status,message FROM jobs
            WHERE base_id=? AND status IN ('queued','running','interrupted') ORDER BY rowid DESC""",(base_id,)))
        try:
            self.check_base_schedule_links(db,base_id)
            blocker=""
        except ValueError as exc:
            blocker=str(exc)
        has_publication=db.execute("SELECT 1 FROM publications WHERE base_id=?",(base_id,)).fetchone() is not None
        return dict(id=base_id,name=base["name"],connection=base["connection"],allowed=not blocker,
                    blocker=blocker,jobs=jobs,has_publication=has_publication)

    def archive_base(self,db,base):
        identifier=base["id"]
        db.execute("DELETE FROM code_rag WHERE base_id=?",(identifier,))
        snapshot={}
        for table,key in (("bases","id"),("registry_bases","base_id"),("publications","base_id"),
                          ("patch_ids","base_id")):
            snapshot[table]=allrows(db.execute(f"SELECT * FROM {table} WHERE {key}=?",(identifier,)))
        snapshot["update_policies"]=allrows(db.execute(
            "SELECT * FROM update_policies WHERE scope='base' AND owner=?",(identifier,)))
        def serialize(value):
            if isinstance(value,bytes):
                return {"blob":value.hex()}
            raise TypeError("Unsupported database value")
        db.execute("INSERT INTO archived_bases VALUES (?,?,?,?,?)",
                   (identifier,base["name"],base["connection"],now(),json.dumps(snapshot,default=serialize)))

    def restore_archived_base(self,db,identifier):
        item=require(db,"archived_bases",identifier)
        snapshot=json.loads(item["snapshot"])
        base=snapshot["bases"][0]
        retained=db.execute("SELECT 1 FROM bases WHERE id=?",(identifier,)).fetchone() is not None
        if db.execute("SELECT 1 FROM bases WHERE id<>? AND connection=?",(identifier,item["connection"])).fetchone():
            raise ValueError("Карточка для этого подключения уже существует.")
        if not retained and base["kind"]=="server":
            key=server_profiles.target_key(base["connection"])
            if any(server_profiles.target_key(row[0])==key for row in
                   db.execute("SELECT connection FROM bases WHERE kind='server'")):
                raise ValueError("Карточка для этого подключения уже существует.")
        registry_entry=snapshot["registry_bases"][0]
        if registry_entry["group_id"] and not db.execute("SELECT 1 FROM registry_groups WHERE id=?",
                                                        (registry_entry["group_id"],)).fetchone():
            registry_entry["group_id"]=""
        registry_entry["position"]=db.execute("SELECT COALESCE(MAX(position),0)+1 FROM registry_bases WHERE group_id=?",
                                              (registry_entry["group_id"],)).fetchone()[0]
        tables=["registry_bases"] if retained else ["bases","registry_bases","update_policies","patch_ids"]
        # Older archives stored the whole card in the snapshot.
        if not retained and not db.execute("SELECT 1 FROM publications WHERE base_id=?",(identifier,)).fetchone():
            tables.append("publications")
        for table in tables:
            for row in snapshot[table]:
                columns=",".join(row)
                values=[bytes.fromhex(value["blob"]) if isinstance(value,dict) else value for value in row.values()]
                bindings=",".join("?" for _ in values)
                db.execute(f"INSERT INTO {table} ({columns}) VALUES ({bindings})",values)
        if not retained:
            db.execute("INSERT INTO target_generations VALUES (?,?)",(identifier,uid()))
        db.execute("DELETE FROM archived_bases WHERE id=?",(identifier,))

    def check_base_schedule_links(self,db,base_id):
        if db.execute("SELECT 1 FROM schedules WHERE base_id=?",(base_id,)).fetchone():
            raise ValueError("Сначала снимите расписание этой базы.")
        if any(base_id in json.loads(row[0])["base_ids"] for row in db.execute("SELECT plan FROM group_schedules")):
            raise ValueError("Сначала исключите базу из группового расписания.")

    def check_base_target_change(self,db,base_id):
        self.check_base_idle(db,base_id)
        self.check_base_schedule_links(db,base_id)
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

    def saved_delivery_integrity(self,job_id,path):
        with self.db() as db:
            return db.execute("""SELECT i.sha256,i.size FROM artifacts a JOIN artifact_integrity i
                ON i.artifact_id=a.id WHERE a.job_id=? AND a.path=?""",(job_id,str(path))).fetchone()

    def verify_delivery_source(self,job_id,path):
        saved=self.saved_delivery_integrity(job_id,path)
        if saved and self.file_integrity(path)!=(saved["sha256"],saved["size"]):
            raise ValueError("Архив изменился после сохранения.")
        return saved["sha256"] if saved else None

    def selection(self,db,data,*,inputs=None,new_target=False):
        action = clean(data.get("action",""),32)
        if action not in dict(ACTIONS):
            raise ValueError("Неизвестная операция.")
        base = self.require_active_base(db,data.get("base_id",""))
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
            if action in FULL_CF_ACTIONS and meta["kind"]!="CF":
                raise ValueError("Для полной загрузки укажите файл CF." if action=="load_cf" else
                                 "Для восстановления поддержки укажите полный CF поставщика.")
            if action in PATCH_ACTIONS and not re.fullmatch(r"EF_[A-Za-z0-9_]+",path.stem,re.I):
                raise ValueError("Выберите исправление с именем EF_*.cfe.")
            args = dict(package_id=package["id"], path=str(path), fingerprint=fingerprint(path))
        elif action=="restore":
            entry = require(db,"artifacts",data.get("artifact_id",""))
            if entry["kind"] not in ("dt","dt_zip") or entry["base_id"]!=base["id"]:
                raise ValueError("Выберите выгрузку DT этой базы.")
            args = dict(artifact_id=entry["id"],path=entry["path"],
                        fingerprint=self.backup_fingerprint(db,entry,fingerprint,same_target=not new_target))
        elif action=="import_backup":
            args=dict(path=str(self.external_dt(data.get("path",""))))
        if action in ("update","commit_config") and data.get("prebackup_id"):
            entry=require(db,"artifacts",data["prebackup_id"])
            if entry["kind"] not in ("dt","dt_zip") or entry["base_id"]!=base["id"]:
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
        if args.get("preview_id") and not (self.root/"jobs"/args["preview_id"]/"update-plan.json").is_file():
            raise ValueError("План недоступен. Подготовьте новый план обновления.")
        row_id=uid()
        if "started" in args:
            args={k:v for k,v in args.items() if k!="started"}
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

    def remember_update_transition(self,job_id,source,target):
        if source and target:
            with self.db() as db:
                db.execute("""UPDATE jobs SET args=json_set(args,'$.source_version',?,'$.target_version',?)
                    WHERE id=? AND status='running'""",(source,target,job_id))

    def enqueue_restore_new(self,db,base,args,data,trigger):
        target=self.new_restore_target(db,data,platform=base["platform"],user=base["user"],secret=base["secret"])
        return self.enqueue(db,target,"restore",dict(args,new_target=True,source_base_id=base["id"],trigger=trigger))

    def new_restore_target(self,db,data,*,platform="",user="",secret=b""):
        target=Path(clean(data.get("connection","")))
        if not target.is_absolute() or target.exists() or not target.parent.is_dir():
            raise ValueError("Укажите новую папку внутри существующего каталога.")
        new_base=self.save_base(db,dict(name=data.get("name",""),kind="file",connection=str(target),
                                       platform=platform,user=user))
        if secret:
            db.execute("UPDATE bases SET secret=? WHERE id=?",(secret,new_base))
        return require(db,"bases",new_base)

    def remote_archive_catalog(self,data,*,guard=None):
        storage_id=clean(data.get("storage_id",""),64)
        source=clean(data.get("source",""),8)
        offset=data.get("offset",0)
        if (source and not re.fullmatch(r"[a-f0-9]{8}",source)) or type(offset) is not int or offset<0:
            raise ValueError("Некорректный фильтр списка внешних копий.")
        with self.db() as db:
            if guard:
                guard(db,data)
            profile=archive_storage.find(db,storage_id)
        objects=archive_storage.Transport(profile).objects()
        with self.db() as db:
            archive_storage.send_profile(db,dict(storage_id=storage_id,storage_revision=profile["revision"]))
            return archive_storage.remote_catalog(db,profile,objects,self.archive_choices,source=source,offset=offset)

    def enqueue_remote_archive(self,db,data):
        item=archive_storage.selected_object(self.archive_choices,data.get("selection"))
        profile=archive_storage.send_profile(db,item)
        if db.execute("""SELECT 1 FROM archive_transfers WHERE object_key=?
                         AND status IN ('sending','removing')""",(item["key"],)).fetchone():
            raise ValueError("Хранилище сейчас передаёт или удаляет эту копию. Обновите список.")
        mode=data.get("mode")
        args=dict(remote_archive=item,trigger="manual")
        if mode=="download":
            if db.execute("""SELECT 1 FROM jobs WHERE action='download_archive' AND status IN ('queued','running')
                             AND json_extract(args,'$.remote_archive.storage_id')=?
                             AND json_extract(args,'$.remote_archive.key')=?""",(profile["id"],item["key"])).fetchone():
                raise ValueError("Эта копия уже поставлена на скачивание.")
            return self.enqueue(db,dict(id="",name=item["source"]),"download_archive",args,ordered=True)
        if mode not in archive_storage.restore_modes(item["kind"],item["purpose"]):
            raise ValueError("Для выбранного формата этот способ восстановления недоступен.")
        if data.get("confirm") is not True:
            raise ValueError("Подтвердите восстановление выбранной копии.")
        if mode=="new":
            platform=clean(data.get("platform",""))
            target=Path(clean(data.get("connection","")))
            base=restore_targets.empty_target(db,target.resolve()) if target.is_absolute() else None
            if base is None:
                base=self.new_restore_target(db,data,platform=platform)
            elif base["name"]!=clean(data.get("name","")) or platform!=base["platform"]:
                raise ValueError("Папка зарезервирована для другой карточки. Повторите из её отчёта.")
            args["new_target"]=True
        else:
            base=require(db,"bases",clean(data.get("base_id",""),64))
            if base["kind"] not in ("file","server"):
                raise ValueError("Выберите файловую или серверную базу 1С 8.")
            if base["kind"]=="file" and not (Path(base["connection"])/"1Cv8.1CD").is_file():
                raise ValueError("Файл существующей базы 1Cv8.1CD отсутствует. Выберите новое назначение.")
        args["target_generation"]=self.target_generation(db,base["id"])
        job_id=self.enqueue(db,base,"restore",args)
        if mode=="new":
            restore_targets.track(db,base,job_id)
        return job_id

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
        run_id=uid()
        with self.db() as db:
            db.execute("BEGIN IMMEDIATE")
            if guard:
                guard(db,data)
            for base,operation,args,selection in planned:
                self.validate_selected_inputs(db,base,args)
                args=dict(args,run_id=run_id)
                if action=="restore_new":
                    jobs.append(self.enqueue_restore_new(db,base,args,selection,"batch"))
                else:
                    jobs.append(self.enqueue(db,base,operation,dict(args,trigger="batch")))
        self.wake.set()
        return {"ids":jobs,"message":f"Заданий поставлено в очередь: {len(jobs)}."}

    def post(self, url, data, *, guard=None, node=None):
        if guard is None and url in ("/api/repositories/check","/api/repositories/locks"):
            return config_repositories.inspect(self,data,check=url.endswith("/check"))
        if guard is None and url=="/api/backups/ibcmd":
            return ibcmd_export.queue(self,data)
        if guard is None and url=="/api/backups/check":
            return backup_center.submit(self,data)
        if guard is None and url=="/api/backups/deadline":
            return backup_center.deadline(self,data)
        if guard is None and url=="/api/cluster/monitor":
            return cluster_monitor.snapshot(self,data,console=data.get("console") is True)
        if guard is None and url=="/api/cluster/watch":
            return self.watch.read(data)
        if guard is None and url=="/api/cluster/watch/windows":
            return self.watch.machine(data)
        if guard is None and url=="/api/cluster/registration":
            return cluster_monitor.registration(self,data)
        if guard is None and url=="/api/cluster/windows":
            return cluster_monitor.windows_inventory(self.platforms)
        if guard is None and url=="/api/cluster":
            return cluster_admin.handle(self,data)
        if guard is None and url=="/api/base-admin":
            return mcp_server.panel_call(self, data)
        if guard is None and url=="/api/mcp/access":
            return mcp_server.token_details(self, clean(data.get("id",""),32))
        if url=="/api/remote-archives/catalog":
            return self.remote_archive_catalog(data,guard=guard)
        if url in ("/api/mcp/tokens","/api/mcp/tokens/revoke"):
            with self.db() as db:
                db.execute("BEGIN IMMEDIATE")
                if url.endswith("/revoke"):
                    mcp_access.revoke(db,clean(data.get("id",""),32))
                    self.wake.set()
                    return {"ok":True}
                if node and not node.node_active():
                    raise ValueError("Разрешение на управление отозвано.")
                issued = mcp_server.issue_token(self,db,data)
                if node:
                    db.execute("UPDATE mcp_tokens SET node_peer=?,node_grant=? WHERE id=?",
                               (node.node_id, node.node_grant, issued["id"]))
                return issued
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
        if guard is None and url=="/api/application/schedule":
            return application_schedule.configure(self,APP_DIR,data)
        if url=="/api/application/check-updates":
            msi=self.service_mode and release_update.managed_service(self.root)
            release=release_update.latest(VERSION,msi=msi)
            return {key:release[key] for key in ("current","version","available","link","size")} | {
                "installable":release["available"] and release_update.portable(APP_DIR) and bool(release["archive"]),
                "service":self.service_mode}
        if url=="/api/application/stage-update":
            if data.get("confirm") is not True:
                raise ValueError("Подтвердите установку новой версии диспетчера.")
            if not release_update.portable(APP_DIR):
                raise ValueError("Установка из GitHub доступна в сборке Windows x64.")
            with self.staging_lock:
                msi=self.service_mode and release_update.managed_service(self.root)
                return release_update.stage_release(self.root,VERSION,data.get("version"),msi=msi)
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
                access=server_profiles.profile_access(profile)
                client,remote,warning=rac_io.choose(self.default,self.platforms,access)
                checks=maintenance.check_cluster_connection(client,access)
                if remote:
                    checks.append(dict(method="Совместимость",ok=not warning,
                        message=f"RAC {Path(client).parent.parent.name} · сервер {remote}. {warning}"))
                return {"checks":checks}
            return {"checks": [native_backups.check_connection(sql_profiles.apply({},profile))]}
        if url=="/api/paths":
            return browse_paths(data)
        if url=="/api/backups/paths":
            return browse_backup_paths(data,self.backup_directory())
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
            with self.staging_lock:
                return platform_ops.stage(data,self.root/"platform")
        if url=="/api/platform/install":
            if data.get("confirm") is not True:
                raise ValueError("Подтвердите запуск установщика 1С.")
            with self.staging_lock:
                platform_ops.open_installer(self.root/"platform",clean(data.get("id",""),32))
            return {"ok":True}
        if url=="/api/jobs/restore-maintenance" and guard is None:
            return self.restore_job_maintenance(data.get("id",""))
        if url=="/api/bases/remove-preview":
            with self.db() as db:
                return self.base_removal_preview(db,data.get("id",""))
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
            if url=="/api/remote-archives/retry":
                if data.get("confirm") is not True:
                    raise ValueError("Подтвердите повторное создание базы.")
                job_id=restore_targets.retry(self,db,require(db,"jobs",data.get("id","")))
                self.wake.set()
                return {"id":job_id}
            if url=="/api/remote-archives/jobs":
                job_id=self.enqueue_remote_archive(db,data)
                self.wake.set()
                return {"id":job_id}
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
                        base=self.require_active_base(db,base_id)
                        publications.save_binding(db,base,{**data,**item},check_retarget=self.check_base_idle)
                    return {"message":f"Сохранено настроек публикаций: {len(items)}."}
                base=self.require_active_base(db,data.get("base_id",""))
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
                return scheduler.saved(db,self.save_group_schedule(db,data,old,legacy=legacy))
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
                    if enabled and scheduler.storage_changed(db,plan):
                        raise ValueError("Подтвердите новое назначение в редакторе расписания.")
                    if plan.get("windows"):
                        startup.windows_schedule(row["id"],plan,enabled)
                    last=self.group_schedule_day(db,row,plan["time"],datetime.now())
                else:
                    current=datetime.now()
                    last=max(row["last_day"] or "",current.date().isoformat()) if row["time"]<=current.strftime("%H:%M") else row["last_day"]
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
                if item["status"] not in ("error","warning","interrupted","reviewed") or item["action"] not in REQUEUE_ACTIONS:
                    raise ValueError("Для этого задания задайте параметры повторного запуска вручную.")
                args=json.loads(item["args"])
                if args.get("ibcmd"):
                    raise ValueError("Повторно подтвердите выгрузку ibcmd в разделе резервных копий.")
                if item["action"]=="send_archives":
                    archive_storage.send_profile(db,args)
                previous=args if item["action"]=="send_archives" else {}
                base,action,_=self.selection(db,{**previous,**data,"action":item["action"],"base_id":item["base_id"]})
                # An operator's retry is a new operation, not a step in the old schedule run.
                for key in ("run_id","started","schedule_run","schedule_step","schedule_steps","group_schedule","schedule_name","retry_at","retries"):
                    args.pop(key,None)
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
            if url in ("/api/bases/remove","/api/bases/restore-card"):
                if guard is not None or data.get("confirm") is not True:
                    raise ValueError("Подтвердите действие с карточкой в веб-интерфейсе.")
                action="registry_archive" if url.endswith("/remove") else "registry_restore"
                table="bases" if action=="registry_archive" else "archived_bases"
                identifier=data.get("id","")
                base=self.require_active_base(db,identifier) if table=="bases" else require(db,table,identifier)
                if base["connection"]!=data.get("connection"):
                    raise ValueError("Подключение карточки изменилось. Откройте её заново.")
                journal=mcp_access.start_event(db,dict(id="web",owner="Веб-интерфейс"),action,base["id"])
                if action=="registry_restore":
                    self.restore_archived_base(db,base["id"])
                    mcp_access.finish_event(db,journal,"success")
                    return {"ok":True,"message":"Карточка восстановлена. Права токенов выдаются заново."}
                self.check_base_schedule_links(db,base["id"])
                self.archive_base(db,base)
                # Existing jobs still use the base and its settings after the card leaves the registry.
                db.execute("DELETE FROM registry_bases WHERE base_id=?",(base["id"],))
                mcp_access.remove_base_grants(db,base["id"],mcp_server.DISPATCHER_GLOBAL_TOOLS)
                mcp_access.finish_event(db,journal,"success")
                return {"ok":True,"message":"Карточка перемещена в архив реестра."}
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
                if "dt_zip" in data:
                    if type(data["dt_zip"]) is not bool:
                        raise ValueError("Укажите признак сжатия DT в ZIP.")
                    db.execute("UPDATE settings SET value=? WHERE key='dt_zip'",(str(int(data["dt_zip"])),))
                if "mssql_compression" in data:
                    compress=data["mssql_compression"]
                    if type(compress) is not bool:
                        raise ValueError("Укажите признак сжатия копий Microsoft SQL Server.")
                    db.execute("UPDATE settings SET value=? WHERE key='mssql_compression'",(str(int(compress)),))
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
                if "release_source" in data:
                    src=clean(data["release_source"]) or engine.template_root()
                    if not Path(src).is_absolute():
                        raise ValueError("Укажите абсолютный путь к каталогу шаблонов 1С.")
                    previous=db.execute("SELECT value FROM settings WHERE key='release_source'").fetchone()[0]
                    if Path(previous)!=Path(src):
                        db.execute("UPDATE packages SET available=0 WHERE origin='scan'")
                    db.execute("UPDATE settings SET value=? WHERE key='release_source'",(src,))
                if "delivery" in data:
                    delivery=clean(data["delivery"])
                    if delivery and not delivery.startswith("rclone:") and not Path(delivery).is_absolute():
                        raise ValueError("Используйте абсолютный путь к каталогу или назначение rclone.")
                    db.execute("UPDATE settings SET value=? WHERE key='delivery'",(delivery,))
                if "backup_root" in data:
                    value=clean(data["backup_root"],32767)
                    if value:
                        directory=Path(value)
                        if not directory.is_absolute() or not directory.is_dir():
                            raise ValueError("Укажите абсолютный путь к существующему основному каталогу копий.")
                        value=str(directory.resolve(strict=True))
                    db.execute("UPDATE settings SET value=? WHERE key='backup_root'",(value,))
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
                cancelled=self.cancel_following_steps(db,item,"cancelled")
            else:
                raise ValueError("Неизвестная операция.")
        if url=="/api/jobs/cancel":
            folder=self.root/"jobs"/item["id"]
            folder.mkdir(parents=True,exist_ok=True)
            self.log(folder,message)
            self.write_report(item["id"])
            for job_id in cancelled:
                self.write_report(job_id)
            self.wake.set()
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

    def restore_job_maintenance(self,job_id):
        with self.db() as db:
            db.execute("BEGIN IMMEDIATE")
            row=require(db,"jobs",job_id)
            base=dict(require(db,"bases",row["base_id"]))
            base_id=base["id"]
            folder=self.root/"jobs"/job_id
            pending=[name for name in RECOVERY_FILES if (folder/name).is_file()]
            if not pending or row["status"] in ("running","queued"):
                raise ValueError("Для этого задания нет доступных действий восстановления.")
            busy=db.execute("""SELECT 1 FROM jobs WHERE base_id=? AND status='running'
                UNION ALL SELECT 1 FROM designer_reservations WHERE base_id=?""",(base_id,base_id)).fetchone()
            if busy or base_id in server_profiles.blocked_aliases(db):
                raise ValueError("Дождитесь завершения активной операции по этой базе.")
            backend=server_profiles.access(db,base) if ("session-recovery.json" in pending
                                                       and base["kind"]=="server") else None
            if "maxdop-recovery.json" in pending:
                base=sql_profiles.apply(base,sql_profiles.effective(db,base)[1])
            if "publication-recovery.json" in pending:
                context=job_reports.progress(folder,dict(row))["context"]
                if context.get("location")!=base["connection"]:
                    raise ValueError("Подключение для возобновления публикации не совпадает с заданием.")
            db.execute("INSERT INTO designer_reservations VALUES (?)",(base_id,))
        platform=self.base_platform(base,folder)
        restore={
            "session-recovery.json":lambda path: maintenance.restore_sessions(base,platform,backend,path),
            "maxdop-recovery.json":lambda path: maintenance.restore_maxdop(base,path),
            "extension-recovery.json":lambda path: maintenance.restore_extensions(base,platform,path),
            "publication-recovery.json":lambda path: maintenance.resume_publication(base,folder,path),
        }
        try:
            for name in pending:
                with job_reports.step(folder,"Восстановление параметров обслуживания",code=name):
                    restore[name](folder/name)
            return {"ok":True,"message":"Параметры обслуживания восстановлены."}
        finally:
            self.designer.release(base_id)
            self.write_report(job_id)

    def read_job_configuration(self,job,folder,*,since=None,verify=False,timeout=15,session=None,base=None):
        with self.db() as db:
            base=dict(require(db,"bases",job["base_id"]) if base is None else base)
            cached=db.execute("SELECT checked_at FROM base_configurations WHERE base_id=?",(base["id"],)).fetchone()
        if base["kind"] not in ("file","server") or (since is not None and cached and cached["checked_at"]>=since):
            return None
        if session:
            base.update(session)
        platform=self.base_platform(base,folder)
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
                                 AND NOT EXISTS (SELECT 1 FROM archived_bases ar WHERE ar.id=b.id)
                                 AND (b.platform<>'' OR ?<>'')
                                 AND b.id NOT IN (SELECT value FROM json_each(?))
                                 AND COALESCE(c.checked_at,0)<?
                                 AND COALESCE(a.attempted,0)<?
                                 AND NOT EXISTS (SELECT 1 FROM jobs j WHERE j.base_id=b.id AND j.status IN ('queued','running'))
                                 AND NOT EXISTS (SELECT 1 FROM designer_reservations d WHERE d.base_id=b.id)
                               ORDER BY COALESCE(c.checked_at,0),b.rowid LIMIT 1""",
                            (self.default or "",json.dumps(server_profiles.blocked_aliases(db,queued=True)),
                             checked_at-CONFIGURATION_REFRESH_INTERVAL,
                             checked_at-CONFIGURATION_REFRESH_INTERVAL)).fetchone()
            if base is None:
                return False
            db.execute("INSERT INTO designer_reservations VALUES (?)",(base["id"],))
            db.execute("""INSERT INTO configuration_attempts (base_id,attempted) VALUES (?,?)
                          ON CONFLICT(base_id) DO UPDATE SET attempted=excluded.attempted,error=''""",(base["id"],checked_at))
        try:
            if base["kind"]=="file" and not (Path(base["connection"])/"1Cv8.1CD").is_file():
                raise ValueError("Файл 1Cv8.1CD недоступен.")
            base=dict(base)
            metadata=engine.background_configuration(base,self.base_platform(base))
            self.remember_configuration(base["id"],metadata)
        except (OSError,ValueError,TimeoutExpired) as exc:
            with self.db() as db:
                db.execute("UPDATE configuration_attempts SET error=? WHERE base_id=? AND attempted=?",
                           (f"Фоновое чтение через COM не удалось. {exc}"[:500],base["id"],checked_at))
        finally:
            self.designer.release(base["id"])
        return True

    def record(self,job,path,kind,*,name=None,integrity=None):
        if integrity is None and kind in ("dt","dt_zip","zip","bak","pgdump"):
            integrity=self.file_integrity(path)
        artifact_id=uid()
        with self.db() as db:
            db.execute("INSERT INTO artifacts VALUES(?,?,?,?,?,?)",
                       (artifact_id,job["id"],job["base_id"],name or path.name,str(path),kind))
            if integrity:
                db.execute("INSERT INTO artifact_integrity VALUES (?,?,?,?)",
                           (artifact_id,self.target_generation(db,job["base_id"]),*integrity))
                if (kind in ("dt","dt_zip","bak","pgdump") and "_before-change_" in path.name
                        and db.execute("""SELECT 1 FROM jobs WHERE id=? AND action IN
                            ('update','update_latest','update_chain') AND status='running'
                            AND json_extract(args,'$.prebackup_id') IS NULL""",(job["id"],)).fetchone()):
                    db.execute("INSERT INTO update_snapshots VALUES(?,?,?,?,?)",
                               (artifact_id,job["id"],str(path),integrity[1],integrity[0]))
        try:
            size=f" · {path.stat().st_size:,} байт".replace(","," ")
        except OSError:
            size=""
        label="DT в ZIP" if kind=="dt_zip" else kind.upper()
        self.log(self.root/"jobs"/job["id"],f"Сохранён файл {path.name} · {label}{size}")

    def backup_directory(self,db=None):
        with (self.db() if db is None else nullcontext(db)) as connection:
            value=connection.execute("SELECT value FROM settings WHERE key='backup_root'").fetchone()[0]
        return Path(value) if value else self.root/"backups"

    def publish_backup(self,job,path,purpose):
        relative=engine.backup_location(job["base_name"],job["base_id"],job["id"],purpose,path.suffix[1:])
        directory=self.backup_directory()
        target=directory/relative
        if directory==self.root/"backups":
            target.parent.mkdir(parents=True,exist_ok=True)
            return path.rename(target)
        # Publish on the destination volume before releasing the working file.
        saved=Path(engine.deliver(path,str(directory),job["id"],relative=relative))
        try:
            path.unlink()
        except OSError as exc:
            job_reports.log(path.parent,f"Не удалось удалить рабочий файл {path}. {exc}",level="ВНИМАНИЕ")
        return saved

    def record_backup(self,job,path,purpose):
        if purpose in ("backup","before-change") and path.suffix==".dt":
            with self.db() as db:
                compress=db.execute("SELECT value FROM settings WHERE key='dt_zip'").fetchone()[0]=="1"
            if compress:
                return self.record_dt_zip(job,path,purpose)
        saved=self.publish_backup(job,path,purpose)
        self.record(job,saved,saved.suffix[1:])
        return saved

    def record_dt_zip(self,job,path,purpose):
        folder=self.root/"jobs"/job["id"]
        directory=self.backup_directory()
        if directory!=self.root/"backups" and not directory.is_dir():
            raise ValueError("Основной каталог копий недоступен.")
        target=directory/engine.backup_location(job["base_name"],job["base_id"],job["id"],purpose,"zip")
        with job_reports.step(folder,"Сжатие DT и проверка архива",method="ZIP"):
            raw=path.stat().st_size
            if not raw:
                raise ValueError("Выгрузка DT пуста.")
            try:
                engine.compress_dump(path,target=target)
                integrity=self.file_integrity(target)
                self.record(job,target,"dt_zip",integrity=integrity)
            except Exception:
                self.log(folder,f"Не удалось сохранить ZIP. Исходная выгрузка оставлена в {path}.")
                raise
            packed=integrity[1]
            percent=round((raw-packed)*100/raw,2)
            change="Размер не изменился"
            if packed!=raw:
                delta=f"{abs(raw-packed):,}".replace(","," ")
                rate=f"{abs(percent):.2f}".replace(".",",")
                change=("Экономия" if packed<raw else "Увеличение") + f" на {delta} байт ({rate} %)"
            job_reports.event(folder,"facts",dt_bytes=raw,dt_zip_bytes=packed,dt_saved_percent=percent,dt_change=change)
            self.log(folder,f"DT {raw:,} байт → ZIP {packed:,} байт · ".replace(","," ")+change)
            try:
                path.unlink()
            except OSError as exc:
                job_reports.log(folder,f"ZIP сохранён. Не удалось удалить рабочий DT {path}. {exc}",level="ВНИМАНИЕ")
        return target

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
                    parent_args=json.loads(job["args"])
                    args["run_id"]=parent_args.get("run_id") or parent_args.get("schedule_run") or job["id"]
                    child_id=self.enqueue(db,base,"update",args)
                    db.execute("UPDATE jobs SET status='running',args=json_set(args,'$.started',?),message='Выполняется шаг цепочки' WHERE id=?",(now(),child_id,))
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

    def update_transition_filter(self,base,folder,meta,platform):
        failures=("Невозможно выполнение обновления конфигурации в командном режиме", "Ошибка формата потока")
        with self.db() as db:
            jobs=allrows(db.execute("""SELECT * FROM jobs
                WHERE base_id=? AND action='update' AND status='error'
                  AND (instr(message,?)>0 OR instr(message,?)>0)
                  AND rowid>COALESCE((SELECT MAX(rowid) FROM jobs
                      WHERE base_id=? AND action='restore' AND status='success'),0)
                ORDER BY rowid DESC LIMIT 100""",(base["id"],*failures,base["id"])))
        failed={}
        for job in jobs:
            report=job_reports.progress(self.root/"jobs"/job["id"],job)
            context,facts=report["context"],report["facts"]
            if (context.get("location")!=base["connection"] or Path(context.get("platform") or "")!=Path(platform)
                    or facts.get("configuration")!=meta["Name"] or facts.get("supplier")!=meta["Vendor"]):
                continue
            source,target,digest=(facts.get(key,"") for key in ("source_version","target_version","input_sha256"))
            if (not source or not target or not re.fullmatch(r"[a-f0-9]{64}",digest)
                    or source!=facts.get("applied_version") or facts.get("package_kind") not in ("CFU","CF")):
                continue
            if any(step["code"]=="update" and step["status"]=="error"
                   and (step.get("exit_code") or re.fullmatch(r"-?[1-9]\d*",str(step.get("platform_result",""))))
                   and any(error in (step.get("output") or "") for error in failures) for step in report["steps"]):
                failed.setdefault((source,target),{}).setdefault(digest,job["id"])

        digests={}
        rejected=set()

        def transition_allowed(source,package):
            edge=(source,package["version"])
            if edge not in failed:
                return True
            path=package["path"]
            if path not in digests:
                digests[path]=engine.sha(Path(path))
            job_id=failed[edge].get(digests[path])
            if job_id is None:
                return True
            if edge not in rejected:
                rejected.add(edge)
                self.log(folder,f"Пропущен ранее отклонённый Конфигуратором переход {source} → {package['version']} · задание {job_id}")
                job_reports.event(folder,"facts",skipped_update_transitions=", ".join(f"{a} → {b}" for a,b in sorted(rejected)))
            return False

        return transition_allowed,rejected

    def latest_route(self,folder,rows,meta,platform,policy,maximum,base):
        transition_allowed,rejected=self.update_transition_filter(base,folder,meta,platform)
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
                return [],target,"",False,False
            if not limit or engine.within_limit(target,limit):
                limit=target
        options=dict(sequential=policy["route"]=="sequential",cf_route=policy["cf_route"],enforce_platform=False,
                     package_priority=policy["package_priority"],transition_allowed=transition_allowed)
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
                            [row],previous,platform,cf_route=policy["cf_route"],enforce_platform=False,
                            transition_allowed=transition_allowed):
                        break
                    route.append(row)
                    previous={**previous,"Version":row["version"]}
                if route and len(route)==len(catalog) and (limit!=target or previous["Version"]==target):
                    description=" → ".join([current,*(row["version"] for row in route)])
                    self.log(folder,"Маршрут 1С:ИТС · "+description)
                    job_reports.event(folder,"facts",its_route=description)
                    return route[:steps],target,"",lookup_failed,False
                reason="Маршрут ИТС недоступен целиком. Используется резервный маршрут по доступным пакетам."
        allowed=self.eligible_releases([*rows,*downloaded],meta,platform,folder,policy,limit)
        route=engine.release_chain(allowed,meta,platform,new_paths={row["path"] for row in downloaded},**options)
        if rejected:
            if route and engine.pending_changes(base,platform,folder,"check-alternative-route"):
                raise ValueError("В базе есть неприменённые изменения. Проверьте конфигурацию перед обновлением по обходному маршруту.")
            reason=("Построен обходной маршрут после ошибки Конфигуратора." if route
                    else "Обходного маршрута для ранее отклонённого перехода нет.")
        return route[:steps],target,reason,lookup_failed or bool(rejected and not route),bool(rejected and route)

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
        route,target,reason,lookup_failed,_=self.latest_route(folder,rows,meta,platform,policy,maximum,base)
        return self.finish_latest(job,base,folder,route,meta,policy,override,target,reason,lookup_failed)

    @staticmethod
    def plan_context(base,platform,meta,policy,maximum):
        settings={key:policy[key] for key,field in update_policy.DEFINITIONS.items()
                  if field["kind"]!="secret" and key in policy}
        if "server_1c" in policy:
            settings["server_1c"]={key:value for key,value in policy["server_1c"].items() if key!="password"}
        if policy.get("force_terminate_sessions"):
            settings["force_terminate_sessions"]=True
        backup_method=base.get("effective_backup_method","dt")
        backup_target=tuple(base.get(key) for key in ("sql_profile_id","sql_kind","sql_host","sql_database","sql_user"))
        context=(base["kind"],base["connection"],base["user"],base["run_bsp"],
                 platform,meta,maximum,settings,backup_method,
                  backup_target if backup_method=="sql" and policy["backup_before"] and not policy["rollback"] else ())
        return hashlib.sha256(json.dumps(context,sort_keys=True).encode()).hexdigest()

    def prepare_latest(self,folder,rows,base,platform,meta,policy,maximum):
        route,target,reason,lookup_failed,alternative=self.latest_route(folder,rows,meta,platform,policy,maximum,base)
        steps=[dict(version=row["version"],path=row["path"],approved_sha=engine.sha(Path(row["path"])),
                    platform=maintenance.required_platform(row,policy)) for row in route]
        summary=dict(current=meta["Version"],target=target,route=[step["version"] for step in steps],
                     source=reason or "Маршрут по данным 1С:ИТС.",
                     platform=Path(platform).parent.parent.name,
                     requirements=list(dict.fromkeys(step["platform"] for step in steps if step["platform"])),
                     bsp=policy["bsp_mode"]!="none",
                      backup=dict(before=policy["backup_before"],rollback=policy["rollback"],
                                  method="dt" if policy["rollback"] else base.get("effective_backup_method","dt"),
                                  sql_kind=base.get("sql_kind")))
        plan=dict(format=3,context=self.plan_context(base,platform,meta,policy,maximum),steps=steps,target=target,
                  reason=reason,lookup_failed=lookup_failed,alternative_route=alternative)
        (folder/"update-plan.json").write_text(json.dumps(plan,ensure_ascii=False),encoding="utf-8")
        job_reports.event(folder,"facts",update_preview=summary)
        if steps:
            return "success","План готов. Изменения в базу не вносились."
        status="warning" if lookup_failed or target and not engine.within_limit(target,meta["Version"]) else "success"
        return status," ".join(part for part in ("Нет доступных переходов для текущей версии.",reason) if part)

    def apply_prepared(self,job,base,folder,platform,meta,policy,override,maximum,preview_id):
        try:
            plan=json.loads((self.root/"jobs"/preview_id/"update-plan.json").read_text(encoding="utf-8"))
        except (OSError,ValueError) as exc:
            raise ValueError("План недоступен. Подготовьте новый план обновления.") from exc
        if plan.get("format")!=3:
            raise ValueError("План подготовлен прежней версией диспетчера. Подготовьте новый план обновления.")
        if plan["context"]!=self.plan_context(base,platform,meta,policy,maximum):
            raise ValueError("Версия базы или настройки изменились. Подготовьте новый план обновления.")
        transition_allowed,_=self.update_transition_filter(base,folder,meta,platform)
        source=meta["Version"]
        for step in plan["steps"]:
            path=Path(step["path"])
            if not path.is_file() or engine.sha(path)!=step["approved_sha"]:
                raise ValueError("Файл подтверждённого плана изменился. Подготовьте новый план.")
            package=engine.package_info(path)
            if package["version"]!=step["version"] or maintenance.required_platform(package,policy)!=step["platform"]:
                raise ValueError("Сведения о поставке изменились. Подготовьте новый план.")
            if not transition_allowed(source,package):
                raise ValueError("Конфигуратор отклонил переход из подтверждённого плана. Подготовьте новый план обновления.")
            source=step["version"]
        if not plan["steps"]:
            raise ValueError("В подтверждённом плане нет переходов.")
        if plan.get("alternative_route") and engine.pending_changes(base,platform,folder,"check-alternative-route"):
            raise ValueError("В базе есть неприменённые изменения. Проверьте конфигурацию перед обновлением по обходному маршруту.")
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
        if job["action"]=="backup" and json.loads(job["args"]).get("ibcmd"):
            return ibcmd_export.execute(self,job,folder)
        if job["action"] in backup_center.ACTIONS:
            return backup_center.execute(self,job,folder)
        if job["action"]=="send_archives":
            try:
                return self.send_archives(job,folder)
            finally:
                self.archive_progress.pop(job["id"],None)
        if job["action"]=="download_archive":
            return self.download_archive(job,folder)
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
                base["effective_backup_method"]=backup_method
            else:
                base=update_operation.base.copy()
                policy=update_operation.policy
                backup_method,sql_profile="dt",None
            platform=self.base_platform(base,folder) if base["kind"] in ("file","server") else ""
            if "remote_archive" not in args:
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
        if action=="compare_config":
            self.compare_configuration(job,base,platform,folder)
            return "success","Сравнение выполнено. Отчёт о различиях доступен в файлах операции."
        if pending and action in (*UPDATE_ACTIONS,"find","plan_update","inspect") and action!="commit_config":
            if not engine.pending_changes(base,platform,folder,"review-current-state"):
                with self.db() as db:
                    db.execute("DELETE FROM pending_config WHERE base_id=?",(base["id"],))
                pending=None
                self.log(folder,"Платформа подтвердила, что подготовленные изменения уже применены к БД.")
            platform=base["platform"] or platform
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
            if native_backup:
                dump=self.make_database_backup(job,base,platform,folder,backup_access,"backup")
            else:
                with job_reports.step(folder,"Создание и проверка резервной копии",method="VSS"):
                    dump=native_backups.shadow_backup(base,folder)
                dump=self.record_backup(job,dump,"vss")
            if settings["delivery"]:
                self.queue_delivery(job,dump,settings["delivery"])
            return "success","Создан и проверен "+dump.name
        if action in ("download_updates","download_test"):
            return self.download_releases(action,base,platform,folder,policy)
        if action=="update_latest" and args.get("preview_id"):
            meta=engine.applied_configuration(base,platform,folder,"current-configuration")
            platform=base["platform"] or platform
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
            platform=base["platform"] or platform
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
        if action=="check_support":
            _,message=self.report_configuration_support(base,platform,folder)
            return "success",message
        if action=="inspect":
            meta=engine.try_com(base,platform,folder,"inspect-applied","metadata",include_pending=True)
            platform=base["platform"] or platform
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
        if action=="restore_support":
            return self.restore_configuration_support(job,base,platform,folder,policy,args,settings["delivery"])
        tag="before-change" if action in MUTATIONS else "backup"
        if action in MUTATIONS and "path" in args and "remote_archive" not in args:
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
        if action=="restore" and args.get("new_target") and Path(base["connection"]).exists():
            raise ValueError("Папка для новой базы уже существует. Выберите другой путь.")
        if action=="restore" and base["kind"]=="file" and not Path(base["connection"]).exists():
            if "remote_archive" in args and not args.get("new_target"):
                raise ValueError("Папка существующей базы исчезла. Укажите назначение заново.")
            with self.restore_input(args,folder) as source:
                self.forget_configuration(base["id"])
                if source.suffix==".1CD":
                    with job_reports.step(folder,"Развёртывание файлового снимка",method="1Cv8.1CD"):
                        archive_storage.install_snapshot(source,args["fingerprint"],base["connection"])
                    return "success","Файл 1Cv8.1CD восстановлен в новой папке."
                engine.restore_new(base,platform,source,folder)
            return "success","Новая файловая база создана и восстановлена из DT."
        applied=None
        if args.get("approved_context"):
            applied=engine.applied_configuration(base,platform,folder,"before-version")
            platform=base["platform"] or platform
            if args["approved_context"]!=self.plan_context(base,platform,applied,policy,maximum):
                raise ValueError("Версия базы или настройки изменились. Подготовьте новый план обновления.")
        if action=="update" and Path(args["path"]).suffix.lower()==".cfu":
            if package["from_versions"]:
                applied=applied or engine.applied_configuration(base,platform,folder,"before-version")
                meta=applied
                job_reports.event(folder,"facts",source_version=meta["Version"],configuration=meta["Name"],supplier=meta["Vendor"])
                if meta["Version"] not in package["from_versions"]:
                    raise ValueError(f"Версия базы {meta['Version']} отсутствует в списке переходов поставки.")
                if package["product"] and meta["Name"].casefold()!=package["product"].casefold():
                    raise ValueError("Конфигурация базы отличается от указанной в манифесте поставки.")
        if action in ("update","load_cf") and update_operation is None:
            args["expected_version"]=package["version"]
            if package["version"]:
                try:
                    applied=applied or engine.applied_configuration(base,platform,folder,"transition-source",timeout=CHECK_TIMEOUT)
                except (ValueError,OSError,TimeoutExpired) as exc:
                    self.log(folder,f"Не удалось прочитать исходную версию для реестра. {exc}")
                else:
                    self.remember_update_transition(job["id"],applied["Version"],package["version"])
        if action in ("update","load_cf"):
            platform=base["platform"] or platform
            can_bsp=maintenance.check_platform(package,policy,platform,lambda message:self.log(folder,message))
        if action in ("update","load_cf","update_repository","update_rib","commit_config"):
            return self.apply_release(job,base,platform,folder,policy,action,args,settings["delivery"],can_bsp,
                                      update_operation=update_operation)
        self.log(folder,"Начата выгрузка "+("конфигурации" if action=="export_cf" else "базы"))
        dump=engine.make_dump(base,platform,folder,tag, "cf" if action=="export_cf" else "dt")
        dump=self.record_backup(job,dump,"config" if action=="export_cf" else tag)
        deliverable=dump
        if action=="backup_zip" and dump.suffix==".dt":
            with job_reports.step(folder,"Сжатие выгрузки и проверка архива",method="ZIP"):
                deliverable=engine.compress_dump(dump)
            self.record(job,deliverable,"zip")
        if settings["delivery"] and self.queue_delivery(job,deliverable,settings["delivery"]):
            self.log(folder,"Копия поставлена в очередь доставки.")
        if action in ("maintain_patches","refresh_extensions"):
            if action=="maintain_patches":
                self.maintain_patches(base,platform,folder,policy)
            else:
                self.refresh_extensions(base,platform,folder,policy)
            summary="Настроенные действия выполнены."
        elif action=="restore":
            self.log(folder,"Восстановление из выбранной выгрузки")
            with self.restore_input(args,folder) as source:
                self.forget_configuration(base["id"])
                try:
                    engine.designer(base,platform,["/RestoreIB",source],folder,"restore")
                except (ValueError,OSError,TimeoutExpired) as exc:
                    return "interrupted",f"Результат восстановления не подтверждён. Предоперационная DT сохранена. {exc}"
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
            platform=base.get("platform") or platform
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
        platform=base.get("platform") or platform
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
        if needed:
            with tempfile.TemporaryDirectory(prefix="patches-",dir=folder,ignore_cleanup_errors=True) as temp:
                for name,path in releases.download_patches(needed,policy["its_login"],policy["its_password"],Path(temp)):
                    maintenance.extension_update(base,platform,folder,path,name,"online-"+name)
                    match=next(i for i in needed if i["name"]==name)
                    with self.db() as db:
                        db.execute("INSERT OR REPLACE INTO patch_ids VALUES (?,?,?)",(base["id"],name,match["ueid"]))
                    self.log(folder,"Установлен патч 1С "+name)

    @staticmethod
    def scheduled_action(action,base):
        return "legacy_zip" if action=="backup" and base["kind"]=="legacy" else action

    @staticmethod
    def restore_future_group_schedules(db,current):
        """Recover schedules moved to a future time before same-day rescheduling was fixed."""
        db.execute("""UPDATE group_schedules AS s SET last_day=''
            WHERE s.last_day=? AND json_extract(s.plan,'$.time')>?
              AND NOT EXISTS(SELECT 1 FROM group_schedule_runs r
                  WHERE r.schedule_id=s.id AND r.day=s.last_day AND r.outcome='scheduled')
            """,(current.date().isoformat(),current.strftime("%H:%M")))

    @staticmethod
    def group_schedule_day(db,row,clock,current):
        today=current.date().isoformat()
        last=(row["last_day"] or "") if row is not None else ""
        if clock<=current.strftime("%H:%M"):
            return max(last,today)
        if last==today and not db.execute("""SELECT 1 FROM group_schedule_runs
                WHERE schedule_id=? AND day=? AND outcome='scheduled' LIMIT 1""",(row["id"],today)).fetchone():
            return ""
        return last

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
            if scheduler.storage_changed(db,previous) and data.get("confirm_destination") is not True:
                raise ValueError("Назначение хранилища изменилось. Подтвердите новое назначение.")
            plan.update(archive_storage.send_options(db,data))
            if "storage_revision" in data and data["storage_revision"] != plan["storage_revision"]:
                raise ValueError("Назначение изменилось при редактировании. Обновите список расписаний.")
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
        last=self.group_schedule_day(db,old,clock,current)
        if legacy is not None:
            # Legacy schedules had no per-base run records. Preserve their daily guard on conversion.
            legacy_day=legacy["last_day"] or ""
            last=max(last,legacy_day)
            if legacy_day==current.date().isoformat():
                db.execute("INSERT OR IGNORE INTO group_schedule_runs VALUES (?,?,?,'scheduled')",
                           (item,legacy["base_id"],legacy_day))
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
            if scheduler.storage_changed(db,plan):
                continue
            if current.weekday() not in plan["days"] or row["last_day"]==today or current.strftime("%H:%M")<clock:
                continue
            run_id=uid()
            for base_id in plan["base_ids"]:
                previous=db.execute("""SELECT outcome FROM group_schedule_runs
                    WHERE schedule_id=? AND base_id=? AND day=?""",(row["id"],base_id,today)).fetchone()
                if previous and previous[0] in ("scheduled","missed"):
                    continue
                base=require(db,"bases",base_id)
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
                    safe_retries=plan["retries"] if action in operations.RETRYABLE else 0
                    order_args=dict(schedule_run=sequence,schedule_step=index,schedule_steps=len(plan["actions"])) if ordered else {}
                    self.enqueue(db,base,action,dict(group_schedule=row["id"],run_id=run_id,retries=safe_retries,
                                                     trigger="group_schedule",schedule_name=row["name"],**args,**order_args),
                                 skip_duplicate=True,ordered=ordered or action=="send_archives")
                db.execute("INSERT OR REPLACE INTO group_schedule_runs VALUES (?,?,?,'scheduled')",
                           (row["id"],base_id,today))
            db.execute("UPDATE group_schedules SET last_day=? WHERE id=?",(today,row["id"]))

    @staticmethod
    def cancel_following_steps(db,job,status):
        """Close the suffix in the same transaction that finishes the failed step."""
        args=json.loads(job["args"])
        if not args.get("schedule_run"):
            return []
        step=args["schedule_step"]
        reason={"error":"завершился ошибкой","cancelled":"отменён",
                "interrupted":"прерван","reviewed":"был прерван"}[status]
        message=f"Операция отменена. Шаг {step+1} «{LABELS.get(job['action'],job['action'])}» {reason}."
        return [row[0] for row in db.execute("""UPDATE jobs
            SET status='cancelled',finished=?,message=?,args=json_set(args,'$.cancelled_by',?)
            WHERE base_id=? AND status='queued'
              AND json_extract(args,'$.schedule_run')=?
              AND json_extract(args,'$.schedule_step')>? RETURNING id""",
            (now(),message,job["id"],job["base_id"],args["schedule_run"],step))]

    def recover_schedule_runs(self,db):
        # Also reconcile queues saved by versions that continued after an error.
        # A failed attempt superseded by a pending or successful retry is not final.
        failed=db.execute("""SELECT j.* FROM jobs j
            WHERE json_extract(j.args,'$.schedule_run') IS NOT NULL
              AND json_extract(j.args,'$.schedule_run') IN (
                  SELECT json_extract(args,'$.schedule_run') FROM jobs WHERE status='queued')
              AND j.status IN ('error','cancelled','interrupted','reviewed')
              AND NOT EXISTS (SELECT 1 FROM jobs newer
                  WHERE json_extract(newer.args,'$.schedule_run')=json_extract(j.args,'$.schedule_run')
                    AND json_extract(newer.args,'$.schedule_step')=json_extract(j.args,'$.schedule_step')
                    AND newer.rowid>j.rowid)
            ORDER BY json_extract(j.args,'$.schedule_step')""").fetchall()
        cancelled=[]
        for job in failed:
            cancelled.extend(self.cancel_following_steps(db,job,job["status"]))
        return cancelled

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
        try:
            engine.designer(base,platform,[*params,"/ConfigurationRepositoryReport",history,"-ReportFormat","txt"],folder,"repository-report")
        finally:
            work_cleanup.unlink_temporary(history)
        for index,rev in enumerate(numbers,1):
            if policy["max_steps"] and index>policy["max_steps"]:
                break
            if policy["deadline"] and datetime.now()>=datetime.fromisoformat(policy["deadline"]):
                raise ValueError("Достигнуто время остановки перед следующей ревизией.")
            with tempfile.TemporaryDirectory(prefix="metadata-",dir=folder,ignore_cleanup_errors=True) as temp:
                cf=Path(temp)/f"repository-{index}.cf"
                engine.designer(base,platform,[*params,"/ConfigurationRepositoryDumpCfg",cf,"-v",str(rev)],folder,f"repository-dump-{index}")
                engine.designer(base,platform,["/LoadCfg",cf,*maintenance.update_db_options(policy)],folder,f"repository-apply-{index}")
            self.log(folder,"Применена ревизия "+("последняя" if rev==-1 else str(rev)))

    def make_database_backup(self,job,base,platform,folder,access,purpose):
        if not base.get("sql_database"):
            if access is None:
                raise ValueError("Укажите имя базы в СУБД в карточке базы.")
            with job_reports.step(folder,"Определение имени базы в СУБД"):
                base=dict(base,sql_database=maintenance.registered_database(base,platform,access))
        method={"mssql":"Microsoft SQL Server","postgres":"PostgreSQL"}.get(base["sql_kind"],"СУБД")
        with job_reports.step(folder,"Создание и проверка резервной копии",method=method):
            if base["sql_kind"]=="mssql":
                with self.db() as db:
                    directory=self.backup_directory(db)
                    compress=db.execute("SELECT value FROM settings WHERE key='mssql_compression'").fetchone()[0]=="1"
                if directory==self.root/"backups":
                    directory.mkdir(exist_ok=True)
                relative=engine.backup_location(job["base_name"],job["base_id"],job["id"],purpose,"bak")
                saved=native_backups.database_backup(dict(base,sql_compression=compress),folder,
                                                     destination=directory,relative=relative)
                self.record(job,saved,"bak")
                return saved
            dump=native_backups.database_backup(base,folder)
            return self.record_backup(job,dump,purpose)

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
            with self.restore_input(dict(path=str(source),fingerprint=args["prebackup_fingerprint"]),backup_folder) as staged:
                dump=staged.rename(backup_folder/"before-change.dt")
            log("Использована ранее выбранная DT. Откат вернёт данные на момент создания этой копии.")
            dump=self.record_backup(operation.job,dump,"before-change")
        else:
            if args.get("prebackup_id"):
                log("Создаётся новая предоперационная копия с текущим состоянием базы.")
            use_sql=(not policy["rollback"] and base["kind"]=="server" and base.get("effective_backup_method")=="sql"
                     and (policy["backup_before"] or args.get("prebackup_id")))
            if use_sql:
                if not base.get("sql_profile_id"):
                    raise ValueError("Для копии перед обновлением выберите подключение к СУБД в карточке базы.")
                log("Перед обновлением создаётся копия средствами СУБД.")
                dump=self.make_database_backup(operation.job,base,platform,backup_folder,policy.get("server_1c"),"before-change")
            else:
                if policy["rollback"] and base.get("effective_backup_method")=="sql":
                    log("Перед обновлением создаётся копия DT для автоматического отката.")
                dump=engine.make_dump(base,platform,backup_folder,"before-change")
                dump=self.record_backup(operation.job,dump,"before-change")
        if delivery:
            self.queue_delivery(operation.job,dump,delivery)
        operation.dump=dump
        if policy["rollback"]:
            with self.db() as db:
                operation.previous_pending=db.execute("SELECT base_id,applied,job_id FROM pending_config WHERE base_id=?",
                                                      (base["id"],)).fetchone()

    def report_configuration_support(self,base,platform,folder):
        main,applied,pending=engine.configuration_support_states(base,platform,folder)
        labels={"full":"полная поддержка, изменения запрещены",
                "editable":"поддержка с возможностью изменения",
                "unsupported":"поддержка поставщика снята"}
        full=main==applied=="full"
        automatic=full and not pending
        outcome=("Режим поддержки допускает автоматическое обновление." if automatic else
                 "Для автоматического обновления сначала разберите подготовленные изменения." if pending else
                 "Автоматическое обновление в текущем режиме поддержки недоступно.")
        message=f"Основная конфигурация — {labels[main]}. Конфигурация БД — {labels[applied]}. {outcome}"
        job_reports.event(folder,"facts",main_support=main,database_support=applied,
                          automatic_update=automatic,support_check=message)
        self.log(folder,message)
        return full,message

    def restore_configuration_support(self,job,base,platform,folder,policy,args,delivery):
        source=Path(args["path"])
        if not package_file_present(source):
            raise ValueError(f"Файл поставки не найден: {source}")
        with tempfile.TemporaryDirectory(prefix="support-files-",dir=folder,ignore_cleanup_errors=True) as temp:
            staged=Path(temp)/"supplier.cf"
            with job_reports.step(folder,"Подготовка проверенной копии поставки",method="SHA-256"):
                with source.open("rb") as stream, staged.open("xb") as target:
                    job_control.copy_stream(stream,target)
                if engine.sha(staged)!=args["fingerprint"]:
                    raise ValueError("Содержимое выбранного файла изменилось. Создайте новое задание.")
            expected=engine.full_support_file_metadata(platform,staged,folder,"support-package")
            if engine.pending_changes(base,platform,folder,"support-pending"):
                raise ValueError("В базе есть подготовленные изменения конфигурации. Разберите их перед восстановлением поддержки.")
            current=engine.configuration_from_files(base,platform,folder,"support-current",include_uuid=True)
            if not all(expected.values()) or current!=expected:
                raise ValueError(f"Требуется полная поставка конфигурации {current['Name']} версии {current['Version']} "
                                 f"от поставщика «{current['Vendor']}» с тем же идентификатором конфигурации.")
            job_reports.event(folder,"facts",configuration=current["Name"],supplier=current["Vendor"],
                              source_version=current["Version"],target_version=expected["Version"])
            operation=UpdateOperation(job,dict(policy,backup_before=True,rollback=True),base)
            self.backup_before_update(operation,base,platform,folder,args,delivery,False,False)
            try:
                engine.designer(base,platform,["/LoadCfg",staged,"/UpdateDBCfg","-WarningsAsErrors","-Dynamic-"],
                                folder,"support-restore")
                applied=Path(temp)/"applied.cf"
                engine.designer(base,platform,["/DumpDBCfg",applied],folder,"support-dump-applied")
                verified=engine.full_support_file_metadata(platform,applied,folder,"support-applied")
                if verified!=expected:
                    raise ValueError("Конфигурация БД после загрузки отличается от проверенной поставки.")
            except job_control.Interrupted:
                raise
            except Exception as exc:
                return self.rollback_update(operation,base,platform,folder,exc,label="восстановления поддержки")
        with self.db() as db:
            db.execute("DELETE FROM pending_config WHERE base_id=?",(base["id"],))
        self.remember_configuration(base["id"],{key:verified[key] for key in ("Name","Version","Vendor")},folder)
        job_reports.event(folder,"facts",verified_version=verified["Version"])
        return "success","Полная поддержка восстановлена. Изменение конфигурации запрещено."

    def rollback_update(self,operation,base,platform,folder,error,*,label="обновления"):
        try:
            digest=self.verify_delivery_source(operation.job["id"],operation.dump)
            source=operation.dump
            prepared=(self.restore_input(dict(path=str(source),fingerprint=digest),folder)
                      if source.suffix==".zip" else nullcontext(source))
            with prepared as dt:
                engine.designer(base,platform,["/RestoreIB",dt],folder,"auto-rollback")
            with self.db() as db:
                if operation.previous_pending is None:
                    db.execute("DELETE FROM pending_config WHERE base_id=?",(base["id"],))
                else:
                    db.execute("INSERT OR REPLACE INTO pending_config VALUES(?,?,?)",operation.previous_pending)
            self.forget_configuration(base["id"])
        except Exception as rollback_error:
            job_reports.event(folder,"facts",rollback="Не удалось подтвердить восстановление DT.")
            return "interrupted",f"Ошибка {label}: {error}. Ошибка отката: {rollback_error}. Проверьте базу и предоперационную копию."
        job_reports.event(folder,"facts",rollback="Предоперационная DT восстановлена.")
        return "error",f"Ошибка {label}: {error}. Восстановление предоперационной DT выполнено."

    def compare_configuration(self,job,base,platform,folder):
        report=folder/"configuration-differences.txt"
        with tempfile.TemporaryDirectory(prefix="metadata-",dir=folder,ignore_cleanup_errors=True) as temp:
            staged=Path(temp)/report.name
            engine.designer(base,platform,["/CompareCfg","-FirstConfigurationType","MainConfiguration",
                "-SecondConfigurationType","DBConfiguration","-ReportFormat","txt",
                "-ReportFile",staged],folder,"review-config")
            if not staged.is_file() or not staged.stat().st_size:
                raise ValueError("Платформа не вернула отчёт сравнения конфигураций.")
            staged.rename(report)
        self.record(job,report,"txt")

    def apply_release(self,job,base,platform,folder,policy,action,args,delivery,can_bsp,*,update_operation=None):
        operation=update_operation or UpdateOperation(job,policy,base)
        final_release=not args.get("parent_id") or args.get("last_step")
        labels={key:next(item["label"] for item in update_policy.DEFINITIONS[key]["choices"] if item["value"]==policy[key])
                for key in ("session_mode","check_before","check_after")}
        review=policy["modified"]=="review" and (action=="update" or (
            action=="load_cf" and args.get("override",{}).get("modified")=="review"))
        mode=("С проверкой различий перед применением" if review else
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
            if action=="commit_config" and not engine.pending_changes(active,platform,folder,"check-before-commit"):
                with self.db() as db:
                    db.execute("DELETE FROM pending_config WHERE base_id=?",(base["id"],))
                return "warning","Платформа не обнаружила изменений для применения к базе данных."
            reset_main=(action in CONFIG_RESET_ACTIONS
                        and engine.pending_changes(active,platform,folder,"check-config-state"))
            platform=active.get("platform") or platform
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
                    if engine.pending_changes(active,platform,folder,"verify-commit"):
                        raise ValueError("После применения конфигурации остались различия с БД. Проверьте отчёт сравнения.")
                    with self.db() as db:
                        db.execute("DELETE FROM pending_config WHERE base_id=?",(base["id"],))
                else:
                    options=["/LoadCfg" if action=="load_cf" else "/UpdateCfg"]
                    with engine.staged_input(Path(args["path"]),args["fingerprint"],folder) as source:
                        options.append(source)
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
                            self.compare_configuration(job,active,platform,folder)
                            return "warning","Конфигурация подготовлена. Проверьте файл сравнения в отчёте и выберите «Конфигурация → Применить к базе данных»."
                mode=policy["bsp_mode"]
                if final_release and can_bsp and mode!="none":
                    if mode in ("client_nowait","client_min") and (active.get("permission_code")
                            or policy["extension_suspend"] or policy["extension_com_names"]):
                        log("Блокировка сеансов будет снята после завершения клиента БСП.")
                        mode="client"
                    with maintenance.application_extensions(active,platform,folder,policy):
                        monitored = dict(active, bsp_sessions=maintenance.bsp_cluster_probe(active, platform, policy))
                        if mode=="com":
                            expected=args.get("expected_version") or args.get("target_version") or ""
                            engine.bsp_com_update(monitored,platform,folder,expected)
                        elif engine.call_application_procedure(monitored,platform,folder,"bsp-update",policy["bsp_com_method"]):
                            log("Прикладная процедура БСП завершилась через COM.")
                        else:
                            if mode=="client":
                                engine.bsp_session(monitored,platform,folder)
                            else:
                                engine.bsp_session(monitored,platform,folder,mode,policy["bsp_wait"])
                            if mode in ("client_nowait","client_min") and args.get("parent_id"):
                                return "warning","Клиент 1С запущен. Завершение обработчиков БСП ещё не подтверждено."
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
                if final_release:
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
        relative=engine.backup_relative_path(path,job["id"])
        if relative is not None and not destination.startswith("rclone:"):
            if Path(destination)/relative==path:
                return False
        with self.db() as db:
            db.execute("INSERT INTO deliveries VALUES(?,?,?,'pending',0,0,?,'В очереди')",
                       (job["id"],str(path),destination,time.time()))
        return True

    def owned_backup_path(self,path,job_id,backup_root):
        if not re.fullmatch(r"[a-f0-9]{32}",job_id):
            return False
        expected=self.root/"jobs"/job_id
        if path.parent==expected and path.name in ("backup.dt","backup.zip","database.pgdump","database.bak"):
            return path.resolve()==path and expected.resolve()==expected
        relative=engine.backup_relative_path(path,job_id)
        return (relative is not None and path in (self.root/"backups"/relative,backup_root/relative)
                and re.search(r"_backup_[a-f0-9]{12}\.(dt|zip|pgdump|bak)$",path.name) is not None and path.resolve()==path)

    def update_snapshot_candidates(self, db, base_id, generation, protected, backup_root, cutoff, limits, covered):
        # A snapshot never displaces a regular backup. Require a full newer
        # retention window, and keep the latest successful rollback point.
        if db.execute("""SELECT 1 FROM jobs WHERE base_id=? AND status IN ('queued','running','interrupted')
                         UNION ALL SELECT 1 FROM pending_config WHERE base_id=? LIMIT 1""",(base_id,base_id)).fetchone():
            return
        today=periods(date.today())
        rows=db.execute("""SELECT s.*,j.created,j.finished FROM update_snapshots s
            JOIN artifacts a ON a.id=s.artifact_id AND a.job_id=s.job_id AND a.path=s.path
            JOIN artifact_integrity i ON i.artifact_id=a.id AND i.size=s.size AND i.sha256=s.sha256
            JOIN jobs j ON j.id=a.job_id AND j.base_id=a.base_id
            WHERE a.base_id=? AND i.generation=? AND j.status='success'
              AND NOT EXISTS (SELECT 1 FROM deliveries d WHERE d.job_id=j.id AND d.status!='delivered')
              AND NOT EXISTS (SELECT 1 FROM archive_transfers t WHERE t.artifact_id=a.id
                              AND t.status IN ('pending','error','sending','removing'))
            ORDER BY j.rowid DESC""",(base_id,generation)).fetchall()
        if not rows or not Path(rows[0]["path"]).is_file():
            return
        for row in rows[1:]:
            finished=work_cleanup.timestamp(row["finished"])
            if not finished or finished>=cutoff or row["artifact_id"] in protected:
                continue
            day=datetime.fromisoformat(row["created"]).astimezone().date()
            if any(0<=today[n]-period<int(limits[key]) and (key,period) not in covered
                   for n,(key,period) in enumerate(zip(RETENTION[1:],periods(day)))):
                continue
            folder=self.root/"jobs"/row["job_id"]
            if any((folder/name).exists() for name in RECOVERY_FILES):
                continue
            path=Path(row["path"])
            if not self.owned_snapshot(path,row["job_id"],backup_root):
                continue
            yield row,rows[0]

    @staticmethod
    def owned_snapshot(path,job_id,backup_root):
        relative=engine.backup_relative_path(path,job_id)
        return (work_cleanup.IDENTIFIER.fullmatch(job_id) and relative is not None
                and re.search(r"_before-change_[a-f0-9]{12}\.(dt|zip|pgdump|bak)$",path.name)
                and path==backup_root/relative and path.resolve()==path)

    def prune_backups(self,trigger):
        # Hash large files outside SQLite. Re-evaluate the protection rules under
        # the write lock immediately before unlinking, including new restore jobs.
        check=self._retention_pass(trigger)
        self.finish_expiry()
        if not check:
            return
        newest,rollback,candidates=check
        def verify(path,expected):
            try:
                before=path.stat()
                if not expected or engine.sha(path)!=expected:
                    return None
                return (before.st_dev,before.st_ino,before.st_size,before.st_mtime_ns)
            except OSError:
                return None
        current=verify(Path(newest["path"]),newest["sha256"])
        last_good=verify(Path(rollback["path"]),rollback["sha256"])
        if not current or not last_good:
            return
        checked={r["artifact_id"]:verify(Path(r["path"]),r["sha256"]) for r in candidates}
        self._retention_pass(trigger,(newest["id"],current,rollback["artifact_id"],last_good,checked))

    def _retention_pass(self,trigger,checks=None):
        with self.db() as db:
            db.execute("BEGIN IMMEDIATE")
            limits=dict(db.execute("SELECT key,value FROM settings WHERE key LIKE 'retain_%'"))
            backup_root=self.backup_directory(db)
            count=int(limits["retain_count"])
            if not count:
                return
            completed=db.execute("""SELECT j.base_id FROM jobs j LEFT JOIN deliveries d ON d.job_id=j.id
                      WHERE j.id=? AND j.action IN ('backup','backup_zip','sql_backup','send_archives') AND j.status='success'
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
            verified=[]
            kept_periods=set()
            today=periods(date.today())
            for job in list(db.execute("""SELECT j.id,j.created FROM jobs j LEFT JOIN deliveries d ON d.job_id=j.id
                              WHERE j.base_id=? AND j.action IN ('backup','backup_zip','sql_backup') AND j.status='success'
                              AND (d.job_id IS NULL OR d.status='delivered')
                              AND NOT EXISTS (SELECT 1 FROM archive_transfers t WHERE t.job_id=j.id
                                  AND t.status IN ('pending','error','sending')) ORDER BY j.rowid DESC""",(base_id,))):
                files=list(db.execute("""SELECT a.id,a.path,a.kind,i.size,i.sha256,COALESCE(i.generation,'') generation,x.ok
                    FROM artifacts a LEFT JOIN artifact_integrity i ON i.artifact_id=a.id
                    LEFT JOIN backup_checks x ON x.artifact=a.id WHERE a.job_id=?""",(job["id"],)))
                if not files or any(f["generation"]!=generation for f in files) or not all(self.owned_backup_path(Path(f["path"]),job["id"],backup_root) for f in files):
                    continue
                if not any(f["kind"] in ("dt","dt_zip","bak","pgdump") and Path(f["path"]).is_file()
                           and Path(f["path"]).stat().st_size>0 for f in files):
                    continue
                # A failed check must never displace a usable copy from the retention window.
                failed_check=any(f["ok"]==0 for f in files)
                if not failed_check:
                    retained+=1
                complete=next((f for f in files if f["kind"] in ("dt","dt_zip","bak","pgdump") and f["sha256"]
                        and f["size"] and Path(f["path"]).is_file() and Path(f["path"]).stat().st_size==f["size"]
                        ),None)
                if not failed_check and retained<=count and complete:
                    stamp=work_cleanup.timestamp(job["created"])
                    if stamp:
                        verified.append((stamp,complete))
                by_period=False
                for i,period in enumerate(periods(datetime.fromisoformat(job["created"]).astimezone().date())):
                    key=RETENTION[i+1]
                    if 0<=today[i]-period<int(limits[key]) and (key,period) not in kept_periods:
                        by_period=True
                        if not failed_check:
                            kept_periods.add((key,period))
                if checks or retained<=count or by_period or any(f["id"] in protected for f in files):
                    continue
                db.executemany("INSERT OR IGNORE INTO expired_files VALUES(?,?)",[(f["path"],job["id"]) for f in files])
                db.executemany("DELETE FROM backup_checks WHERE artifact=?",[(f["id"],) for f in files])
                db.executemany("DELETE FROM artifact_integrity WHERE artifact_id=?",[(f["id"],) for f in files])
                db.execute("DELETE FROM artifacts WHERE job_id=?",(job["id"],))
            if len(verified)!=count:
                return
            newest=verified[0][1]
            cutoff=min(stamp for stamp,_ in verified)
            pairs=list(self.update_snapshot_candidates(db,base_id,generation,protected,backup_root,cutoff,limits,kept_periods))
            if not pairs:
                return
            rollback=pairs[0][1]
            candidates=[row for row,_ in pairs]
            if not checks:
                return newest,rollback,candidates
            latest_id,signature,rollback_id,last_good,checked=checks
            def unchanged(path,expected):
                info=work_cleanup.local_stat(path)
                return info and (info.st_dev,info.st_ino,info.st_size,info.st_mtime_ns)==expected
            if latest_id!=newest["id"] or not unchanged(Path(newest["path"]),signature):
                return
            if rollback_id!=rollback["artifact_id"] or not unchanged(Path(rollback["path"]),last_good):
                return
            for row in candidates:
                ident=row["artifact_id"]
                path=Path(row["path"])
                if not unchanged(path,checked.get(ident)):
                    continue
                try:
                    path.unlink()
                except OSError:
                    continue
                db.execute("DELETE FROM artifact_integrity WHERE artifact_id=?",(ident,))
                db.execute("DELETE FROM artifacts WHERE id=?",(ident,))
                db.execute("DELETE FROM update_snapshots WHERE artifact_id=?",(ident,))
                print(f"Удалена устаревшая копия перед обновлением {row['job_id']}",flush=True)

    def finish_expiry(self):
        with self.expiry_lock:
            with self.db() as db:
                files=list(db.execute("SELECT path,job_id FROM expired_files"))
                backup_root=self.backup_directory(db)
            removed=set()
            for item in files:
                path=Path(item["path"])
                if not self.owned_backup_path(path,item["job_id"],backup_root):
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
        pending_files=[]
        for row in files:
            if row["transfer_status"] in ("expired","delivered"):
                skipped+=1
                continue
            try:
                size=Path(row["path"]).stat().st_size
            except OSError:
                size=0
            pending_files.append((row,size))
        for index,(row,size) in enumerate(pending_files,1):
            report_progress=archive_storage.TransferProgress(Path(row["path"]).name,size,index,len(pending_files))
            self.archive_progress[job["id"]]=report_progress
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
                sent_digest=None
                try:
                    source=Path(item["path"])
                    saved=self.saved_delivery_integrity(item["job_id"],source)
                    if saved and saved["size"]!=source.stat().st_size:
                        raise ValueError("Размер архивного файла изменился после сохранения.")
                    # Transport hashes the source once and compares it before copyto.
                    digest=saved["sha256"] if saved else None
                    result=archive_storage.Transport(profile).upload(source,item["object_key"],expected=digest,
                                                                     on_progress=report_progress)
                    sent_digest=result if isinstance(result,str) else digest
                    step["output"]=profile["name"]+" · SHA-256 подтверждена · "+item["object_key"]
                    sent+=1
                except Exception as exc:
                    error=str(exc) or type(exc).__name__
                    step.update(status="error",output=error,error_type=type(exc).__name__)
                    failed+=1
                    if isinstance(exc,job_control.Interrupted):
                        raise
                finally:
                    self.archive_progress.pop(job["id"],None)
                    with self.db() as db:
                        db.execute("BEGIN IMMEDIATE")
                        archive_storage.finish(db,item,profile,error,datetime.now(),sha256=sent_digest)
            self.write_report(item["job_id"])
        return "error" if failed else "success",(
            f"{profile['name']} · отправлено и проверено: {sent}, ранее обработано: {skipped}, ошибок: {failed}.")

    @staticmethod
    @contextmanager
    def restore_input(args,folder):
        source=Path(args["path"])
        if "remote_archive" in args:
            yield source
            return
        if source.suffix.lower()!=".zip":
            with engine.staged_input(source,args["fingerprint"],folder) as staged:
                yield staged
            return
        # Verify and unpack the same open file. Only the DT needs working space.
        with tempfile.TemporaryDirectory(prefix="input-",dir=folder) as temp:
            with job_reports.step(folder,"Распаковка и проверка DT",method="ZIP"), source.open("rb") as stream:
                if job_control.digest(stream,"sha256").hexdigest()!=args["fingerprint"]:
                    raise ValueError("Содержимое выбранного ZIP изменилось. Создайте новое задание.")
                stream.seek(0)
                try:
                    staged=archive_storage.unpack_backup(stream,Path(temp),new_target=False)
                except engine.zipfile.BadZipFile as exc:
                    raise ValueError(f"ZIP повреждён. {exc}") from exc
                archive_storage.check_backup_header(staged)
            yield staged

    def fetch_remote_archive(self,job,folder,item,target):
        with self.db() as db:
            profile=archive_storage.send_profile(db,item)
        job_reports.event(folder,"facts",archive_storage=profile["name"],archive_source=item["source"],
                          archive_file=item["filename"],archive_size=item["size"])
        self.log(folder,f"Внешняя копия · {profile['name']} · {item['source']} · {item['filename']}")

        progress=archive_storage.TransferProgress(item["filename"],item["size"])
        self.archive_progress[job["id"]]=progress
        try:
            with job_reports.step(folder,"Скачивание и проверка размера и SHA-256",
                                  method=archive_storage.PROTOCOLS[profile["kind"]]):
                digest=archive_storage.Transport(profile).download(item,target,progress)
        finally:
            self.archive_progress.pop(job["id"],None)
        verification="Исходная SHA-256 подтверждена" if item["sha256"] else "SHA-256 совпала с текущим файлом в хранилище"
        job_reports.event(folder,"facts",archive_sha256=digest,archive_verification=verification)
        self.log(folder,f"{verification} · {digest}")
        return digest

    def download_archive(self,job,folder):
        item=json.loads(job["args"])["remote_archive"]
        destination=folder/"download"/item["filename"]
        destination.parent.mkdir(exist_ok=True)
        with self.db() as db:
            recorded=db.execute("SELECT id FROM artifacts WHERE job_id=? AND path=?",(job["id"],str(destination))).fetchone()
        if recorded:
            with self.db() as db:
                self.backup_fingerprint(db,dict(id=recorded["id"],base_id="",path=str(destination)),
                                        engine.sha,same_target=False)
        else:
            job_reports.event(folder,"start",trigger="manual")
            destination.unlink(missing_ok=True)
            with tempfile.TemporaryDirectory(prefix="remote-input-",dir=folder) as directory:
                staging=Path(directory)/item["filename"]
                digest=self.fetch_remote_archive(job,folder,item,staging)
                job_control.check()
                staging.rename(destination)
            try:
                self.record(job,destination,item["kind"],integrity=(digest,item["size"]))
            except Exception:
                destination.unlink(missing_ok=True)
                raise
        return "success","Копия скачана и проверена. Файл доступен в отчёте."

    @contextmanager
    def prepare_remote_restore(self,job,folder,args):
        with self.db() as db:
            base=dict(require(db,"bases",job["base_id"]))
            if self.target_generation(db,base["id"])!=args["target_generation"]:
                raise ValueError("Подключение базы изменилось. Подтвердите восстановление заново.")
        if args.get("new_target"):
            location=Path(base["connection"])
            if location.exists() or not location.parent.is_dir():
                raise ValueError("Для новой базы укажите свободную папку внутри существующего каталога.")
        elif base["kind"]=="file" and not (Path(base["connection"])/"1Cv8.1CD").is_file():
            raise ValueError("Файл существующей базы 1Cv8.1CD отсутствует.")
        folder.mkdir(parents=True,exist_ok=True)
        item=args["remote_archive"]
        self.report_start(folder,base,base["platform"] or self.default,args)
        with tempfile.TemporaryDirectory(prefix="remote-input-",dir=folder) as directory:
            staging=Path(directory)
            archive=staging/item["filename"]
            digest=self.fetch_remote_archive(job,folder,item,archive)
            with job_reports.step(folder,"Проверка формата входного файла",method=item["kind"].upper()):
                try:
                    source,digest=archive_storage.restore_file(archive,digest,staging,new_target=args.get("new_target"))
                except engine.zipfile.BadZipFile as exc:
                    raise ValueError(f"ZIP повреждён. {exc}") from exc
                if source.suffix!=".1CD" and not (base["platform"] or self.default):
                    raise ValueError("Для восстановления DT нужна установленная платформа 1С.")
            job_reports.event(folder,"facts",input_file=source.name,input_sha256=digest)
            yield dict(job,args=json.dumps(dict(args,path=str(source),fingerprint=digest)))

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
        if action=="backup" and json.loads(job["args"]).get("ibcmd"):
            yield dict(native_backup=True)
            return
        if action=="download_archive" or (action=="restore" and json.loads(job["args"]).get("new_target")):
            yield session
            return
        with self.db() as db:
            base=dict(require(db,"bases",job["base_id"]))
            if action in ("backup","sql_backup"):
                # Resolve the backup method before acquiring a 1C session lock and keep it for this run.
                session["native_backup"]=action=="sql_backup" or sql_profiles.effective(db,base)[0]=="sql"
            if (session.get("native_backup") or base["kind"] not in ("file","server")
                    or operations.session_policy(action)=="none"):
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
        if action=="restore_support":
            folder.mkdir(parents=True,exist_ok=True)
            full,message=self.report_configuration_support(base,base["platform"] or self.default,folder)
            if full:
                yield {"skip_reason":"Восстановление не требуется. "+message,"skip_status":"success"}
                return
        if policy is None:
            yield session
            return
        folder.mkdir(parents=True,exist_ok=True)
        platform=self.base_platform(base,folder)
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
        args=json.loads(job["args"])
        remote_restore=job["action"]=="restore" and "remote_archive" in args
        remote_ready=False
        with self.operation_control(job) as (request,child):
            try:
                job_control.check()
                if update_operation is None and job["action"] in PACKAGE_CHECK_ACTIONS:
                    folder.mkdir(parents=True,exist_ok=True)
                    result=self.check_packages()
                    if result["removed"] or result["unverified"]:
                        self.log(folder,result["message"])
                if job["action"] in FILE_PACKAGE_ACTIONS and job["action"]!="restore_support":
                    args=json.loads(job["args"])
                    if not args.get("extension"):
                        path=args.get("path")
                        if not path:
                            raise ValueError("Пакет обновления удалён из списка. Выберите пакет заново.")
                        if not package_file_present(Path(path)):
                            raise ValueError(f"Файл пакета не найден: {path}")
                prepared=self.prepare_remote_restore(job,folder,args) if remote_restore else nullcontext(job)
                with prepared as active_job:
                    job_control.check()
                    remote_ready=True
                    guard=self.job_sessions(active_job,folder) if session is None else nullcontext(session)
                    with guard as active:
                        job_control.check()
                        if active.get("skip_reason"):
                            status,message=active.get("skip_status","warning"),active["skip_reason"]
                        else:
                            status,message,metadata=self.execute_and_verify(active_job,folder,started,target_version,active,
                                                                            update_operation)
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
                    message="Операция принудительно остановлена."
                    if job["action"]=="send_archives":
                        status,message="cancelled","Отправка остановлена. Уже проверенные архивы учтены."
                    if job["action"]=="download_archive" or (remote_restore and not remote_ready):
                        status,message="cancelled","Получение копии остановлено."
                if pending_recovery:
                    status="interrupted"
                    if (folder/"session-recovery.json").is_file():
                        message+=" Снятие блокировки сеансов не подтверждено. Откройте отчёт о прерванном задании."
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
                and job["action"] not in ("sql_backup","import_backup","send_archives","download_archive",*backup_center.ACTIONS,*publications.ACTION_IDS)):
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
            if self.stopping.is_set() or self.debugger.changing:
                return None
            db.execute("DELETE FROM group_schedule_runs WHERE day<date(?,'-30 days')",(day,))
            self.queue_group_schedules(db,current)
            for sched in list(db.execute("SELECT * FROM schedules WHERE enabled AND last_day<>? AND time<=?",
                                         (day,current.strftime("%H:%M")))):
                base=require(db,"bases",sched["base_id"])
                args={}
                if sched["package_id"]:
                    args=self.scheduled_package_args(db,sched["package_id"],sched["fingerprint"])
                self.enqueue(db,base,sched["action"],dict(args,trigger="schedule",group_schedule=sched["id"],run_id=uid(),schedule_name=sched["time"]),
                             skip_duplicate=True)
                db.execute("UPDATE schedules SET last_day=? WHERE id=?",(day,sched["id"]))
            workers=int(db.execute("SELECT value FROM settings WHERE key='job_workers'").fetchone()[0])
            running=db.execute("""SELECT COUNT(*) FROM jobs WHERE status='running'
                                  AND json_extract(args,'$.parent_id') IS NULL""").fetchone()[0]
            if max(running,len(active_bases))>=workers:
                return None
            reserved=set(active_bases)
            busy=reserved.union(server_profiles.blocked_aliases(db,extra=reserved))
            # A pending retry keeps its position without occupying a worker.
            row=db.execute("""SELECT * FROM jobs j WHERE status='queued'
                    AND COALESCE(json_extract(args,'$.retry_at'),'')<=:current AND NOT EXISTS
                    (SELECT 1 FROM jobs b WHERE b.base_id=j.base_id AND b.status='running')
                    AND NOT EXISTS (SELECT 1 FROM designer_reservations d WHERE d.base_id=j.base_id)
                    AND j.base_id NOT IN (SELECT value FROM json_each(:busy))
                    AND j.rowid=COALESCE((
                        SELECT r.rowid FROM jobs r WHERE r.base_id=j.base_id
                          AND r.status='queued' AND json_extract(r.args,'$.retry_at') IS NOT NULL
                        ORDER BY r.rowid LIMIT 1),j.rowid)
                    AND NOT EXISTS (
                        SELECT 1 FROM jobs previous
                        WHERE json_extract(previous.args,'$.schedule_run') IS NOT NULL
                          AND json_extract(previous.args,'$.schedule_run')=json_extract(j.args,'$.schedule_run')
                          AND json_extract(previous.args,'$.schedule_step')<json_extract(j.args,'$.schedule_step')
                          AND previous.status IN ('queued','running'))
                    ORDER BY rowid LIMIT 1""",dict(current=current.isoformat(timespec="seconds"),
                                                  busy=json.dumps(sorted(busy)))).fetchone()
            if not row:
                return None
            job=dict(row)
            db.execute("UPDATE jobs SET status='running',args=json_set(args,'$.started',?),message='Выполняется' WHERE id=?",(now(),job["id"],))
            return job,current

    def tick(self):
        claimed=self.claim_job()
        if not claimed:
            return False
        self.run_queued_job(*claimed)
        return True

    def run_queued_job(self,job,current):
        status,_,_=self.run_job(job)
        if job["action"] in ("backup","backup_zip","sql_backup","send_archives") and status=="success":
            self.prune_backups(job["id"])

    def finish_job(self,job,status,msg):
        folder=self.root/"jobs"/job["id"]
        if folder.is_dir():
            job_reports.event(folder,"finish")
        retry=None
        retry_at=""
        cancelled=[]
        with self.db() as db:
            db.execute("BEGIN IMMEDIATE")
            db.execute("UPDATE jobs SET status=?,message=?,finished=? WHERE id=?",(status,msg,now(),job["id"]))
            if job["action"] in (*MUTATIONS,"import_backup"):
                code_rag.invalidate(db,job["base_id"])
            params=json.loads(job["args"])
            if status=="success":
                db.execute("DELETE FROM restore_targets WHERE job_id=?",(job["id"],))
            if status=="error" and params.get("retries",0):
                base=require(db,"bases",job["base_id"])
                retry_at=datetime.fromtimestamp(time.time()+300).isoformat(timespec="seconds")
                retry=self.enqueue(db,base,job["action"],
                                   dict(params,retries=params["retries"]-1,trigger="retry",retry_of=job["id"],retry_at=retry_at),
                                   ordered=True)
            elif status in ("error","interrupted","cancelled"):
                cancelled=self.cancel_following_steps(db,job,status)
        if retry and folder.is_dir():
            self.log(folder,f"Повтор назначен на {retry_at}: {retry}")
        if folder.is_dir():
            level={"success":"ГОТОВО","warning":"ВНИМАНИЕ","error":"ОШИБКА","interrupted":"ПРЕРВАНО"}
            job_reports.log(folder,msg,level=level.get(status,"ИНФО"))
        self.write_report(job["id"])
        for job_id in cancelled:
            self.write_report(job_id)

    def background_refresh(self, allow_login=True):
        if time.monotonic() >= self.rag_cleanup_at:
            self.rag_cleanup_at=time.monotonic()+60
            code_rag.cleanup(self)
        if not code_rag.refresh_one(self) and allow_login:
            self.refresh_configuration()

    def worker(self):
        active={}
        refresh=None
        # A slow background login reserves only its own base. Keep admitting
        # queued work for other bases while that one refresh finishes.
        with ThreadPoolExecutor(max_workers=MAX_JOB_WORKERS+1,thread_name_prefix="dispatcher-job") as pool:
            while not self.stopping.is_set():
                self.wake.clear()
                try:
                    if refresh is not None and refresh.done():
                        finished,refresh=refresh,None
                        finished.result()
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
                    if refresh is None and not self.stopping.is_set():
                        refresh=pool.submit(self.background_refresh,not active)
                except Exception as exc:
                    print("Ошибка очереди:",exc,flush=True)
                self.wake.wait(2)

    def detail(self,job_id,*,include_log=True,db=None):
        with (self.db() if db is None else nullcontext(db)) as db:
            job=dict(require(db,"jobs",job_id))
            job["label"]=LABELS.get(job["action"],job["action"])
            check=db.execute("SELECT * FROM interrupted_checks WHERE job_id=?",(job_id,)).fetchone()
            if check:
                job["interruption"]={key:check[key] for key in ("original_message","reviewed_by","reviewed_at")}
                job["interruption"]["assessment"]=json.loads(check["assessment"] or "null")
            params=json.loads(job.pop("args"))
            job.update({k:params[k] for k in ("package_id","artifact_id","extension","parent_id","prebackup_id",
                       "group_schedule","schedule_run","schedule_step","schedule_steps","retry_of","retry_at",
                       "cancelled_by","source_base_id","stop_requested") if k in params})
            if "remote_archive" in params:
                item=params["remote_archive"]
                job["remote_archive"]={key:item[key] for key in ("storage_id","source","filename")}
                target=db.execute("SELECT connection FROM restore_targets WHERE job_id=?",(job["id"],)).fetchone()
                if target and restore_targets.empty_target(db,target[0]):
                    job["empty_target"]=target[0]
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
            monitor=job_reports.read_bsp_monitor(self.root/"jobs"/child["id"],child["status"])
            if monitor:
                child["bsp_monitor"]=monitor
        folder=self.root/"jobs"/job_id
        job["maintenance_recovery"]=job["status"] not in ("queued","running") and any(
            (folder/name).is_file() for name in RECOVERY_FILES)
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
        job_reports.server_times((job,),"created","finished","retry_at")
        self.attach_archive_progress((job,))
        job_reports.server_times(children,"created","finished")
        job_reports.server_times(progress["steps"],"started","finished")
        job_reports.server_times((progress["timing"],),"started","finished")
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
            try:
                temp.write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding="utf-8")
                temp.replace(folder/"report.json")
            finally:
                work_cleanup.unlink_temporary(temp)


class LocalServer(ThreadingHTTPServer):
    request_queue_size=64
    allow_reuse_address=False
    daemon_threads=False
    startup_gate=None

    def server_bind(self):
        self.socket.setsockopt(socket.SOL_SOCKET,socket.SO_EXCLUSIVEADDRUSE,1)
        super().server_bind()


class Handler(BaseHTTPRequestHandler):
    server_version="Dispatcher1C"
    timeout=60

    def finish(self):
        # Windows can reset the connection, losing an early 403, if some of
        # the POST body is still in flight. Send EOF first and drain briefly.
        if getattr(self, "_rejected_post", False) and self.close_connection:
            try:
                self.wfile.flush()
                self.connection.shutdown(socket.SHUT_WR)
                self.connection.settimeout(.15)
                remaining = 65536
                deadline = time.monotonic() + .15
                while remaining and time.monotonic() < deadline:
                    chunk = self.rfile.read1(remaining)
                    if not chunk:
                        break
                    remaining -= len(chunk)
            except OSError:
                pass
        super().finish()

    def send_response(self, code, message=None):
        self._rejected_post = code >= 400 and self.command == "POST"
        super().send_response(code, message)

    def log_request(self,code="-",size="-"):
        path=re.sub(r"^/nodes/[a-f0-9]{64}/", "/", urlsplit(self.path).path)
        quiet=path in ("/api/state","/api/health","/api/nodes","/api/mcp","/api/mcp/activity","/api/server/operations",
            "/api/server/terminal-read","/api/server/terminal-send","/api/server/terminal-resize") or self.path.endswith("/log")
        if not quiet or code!=200:
            super().log_request(code,size)

    def local_route(self):
        if len(self.headers.get_all("Host", [])) != 1 or self.headers.get("Host") not in self.server.hosts:
            self.send_error(403)
            return False
        path=urlsplit(self.path).path
        desk=self.server.desk
        peer=getattr(self,"node_id",None)
        if path in ("/api/auth","/api/auth/setup","/api/auth/login","/api/auth/logout"):
            desk.accounts.http(self,path.removeprefix("/api/auth").lstrip("/"))
            return False
        shell=bool(self.command=="GET" and (path=="/" or re.fullmatch(r"/nodes/[a-f0-9]{64}/",path)))
        node_path=re.fullmatch(r"/nodes/[a-f0-9]{64}(/.*)",path)
        mcp=mcp_server.is_path(node_path[1] if node_path else path)
        protected=path.startswith(("/api/","/client/","/nodes/")) and path!="/api/health" and not mcp
        if shell or protected:
            if not peer:
                self.actor=desk.accounts.resolve(accounts.cookie_token(self))
            if not getattr(self,"actor",None):
                if shell:
                    self.path="/login.html"
                    return True
                self.answer({"error":"Войдите в Диспетчер."},401)
                return False
            if protected and not accounts.allowed(self.actor,self.command,path):
                self.answer({"error":"Недостаточно прав для этой операции."},403)
                return False
        if self.path.startswith("/nodes/"):
            if getattr(self, "node_id", None):
                self.answer({"error":"Транзит запрещён."},403)
                return False
            if self.command=="GET" and re.fullmatch(r"/nodes/[a-f0-9]{64}/",self.path):
                self.path="/"
            else:
                self.server.desk.nodes.forward(self)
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

    def answer(self,obj,status=200,*,headers=None):
        data=json.dumps(obj,ensure_ascii=False).encode()
        self.headers_for(status,"application/json; charset=utf-8",len(data))
        for key,value in (headers or {}).items():
            self.send_header(key,value)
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
        check_at=0
        while not desk.stopping.is_set():
            if time.monotonic()>=check_at:
                check_at=time.monotonic()+2
                if getattr(self,"node_id",None):
                    with desk.db() as db:
                        if not self.node_active() or not accounts.peer_user(
                                db,self.node_id,self.node_grant,self.actor["id"],self.actor["revision"]):
                            break
                elif not desk.accounts.resolve(accounts.cookie_token(self)):
                    break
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
        if not self.local_route():
            return
        if urlsplit(self.path).path.startswith("/client/"):
            return web_client.forward(self)
        address=urlsplit(self.path)
        url=address.path
        if mcp_server.is_path(url):
            return mcp_server.handle(self)
        desk=self.server.desk
        try:
            if url=="/api/nodes" and not getattr(self,"node_id",None):
                directory=desk.nodes.snapshot()
                directory["identity"]=[self.actor[k] for k in ("peer","id","revision")]
                directory["links"]="links" in self.actor["rights"]
                directory["updates"]="updates" in self.actor["rights"]
                if "links" not in self.actor["rights"]:
                    directory["peers"]=[p for p in directory["peers"]
                                        if "remote" in self.actor["rights"] and p["managing"]]
                return self.answer(directory)
            if url=="/api/users":
                with desk.db() as db:
                    listing=accounts.account_list(db)
                for user in listing["imported"]:
                    source=desk.nodes.peers.get(user["peer"],{}).get("name","")
                    user["source"]=f'{source} · {user["peer"][:8]}'
                return self.answer(listing)
            if url=="/api/health":
                health={"application":"dispatcher-1c","version":VERSION,"build":BUILD}
                stage=parse_qs(address.query).get("update",[""])[0]
                if re.fullmatch("[a-f0-9]{32}",stage):
                    health["update"]=release_update.update_report(desk.root,stage)
                if getattr(self.server,"startup_gate",None) and self.server.startup_gate.exists():
                    health["installer_pid"]=self.server.installer_pid
                return self.answer(health)
            if url=="/api/backups/overview":
                return self.answer(backup_center.coverage(desk))
            if url=="/api/cluster/catalog":
                with desk.db() as db:
                    return self.answer(dict(token=desk.token,servers=[dict(id=r["id"],name=r["name"])
                        for r in server_profiles.listed(db) if r["ras_port"] or r["temporary"]]))
            if url=="/api/state":
                state=desk.state(live=address.query=="view=live",include_backups=False)
                state["user"]=self.actor
                job_reports.server_times(state["jobs"],"created","started","finished","retry_at")
                job_reports.server_times(state["bases"],"last_backup","its_release_checked_at")
                if "publications" in state:
                    job_reports.server_times(state["publications"]["bases"].values(),"checked")
                return self.answer(state)
            if url=="/api/backups":
                query=parse_qs(address.query,keep_blank_values=True)
                base_id=query.get("base_id",[""])[0]
                before=query.get("before",[""])[0]
                if (base_id and not re.fullmatch(r"[a-f0-9]{32}",base_id) or
                        before and (not re.fullmatch(r"[1-9][0-9]{0,18}",before) or int(before)>2**63-1)):
                    raise ValueError("Некорректная позиция списка копий.")
                with desk.db() as db:
                    backups=desk.backup_page(db,base_id,int(before) if before else None)
                return self.answer(backups)
            if url=="/api/platform/thin-client/catalog":
                return self.answer(platform_ops.thin_catalog())
            if url=="/api/platform/thin-client":
                root=platform_ops.thin_client_root(desk.root)
                clients=platform_ops.thin_clients(root)
                job_reports.server_times(clients,"saved")
                return self.answer(dict(directory=str(root),clients=clients))
            if url in ("/api/mcp","/api/mcp/activity"):
                if not hmac.compare_digest(self.headers.get("X-CSRF","").encode("utf-8"),desk.token.encode("ascii")):
                    return self.answer({"error":"Обновите страницу для подтверждения запроса."},403)
                before=parse_qs(address.query,keep_blank_values=True).get("before",[None])[0]
                with desk.db() as db:
                    if url=="/api/mcp/activity":
                        return self.answer(mcp_server.activity(db))
                    snapshot=mcp_access.snapshot(db,before)
                job_reports.server_times(snapshot["events"],"started","finished")
                job_reports.server_times(snapshot["tokens"],"created")
                return self.answer(dict(**snapshot, tool_catalog=mcp_server.tool_catalog(),
                                        permission_groups=mcp_groups.GROUPS,
                                        os_profiles=mcp_os.profile_tools(desk.root)))
            cancellation=re.fullmatch(r"/api/jobs/([a-f0-9]{32})/cancel-preview",url)
            if cancellation:
                return self.answer(desk.cancellation_preview(cancellation[1]))
            history=re.fullmatch(r"/api/history(?:/before/([a-f0-9]{32}))?",url)
            if history:
                query=parse_qs(address.query,keep_blank_values=True)
                result=desk.history(history[1],base_id=query.get("base_id",[None])[0],
                                    status=query.get("status",[""])[0],
                                    **{k:query[k][0] for k in ("action","search","since","until") if k in query})
                return self.answer(result)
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
                    monitors = (row.get("bsp_monitor") for row in report["steps"] + report["children"])
                    return self.answer(dict(job=report["job"],deliveries=report["deliveries"],
                                            bsp_monitoring=any(monitor and monitor["live"] for monitor in monitors),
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
            files["/commander.js"]=("commander.js","text/javascript")
            files["/overview.js"]=("overview.js","text/javascript")
            files["/dashboard.js"]=("dashboard.js","text/javascript")
            files["/servers.js"]=("servers.js","text/javascript")
            files["/dashboard.css"]=("dashboard.css","text/css")
            files["/mcp-activity.js"]=("mcp-activity.js","text/javascript")
            files["/mcp-activity.css"]=("mcp-activity.css","text/css")
            files["/cluster.js"]=("cluster.js","text/javascript")
            files["/cluster.css"]=("cluster.css","text/css")
            files["/server.js"]=("server.js","text/javascript")
            files["/server.css"]=("server.css","text/css")
            files["/terminal.js"]=("terminal.js","text/javascript")
            files["/xterm.js"]=("xterm.js","text/javascript")
            files["/addon-fit.js"]=("addon-fit.js","text/javascript")
            files["/xterm.css"]=("xterm.css","text/css")
            files["/debug.js"]=("debug.js","text/javascript")
            files["/debug.css"]=("debug.css","text/css")
            files["/admin.js"]=("admin.js","text/javascript")
            files["/workspace.js"]=("workspace.js","text/javascript")
            files["/workspace.css"]=("workspace.css","text/css")
            files["/themes.js"]=("themes.js","text/javascript")
            files["/themes.css"]=("themes.css","text/css")
            files.update({"/app.js":files["/static/app.js"],"/style.css":files["/static/style.css"]})
            files.update({"/update-settings.js":("update-settings.js","text/javascript"),
                          "/update-settings.css":("update-settings.css","text/css")})
            files["/nodes.js"]=("nodes.js","text/javascript")
            files["/login.html"]=("login.html","text/html")
            files["/accounts.js"]=("accounts.js","text/javascript")
            files["/login.js"]=("login.js","text/javascript")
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
        if not self.local_route():
            return
        if urlsplit(self.path).path.startswith("/client/"):
            return web_client.forward(self)
        if mcp_server.is_path(urlsplit(self.path).path):
            return mcp_server.handle(self)
        control=getattr(self.server,"control",self.server)
        desk=control.desk
        if control.startup_gate and control.startup_gate.is_file():
            return self.answer({"error":"Проверяется запуск новой версии диспетчера."},503)
        path=urlsplit(self.path).path
        if path.startswith("/api/server/"):
            return server_panel.handle(self,control,path.removeprefix("/api/server/"))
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
            accounts.require_operation(desk,self.actor,path,data)
            with control.request_lock:
                if desk.stopping.is_set():
                    return self.answer({"error":"Диспетчер завершает работу."},503)
                if path=="/api/application/install-update":
                    if data.get("confirm") is not True:
                        raise ValueError("Подтвердите установку новой версии диспетчера.")
                    if control.active_posts:
                        raise ValueError("Дождитесь завершения выполняющихся операций и передач.")
                    with desk.staging_lock, desk.db() as db:
                        db.execute("BEGIN IMMEDIATE")
                        if application_schedule.busy(control,db):
                            raise ValueError("Дождитесь завершения выполняющихся операций и передач.")
                        _,info=release_update.metadata(desk.root,data.get("id"))
                        if release_update.version_key(info["version"])<=release_update.version_key(VERSION):
                            raise ValueError("Выбранная версия уже установлена или устарела.")
                        result=release_update.launch_installer(desk.root,data["id"],APP_DIR,control.server_port,
                                                               service=desk.service_mode)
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
                if path=="/api/debug":
                    return self.answer(mcp_server.debug_panel(desk, self.actor, data))
                if path.startswith("/api/users/") or path=="/api/auth/password":
                    return self.answer(desk.accounts.admin(self.actor,path.rsplit("/",1)[1],data))
                if path.startswith("/api/nodes/") and not getattr(self,"node_id",None):
                    return self.answer(dict(desk.nodes.action(path.removeprefix("/api/nodes/"),data),
                                            links="links" in self.actor["rights"],updates="updates" in self.actor["rights"]))
                if path=="/api/mcp/tokens" and self.actor["peer"] and not getattr(self,"node_id",None):
                    return self.answer({"error":"Выпускайте токены через панель управляющего сервера."},403)
                if path == "/api/mcp/tokens" and getattr(self,"node_id",None):
                    return self.answer(desk.post(path,data,node=self))
                self.answer(desk.post(path,data))
            finally:
                with control.request_lock:
                    control.active_posts-=1
        except accounts.Denied as exc:
            self.answer({"error":str(exc)},403)
        except (ValueError,KeyError,OSError,sqlite3.Error,engine.zipfile.BadZipFile) as exc:
            self.answer({"error":str(exc)},400)

    def do_DELETE(self):
        if not self.local_route():
            return
        if mcp_server.is_path(urlsplit(self.path).path):
            return mcp_server.handle(self)
        self.send_error(501)


def main():
    parser=argparse.ArgumentParser()
    parser.add_argument("--port",type=int,default=8791)
    parser.add_argument("--data",type=Path,default=Path(os.environ["LOCALAPPDATA"])/"Dispatcher1C")
    parser.add_argument("--service-stop-file",type=Path)
    parser.add_argument("--startup-gate",type=Path)
    parser.add_argument("--installer-pid",type=int)
    parser.add_argument("--file-log",action="store_true")
    args=parser.parse_args()
    if not 1<=args.port<=65535:
        parser.error("Неверный порт")
    if args.service_stop_file and args.startup_gate is None:
        startup_info = release_update.service_startup(APP_DIR, args.data)
        if startup_info:
            args.startup_gate, args.installer_pid = startup_info
    if args.startup_gate is None:
        release_update.recover_installation(APP_DIR)
    # One worker per data directory, including across alternate ports.
    import msvcrt
    args.data.mkdir(parents=True,exist_ok=True)
    with (args.data/"server.lock").open("a+b") as lock:
        lock.seek(0)
        try:
            msvcrt.locking(lock.fileno(),msvcrt.LK_NBLCK,1)
        except OSError:
            parser.exit(1,"Этот каталог данных уже обслуживает другой процесс.\n")
        if args.file_log or sys.stdout is None or sys.stderr is None:
            log = work_cleanup.ServerLog(args.data/"server.log")
            if args.file_log or sys.stdout is None:
                sys.stdout = log
            if args.file_log or sys.stderr is None:
                sys.stderr = log
        work_cleanup.configure_platform_temp(args.data)
        with LocalServer(("127.0.0.1",args.port),Handler) as server:
            server.desk=Desk(args.data)
            server.desk.os_management.files.cleanup_staging()
            server.desk.service_mode=args.service_stop_file is not None
            if server.desk.service_mode:
                server.desk.service_port=args.port
            server.startup_gate=args.startup_gate
            server.installer_pid=args.installer_pid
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
            def os_worker():
                while not server.desk.stopping.wait(10):
                    try:
                        server.desk.server_panel.reap()
                        server.desk.os_management.reap()
                    except (OSError, sqlite3.Error):
                        print("Не удалось очистить ресурсы MCP ОС.",file=sys.stderr,flush=True)

            workers=[threading.Thread(target=start_worker,args=(fn,),daemon=True)
                     for fn in (server.desk.worker,server.desk.delivery_worker,partial(server.desk.nodes.start,server),os_worker,
                                server.desk.watch.worker,
                                server.desk.cleanup_worker,lambda: application_schedule.worker(server,APP_DIR))]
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
                server.desk.nodes.close()
                server.desk.delivery_stop.requested.set()
                server.desk.wake.set()
                server.desk.debugger.shutdown()
                server.desk.designer.reap(shutdown=True)
                for worker in workers:
                    worker.join()
                server.desk.server_panel.reap(shutdown=True)
                server.desk.os_management.close()


if __name__=="__main__":
    main()
