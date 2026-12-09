import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import app
import com_bridge
import engine
import maintenance


class ComPriorityTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory(prefix="dispatcher-com-policy-")
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.base = dict(kind="server", connection=r"server\Training", name="Учебная база", user="", secret=b"")
        self.platform = str(self.root / "8.5.1.1343" / "bin" / "1cv8.exe")
        Path(self.platform).parent.mkdir(parents=True)
        Path(self.platform).touch()
        self.metadata = dict(Name="БухгалтерияПредприятия", Version="3.0.175.19", Vendor='Фирма "1С"')

    def test_download_metadata_prioritizes_com_and_mapped_catalog_name(self):
        desk = app.Desk(self.root / "profile")
        base_id = desk.post("/api/bases", self.base)["id"]
        policy = dict(search_online=True, its_login="", its_password="",
                      its_branch="current", download_dir="")
        with (patch.object(com_bridge, "call", return_value=self.metadata) as connector,
              patch.object(engine, "designer") as designer,
              patch("releases.download", return_value=[]) as download):
            status, _ = desk.download_releases("download_updates", {**self.base, "id": base_id}, self.platform, self.root, policy)
        self.assertEqual(status, "success")
        self.assertEqual(connector.call_args.args[1], "metadata")
        self.assertEqual(download.call_args.args[0]["product"], "Accounting")
        self.assertEqual(download.call_args.args[0]["version"], self.metadata["Version"])
        self.assertEqual(desk.state()["bases"][0]["config_version"], self.metadata["Version"])
        designer.assert_not_called()

    def test_applied_metadata_falls_back_to_native_when_com_is_unavailable(self):
        with (patch.object(com_bridge, "call", side_effect=com_bridge.Unavailable("без COM")),
              patch.object(engine, "configuration_difference", return_value=False) as difference,
              patch.object(engine, "configuration_from_files", return_value=self.metadata) as metadata):
            result = engine.applied_configuration(self.base, self.platform, self.root, "version")
        self.assertEqual(result, self.metadata)
        difference.assert_called_once()
        metadata.assert_called_once()

    def test_positive_com_pending_flag_skips_designer(self):
        with (patch.object(com_bridge, "call", return_value=True),
              patch.object(engine, "configuration_difference") as compare):
            self.assertTrue(engine.pending_changes(self.base, self.platform, self.root, "pending"))
        compare.assert_not_called()

    def test_native_extension_write_runs_only_if_com_refuses_before_modification(self):
        path = self.root / "EF_Test.cfe"
        path.write_bytes(b"package")
        with (patch.object(com_bridge, "call", side_effect=com_bridge.Unavailable("подтверждение")),
              patch.object(engine, "designer") as designer):
            maintenance.extension_update(self.base, self.platform, self.root, path, "EF_Test", "update")
        self.assertEqual([call.args[2][0] for call in designer.call_args_list],
                         ["/LoadCfg", "/CheckCanApplyConfigurationExtensions", "/UpdateDBCfg"])

        with (patch.object(com_bridge, "call", side_effect=com_bridge.OutcomeUnknown("оборвалось")),
              patch.object(engine, "designer") as designer):
            with self.assertRaises(com_bridge.OutcomeUnknown):
                maintenance.extension_update(self.base, self.platform, self.root, path, "EF_Test", "update")
        designer.assert_not_called()

    def test_com_cluster_restore_keeps_the_saved_backend_after_interruption(self):
        recovery = self.root / "session-recovery.json"
        access = dict(ras="ras:1545", user="", password="", agent="server:1540", port=1541)
        state = dict(ConnectDenied=False, SessionsDenied=False, ScheduledJobsDenied=False)
        saved = dict(transport="com", endpoint="tcp://server:1540", cluster_port=1541,
                     database="Training", identity="sql/Training", message="block", previous=state)
        recovery.write_text(json.dumps(saved), encoding="utf-8")
        with (patch.object(com_bridge, "call", return_value=True) as connector,
              patch.object(maintenance, "restore_ras") as ras):
            maintenance.restore_sessions(self.base, self.platform, access, recovery)
        self.assertFalse(recovery.exists())
        self.assertEqual(connector.call_args.args[1], "cluster_restore")
        ras.assert_not_called()

    def test_cluster_connection_checks_saved_agent_and_ras_separately(self):
        desk=app.Desk(self.root/"profile")
        profile=desk.post("/api/servers",dict(name="Cluster",host="server",cluster_port=1641,
            agent_port=1640,ras_port=1645,cluster_user="fixture",cluster_password="test-cluster-password"))["id"]
        with (patch.object(com_bridge,"call",side_effect=com_bridge.Unavailable("COM недоступен")) as connector,
              patch.object(maintenance,"rac",side_effect=[
                  [{"cluster":"other","port":"1541"},{"cluster":"selected","port":"1641"}], [],
              ]) as ras):
            checks=desk.post("/api/servers/check",dict(id=profile))["checks"]
        self.assertEqual([(check["method"],check["ok"]) for check in checks],[("Агент 1С (COM)",False),("RAS",True)])
        self.assertEqual(connector.call_args.args[1],"cluster_connection")
        self.assertEqual(connector.call_args.kwargs["endpoint"],"tcp://server:1640")
        self.assertEqual(connector.call_args.kwargs["agent_password"],"test-cluster-password")
        self.assertEqual(ras.call_args.args[2:],("infobase","summary","list","--cluster=selected"))
        self.assertNotIn("test-cluster-password",str(checks))

        with patch.object(maintenance,"check_cluster_connection",return_value=[]) as verify:
            desk.post("/api/servers/check",dict(id=profile,settings={
                "host":"other-server","cluster_port":1641,"agent_port":1640,"cluster_user":"fixture",
            }))
        self.assertEqual(verify.call_args.args[1]["agent"],"other-server:1640")
        self.assertEqual(verify.call_args.args[1]["password"],"")
        self.assertEqual(desk.state()["servers"][0]["host"],"server")
