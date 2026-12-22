"""End-to-end permission checks against real Desk storage and JSON-RPC dispatch."""
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from app import Desk
import mcp_access
import mcp_cluster
import mcp_designer
import mcp_groups
import mcp_os
import mcp_server


class GroupTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.desk = Desk(self.root)
        self.a, self.b = [self.desk.post("/api/bases", dict(
            name=n, kind="file", connection=str(self.root/n)))["id"] for n in ("A","B")]
        self.file = self.root / "mcp-os.json"
        self.file.write_text(json.dumps({"profiles": {
            "monitor": {"services": {"Example": ["status"]}, "roots": {"docs": {"rights": ["read"]}}},
            "operator": {"services": {"Example": ["status","restart"]}},
            "full": {"allow_any_program": True, "diagnostics": True, "process_list": True,
                     "commands": ["identity"], "services": {"Example": list(mcp_os.SERVICE_ACTIONS)},
                     "roots": {"docs": {"rights": list(mcp_os.OS_RIGHTS), "run_scripts": True}}}
        }}), encoding="utf-8")

    def issue(self, permissions, **extra):
        result = self.desk.post("/api/mcp/tokens", dict(owner="Test", permissions=permissions, **extra))
        with self.desk.db() as db:
            return mcp_access.lookup(db, mcp_access.token_digest(result["token"]))

    def rpc(self, token, tool=None, **args):
        method = "tools/list" if tool is None else "tools/call"
        _, data = mcp_server.dispatch(self.desk, {}, dict(jsonrpc="2.0", id=1, method=method,
            params={} if tool is None else dict(name=tool, arguments=args)), token)
        if tool is None:
            return {t["name"]:t for t in data["result"]["tools"]}
        return data["result"]

    def denied(self, token, tool, **args):
        self.assertTrue(self.rpc(token, tool, **args).get("isError"), tool)
        with self.desk.db() as db:
            self.assertEqual(mcp_access.snapshot(db)["events"][0]["status"], "denied", tool)

    def test_coverage_and_each_grant_in_isolation(self):
        inventory = mcp_server.TOOLS.keys() | mcp_designer.TOOLS.keys() | mcp_os.SPECS.keys()
        self.assertEqual(set(mcp_groups.MEMBERSHIP), inventory)
        self.assertEqual(len({g["key"] for g in mcp_groups.GROUPS}), len(mcp_groups.GROUPS))
        self.assertEqual(sum(map(len, mcp_groups.RULES.values())), len(inventory)+len(mcp_groups.SERVICES)+1)
        server = self.desk.post("/api/servers",dict(name="RAS",host="cluster.test"))["id"]
        base = self.desk.post("/api/bases",dict(kind="server",name="Server",connection=r"cluster.test\Main",
                                                  server_id=server))["id"]
        for (scope, key), names in mcp_groups.RULES.items():
            with self.subTest(key=key):
                options = {"os_profile":"full"} if scope=="windows" else {}
                token = self.issue({scope:{base:[key]} if scope=="bases" else [key]}, **options)
                self.assertEqual(set(self.rpc(token)), set(names))
                details = mcp_server.token_details(self.desk, token["id"])
                self.assertEqual(set(details["common"] + details["bases"].get(base, [])), set(names))
                self.assertFalse(details["unavailable"])

    def test_different_functions_same_legacy_right_do_not_leak_between_bases(self):
        token = self.issue(dict(bases={self.a:["metadata.read","cards.read","operations.read"],
                                       self.b:["roles.read","jobs.read","users.write"]}))
        self.assertEqual([x["id"] for x in json.loads(self.rpc(token, "list_infobases")["content"][0]["text"])["infobases"]], [self.a])
        details = mcp_server.token_details(self.desk, token["id"])
        self.assertNotIn("metadata_read_object", details["bases"][self.b])
        self.assertNotIn("role_read", details["bases"][self.a])
        self.denied(token,"describe_infobase",base_id=self.b)
        self.denied(token,"role_list",base_id=self.a)
        self.denied(token,"list_infobase_users",base_id=self.b)
        self.denied(token,"get_infobase_settings",base_id=self.a)
        job = self.desk.post("/api/jobs", dict(base_id=self.b,action="check"))["id"]
        self.denied(token,"get_operation_status",job_id=job)
        self.denied(token,"list_infobase_operations",base_id=self.b)
        self.denied(token,"get_operation_script_log",job_id=job,stage="before")

    def test_write_and_bulk_guard_and_revocation(self):
        token = self.issue(dict(bases={self.a:["operations.write"],self.b:["jobs.write"]}))
        self.denied(token,"queue_infobase_batch",base_ids=[self.a,self.b],action="check",confirm=True)
        self.denied(token,"queue_infobase_operation",base_id=self.b,action="check",confirm=True)
        self.assertFalse(self.desk.state()["jobs"])
        self.assertFalse(self.rpc(token,"queue_infobase_operation",base_id=self.a,action="check",confirm=True).get("isError"))
        self.denied(token,"list_infobase_operations",base_id=self.a)
        with self.desk.db() as db:
            mcp_access.revoke(db, token["id"])
        self.denied(token,"queue_infobase_operation",base_id=self.a,action="check",confirm=True)

    def test_service_action_read_and_write_and_changed_profile(self):
        for mode, actions in (("read",["status"]),("write",["restart"])):
            token = self.issue(dict(windows=["services."+mode],common=["agent."+mode]),os_profile="operator")
            specs = self.rpc(token)
            self.assertEqual(specs["os_service"]["inputSchema"]["properties"]["action"]["enum"], actions)
            self.assertEqual(specs[mcp_cluster.AGENT]["annotations"]["readOnlyHint"], mode=="read")
            if mode=="read":
                self.denied(token,"os_service",action="restart",name="Example",confirm=True)
                self.denied(token,mcp_cluster.AGENT,action="stop",confirm=True)
                with patch("mcp_cluster.agent_call",return_value={"items":[]}) as call:
                    self.rpc(token,mcp_cluster.AGENT,action="list")
                    call.assert_called_once()
            else:
                self.assertIn("action",specs["os_service"]["inputSchema"]["required"])
                self.denied(token,"os_service")
                self.denied(token,mcp_cluster.AGENT,action="list")
        self.assertNotIn("enum",mcp_os.SPECS["os_service"][2]["action"])
        self.file.write_text('{"profiles":{}}',encoding="utf-8")
        self.assertNotIn("os_service",self.rpc(token))

    def test_global_retained_after_card_removal(self):
        token = self.issue(dict(common=["techlog.read","cluster.read"],bases={self.a:["rag.read"]}))
        with self.desk.db() as db:
            mcp_access.remove_base_grants(db,self.a,mcp_server.DISPATCHER_GLOBAL_TOOLS)
            token = mcp_access.lookup(db,token["digest"])
        self.assertEqual(token["permissions"]["bases"],{})
        self.assertNotIn("rag_status",self.rpc(token))
        self.denied(token,"rag_status",base_id=self.a)
        self.denied(token,"techlog_start",base_id=self.a,confirm=True)
        self.denied(token,"turn_off_cluster_working_process",confirm=True)
        with patch.object(self.desk.techlog,"call",return_value={"items":[]}) as call:
            self.rpc(token,"techlog_status")
            call.assert_called_once()

    def test_cluster_settings_by_card_and_by_server_are_independent(self):
        server = self.desk.post("/api/servers",dict(name="RAS",host="cluster.test"))["id"]
        base = self.desk.post("/api/bases",dict(kind="server",name="Server",connection=r"cluster.test\Main",
                                                  server_id=server))["id"]
        local = self.issue(dict(bases={base:["sessions.read"]}))
        global_reader = self.issue(dict(common=["cluster.read"],bases={base:["settings.read"]}))
        args = dict(server_id=server,infobase_id="abcdef")
        with patch("mcp_cluster.cluster_call", return_value={}) as cluster, patch("mcp_cluster.base_call", return_value={}) as card:
            self.denied(local, mcp_cluster.INFO, **args)
            self.denied(global_reader, mcp_cluster.INFO, base_id=base)
            self.assertNotIn(mcp_cluster.INFO,mcp_server.token_details(self.desk,global_reader["id"])["bases"][base])
            self.rpc(local,mcp_cluster.INFO,base_id=base)
            self.rpc(global_reader,mcp_cluster.INFO,**args)
            card.assert_called_once()
            cluster.assert_called_once()

    def test_profile_is_an_upper_bound(self):
        token = self.issue(dict(windows=["diagnostics.read","services.read","files.read"]),os_profile="full")
        info = json.loads(self.rpc(token,"os_capabilities")["content"][0]["text"])
        self.assertEqual(info, dict(roots={"docs":["read"]}, services={"Example":["status"]},
                                    allow_any_program=False,commands=[],script_roots=[]))
        self.denied(token,"os_upload_chunk")
        self.denied(token,"os_program_start")
        self.denied(token,"os_script_save")

    def test_invalid_requests(self):
        for permissions, options in [
            ({},{}), (None,{}), ({"bogus":[]},{}), ({"bases":{self.a:["sessions.read"]}},{}),
            ({"common":["roles.write"]},{}), ({"common":["agent.read"]},{"super_access":True}),
            ({"common":["agent.read"]},{"tools":[]}), ({"common":["agent.read"]},{"grants":{}}),
            ({"bases":{"missing":["data.read"]}},{}), ({"windows":["services.read"]},{}),
            ({"windows":["services.write"]},{"os_profile":"monitor"}),
            ({"windows":["files.write"]},{"os_profile":"monitor"}),
            ({"windows":["program.write"]},{"os_profile":"monitor"}),
            ({"common":[{}]},{}), ({"common":["registry.read","registry.read"]},{})
        ]:
            with self.subTest(permissions=permissions), self.assertRaises(ValueError):
                self.issue(permissions,**options)
