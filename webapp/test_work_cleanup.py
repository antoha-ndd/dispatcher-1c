from datetime import datetime
import io
import json
import os
import stat
from pathlib import Path
import subprocess
import sys
from subprocess import CompletedProcess
from tempfile import TemporaryDirectory
import time
from types import SimpleNamespace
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

    def test_external_staging_survives_only_while_active_or_replaced(self):
        destination = self.root / "external"
        destination.mkdir()
        future = time.time() + 2 * work_cleanup.DAY
        with patch.object(work_cleanup, "_platform_root", self.desk.root / "platform-temp"):
            with work_cleanup.staging(destination) as active:
                self.file(active / "writing.zip")
                self.desk.cleanup_work_files(future)
                self.assertTrue(active.is_dir())
            self.assertFalse(active.exists())
            with work_cleanup.staging(destination) as published:
                self.file(published / "1Cv8.1CD")
                published.rename(destination / "result")
        # Exit before any context manager or atexit hook has a chance to run.
        script = """
import os, sys, work_cleanup
from pathlib import Path
work_cleanup.configure_platform_temp(Path(sys.argv[1]))
with work_cleanup.staging(Path(sys.argv[2])) as first, work_cleanup.staging(Path(sys.argv[2])) as second:
    (first / "writing.zip").write_bytes(b"partial")
    (second / "writing.zip").write_bytes(b"partial")
    os._exit(17)
"""
        result = subprocess.run([sys.executable, "-B", "-c", script, self.desk.root, destination],
                                cwd=Path(__file__).parent, timeout=15)
        self.assertEqual(result.returncode, 17)
        stale, replaced = destination.glob(".dispatcher-*")
        replaced.rename(destination / "elsewhere")
        other = self.file(replaced / "user.dt")
        unrelated = self.file(destination / (".dispatcher-" + app.uid()) / "user.dt")
        self.desk.cleanup_work_files(time.time())
        self.assertTrue(stale.exists())
        self.desk.cleanup_work_files(future)
        self.assertFalse(stale.exists())
        self.assertTrue(all(path.is_file() for path in (other, unrelated, destination / "result" / "1Cv8.1CD")))

    def test_periodic_sweep_protects_manual_files_active_transfers_and_reserved_bases(self):
        root = self.desk.root
        workspace = root / "mcp-designer" / app.uid()
        manual = self.file(workspace / "0" / "backups" / "before-change.dt")
        old = self.file(workspace / "0" / (".selection-" + app.uid() + ".txt"))
        pem = self.file(workspace / "host-12345.pem")
        thin = root / "platform" / "thin-client" / "8.3.27.2074" / "x64"
        client = self.file(thin / "client.zip")
        scratch = [workspace / "export-abcdefgh", root / "repository-check-abcdefgh",
                   thin / ".download-abcdefgh", workspace / "0" / (".metadata-" + app.uid())]
        for folder in scratch:
            self.file(folder / "data")
            os.utime(folder, (self.old, self.old))
        manager = self.desk.os_management
        staging = manager.files.staging()
        upload = self.file(staging / "mcp-12345678")
        script = self.file(staging / "mcp-abcdefgh.ps1")
        unknown = self.file(staging / "mcp-user-notes.txt")
        abandoned = self.file(staging / "mcp-1234abcd")
        manager.files.transfers["busy"] = SimpleNamespace(temporary=upload)
        manager.processes["busy"] = SimpleNamespace(temporary=script, finished=None)
        with self.desk.db() as db:
            db.execute("INSERT INTO designer_reservations VALUES (?)", (workspace.name,))
        self.desk.cleanup_work_files(self.current)
        self.assertTrue(all(p.exists() for p in (manual, old, pem, upload, script, unknown, client, scratch[0], scratch[3])))
        self.assertFalse(any(p.exists() for p in (abandoned, scratch[1], scratch[2])))
        manager.files.transfers.clear()
        manager.processes.clear()
        self.desk.designer.release(workspace.name)
        self.desk.cleanup_work_files(self.current)
        self.assertFalse(any(p.exists() for p in (old, pem, upload, script, *scratch)))
        self.assertTrue(all(p.exists() for p in (manual, client, unknown)))

    def test_working_dump_removed_only_after_registered_zip_and_content_check(self):
        folder = self.job(action="backup")
        job = dict(id=folder.name, base_id=app.uid(), base_name="Demo")
        source = self.file(folder / "backup.dt", text="1CIBDmp" + "0" * 1000)
        data = source.read_bytes()
        original_unlink = Path.unlink
        def held(path, *args, **kwargs):
            if path == source:
                raise PermissionError("locked")
            return original_unlink(path, *args, **kwargs)
        with patch.object(Path, "unlink", held):
            archive = self.desk.record_dt_zip(job, source, "backup")
        self.assertTrue(source.is_file())
        saved = archive.read_bytes()
        archive.write_bytes(bytes(len(saved)))
        self.desk.cleanup_work_files(self.current)
        self.assertTrue(source.is_file())
        archive.write_bytes(saved)
        self.file(source, text="x" * len(data))
        self.desk.cleanup_work_files(self.current)
        self.assertTrue(source.is_file())
        self.file(source, text=data.decode())
        self.desk.cleanup_work_files(self.current)
        self.assertFalse(source.exists())
        self.assertEqual(archive.read_bytes(), saved)

    def test_partial_reports_and_probe_are_released_on_errors(self):
        folder = self.job()
        with patch.object(Path, "replace", side_effect=PermissionError("locked")):
            with self.assertRaises(PermissionError):
                self.desk.write_report(folder.name)
            app.job_reports.write_bsp_monitor(folder, {})
        self.assertFalse(list(folder.glob("*.partial")))
        transport = object.__new__(app.archive_storage.Transport)
        transport.root = "archive:"
        with patch.object(transport, "run", side_effect=[ValueError("timeout"), b""]) as run:
            with self.assertRaisesRegex(ValueError, "timeout"):
                transport.check()
        upload, delete = run.call_args_list
        self.assertEqual(delete.args, ("deletefile", upload.args[-1]))
        self.assertFalse(Path(upload.args[-2]).exists())

    def test_panel_audit_rotates_complete_json_records(self):
        with patch.object(work_cleanup, "SERVER_LOG_LIMIT", 190):
            for n in range(10):
                self.desk.server_panel.audit("write", {"path": str(n) * 55})
        files = sorted(self.desk.root.glob("server-panel.jsonl*"))
        self.assertEqual(len(files), 3)
        self.assertEqual([json.loads(p.read_bytes())["path"] for p in files], [str(n)*55 for n in (9,8,7)])

    def test_readonly_copy_and_incomplete_package_are_disposable(self):
        destination = self.root / "downloads"
        destination.mkdir()
        with work_cleanup.staging(destination) as stage:
            path = self.file(stage / "unverified.cfu")
            path.chmod(stat.S_IREAD)
            self.assertEqual(engine.discover(destination), [])
        self.assertFalse(stage.exists())
        response = io.BytesIO(b"partial")
        response.headers = {"Content-Length": "999"}
        with patch("urllib.request.OpenerDirector.open", return_value=response):
            with self.assertRaisesRegex(ValueError, "не полностью"):
                engine.download("https://example.org/update.cfu", destination / app.uid())
        self.assertEqual(list(destination.iterdir()), [])

    def test_partial_comparison_and_update_report_failure(self):
        folder = self.job()
        folder.mkdir(parents=True)
        def fail(base, platform, args, folder, step):
            args[args.index("-ReportFile") + 1].write_bytes(b"partial")
            raise ValueError("cancelled")
        with patch("engine.designer", side_effect=fail), self.assertRaisesRegex(ValueError, "cancelled"):
            self.desk.compare_configuration({}, {}, "", folder)
        self.assertEqual(list(folder.iterdir()), [])
        report = self.root / "application-update.json"
        with patch.object(Path, "replace", side_effect=PermissionError("locked")), self.assertRaises(PermissionError):
            release_update.write_update_json(report, {})
        self.assertFalse(report.with_suffix(".partial").exists())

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
