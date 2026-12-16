import os
from pathlib import Path
import subprocess
import sys
import tempfile
import time
from types import SimpleNamespace
import unittest
from unittest.mock import patch

import bsp_monitor
import com_bridge
import engine
import job_control
import job_reports
import maintenance


class BspMonitorTests(unittest.TestCase):
    def test_native_bsp_update_records_the_verified_result(self):
        reply = dict(version="3.0.182.33", update_result="Успешно", confirmation_written=True,
                     update_required=False, deferred_complete=True, confirmation_required=False)
        with tempfile.TemporaryDirectory() as directory:
            folder = Path(directory)
            base = {"kind": "server", "user": "Администратор"}
            with patch("engine.com_credentials", return_value={"connection": "test;"}), \
                 patch("com_bridge.call", return_value=reply) as worker:
                engine.bsp_com_update(base, "1cv8.exe", folder, "3.0.182.33")
            self.assertEqual(worker.call_args.args, ("1cv8.exe", "bsp_update"))
            self.assertEqual(worker.call_args.kwargs["expected_version"], "3.0.182.33")
            self.assertTrue(worker.call_args.kwargs["server_database"])
            report = job_reports.progress(folder, {"created": None, "finished": None, "status": "success"})
            self.assertEqual(report["facts"]["bsp_confirmation"], "Подтверждение записано")
            self.assertEqual(report["steps"][-1]["status"], "success")

    def test_native_bsp_update_fails_without_a_verified_result(self):
        with tempfile.TemporaryDirectory() as directory:
            folder = Path(directory)
            base = {"kind": "server"}
            for failure in (com_bridge.Unavailable("Нет COM"), None):
                with self.subTest(failure=failure), patch("engine.com_credentials", return_value={"connection": ""}), \
                     patch("com_bridge.call", side_effect=failure, return_value={"update_result": "Успешно"}):
                    error = ValueError if failure else com_bridge.OutcomeUnknown
                    with self.assertRaises(error):
                        engine.bsp_com_update(base, "1cv8.exe", folder, "3.0.182.33")
            report = job_reports.progress(folder, {"created": None, "finished": None, "status": "interrupted"})
            self.assertNotIn("bsp_confirmation", report["facts"])
            self.assertEqual([step["status"] for step in report["steps"]], ["error", "interrupted"])

    def test_quiet_client_is_distinct_from_platform_activity_and_stale_monitor(self):
        with tempfile.TemporaryDirectory() as directory:
            folder = Path(directory)
            monitor = bsp_monitor.Monitor(folder, "stage", "client")
            monitor.process = SimpleNamespace(pid=123)
            with patch("bsp_monitor.time.monotonic", side_effect=[0, 301, 316, 331]), \
                 patch("bsp_monitor.process_counters", side_effect=[{"cpu_100ns": 1}, {"cpu_100ns": 1},
                                                                  {"cpu_100ns": 2}, {}]):
                monitor.sample_client()
                monitor.sample_client()
                self.assertEqual(monitor.snapshot["state"], "quiet")
                self.assertEqual(monitor.snapshot["quiet_seconds"], 301)
                self.assertEqual(monitor.snapshot["application"]["state"], "unverified")
                monitor.sample_client()
                self.assertEqual(monitor.snapshot["state"], "activity")
                self.assertEqual(monitor.snapshot["quiet_seconds"], 0)
                monitor.sample_client()
                self.assertEqual(monitor.snapshot["state"], "unavailable")
                self.assertIsNone(monitor.snapshot["quiet_seconds"])
            with patch("job_reports.time.time", return_value=time.time() + 120):
                snapshot = job_reports.read_bsp_monitor(folder, "running")
            self.assertEqual(snapshot["state"], "stale")
            self.assertFalse(snapshot["live"])

    def test_verified_outcomes_by_application_without_inference_from_exit_code(self):
        scenarios = [
            (None, "unavailable"), ({"update_required": True}, "pending"),
            ({"update_required": False}, "deferred_unknown"),
            ({"update_required": False, "deferred_complete": False}, "deferred_pending"),
            ({"update_required": False, "deferred_complete": True}, "confirmed"),
        ]
        with tempfile.TemporaryDirectory() as directory:
            folder = Path(directory)
            for value, expected in scenarios:
                with self.subTest(state=expected), patch("engine.com_credentials", return_value={"connection": ""}), \
                     patch("com_bridge.call", return_value=value):
                    self.assertEqual(engine.bsp_application_status({"kind": "file"}, "1cv8.exe", folder),
                                     {"state": expected})

    def test_client_monitored_via_normal_entry_point(self):
        with tempfile.TemporaryDirectory() as directory:
            folder = Path(directory)
            for mode in ("client", "client_nowait", "client_min"):
                with self.subTest(mode=mode), patch("engine.platform_login", return_value=(
                    [sys.executable, "-c", "import time; time.sleep(.15)"], ""
                )), patch("engine.bsp_application_status", return_value={"state": "confirmed"}) as verify:
                    engine.bsp_session({}, "", folder, mode=mode, minimum=0)
                    end = time.monotonic() + 5
                    while job_reports.read_bsp_monitor(folder, "running")["live"]:
                        self.assertLess(time.monotonic(), end)
                        time.sleep(.02)
                    progress = job_reports.progress(folder, {"created": None, "status": "running"})
                    step = progress["steps"][-1]
                    monitor = step["bsp_monitor"]
                    self.assertEqual(step["code"], "bsp-client")
                    self.assertEqual(monitor["state"], "exited")
                    self.assertEqual(monitor["exit_code"], 0)
                    self.assertGreater(monitor["pid"], 0)
                    self.assertIn("Результат по данным БСП", job_reports.bsp_monitor_content(monitor))
                    if mode == "client":
                        verify.assert_called_once()
                        self.assertEqual(monitor["application"]["state"], "confirmed")
                    else:
                        verify.assert_not_called()
                        self.assertEqual(monitor["application"]["state"], "unverified")

    def test_error_and_user_stop_do_not_confirm_bsp(self):
        start = bsp_monitor.Monitor.start
        with tempfile.TemporaryDirectory() as directory:
            folder = Path(directory)
            for stopped in (False, True):
                request = job_control.StopRequest()

                def start_monitor(monitor, process):
                    start(monitor, process)
                    if stopped:
                        request.requested.set()

                program = "import time; time.sleep(20)" if stopped else "raise SystemExit(7)"
                token = job_control.current.set(request)
                try:
                    with self.subTest(stopped=stopped), patch("engine.platform_login", return_value=(
                         [sys.executable, "-c", program], ""
                    )), patch.object(bsp_monitor.Monitor, "start", start_monitor), \
                         patch("engine.bsp_application_status") as verify:
                        with self.assertRaises(job_control.Interrupted if stopped else ValueError):
                            engine.bsp_session({}, "", folder)
                        monitor = job_reports.read_bsp_monitor(folder, "running")
                        self.assertEqual(monitor["state"], "interrupted" if stopped else "exit_error")
                        self.assertFalse(monitor["live"])
                        self.assertEqual(monitor["application"]["state"], "unverified")
                        verify.assert_not_called()
                finally:
                    job_control.current.reset(token)

    @unittest.skipUnless(os.name == "nt", "Windows process counters")
    def test_windows_counters_are_taken_from_owned_process_handle(self):
        with subprocess.Popen([sys.executable, "-c", "import time; time.sleep(5)"]) as process:
            try:
                self.assertIn("cpu_100ns", bsp_monitor.process_counters(process))
                self.assertIn("write_operations", bsp_monitor.process_counters(process))
            finally:
                process.terminate()

    def test_ras_keeps_missing_counters_unknown_and_queries_only_target(self):
        base = dict(kind="server", connection="host\\db", bsp_ras_target=("--cluster=cluster", "--infobase=db"))
        with patch("maintenance._ras_session_rows", return_value=[
            {"session": "one", "duration-current": "0", "blocked-by-dbms": "0", "blocked-by-ls": "0"},
            {"session": "two", "duration-current": "31", "blocked-by-dbms": "84"},
        ]) as sessions:
            probe = maintenance.bsp_cluster_probe(base, "1cv8.exe", {"server_1c": {"ras": "host:1545"}})
            self.assertEqual(probe(), {"state": "observed", "sessions": 2, "busy": 1,
                                       "blocked_dbms": 1, "blocked_1c": None, "changed": False})
            sessions.assert_called_once_with("1cv8.exe", {"ras": "host:1545"}, "--cluster=cluster",
                                             "--infobase=db", timeout=5)
