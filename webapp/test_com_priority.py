import json
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

import app
import com_bridge
import engine
import job_control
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

    def test_forced_session_guard_finishes_other_sessions_before_granting_its_connection(self):
        access = dict(agent="server:1540", ras="", port=1541, user="", password="")
        policy = dict(server_1c=access, session_mode="wait", session_wait=120,
                      session_message="Обслуживание", force_terminate_sessions=True)
        state = dict(ConnectDenied=False, SessionsDenied=False, ScheduledJobsDenied=False)
        first = dict(session=7, started="first")
        second = dict(session=9, started="second")
        with (patch.object(com_bridge, "call", side_effect=[dict(state=state, identity="demo"),
                                                          True, [first, second], True, True, [], True]) as call,
              patch("maintenance.time.sleep") as sleep):
            with maintenance.session_guard(self.base, self.platform, policy, self.root, lambda _: None) as active:
                token = call.call_args_list[1].kwargs["permission_code"]
                self.assertEqual(active["permission_code"], token)
                command, _ = engine.platform_login(active, self.platform, "DESIGNER")
                self.assertEqual(command[-2:], ["/UC", token])
                self.assertEqual(
                    [c.args[1] for c in call.call_args_list],
                    ["cluster_probe", "cluster_lock", "cluster_sessions", "cluster_terminate",
                     "cluster_terminate", "cluster_sessions"])
                self.assertEqual([c.kwargs["session"] for c in call.call_args_list[3:5]], [7, 9])
                self.assertTrue(all(c.kwargs["database"] == "Training" for c in call.call_args_list))
                sleep.assert_not_called()
            self.assertEqual(call.call_args.args[1], "cluster_restore")
        self.assertFalse((self.root / "session-recovery.json").exists())

    def test_forced_session_guard_does_not_update_when_ras_sessions_remain(self):
        access = dict(agent="server:1540", ras="localhost:1545", port=1541, user="", password="")
        policy = dict(server_1c=access, session_mode="platform", session_wait=0,
                      session_message="Обслуживание", force_terminate_sessions=True)
        previous = {"sessions-deny": "off", "scheduled-jobs-deny": "off",
                    "denied-to": "2021-12-01T22:00:00"}
        locked = {"sessions-deny": "on", "scheduled-jobs-deny": "on",
                  "denied-message": f"Обслуживание [Диспетчер {self.root.name}]"}
        session_id="aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa"
        sessions = [{"session":session_id,"app-id":"Designer","host":"server"}]
        with (patch.object(com_bridge, "call", side_effect=com_bridge.Unavailable("без COM")),
              patch.object(maintenance, "cluster_target", return_value=("--cluster=1", "--infobase=2")),
              patch.object(maintenance, "rac", side_effect=[
                  [previous], [], [locked], sessions, [], sessions, [], [], sessions, [locked], [], [previous]]) as rac,
              patch("maintenance.time.monotonic", side_effect=[10, 10, 25, 25, 40])):
            with self.assertRaisesRegex(ValueError, "Осталось: 1.*Designer server"):
                with maintenance.session_guard(self.base, self.platform, policy, self.root, lambda _: None):
                    self.fail("An active session must block the update")
        self.assertIn("--infobase=2", rac.call_args_list[3].args)
        self.assertIn("--session="+session_id, rac.call_args_list[4].args)
        self.assertEqual(rac.call_args_list[6].args[3],"interrupt-current-server-call")
        self.assertIn("--denied-to=2099-12-31T23:59:59", rac.call_args_list[1].args)
        self.assertIn("--sessions-deny=off", rac.call_args_list[-2].args)
        self.assertIn("--denied-to=2021-12-01T22:00:00", rac.call_args_list[-2].args)
        self.assertEqual(rac.call_args_list[-2].kwargs["base"], self.base)
        self.assertFalse((self.root / "session-recovery.json").exists())

    def test_force_prefers_ras_and_interrupts_only_remaining_session_before_retry(self):
        access=dict(agent="server:1540",ras="",port=1541,user="",password="")
        policy=dict(server_1c=access,session_mode="platform",session_wait=0,
                    session_message="Обслуживание",force_terminate_sessions=True)
        previous={"sessions-deny":"off","scheduled-jobs-deny":"off"}
        locked={"sessions-deny":"on","scheduled-jobs-deny":"on",
                "denied-message":f"Обслуживание [Диспетчер {self.root.name}]"}
        first={"session":"aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa"}
        stubborn={"session":"bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb"}
        with (patch.object(com_bridge,"call") as com,
              patch.object(maintenance,"cluster_target",return_value=("--cluster=1","--infobase=2")),
              patch.object(maintenance,"rac",side_effect=[
                  [previous],[],[locked],[first,stubborn],[],[],[stubborn],[],[],[],[locked],[],[previous]]) as rac,
              patch("maintenance.time.monotonic",side_effect=[0,0,15,15])):
            with maintenance.session_guard(self.base,self.platform,policy,self.root,lambda _:None,block_only=True) as active:
                self.assertEqual(rac.call_count,3)
                self.assertTrue(active["permission_code"])
                with maintenance.session_guard(active,self.platform,policy,self.root,lambda _:None):
                    self.assertEqual(rac.call_args.args[2:4],("session","list"))
                self.assertTrue((self.root/"session-recovery.json").is_file())
        com.assert_not_called()
        calls=[(call.args[3],call.args[5]) for call in rac.call_args_list if call.args[2]=="session" and call.args[3]!="list"]
        self.assertEqual(calls,[
            ("terminate","--session="+first["session"]),
            ("terminate","--session="+stubborn["session"]),
            ("interrupt-current-server-call","--session="+stubborn["session"]),
            ("terminate","--session="+stubborn["session"]),
        ])
        self.assertEqual(rac.call_args_list[0].args[1]["ras"],"server:1545")
        self.assertFalse((self.root/"session-recovery.json").exists())

    def test_ras_rejects_a_session_from_another_infobase(self):
        wanted="aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa"
        foreign="bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb"
        with patch.object(maintenance,"rac",return_value=[{"session":wanted,"infobase":foreign}]):
            with self.assertRaisesRegex(ValueError,"сеанс другой базы"):
                maintenance._ras_session_rows(self.platform,{},"--cluster=1","--infobase="+wanted)

    def test_uncertain_com_lock_is_released_without_starting_the_operation(self):
        access=dict(agent="server:1540",ras="",port=1541,user="",password="")
        policy=dict(server_1c=access,session_mode="platform",session_message="Обслуживание")
        state=dict(ConnectDenied=False,SessionsDenied=False,ScheduledJobsDenied=False)
        unknown=com_bridge.OutcomeUnknown("Ответ потерян")
        with (patch.object(com_bridge,"call",side_effect=[dict(state=state,identity="demo"),unknown,
                    com_bridge.Unavailable("Кластер временно недоступен"),True]) as call,
              patch("maintenance.time.sleep") as wait):
            with self.assertRaisesRegex(com_bridge.OutcomeUnknown,"Ответ потерян"):
                with maintenance.session_guard(self.base,self.platform,policy,self.root,lambda _:None,block_only=True):
                    self.fail("Операция запущена без подтверждённой блокировки")
        self.assertEqual([item.args[1] for item in call.call_args_list],
                         ["cluster_probe","cluster_lock","cluster_restore","cluster_restore"])
        wait.assert_called_once()
        self.assertFalse((self.root/"session-recovery.json").exists())

    def test_force_stop_during_cluster_lock_restores_sessions_before_returning(self):
        access=dict(agent="server:1540",ras="",port=1541,user="",password="")
        policy=dict(server_1c=access,session_mode="platform",session_message="Обслуживание")
        previous=dict(ConnectDenied=False,SessionsDenied=False,ScheduledJobsDenied=True)
        stop=job_control.StopRequest()

        def lock_or_restore(platform, operation, **params):
            if operation=="cluster_probe":
                return dict(state=previous,identity="demo")
            self.assertIsNone(job_control.current.get())
            if operation=="cluster_lock":
                stop.requested.set()
            else:
                self.assertEqual(operation,"cluster_restore")
                self.assertEqual(params["previous"],dict(previous,PermissionCode=""))
                self.assertTrue(stop.requested.is_set())
            return True

        token=job_control.current.set(stop)
        try:
            with patch.object(com_bridge,"call",side_effect=lock_or_restore) as call:
                with self.assertRaises(job_control.Interrupted):
                    with maintenance.session_guard(self.base,self.platform,policy,self.root,lambda _:None,block_only=True):
                        self.fail("An operation cancelled during locking must not start")
            self.assertEqual([entry.args[1] for entry in call.call_args_list],
                             ["cluster_probe","cluster_lock","cluster_restore"])
        finally:
            job_control.current.reset(token)
        self.assertFalse((self.root/"session-recovery.json").exists())

    def test_force_stop_during_ras_lock_restores_the_original_flags(self):
        access=dict(agent="server:1540",ras="localhost:1545",port=1541,user="",password="")
        policy=dict(server_1c=access,session_mode="terminate",session_message="Обслуживание")
        previous={"sessions-deny":"off","scheduled-jobs-deny":"on"}
        state=previous.copy()
        stop=job_control.StopRequest()

        def lock_or_restore(platform, profile, entity, action, *options, **kwargs):
            self.assertEqual(entity,"infobase")
            if action=="info":
                return [state.copy()]
            self.assertEqual(action,"update")
            self.assertIsNone(job_control.current.get())
            state.update(option[2:].split("=",1) for option in options[2:])
            if state["sessions-deny"]=="on":
                stop.requested.set()
            return []

        token=job_control.current.set(stop)
        try:
            with (patch.object(maintenance,"cluster_target",return_value=("--cluster=1","--infobase=2")),
                  patch.object(maintenance,"rac",side_effect=lock_or_restore)):
                with self.assertRaises(job_control.Interrupted):
                    with maintenance.session_guard(self.base,self.platform,policy,self.root,lambda _:None,block_only=True):
                        self.fail("An operation cancelled during locking must not start")
        finally:
            job_control.current.reset(token)
        self.assertEqual({key:state[key] for key in previous},previous)
        self.assertFalse((self.root/"session-recovery.json").exists())

    def test_ras_preserves_consecutive_empty_lock_fields(self):
        Path(self.platform).with_name("rac.exe").touch()
        access = dict(ras="localhost:1545", user="", password="")
        output = (b"sessions-deny   : off\r\ndenied-from     : \r\n"
                  b"denied-message : \r\ndenied-to       : \r\npermission-code : \r\n")
        with patch("maintenance.subprocess.run", return_value=SimpleNamespace(returncode=0, stdout=output)):
            self.assertEqual(maintenance.rac(self.platform, access, "infobase", "info"), [
                {"sessions-deny": "off", "denied-from": "", "denied-message": "", "denied-to": "", "permission-code": ""}])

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
