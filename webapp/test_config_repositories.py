import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
from subprocess import TimeoutExpired

from app import Desk
import config_repositories
import repository_locks
import update_policy


class RepositoryTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.desk = Desk(self.root)
        self.main = dict(extension="", path="tcp://store:1542/main", user="dev", password="main-password")
        self.extra = dict(extension="Расширение", path=str(self.root/"ext"), user="dev2", password="ext-password")
        self.base = dict(name="Test", kind="file", connection=str(self.root/"file"))
        self.base["id"] = self.desk.post("/api/bases", dict(self.base, repositories=dict(
            main=self.main, extensions=[self.extra])))["id"]

    def edit(self, **changes):
        self.desk.post("/api/bases/edit", dict(self.base, repositories=changes))

    def secret(self, profile):
        with self.desk.db() as db:
            return config_repositories.password(db, self.base["id"], dict(profile, password="", clear_password=False))

    def test_passwords_roundtrip_and_clear(self):
        self.desk = Desk(self.root)
        state = self.desk.state()
        for row in (self.main, self.extra):
            self.assertNotIn(row["password"], json.dumps(state))
            self.assertNotIn(row["password"].encode(), self.desk.database.read_bytes())
        self.assertEqual(state["update_policies"]["base:"+self.base["id"]]["repo_path"], self.main["path"])
        self.assertEqual(state["extension_repositories"][self.base["id"]][0]["user"], "dev2")
        self.edit(main=dict(self.main, password=""), extensions=[dict(self.extra, password="")])
        for row in (self.main, self.extra):
            self.assertEqual(self.secret(row), row["password"])
            self.assertEqual(self.secret(dict(row, path="tcp://other/new")), "")
            self.assertEqual(self.secret(dict(row, user="other")), "")
        self.edit(main=dict(self.main, password="", clear_password=True),
                  extensions=[dict(self.extra, password="", clear_password=True)])
        for row in (self.main, self.extra):
            self.assertEqual(self.secret(row), "")
        self.edit(main=None, extensions=[])
        self.assertFalse(self.desk.state()["extension_repositories"])
        with self.desk.db() as db:
            self.assertNotIn("repo_path", update_policy.settings(db, "base", self.base["id"]))

    def test_changed_credentials_and_duplicates(self):
        with self.assertRaisesRegex(ValueError, "повторяется"):
            self.edit(main=None, extensions=[self.extra, dict(self.extra, extension="РАСШИРЕНИЕ")])
        self.assertEqual(self.secret(self.main), self.main["password"])
        changed = dict(self.main, path="tcp://another/repo", password="")
        renamed = dict(self.extra, extension="Иное", password="")
        self.edit(main=changed, extensions=[renamed])
        self.assertFalse(self.secret(changed))
        self.assertFalse(self.secret(renamed))
        with self.assertRaises(ValueError):
            self.edit(main=dict(self.main, path="tcp://user:password@host/repo"))
        with self.assertRaises(ValueError):
            self.edit(extensions=[dict(self.extra, extension="")])

    def test_check_uses_saved_password_and_releases_reservation(self):
        request = dict(base_id=self.base["id"], repository=dict(self.extra, password=""))
        def run(base, platform, args, folder, step, **kwargs):
            self.assertEqual(args[args.index("-Extension")+1], self.extra["extension"])
            self.assertEqual(args[args.index("/ConfigurationRepositoryP")+1], self.extra["password"])
            self.assertEqual(args[args.index("-NBegin")+1], "-1")
            with self.desk.db() as db, self.assertRaises(ValueError):
                self.desk.check_base_idle(db, self.base["id"])
            args[args.index("/ConfigurationRepositoryReport")+1].write_text("1")
        with patch("engine.designer", side_effect=run):
            self.assertTrue(self.desk.post("/api/repositories/check", request)["ok"])
        with patch("engine.designer", return_value=""), self.assertRaisesRegex(ValueError, "отчёт"):
            self.desk.post("/api/repositories/check", request)
        with patch("engine.designer", side_effect=TimeoutExpired("1C", 90)), self.assertRaisesRegex(ValueError, "90 секунд"):
            self.desk.post("/api/repositories/check", request)
        with self.desk.db() as db:
            self.desk.check_base_idle(db, self.base["id"])
        self.assertFalse(list(self.root.glob("repository-check-*")))

    def test_file_read_uses_selected_user_and_reports_failure(self):
        request = dict(base_id=self.base["id"], repository=self.main)
        with self.assertRaisesRegex(ValueError, "папку"):
            self.desk.post("/api/repositories/locks", request)
        request["repository"] = dict(self.main, directory=str(self.root))
        with patch("repository_locks.read", return_value=[]) as read:
            self.assertEqual(self.desk.post("/api/repositories/locks", request)["objects"], [])
            read.assert_called_once_with(str(self.root), self.main["user"])
        with self.assertRaisesRegex(ValueError, "открыть"):
            self.desk.post("/api/repositories/locks", request)
        (self.root/"1cv8ddb.1CD").write_bytes(b"corrupt")
        with self.assertRaisesRegex(ValueError, "формате"):
            self.desk.post("/api/repositories/locks", request)

    def test_only_active_users_current_locks_and_latest_names(self):
        root, child, other = (bytes([i])*16 for i in range(1, 4))
        def name(value):
            return len(value).to_bytes(2, "little") + value.encode("utf-16-le")
        class Sample:
            def records(self, table, *fields):
                return {"USERS": [(b"a", name("Иван"), b"\0"), (b"b", name("Пётр"), b"\0")],
                        "OBJECTS": [(root, b"\0", b"a", b""), (child, b"\1", b"a", bytes.fromhex("20260912153000")),
                                    (other, b"\1", b"b", b"")],
                        "HISTORY": [(root, b"1", bytes(16), name("Главная")), (child, b"3", root, name("Новое")),
                                    (child, b"2", root, name("Старое"))]}[table]
        objects = repository_locks.locks(Sample(), "иван")
        self.assertEqual(len(objects), 1)
        self.assertEqual(objects[0]["name"], "Главная.Новое")
        self.assertEqual(objects[0]["captured_at"], "2026-09-12T15:30:00")
        with self.assertRaisesRegex(ValueError, "Логин"):
            repository_locks.locks(Sample(), "нет")
