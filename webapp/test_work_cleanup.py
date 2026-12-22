from datetime import datetime
import json
import os
from pathlib import Path
from subprocess import CompletedProcess
from tempfile import TemporaryDirectory
import time
import unittest
from unittest.mock import patch

import app
import engine
import maintenance
import release_update
import work_cleanup


class WorkCleanupTests(unittest.TestCase):
    def setUp(self):
        temporary = TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name).resolve()
        self.desk = app.Desk(self.root / "data")
        self.addCleanup(self.desk.stopping.set)
        self.current = time.time()
        self.old = self.current - 35 * work_cleanup.DAY

    def file(self, path, *, age=None, text="data"):
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
        stamp = self.old if age is None else age
        os.utime(path, (stamp, stamp))
        return path

    def job(self, status="success", *, args=None, action="plan_update"):
        job_id = app.uid()
        finished = datetime.fromtimestamp(self.old).astimezone().isoformat()
        with self.desk.db() as db:
            db.execute("INSERT INTO jobs VALUES (?,?,?,?,?,?,?,?,?)",
                       (job_id, "base", "Demo", action, status, finished, finished, status, json.dumps(args or {})))
        return self.desk.root / "jobs" / job_id

    def test_expired_diagnostics_and_scratch_leave_history_and_registered_files(self):
        job = self.job()
        files = [self.file(job / name) for name in (
            "operation.txt", "progress.jsonl", "report.json", "preview.log", "writing-before-change.dt",
            "update-plan.json", "suspend-publication-context.json")]
        scratch = job / "metadata-abcdefgh"
        self.file(scratch / "data.xml")
        os.utime(scratch, (self.old, self.old))
        result = self.file(job / "download" / "manual.dt")
        retained = self.file(job / "repository-1.cf")
        recent = self.file(job / "new.log", age=self.current)
        with self.desk.db() as db:
            db.execute("INSERT INTO artifacts VALUES (?,?,?,?,?,?)",
                       ("artifact", job.name, "base", result.name, str(result), "dt"))
            db.execute("INSERT INTO packages(id,path,metadata) VALUES (?,?,?)", ("package",str(retained),"{}"))

        self.desk.cleanup_work_files(self.current, startup=True)
        self.desk.cleanup_work_files(self.current)

        self.assertFalse(any(path.exists() for path in [scratch, *files]))
        self.assertTrue(all(path.is_file() for path in (result, retained, recent)))
        detail = self.desk.detail(job.name)
        self.assertEqual(detail["job"]["status"], "success")
        self.assertTrue(detail["artifacts"][0]["available"])

    def test_cleanup_respects_active_jobs_recovery_delivery_and_plans(self):
        preview = self.job()
        plan = self.file(preview / "update-plan.json")
        running = self.job("running", args={"preview_id":preview.name}, action="update_latest")
        active = self.file(running / "operation.txt")
        child = self.file(self.job(args={"parent_id":running.name}) / "operation.txt")
        failed = self.job("interrupted")
        recovery = self.file(failed / "session-recovery.json")
        failed_log = self.file(failed / "operation.txt")
        backup = self.job(action="backup")
        delivered_log = self.file(backup / "operation.txt")
        with self.desk.db() as db:
            db.execute("INSERT INTO deliveries VALUES (?,?,?,?,?,?,?,?)",
                       (backup.name, "backup.dt", "destination", "pending", 1, 0, 0, ""))

        self.desk.cleanup_work_files(self.current)
        self.assertTrue(all(path.exists() for path in (plan, active, child, recovery, failed_log, delivered_log)))

        with self.desk.db() as db:
            db.execute("UPDATE jobs SET status='success' WHERE id=?",(running.name,))
            db.execute("UPDATE deliveries SET status='delivered' WHERE job_id=?",(backup.name,))
        self.desk.cleanup_work_files(self.current)
        self.assertFalse(any(path.exists() for path in (plan, active, child, delivered_log)))
        self.assertTrue(recovery.is_file())
        self.assertTrue(failed_log.is_file())

    def test_cleans_only_expired_staging_and_keeps_update_recovery(self):
        updates = self.desk.root / "application-updates"
        platform = self.desk.root / "platform"
        expired = self.file(updates / app.uid() / "ready.json")
        installing = self.file(updates / app.uid() / "ready.json")
        recently_staged = self.file(updates / app.uid() / "ready.json", age=self.current)
        old_platform = self.file(platform / app.uid() / "distribution.json")
        thin_client = self.file(platform / "thin-client" / "setuptc.zip")
        scratch = self.desk.root / "dispatcher-config-abcdefgh"
        self.file(scratch / "Configuration.xml")
        for folder in (expired.parent, installing.parent, old_platform.parent, scratch):
            os.utime(folder, (self.old, self.old))
        self.file(self.root / release_update.UPDATE_POINTER, text=str(installing.parent))

        with patch.object(app, "APP_DIR", self.root):
            self.desk.cleanup_work_files(self.current, startup=True)

        self.assertFalse(any(path.exists() for path in (expired.parent, old_platform.parent, scratch)))
        self.assertTrue(all(path.is_file() for path in (installing, recently_staged, thin_client)))

    def test_configuration_export_and_script_context_are_removed_after_use(self):
        folder = self.desk.root / "jobs" / app.uid()
        folder.mkdir(parents=True)

        def export(base, platform, args, folder, step, **kwargs):
            path = args[1] / "Configuration.xml"
            path.write_text("<root><Configuration><Properties><Name>Demo</Name></Properties></Configuration></root>",
                            encoding="utf-8")

        with patch.object(engine, "designer", side_effect=export):
            self.assertEqual(engine.configuration_from_files({}, "", folder, "inspect")["Name"], "Demo")
        self.assertEqual(list(folder.iterdir()), [])
        script = self.file(self.root / "test.ps1")
        base = dict(id="x", name="Demo", kind="file", connection="Test")

        def run(args, *, env, **kwargs):
            context = Path(env["DISPATCHER_CONTEXT"])
            self.assertEqual(json.loads(context.read_text(encoding="utf-8"))["base"]["id"], "x")
            return CompletedProcess(args, 1)

        with patch.object(maintenance.job_control, "run", side_effect=run):
            with self.assertRaises(ValueError):
                maintenance.script(str(script), folder, "test", base)
        self.assertFalse((folder / "test-context.json").exists())
        self.assertTrue((folder / "test.log").is_file())
        self.assertTrue(script.is_file())

    def test_server_log_reclaims_oversized_legacy_log_and_rotates(self):
        path = self.file(self.root / "server.log", text="old line\n" * 100)
        with patch.object(work_cleanup, "SERVER_LOG_LIMIT", 128):
            log = work_cleanup.ServerLog(path)
            self.addCleanup(log.close)
            self.assertLessEqual(path.stat().st_size, 64)
            for value in range(100):
                log.write(f"line {value:03d}\n")
            log.close()
        files = list(self.root.glob("server.log*"))
        self.assertEqual(len(files), 3)
        self.assertTrue(all(file.stat().st_size <= 128 for file in files))
        self.assertIn("line 099", path.read_text(encoding="utf-8"))

    def test_platform_temp_is_private_and_sweeps_only_orphans(self):
        with patch.object(work_cleanup, "_platform_root", None):
            work_cleanup.configure_platform_temp(self.desk.root)
            root = self.desk.root / "platform-temp"
            stale = self.file(root / "com-abcde123" / "aborted.tmp")
            os.utime(stale.parent, (self.old, self.old))
            other = self.file(root / "unknown" / "user.dt")
            with self.assertRaisesRegex(RuntimeError, "cancel"):
                with work_cleanup.platform_temp("designer") as (active, env):
                    self.assertEqual(env["TMP"], str(active))
                    self.assertEqual(env["TEMP"], str(active))
                    self.file(active / "v8.tmp")
                    os.utime(active, (self.old, self.old))
                    self.desk.cleanup_work_files(self.current)
                    self.assertTrue(active.is_dir())
                    self.assertFalse(stale.exists())
                    raise RuntimeError("cancel")
            self.assertFalse(active.exists())
            self.assertTrue(other.is_file())

    def test_platform_reserve_stops_before_creating_scratch(self):
        with (patch.object(work_cleanup, "_platform_root", None),
              patch("work_cleanup.shutil.disk_usage") as usage):
            work_cleanup.configure_platform_temp(self.desk.root)
            usage.return_value.free = 1024
            with self.assertRaisesRegex(ValueError, "резерв"):
                with work_cleanup.platform_temp("com"):
                    self.fail("unexpected launch")
            self.assertEqual(list((self.desk.root / "platform-temp").iterdir()), [])

    def test_compare_reserves_cache_growth_without_removing_shared_cache(self):
        cache = self.file(self.root / "1C" / "1cv8" / ("a"*36) / "Config" / "ConfigCacheStorage", text="D"*500)
        with (patch.dict(os.environ, LOCALAPPDATA=str(self.root)),
              patch("work_cleanup.shutil.disk_usage") as usage,
              patch("engine.job_control.run") as process):
            usage.return_value.free = work_cleanup.PLATFORM_RESERVE + 99
            with self.assertRaisesRegex(ValueError, "Кэш 1С"):
                engine.designer({}, "", ["/CompareCfg"], self.root, "compare")
            process.assert_not_called()
            usage.return_value.free += 1
            work_cleanup.check_compare_space()
        self.assertEqual(cache.read_bytes(), b"D"*500)
