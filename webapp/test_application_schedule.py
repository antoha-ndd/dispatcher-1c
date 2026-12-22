from datetime import datetime, timedelta
from io import BytesIO
import json
import os
from pathlib import Path
import tempfile
import threading
from types import SimpleNamespace
import unittest
from unittest.mock import patch, Mock

from app import Desk
import application_schedule as schedule
import release_update as updater


class ScheduledReleaseTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.app = Path(folder.name)
        with patch("engine.discover", return_value=[]):
            self.desk = Desk(self.app/"profile")
        self.control = SimpleNamespace(desk=self.desk, active_posts=0, server_port=8791,
                                       request_lock=threading.Lock(), shutdown=Mock())
        self.now = datetime.now().replace(second=0, microsecond=0) + timedelta(days=1)
        self.options = dict(enabled=True, time=self.now.strftime("%H:%M"), days=[self.now.weekday()])
        self.app.joinpath("runtime").mkdir()
        for exe in ("python.exe", "pythonw.exe"):
            self.app.joinpath("runtime", exe).touch()

    def save(self, **args):
        return schedule.configure(self.desk, self.app, self.options | args)

    def tick(self):
        schedule.tick(self.control, self.app, lambda: self.now)

    def result(self):
        with self.desk.db() as db:
            return schedule.snapshot(db, self.desk.root)

    def test_calendar_window(self):
        monday = datetime(2026, 12, 21, 23, 45)
        config = dict(enabled=True, days=[0], time="23:45")
        self.assertIsNone(schedule.window(config, monday - timedelta(seconds=1)))
        self.assertEqual(schedule.window(config, monday+timedelta(minutes=59)), "2026-12-21T23:45")
        self.assertIsNone(schedule.window(config, monday + timedelta(hours=1)))
        self.assertIsNone(schedule.window(config, monday + timedelta(days=1)))
        self.assertIsNone(schedule.window(dict(config, since="2026-12-22T00:01"), monday + timedelta(minutes=20)))

    def test_invalid_schedule(self):
        for args in [dict(days=[]), dict(days=[0,0]), dict(days=[True]), dict(days=[7]),
                     dict(time="24:00"), dict(time="12:60"), dict(enabled="false")]:
            with self.subTest(args=args), self.assertRaises(ValueError):
                self.save(**args)
        self.assertFalse(self.result()["enabled"])

    @patch("release_update.latest",return_value=dict(available=False,version="1.0.0"))
    def test_idle_only_and_once(self, latest):
        self.tick()
        self.save()
        self.control.active_posts = 1
        self.tick()
        self.control.active_posts = 0
        self.desk.server_panel.sessions["terminal"] = SimpleNamespace(
            process=SimpleNamespace(done=threading.Event()))
        self.tick()
        self.desk.server_panel.sessions.clear()
        with self.desk.db() as db:
            db.execute("INSERT INTO jobs VALUES (?,?,?,?,?,?,?,?,?)",
                       ("id","base","A","backup","queued","2026-01-01","","","{}"))
        self.tick()
        latest.assert_not_called()
        with self.desk.db() as db:
            db.execute("DELETE FROM jobs")
        self.tick()
        self.save()
        self.tick()
        latest.assert_called_once()
        self.assertIn("Новых версий нет", self.result()["message"])
        self.assertFalse(self.desk.stopping.is_set())

    @patch("release_update.launch_installer")
    @patch("release_update.stage_release")
    @patch("release_update.latest",return_value=dict(available=True,version="9.0.0"))
    def test_recheck_before_shutdown(self, latest, stage, launch):
        package=dict(id="a"*32,version="9.0.0")
        def became_busy(*args,**kwargs):
            self.control.active_posts = 1
            return package
        self.save()
        stage.side_effect = became_busy
        self.tick()
        launch.assert_not_called()
        self.control.active_posts = 0
        def disable(*args,**kwargs):
            self.save(enabled=False)
            return package
        stage.side_effect = disable
        self.tick()
        launch.assert_not_called()
        self.assertFalse(self.desk.stopping.is_set())
        self.save()
        stage.side_effect = None
        stage.return_value = package
        self.desk.service_mode = True
        self.tick()
        launch.assert_called_once_with(self.desk.root, package["id"], self.app, 8791, service=True)
        self.assertTrue(self.desk.stopping.is_set())
        updater.write_update_json(self.desk.root/"application-update.json",
                                  dict(ok=True, stage=package["id"], version="9.0.0"))
        self.assertIn("Установлена версия 9.0.0", self.result()["message"])

    def test_bad_checksum_prevents_restart(self):
        self.save()
        release = dict(version="9.0.0",available=True,archive="fixture",size=5,digest="sha256:"+"0"*64)
        with patch("release_update.latest",return_value=release), patch(
                "release_update.open_url",return_value=BytesIO(b"wrong")), patch(
                "release_update.launch_installer") as launch:
            self.tick()
            self.tick()
            launch.assert_not_called()
        self.assertIn("Контрольная сумма", self.result()["message"])
        self.assertFalse(self.desk.stopping.is_set())

    def test_service_restart_and_rollback(self):
        stage = self.desk.root/"application-updates"/("a"*32)
        (stage/"files").mkdir(parents=True)
        (stage/"files"/"product").write_text("new")
        for ok in (False, True):
            with self.subTest(success=ok):
                (self.app/"product").write_text("old")
                commands = []
                def command(action):
                    commands.append(action)
                    if len(commands) == 1:
                        gate,pid=updater.service_startup(self.app, self.desk.root)
                        self.assertTrue(gate.exists())
                        self.assertEqual(pid,os.getpid())
                def wait(pid, seconds=120):
                    if seconds==0:
                        raise TimeoutError
                health=dict(application="dispatcher-1c",version="9.0.0",installer_pid=os.getpid())
                with patch("release_update.__file__",str(stage/"apply_release.py")), \
                     patch("release_update.wait_exit",side_effect=wait), \
                     patch("release_update.service_command",side_effect=command), \
                     patch("release_update.stop_service_for_update") as stop, \
                     patch("release_update.service_state",return_value=4), \
                     patch("release_update.urllib.request.build_opener") as client:
                    if ok:
                        client.return_value.open.return_value = BytesIO(json.dumps(health).encode())
                    else:
                        client.return_value.open.side_effect=RuntimeError("test rejection")
                    updater.apply_release(self.app,self.desk.root,8791,42,"9.0.0",service=True)
                self.assertEqual(commands,["start"] if ok else ["start","start"])
                self.assertEqual(stop.call_count,1 if ok else 2)
                self.assertEqual((self.app/"product").read_text(),"new" if ok else "old")
                self.assertFalse((self.app/updater.UPDATE_POINTER).exists())
                report=json.loads((self.desk.root/"application-update.json").read_bytes())
                self.assertEqual(report["ok"],ok)
