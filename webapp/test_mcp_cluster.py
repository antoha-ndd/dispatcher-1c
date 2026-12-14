import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
from uuid import uuid4

from app import Desk
import mcp_access
import mcp_cluster as cluster
import mcp_server


class MCPClusterTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.desk = Desk(Path(directory.name))
        self.server = self.desk.post("/api/servers", dict(
            name="RAS", host="cluster.test", ras_port=1545))["id"]
        self.base = self.desk.post("/api/bases", dict(
            name="Main", kind="server", connection="cluster.test\\Main", server_id=self.server))["id"]
        self.other = self.desk.post("/api/bases", dict(
            name="Other", kind="server", connection="cluster.test\\Other", server_id=self.server))["id"]
        self.cluster, self.infobase, self.other_infobase, self.session, self.process = (
            str(uuid4()) for _ in range(5))
        self.admin = self.token(super_access=True)
        self.operator = self.token(tools=list(cluster.RIGHTS), grants={
            self.base: ["settings_read", "settings_write"]})

    def token(self, **args):
        issued = self.desk.post("/api/mcp/tokens", dict(owner="Test", **args))
        with self.desk.db() as db:
            return mcp_access.lookup(db, mcp_access.token_digest(issued["token"]))

    def rpc(self, token, method, **params):
        _, response = mcp_server.dispatch(self.desk, {}, dict(
            jsonrpc="2.0", id=1, method=method, params=params), token)
        return response["result"]

    def call(self, token, tool, *, error=False, **args):
        result = self.rpc(token, "tools/call", name=tool, arguments=args)
        self.assertEqual(bool(result.get("isError")), error, result)
        return result["content"][0]["text"] if error else json.loads(result["content"][0]["text"])

    def ras(self, platform, access, entity, action, *options, **kwargs):
        self.assertEqual(access["ras"], "cluster.test:1545")
        if (entity, action) == ("cluster", "list"):
            return [dict(cluster=self.cluster, port="1541"), dict(cluster=str(uuid4()), port="2541")]
        self.assertIn("--cluster=" + self.cluster, options)
        if (entity, action) == ("infobase", "summary"):
            self.assertEqual(options[0], "list")
            return [dict(infobase=self.infobase, name="Main"), dict(infobase=self.other_infobase, name="Other")]
        self.fail(f"Unexpected RAC operation {entity} {action}")

    def test_explicit_tools_confirmation_and_base_scope(self):
        legacy = self.token(grants={self.base: ["config_read"]})
        self.assertFalse(cluster.SPECS.keys() & {item["name"] for item in self.rpc(legacy, "tools/list")["tools"]})
        names = {item["name"] for item in self.rpc(self.operator, "tools/list")["tools"]}
        self.assertEqual(cluster.SPECS.keys() & names, cluster.RIGHTS.keys())
        with patch("maintenance.rac") as rac:
            self.call(self.operator, cluster.SESSIONS, base_id=self.other, error=True)
            self.call(self.operator, cluster.SCHEDULED, base_id=self.base, locked=True, error=True)
            self.call(self.operator, cluster.INFO, server_id=self.server, infobase_id=self.infobase, error=True)
            self.call(self.operator, cluster.INFOBASES, server_id=self.server, error=True)
            self.call(self.admin, cluster.AGENT, action="restart", name="Service", error=True)
            rac.assert_not_called()

    def test_locks_update_independent_fields_and_recheck(self):
        state = {"infobase": self.infobase, "sessions-deny": "off", "scheduled-jobs-deny": "off",
                 "denied-from": "2010-01-01T00:00:00", "denied-to": "2011-01-01T00:00:00"}
        updates = []

        def rac(platform, access, entity, action, *options, **kwargs):
            if entity == "infobase" and action in ("info", "update"):
                self.assertEqual(options[:2], ("--cluster=" + self.cluster, "--infobase=" + self.infobase))
                if action == "info":
                    return [dict(state)]
                update = dict(item[2:].split("=", 1) for item in options[2:])
                updates.append(update)
                state.update(update)
                return []
            return self.ras(platform, access, entity, action, *options, **kwargs)

        with patch("maintenance.rac", side_effect=rac):
            self.assertTrue(self.call(self.operator, cluster.SCHEDULED, base_id=self.base,
                                      locked=True, confirm=True)["changed"])
            self.assertFalse(self.call(self.operator, cluster.SCHEDULED, base_id=self.base,
                                       locked=True, confirm=True)["changed"])
            self.call(self.operator, cluster.SESSIONS_LOCK, base_id=self.base, locked=True,
                      message="Работы", confirm=True)
            self.call(self.operator, cluster.SESSIONS_LOCK, base_id=self.base, locked=False, confirm=True)
            self.call(self.operator, cluster.SCHEDULED, base_id=self.base, locked=False, confirm=True)
        self.assertEqual(updates, [
            {"scheduled-jobs-deny": "on"},
            {"sessions-deny": "on", "denied-from": cluster.ZERO_DATE, "denied-to": cluster.ZERO_DATE,
             "denied-message": "Работы"},
            {"sessions-deny": "off"},
            {"scheduled-jobs-deny": "off"},
        ])

    def test_session_must_belong_to_base_before_termination(self):
        rows = [dict(session=self.session, infobase=self.other_infobase, user="Bob")]
        terminated = []

        def rac(platform, access, entity, action, *options, **kwargs):
            if (entity, action) == ("session", "list"):
                self.assertIn("--infobase=" + self.infobase, options)
                return rows.copy()
            if (entity, action) == ("session", "terminate"):
                self.assertIn("--session=" + self.session, options)
                self.assertIn("--cluster=" + self.cluster, options)
                rows.clear()
                terminated.append(self.session)
                return []
            return self.ras(platform, access, entity, action, *options, **kwargs)

        with patch("maintenance.rac", side_effect=rac):
            args = dict(base_id=self.base, session_id=self.session, confirm=True)
            self.call(self.operator, cluster.TERMINATE, error=True, **args)
            self.assertEqual(terminated, [])
            rows[0]["infobase"] = self.infobase
            page = self.call(self.operator, cluster.SESSIONS, base_id=self.base, limit=1)
            self.assertEqual(page["sessions"][0]["session"], self.session)
            self.assertTrue(self.call(self.operator, cluster.TERMINATE, **args)["terminated"])
            self.assertEqual(terminated, [self.session])

    def test_cluster_listing_and_settings_hide_secrets(self):
        def rac(platform, access, entity, action, *options, **kwargs):
            if (entity, action) == ("infobase", "info"):
                selected = options[1].split("=")[1]
                return [{"infobase": selected, "name": "Main", "db-name": "db",
                         "permission-code": "secret", "db-pwd": "secret",
                         "external-session-manager-connection-string": "secret"}]
            return self.ras(platform, access, entity, action, *options, **kwargs)

        with patch("maintenance.rac", side_effect=rac):
            first = self.call(self.admin, cluster.INFOBASES, server_id=self.server, limit=1)
            self.assertEqual((first["total"], first["next_offset"]), (2, 1))
            second = self.call(self.admin, cluster.INFOBASES, server_id=self.server, offset=first["next_offset"])
            self.assertNotEqual(first["infobases"], second["infobases"])
            scoped = self.call(self.operator, cluster.INFO, base_id=self.base)
            global_info = self.call(self.admin, cluster.INFO, server_id=self.server, infobase_id=self.other_infobase)
        self.assertEqual(scoped["settings"], {"infobase": self.infobase, "name": "Main", "db-name": "db"})
        self.assertEqual(global_info["settings"]["infobase"], self.other_infobase)
        self.assertNotIn("secret", json.dumps(global_info))

    def test_working_process_list_info_and_shutdown(self):
        rows = [{"process": self.process, "is-enable": "yes", "pid": "1234"}]

        def rac(platform, access, entity, action, *options, **kwargs):
            if entity == "process":
                self.assertIn("--cluster=" + self.cluster, options)
                if action != "list":
                    self.assertIn("--process=" + self.process, options)
                if action == "turn-off":
                    rows[0]["is-enable"] = "no"
                    return []
                return [dict(row) for row in rows]
            return self.ras(platform, access, entity, action, *options, **kwargs)

        with patch("maintenance.rac", side_effect=rac):
            args = dict(server_id=self.server, process_id=self.process)
            listed = self.call(self.admin, cluster.PROCESSES, server_id=self.server)
            self.assertEqual(listed["processes"][0]["process"], self.process)
            self.assertEqual(self.call(self.admin, cluster.PROCESSES, **args)["process"]["pid"], "1234")
            self.assertTrue(self.call(self.admin, cluster.TURN_OFF, confirm=True, **args)["disabled"])

    def test_only_discovered_local_agent_services_can_be_managed(self):
        agent = "1C:Enterprise 8.3 Server Agent (x86-64)"
        discovered = [dict(name=agent, display_name=agent, state="Running")]
        with (patch.object(cluster, "agent_services", return_value=discovered),
              patch("mcp_os.manage_service", return_value={"state": 1}) as manage):
            service = self.call(self.admin, cluster.AGENT, action="list")["services"][0]
            self.assertEqual(service["name"], agent)
            self.call(self.admin, cluster.AGENT, action="stop", name="Spooler", confirm=True, error=True)
            manage.assert_not_called()
            current = self.call(self.admin, cluster.AGENT, action="stop", name=agent, confirm=True)["service"]
            self.assertEqual(current["state"], "Stopped")
            manage.assert_called_once_with({"services": {agent: cluster.mcp_os.SERVICE_ACTIONS}},
                                           agent, "stop", True, wait_for_state=True)

    def test_agent_restart_waits_for_stopped_and_running(self):
        agent = "1C:Enterprise 8.3 Server Agent (x86-64)"
        discovered = [dict(name=agent, display_name=agent, state="Running")]
        actions = []
        states = iter((4, 4, 3, 1, 1, 2, 4, 4))

        def scm(executable, command, name):
            self.assertEqual((executable, name), ("sc.exe", agent))
            if command == "query":
                return f"TYPE : 10 WIN32_OWN_PROCESS\r\nSTATE : {next(states)} CURRENT\r\n".encode()
            actions.append(command)
            return b""

        with (patch.object(cluster, "agent_services", return_value=discovered),
              patch("mcp_os.execute", side_effect=scm),
              patch("mcp_os.time.sleep")):
            result = self.call(self.admin, cluster.AGENT, action="restart", name=agent, confirm=True)
        self.assertEqual(actions, ["stop", "start"])
        self.assertEqual(result["service"]["state"], "Running")
