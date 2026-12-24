import json
import os
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch
from uuid import uuid4

import app
import com_bridge
import engine
import maintenance
import mcp_access
import mcp_server


class ComVersionTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.old = self.install("8.3.27.2074")
        self.new = self.install("8.3.27.1859")
        self.desk = app.Desk(self.root / "profile")
        self.desk.platforms = [self.old, self.new]
        self.desk.default = self.old
        self.card = dict(kind="server", connection=r"server\Training", name="Учебная")
        self.ident = self.desk.post("/api/bases", self.card)["id"]
        self.problem = ("Несоответствие версий клиента и сервера 1С:Предприятия\r\n"
                        "Различаются версии клиента и сервера (8.3.27.2074 — 8.3.27.1859), "
                        "клиентское приложение: COM-соединение.")
        self.mismatch = com_bridge.VersionMismatch(self.problem, "8.3.27.1859")
        self.metadata = dict(Name="Учебная", Version="1.0", Vendor="Test")

    def install(self, version):
        path = self.root / version / "bin" / "1cv8.exe"
        path.parent.mkdir(parents=True)
        path.touch()
        path.with_name("comcntr.dll").touch()
        return str(path)

    def base(self):
        with self.desk.db() as db:
            return dict(app.require(db, "bases", self.ident))

    def test_exact_server_build_from_message(self):
        client = "8.3.27.2074"
        for separator in ("-", "–", "—"):
            message = self.problem.replace("—", separator)
            self.assertEqual(com_bridge.required_version(message, client), "8.3.27.1859")
        message = "Версия клиента: 8.3.27.2074, версия сервера: 8.5.1.1343."
        self.assertEqual(com_bridge.required_version(message, client), "8.5.1.1343")
        self.assertIsNone(com_bridge.required_version(message, "8.3.27.1859"))
        self.assertIsNone(com_bridge.required_version(message.replace("8.5.1.1343", client), client))
        self.assertIsNone(com_bridge.required_version(message.replace("8.5.1.1343", "8.5.1"), client))

    @unittest.skipUnless(os.name == "nt", "Windows COM bridge")
    def test_check_retries_failed_login_then_reads_metadata_with_saved_platform(self):
        other = self.desk.post("/api/bases", dict(self.card, name="Другая", connection=r"server\Other"))["id"]
        job = self.desk.post("/api/jobs", dict(base_id=self.ident, action="check"))["id"]
        calls = []

        def worker(*args, **kwargs):
            payload = json.loads(kwargs["input"])
            calls.append((Path(payload["dll"]).parent.parent.name, payload["operation"]))
            if len(calls) == 1:
                reply = dict(status="connect", error=self.problem)
            else:
                self.assertEqual(self.base()["platform"], self.new)
                reply = dict(status="ok", value=True if payload["operation"] == "ping" else self.metadata)
            return SimpleNamespace(stdout=json.dumps(reply).encode(), returncode=0)

        with (patch("com_bridge._powershell", return_value="powershell"),
              patch("job_control.run", side_effect=worker), patch("engine.designer") as designer):
            self.desk.tick()
        designer.assert_not_called()
        self.assertEqual(calls, [("8.3.27.2074", "ping"), ("8.3.27.1859", "ping"), ("8.3.27.1859", "metadata")])
        report = self.desk.detail(job)
        self.assertEqual(report["job"]["status"], "success", report["job"]["message"])
        self.assertEqual(report["context"]["platform"], self.new)
        self.assertEqual(self.desk.default, self.old)
        with self.desk.db() as db:
            self.assertEqual(app.require(db, "bases", other)["platform"], "")

    @unittest.skipUnless(os.name == "nt", "Windows COM bridge")
    def test_only_matching_client_pair_during_connect_triggers_retry(self):
        base = self.base()
        platform = self.desk.base_platform(base)
        for status, message, error in [
                ("uncertain", self.problem, com_bridge.OutcomeUnknown),
                ("error", self.problem, com_bridge.OperationError),
                ("unavailable", self.problem, com_bridge.Unavailable),
                ("connect", "Неверный пароль (8.3.27.2074 - 8.3.27.1859)", com_bridge.Unavailable),
                ("connect", self.problem.replace("2074", "1234"), com_bridge.Unavailable)]:
            result = SimpleNamespace(stdout=json.dumps(dict(status=status, error=message)).encode())
            with (self.subTest(status=status, message=message), patch("com_bridge._powershell"),
                  patch("job_control.run", return_value=result) as worker, self.assertRaises(error)):
                com_bridge.call_for_base(base, platform, "write_extension")
            worker.assert_called_once()
            self.assertEqual(self.base()["platform"], "")

    def test_background_retry_is_bounded_and_keeps_refresh_interval(self):
        with self.desk.db() as db:
            db.execute("UPDATE bases SET platform=?", (self.old,))
            db.execute("INSERT INTO configuration_attempts VALUES (?,0,'previous failure')", (self.ident,))
        self.desk.platforms = [self.old]
        with (patch("engine.platforms", return_value=[self.old, self.new]),
              patch("com_bridge.call", side_effect=[self.mismatch,
                    com_bridge.VersionMismatch("Снова изменена версия", "8.3.27.2074")]) as call):
            self.assertTrue(self.desk.refresh_configuration())
            self.assertFalse(self.desk.refresh_configuration())
        self.assertEqual([c.args[0] for c in call.call_args_list], [self.old, self.new])
        self.assertEqual(self.base()["platform"], self.new)
        self.assertIn(self.new, self.desk.platforms)

    def test_missing_component_or_concurrent_edit_does_not_replace_setting(self):
        base = self.base()
        platform = self.desk.base_platform(base)
        dll = Path(self.new).with_name("comcntr.dll")
        dll.unlink()
        with (patch("engine.platforms", return_value=self.desk.platforms),
              patch("com_bridge.call", side_effect=self.mismatch) as call,
              self.assertRaisesRegex(com_bridge.Unavailable, "8.3.27.1859")):
            engine.background_configuration(base, platform)
        call.assert_called_once()
        self.assertEqual(self.base()["platform"], "")
        dll.touch()
        with self.desk.db() as db:
            db.execute("UPDATE bases SET platform=?", (self.old,))
        with (patch("com_bridge.call", side_effect=self.mismatch) as call,
              self.assertRaises(com_bridge.OperationError)):
            engine.background_configuration(base, platform)
        call.assert_called_once()
        self.assertEqual(self.base()["platform"], self.old)

    def test_mcp_mutation_retries_with_same_arguments_and_preserves_uncertain_outcome(self):
        token = self.desk.post("/api/mcp/tokens", dict(owner="Test", super_access=True))
        with self.desk.db() as db:
            access = mcp_access.lookup(db, mcp_access.token_digest(token["token"]))
        with (patch("com_bridge.call", side_effect=[self.mismatch, com_bridge.OutcomeUnknown("Потерян ответ")]) as call,
              self.assertRaises(com_bridge.OutcomeUnknown)):
            mcp_server.call_tool(self.desk, access, "write_catalog_item", dict(
                base_id=self.ident, catalog="Probe", item_id=str(uuid4()), fields={"Description": "test"}, confirm=True))
        self.assertEqual([c.args for c in call.call_args_list],
                         [(self.old, "mcp_write_catalog"), (self.new, "mcp_write_catalog")])
        self.assertEqual(call.call_args_list[0].kwargs, call.call_args_list[1].kwargs)
        self.assertEqual(self.base()["platform"], self.new)

    def test_cluster_and_following_steps_use_corrected_version(self):
        base = self.base()
        platform = self.desk.base_platform(base)
        access = dict(agent="server:1540", ras="", port=1541, user="", password="")
        with patch("com_bridge.call", side_effect=[self.mismatch, "Training", self.metadata]) as call:
            self.assertEqual(maintenance.registered_database(base, platform, access), "Training")
            self.assertEqual(engine.background_configuration(base, platform), self.metadata)
        self.assertEqual([c.args[0] for c in call.call_args_list], [self.old, self.new, self.new])
        self.assertEqual(engine.platform_login(base, platform, "DESIGNER")[0][0], self.new)
