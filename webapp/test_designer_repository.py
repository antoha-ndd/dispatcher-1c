import json
from pathlib import Path
from subprocess import TimeoutExpired
import tempfile
import unittest
from unittest.mock import patch
from xml.etree import ElementTree as ET

from app import Desk
import designer_repository as repository
import mcp_access
import mcp_server


class RepositoryToolsTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.desk = Desk(self.root)
        self.main = dict(path="tcp://store:1542/main", user="dev", password="main-password")
        self.extra = dict(extension="Расширение", path=str(self.root / "patch"), user="dev2",
                          password="extension-password")
        self.base = self.desk.post("/api/bases", dict(name="Test", kind="file", connection=str(self.root / "db"),
                                   repositories=dict(main=self.main, extensions=[self.extra])))["id"]
        self.token = self.issue(list(repository.TOOLS), ["config_read", "config_write"])

    def issue(self, tools, grants):
        response = self.desk.post("/api/mcp/tokens", dict(owner="Tests", tools=tools, grants={self.base: grants}))
        with self.desk.db() as db:
            return mcp_access.lookup(db, mcp_access.token_digest(response["token"]))

    def call(self, operation, *, error=False, token=None, **args):
        name = "repository_" + operation
        args.setdefault("base_id", self.base)
        if name in repository.WRITE_TOOLS:
            args.setdefault("confirm", True)
        status, response = mcp_server.dispatch(self.desk, {}, dict(jsonrpc="2.0", id=1, method="tools/call",
                                              params=dict(name=name, arguments=args)), token or self.token)
        self.assertEqual(status, 200)
        text = response["result"]["content"][0]["text"]
        self.assertNotIn(self.main["password"], text)
        self.assertNotIn(self.extra["password"], text)
        self.assertEqual(bool(response["result"].get("isError")), error, text)
        with self.desk.db() as db:
            self.desk.check_base_idle(db, self.base)
        return text if error else json.loads(text)

    def test_explicit_scope_confirm_and_input_guards(self):
        reader = self.issue(list(repository.READ_TOOLS), ["config_read"])
        with patch("engine.designer") as run:
            self.call("connect", token=reader, error=True)
            self.call("disconnect", confirm=False, error=True)
            self.call("disconnect", extension="Неизвестно", error=True)
            self.call("connect", path="tcp://other:1542/config", error=True)
            self.call("lock", objects=[], error=True)
            self.call("lock", objects=["*"], error=True)
            self.call("lock", objects=["Catalog.Test", "Справочник.Test"], error=True)
            self.call("lock", objects=["Configuration.Wrong"], error=True)
            self.call("commit", objects=["Role.Test"], comment="/LoadCfg", error=True)
            self.call("commit", objects=["Role.Test"], comment="OK", label_comment="x", error=True)
            self.call("set_label", revision=-1, label="test", error=True)
            self.call("set_label", revision=2, label="-force", error=True)
            run.assert_not_called()

    def test_saved_extension_and_exact_scope(self):
        def capture(base, platform, args, folder, step, **kw):
            self.assertEqual(args[args.index("-Extension")+1], "Расширение")
            self.assertEqual(args[args.index("/ConfigurationRepositoryP")+1], self.extra["password"])
            self.assertNotIn("-force", args)
            objects = ET.parse(args[args.index("-Objects")+1]).getroot()
            self.assertEqual(objects.tag, "{http://v8.1c.ru/8.3/config/objects}Objects")
            self.assertEqual(list(objects)[0].attrib, dict(includeChildObjects="false"))
            self.assertEqual(list(objects)[1].attrib, dict(fullName="Catalog.Товары.Form.Элемент",
                                                           includeChildObjects="false"))
            return "OK " + self.extra["password"]
        with patch("engine.designer", side_effect=capture):
            self.call("unlock", extension="расширение", objects=["Конфигурация", "Справочник.Товары.Форма.Элемент"])
        with patch("engine.designer", return_value="Объекты, отсутствующие в обеих конфигурациях:\nRole.Тест"):
            message = self.call("lock", objects=["Role.Тест", "Configuration"], error=True)
            self.assertIn("частичная", message)

    def test_backup_before_replace_and_discard(self):
        def save(base, platform, args, folder, step, **kw):
            if "/DumpCfg" in args:
                args[1].write_bytes(b"CF")
            return "OK"
        with patch("engine.designer", side_effect=save) as run:
            response = self.call("connect", replace_configuration=True)
            self.assertIn("-forceReplaceCfg", run.call_args.args[2])
            self.assertEqual((self.root / "mcp-designer" / self.base / "0" / response["backup"]).read_bytes(), b"CF")
            response = self.call("unlock", extension="Расширение", objects=["Configuration"], discard_changes=True)
            self.assertIn("-force", run.call_args.args[2])
            self.assertTrue(response["backup"].endswith(".cfe"))
        with patch("engine.designer", return_value="") as run:
            self.call("connect", replace_configuration=True, error=True)
            self.assertEqual(run.call_count, 1)

    def test_repo_locks_and_timeout(self):
        self.assertIn("папку", self.call("locks", error=True))
        with patch("repository_locks.read", return_value=[dict(name=i) for i in ("A", "B", "C")]) as read:
            value = self.call("locks", extension="Расширение", offset=1, limit=1)
            self.assertEqual(value["items"], [dict(name="B")])
            read.assert_called_once_with(self.extra["path"], self.extra["user"])
        with patch("engine.designer", side_effect=TimeoutExpired(self.main["password"], 1)):
            self.assertIn("перед повтором", self.call("disconnect", error=True))

    def test_verified_commit_and_label(self):
        history = iter([(4, ""), (5, ""), (5, "Релиз")])
        def batch(base, platform, argv, folder, step, **kw):
            if "/ConfigurationRepositoryReport" in argv:
                number, label = next(history)
                path = argv[argv.index("/ConfigurationRepositoryReport")+1]
                path.write_text(f"Версия:\t{number}\nПользователь:\tdev\nМетка:\t{label}\n"
                                "Комментарий метки:\nМетка версии\nКомментарий:\nПравка\n\n\tИзменены\t1",
                                encoding="utf-8-sig")
            elif "/ConfigurationRepositoryCommit" in argv:
                self.assertIn("-keepLocked", argv)
                self.assertEqual(argv[argv.index("-comment")+1], "Правка")
            else:
                self.assertIn("/ConfigurationRepositorySetLabel", argv)
                self.assertEqual(argv[argv.index("-v")+1], "5")
            return "OK"
        with patch("engine.designer", side_effect=batch):
            result = self.call("commit", objects=["Role.Проба"], comment="Правка", keep_locked=True,
                               label="Релиз", label_comment="Метка версии")
        self.assertTrue(result["label_verified"])
        self.assertEqual(result["revision"], 5)

    def test_no_blind_label_after_noop_competing_commit_or_missing_report(self):
        before = dict(revision=4, user="dev", comment="Правка", label="")
        for after in (before, dict(before, revision=6), dict(before, revision=5, user="Иной"),
                      dict(before, revision=5, comment="Чужой"), ValueError("Ошибка")):
            with self.subTest(after=after), patch.object(repository.Repository, "version", side_effect=[before, after]), \
                    patch("engine.designer", return_value="OK") as run:
                text = self.call("commit", objects=["Role.Проба"], comment="Правка", label="Релиз", error=True)
                self.assertTrue(json.loads(text)["commit_command_succeeded"])
                self.assertEqual(run.call_count, 1)
