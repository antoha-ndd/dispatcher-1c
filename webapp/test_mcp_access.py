import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
from uuid import uuid4

from app import Desk
import mcp_access
import mcp_designer
import mcp_os
import mcp_server


class MCPAccessTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.desk = Desk(self.root / "profile")
        self.alpha, self.beta = (
            self.desk.post("/api/bases", dict(name=name, kind="file", connection=str(self.root / name)))["id"]
            for name in ("Alpha", "Beta")
        )

    def access(self, issued):
        with self.desk.db() as db:
            return mcp_access.lookup(db, mcp_access.token_digest(issued["token"]))

    def rpc(self, access, method, **params):
        status, response = mcp_server.dispatch(self.desk, {}, dict(jsonrpc="2.0", id=1, method=method,
                                                                  params=params), access)
        self.assertEqual(status, 200)
        return response["result"]

    def tool_names(self, access):
        return {item["name"] for item in self.rpc(access, "tools/list")["tools"]}

    def dispatcher_token(self, tools, grants=None):
        return self.access(self.desk.post("/api/mcp/tokens", dict(owner="Operator", tools=tools, grants=grants or {})))

    def call_dispatcher(self, token, tool_name, *, denied=False, **arguments):
        result = self.rpc(token, "tools/call", name=tool_name, arguments=arguments)
        if denied:
            self.assertTrue(result.get("isError"), result)
            return result["content"][0]["text"]
        self.assertFalse(result.get("isError"), result)
        return json.loads(result["content"][0]["text"])

    def test_extension_tools_group_and_grants_are_independent(self):
        names = ("list_infobase_extensions", "check_infobase_extension_applicability",
                 "set_infobase_extensions_active")
        catalog = {item["name"]: item for item in mcp_server.tool_catalog(include_super_only=False)}
        self.assertEqual([catalog[name]["group"] for name in names], ["extensions"] * 3)
        self.assertEqual([catalog[name]["base_rights"] for name in names],
                         [[["config_read"]], [["config_read"]], [["config_write"]]])
        reader = self.dispatcher_token([names[1]], {self.alpha: ["config_read"], self.beta: ["data_read"]})
        self.assertEqual(self.tool_names(reader), {names[1]})
        message = self.call_dispatcher(reader, names[1], denied=True, base_id=self.beta, name="Probe")
        self.assertIn("не предоставлен доступ", message)

    def test_registered_base_management_does_not_inherit_legacy_permissions(self):
        legacy = self.access(self.desk.post("/api/mcp/tokens", dict(owner="Legacy", grants={self.alpha:["data_read"]})))
        self.assertNotIn("get_dispatcher_settings", self.tool_names(legacy))
        self.call_dispatcher(legacy, "get_dispatcher_settings", denied=True)
        registration = self.dispatcher_token(["register_infobase", "list_registered_infobases", "manage_registry_groups"])
        group = self.call_dispatcher(registration, "manage_registry_groups", command="create", name="Sites", confirm=True)["id"]
        web = self.call_dispatcher(registration, "register_infobase", kind="web", name="Web",
                                   connection="https://example.test/1c/", registry_group=group, confirm=True)["id"]
        tools = ["get_infobase_settings", "set_infobase_settings", "edit_registered_infobase",
                 "preview_infobase_unregistration", "list_managed_infobases", "list_archive_storages"]
        editor = self.dispatcher_token(tools, {web:["settings_read","settings_write"]})
        rows = self.call_dispatcher(editor, "list_managed_infobases")["infobases"]
        self.assertEqual([row["id"] for row in rows], [web])
        self.call_dispatcher(editor, "edit_registered_infobase", base_id=web, name="Renamed", denied=True)
        self.call_dispatcher(editor, "edit_registered_infobase", base_id=web, name="Renamed", registry_group="", confirm=True)
        current = self.call_dispatcher(editor, "get_infobase_settings", base_id=web)["base"]
        self.assertEqual((current["name"], current["connection"], current["registry_group"]),
                         ("Renamed", "https://example.test/1c/", ""))
        self.call_dispatcher(editor, "set_infobase_settings", base_id=self.alpha, max_version="3.1", confirm=True, denied=True)
        preview=self.call_dispatcher(editor,"preview_infobase_unregistration",base_id=web)
        self.assertTrue(preview["allowed"])
        self.assertNotIn("unregister_infobase",self.tool_names(editor))
        self.desk.post("/api/bases/remove",dict(id=web,connection=preview["connection"],confirm=True))
        self.assertEqual(self.desk.state()["archived_bases"][0]["id"],web)
        self.desk.post("/api/bases/restore-card",dict(id=web,connection=preview["connection"],confirm=True))
        with self.desk.db() as db:
            restored=db.execute("SELECT name FROM bases WHERE id=?",(web,)).fetchone()
        self.assertEqual(restored[0],"Renamed")
        self.call_dispatcher(editor, "get_infobase_settings", base_id=web, denied=True)
        self.assertEqual(self.call_dispatcher(editor, "list_archive_storages"), {"storages":[]})

    def test_job_status_and_queue_are_scoped_and_rechecked(self):
        tools = ["queue_infobase_operation", "queue_infobase_batch", "get_operation_status",
                 "list_infobase_operations", "control_infobase_operation"]
        operator = self.dispatcher_token(tools, {self.alpha:["job_read","job_run"],self.beta:["job_read"]})
        self.call_dispatcher(operator, "queue_infobase_batch", base_ids=[self.alpha,self.beta], action="check",
                             confirm=True, denied=True)
        self.assertEqual(self.desk.state()["jobs"], [])
        alpha_job = self.call_dispatcher(operator, "queue_infobase_operation", base_id=self.alpha,
                                         action="check", confirm=True)["id"]
        beta_job = self.desk.post("/api/jobs", dict(base_id=self.beta, action="check"))["id"]
        self.assertEqual(self.call_dispatcher(operator, "get_operation_status", job_id=alpha_job)["job"]["status"], "queued")
        self.assertEqual(self.call_dispatcher(operator, "list_infobase_operations", base_id=self.beta)["jobs"][0]["id"], beta_job)
        self.call_dispatcher(operator, "control_infobase_operation", command="cancel", job_id=beta_job, confirm=True, denied=True)
        self.call_dispatcher(operator, "control_infobase_operation", command="cancel", job_id=alpha_job, confirm=True)
        self.assertEqual(self.call_dispatcher(operator, "get_operation_status", job_id=alpha_job)["job"]["status"], "cancelled")
        reader = self.dispatcher_token(["get_operation_status"], {self.alpha:["job_read"]})
        self.call_dispatcher(reader, "get_operation_status", job_id=beta_job, denied=True)
        selection = self.desk.selection

        def revoke_during_selection(*args, **kwargs):
            selected = selection(*args, **kwargs)
            self.desk.post("/api/mcp/tokens/revoke", dict(id=operator["id"]))
            return selected

        with patch.object(self.desk, "selection", side_effect=revoke_during_selection):
            self.call_dispatcher(operator, "queue_infobase_operation", base_id=self.alpha,
                                 action="backup", confirm=True, denied=True)
        self.assertEqual(len(self.desk.state()["jobs"]), 2)

    def test_schedule_permissions_apply_to_existing_and_new_bases(self):
        tools = ["list_dispatcher_schedules","save_dispatcher_schedule","change_dispatcher_schedule"]
        a = ["schedule_read","schedule_write"]
        local = self.dispatcher_token(tools, {self.alpha:a})
        full = self.dispatcher_token(tools, {self.alpha:a,self.beta:a})
        plan = dict(name="Backups", time="23:50", actions=["backup"], days=[0,2], confirm=True)
        identifier = self.call_dispatcher(full, "save_dispatcher_schedule", base_ids=[self.alpha,self.beta], **plan)["id"]
        self.assertEqual(self.call_dispatcher(local, "list_dispatcher_schedules")["schedules"], [])
        self.call_dispatcher(local, "save_dispatcher_schedule", id=identifier, base_ids=[self.alpha], **plan, denied=True)
        self.call_dispatcher(local, "change_dispatcher_schedule", id=identifier, command="remove", confirm=True, denied=True)
        self.call_dispatcher(full, "save_dispatcher_schedule", id=identifier, base_ids=[self.alpha], **plan)
        self.call_dispatcher(local, "save_dispatcher_schedule", id=identifier, base_ids=[self.alpha,self.beta], **plan, denied=True)
        self.call_dispatcher(local, "change_dispatcher_schedule", id=identifier, command="toggle", enabled=False, confirm=True)
        self.assertFalse(self.call_dispatcher(local, "list_dispatcher_schedules")["schedules"][0]["enabled"])
        self.call_dispatcher(local, "change_dispatcher_schedule", id=identifier, command="remove", confirm=True)
        self.assertEqual(self.call_dispatcher(full, "list_dispatcher_schedules")["schedules"], [])
        self.desk.post("/api/schedules", dict(action="backup", base_id=self.alpha, time="23:50"))
        identifier = self.call_dispatcher(local, "list_dispatcher_schedules")["schedules"][0]["id"]
        self.call_dispatcher(local, "save_dispatcher_schedule", id=identifier, base_ids=[self.alpha], **plan)
        self.assertEqual(self.call_dispatcher(local, "list_dispatcher_schedules")["schedules"][0]["days"], [0,2])

    def test_restore_new_requires_registration_and_exposes_only_its_job(self):
        source = self.root / "sample.dt"
        source.write_bytes(b"1CIBDmp" + b"\0"*16)
        artifact = self.desk.post("/api/backups/import", dict(path=str(source), base_id=self.alpha))["id"]
        tools = ["queue_infobase_operation", "get_operation_status", "list_operation_inputs"]
        grants = {self.alpha:["job_read","job_run"]}
        operator = self.dispatcher_token(tools, grants)
        args = dict(base_id=self.alpha, action="restore_new", artifact_id=artifact, name="Restored",
                    connection=str(self.root / "restored"), confirm=True)
        self.call_dispatcher(operator, "queue_infobase_operation", **args, denied=True)
        self.call_dispatcher(operator, "queue_infobase_operation", base_id=self.alpha, action="import_backup",
                             path=str(source), confirm=True, denied=True)
        importer = self.dispatcher_token(["import_infobase_backup"], grants)
        import_job = self.call_dispatcher(importer, "import_infobase_backup", base_id=self.alpha,
                                          path=str(source), confirm=True)["id"]
        self.assertEqual(self.call_dispatcher(operator, "get_operation_status", job_id=import_job)["job"]["action"],
                         "import_backup")
        admin = self.dispatcher_token([*tools, "register_infobase"], grants)
        backups = self.call_dispatcher(admin, "list_operation_inputs", base_id=self.alpha)["backups"]["items"]
        self.assertEqual([item["id"] for item in backups], [artifact])
        job_id = self.call_dispatcher(admin, "queue_infobase_operation", **args)["id"]
        job = self.call_dispatcher(admin, "get_operation_status", job_id=job_id)["job"]
        self.assertEqual((job["source_base_id"], job["status"]), (self.alpha, "queued"))
        self.assertNotEqual(job["base_id"], self.alpha)
        self.call_dispatcher(admin, "list_operation_inputs", base_id=job["base_id"], denied=True)

    def test_storage_and_global_settings_keep_passwords_and_other_fields_private(self):
        tools = ["get_dispatcher_settings", "set_dispatcher_settings", "set_dispatcher_backup_policy",
                 "set_dispatcher_update_policy", "manage_dispatcher_profile", "list_archive_storages",
                 "save_archive_storage", "check_archive_storage", "remove_archive_storage"]
        admin = self.dispatcher_token(tools)
        observer = self.dispatcher_token(["get_dispatcher_settings", "list_archive_storages"])
        password = "test-password-for-mcp"
        self.call_dispatcher(admin, "set_dispatcher_settings", delivery=str(self.root / "archives"), confirm=True)
        self.call_dispatcher(admin, "set_dispatcher_settings", job_workers=3, mssql_compression=True, dt_zip=False, confirm=True)
        self.call_dispatcher(admin, "set_dispatcher_backup_policy", backup_method="sql", confirm=True)
        self.call_dispatcher(admin, "set_dispatcher_update_policy", scope="global", confirm=True,
                             values=dict(its_login="its-user", its_password=password))
        self.call_dispatcher(admin, "manage_dispatcher_profile", profile="cluster", command="create",
                             settings=dict(name="Cluster", host="cluster.example"), confirm=True)
        result = self.call_dispatcher(observer, "get_dispatcher_settings")
        self.assertEqual(result["settings"]["job_workers"], 3)
        self.assertIs(result["settings"]["mssql_compression"], True)
        self.assertIs(result["settings"]["dt_zip"], False)
        self.assertEqual(result["settings"]["delivery"], str(self.root / "archives"))
        self.assertEqual(result["backup_defaults"]["backup_method"], "sql")
        self.assertEqual(result["update_policy"]["its_login"], "its-user")
        self.assertEqual(result["servers"][0]["name"], "Cluster")
        self.assertNotIn(password, json.dumps(result))
        storage = dict(name="Archives", kind="webdav", url="https://example.test/dav", username="archive-user", confirm=True)
        identifier = self.call_dispatcher(admin, "save_archive_storage", **storage, password=password)["id"]
        self.call_dispatcher(admin, "save_archive_storage", **(storage | {"id":identifier,"name":"Renamed"}))
        saved = self.call_dispatcher(observer, "list_archive_storages")["storages"][0]
        self.assertEqual(saved["name"], "Renamed")
        self.assertTrue(saved["has_password"])
        self.assertNotIn(password, json.dumps(saved))
        with patch("archive_storage.Transport") as transport:
            check = self.call_dispatcher(admin, "check_archive_storage", id=identifier, confirm=True)
            self.assertTrue(check["checks"][0]["ok"])
            transport.return_value.check.assert_called_once()
        self.call_dispatcher(observer, "remove_archive_storage", id=identifier, confirm=True, denied=True)
        self.call_dispatcher(admin, "remove_archive_storage", id=identifier, confirm=True)
        self.assertEqual(self.call_dispatcher(observer, "list_archive_storages"), {"storages":[]})

    def test_maintenance_script_bindings_inline_versions_and_job_log_scope(self):
        self.desk.platforms = ["test-platform"]
        server = self.desk.post("/api/publication-servers", dict(
            name="Web server", kind="iis", platform="test-platform", root=str(self.root / "web"),
            restart_script="Write-Output 'restart'", url="https://web.example"))["id"]
        self.desk.post("/api/publications", dict(base_id=self.alpha, server_id=server))
        global_script = str(self.root / "pause.ps1")
        self.desk.post("/api/update/policy", dict(scope="global", values={"extension_suspend":global_script}))
        reader = self.dispatcher_token(["get_infobase_script_bindings","get_operation_script_log"],
                                       {self.alpha:["settings_read","job_read"]})
        bindings = self.call_dispatcher(reader, "get_infobase_script_bindings", base_id=self.alpha)
        hook = next(hook for hook in bindings["hooks"] if hook["setting"] == "extension_suspend")
        self.assertEqual((hook["scope"],hook["path"]),("global",global_script))
        self.assertEqual(bindings["web_server"]["mode"],"inline")
        self.call_dispatcher(reader, "get_infobase_script_bindings", base_id=self.beta, denied=True)
        self.call_dispatcher(reader, "get_publication_restart_script", id=server, denied=True)
        editor = self.dispatcher_token(["get_publication_restart_script","set_publication_restart_script"])
        original = self.call_dispatcher(editor, "get_publication_restart_script", id=server)
        self.assertEqual(original["source"],"Write-Output 'restart'")
        self.call_dispatcher(editor, "set_publication_restart_script", id=server, source="Write-Output 'changed'",
                             expected_sha256=original["sha256"], confirm=True)
        self.call_dispatcher(editor, "set_publication_restart_script", id=server, source="",
                             expected_sha256=original["sha256"], confirm=True, denied=True)
        current = self.call_dispatcher(editor, "get_publication_restart_script", id=server)
        self.assertEqual(current["source"],"Write-Output 'changed'")
        profile = self.desk.state()["publications"]["servers"][0]
        self.assertEqual(profile["url"],"https://web.example")
        self.assertEqual(self.desk.state()["publications"]["bases"][self.alpha]["server_id"],server)
        job = self.desk.post("/api/jobs", dict(base_id=self.alpha, action="check"))["id"]
        other = self.desk.post("/api/jobs", dict(base_id=self.beta, action="check"))["id"]
        folder = self.desk.root / "jobs" / job
        folder.mkdir(parents=True)
        (folder / "suspend-extensions.log").write_text("Пауза включена",encoding="utf-8")
        log = self.call_dispatcher(reader, "get_operation_script_log", job_id=job, stage="suspend-extensions")
        self.assertEqual(log["text"],"Пауза включена")
        self.call_dispatcher(reader, "get_operation_script_log", job_id=other, stage="suspend-extensions", denied=True)
        self.call_dispatcher(reader, "get_operation_script_log", job_id=job, stage="../desk.sqlite3", denied=True)

    def test_registry_permission_covers_every_card_kind_without_base_access(self):
        web = self.desk.post("/api/bases", dict(name="Web", kind="web", connection="https://example.test/1c/"))["id"]
        legacy = self.desk.post("/api/bases", dict(name="Legacy", kind="legacy", connection=str(self.root / "Legacy")))["id"]
        server = self.desk.post("/api/bases", dict(name="Server", kind="server", connection=r"host\database"))["id"]
        registry = mcp_access.REGISTRY_TOOL
        issued = self.desk.post("/api/mcp/tokens", dict(owner="Registry", tools=[registry]))
        access = self.access(issued)
        self.assertEqual(self.tool_names(access), {registry})
        result = self.rpc(access, "tools/call", name=registry)
        rows = json.loads(result["content"][0]["text"])["infobases"]
        self.assertEqual({row["id"]:row["kind"] for row in rows},
                         {web:"web",legacy:"legacy",server:"server",self.alpha:"file",self.beta:"file"})
        self.assertTrue(all(set(row)=={"id","name","kind"} for row in rows))
        denied = self.rpc(access, "tools/call", name="query_infobase",
                          arguments=dict(base_id=self.alpha, query="SELECT 1"))
        self.assertTrue(denied["isError"])
        prior = self.desk.post("/api/mcp/tokens", dict(owner="Prior", grants={self.alpha:["data_read"]}))
        self.assertNotIn(registry, self.tool_names(self.access(prior)))
        self.assertTrue(self.rpc(self.access(prior), "tools/call", name=registry)["isError"])

    def test_explicit_tools_intersect_with_base_rights_and_survive_restart(self):
        grants = {self.alpha:["data_read", "config_write"], self.beta:["config_read"]}
        tools = ["query_infobase", "agent_command", mcp_access.REGISTRY_TOOL]
        issued = self.desk.post("/api/mcp/tokens", dict(owner="Scoped", grants=grants, tools=tools))
        self.desk = Desk(self.desk.root)
        access = self.access(issued)
        self.assertEqual(self.tool_names(access), set(tools))
        with patch.object(self.desk.designer, "for_base", return_value={"ok":True}) as designer:
            args = dict(command="help", confirm=True)
            for base, allowed in ((self.alpha, True), (self.beta, False)):
                response = self.rpc(access, "tools/call", name="agent_command", arguments=dict(base_id=base, **args))
                self.assertEqual(not response.get("isError"), allowed)
            denied = self.rpc(access, "tools/call", name="describe_infobase", arguments=dict(base_id=self.beta))
            self.assertTrue(denied["isError"])
            designer.assert_called_once()
        for base in grants:
            preview=self.desk.post("/api/bases/remove-preview",dict(id=base))
            self.desk.post("/api/bases/remove",dict(id=base,connection=preview["connection"],confirm=True))
        self.assertEqual(self.tool_names(self.access(issued)), {mcp_access.REGISTRY_TOOL})
        for invalid in (["unknown"], ["os_status"], ["agent_command"], [], "list_infobases"):
            with self.assertRaises(ValueError):
                self.desk.post("/api/mcp/tokens", dict(owner="Invalid", tools=invalid))
        with self.assertRaises(ValueError):
            self.desk.post("/api/mcp/tokens", dict(owner="Invalid", super_access="true"))

    def test_super_token_covers_all_tools_and_new_bases(self):
        for base in (self.alpha, self.beta):
            preview=self.desk.post("/api/bases/remove-preview",dict(id=base))
            self.desk.post("/api/bases/remove",dict(id=base,connection=preview["connection"],confirm=True))
        issued = self.desk.post("/api/mcp/tokens", dict(owner="Admin", super_access=True))
        access = self.access(issued)
        self.assertTrue(access["super_access"])
        all_tools = mcp_server.TOOLS.keys() | mcp_designer.TOOLS.keys() | mcp_os.SPECS.keys()
        self.assertEqual(self.tool_names(access), all_tools)
        self.assertEqual({item["name"] for item in mcp_server.tool_catalog()}, all_tools)
        later = self.desk.post("/api/bases", dict(name="Later", kind="file", connection=str(self.root / "Later")))["id"]
        with (
            patch("mcp_server.engine.com_credentials", return_value={}),
            patch("mcp_server.com_bridge.call", return_value={"ok":True}) as com,
        ):
            result = self.rpc(access, "tools/call", name="write_catalog_item", arguments=dict(
                base_id=later, catalog="Probe", item_id=str(uuid4()), fields={"Description":"test"}, confirm=True))
            self.assertFalse(result.get("isError"), result)
            com.assert_called_once()
        os_access = dict(access, via_tunnel=True)
        result = self.rpc(os_access, "tools/call", name="os_file_mkdir", arguments=dict(root="super", path="test"))
        self.assertFalse(result.get("isError"), result)
        self.desk.post("/api/mcp/tokens/revoke", dict(id=issued["id"]))
        self.assertIsNone(self.access(issued))
        self.assertTrue(self.rpc(access, "tools/call", name=mcp_access.REGISTRY_TOOL)["isError"])

    def test_infobase_job_tools_require_explicit_base_rights_and_confirmation(self):
        test_cases = {
            "list_infobase_scheduled_jobs": "job_read",
            "list_infobase_background_jobs": "job_read",
            "read_infobase_event_log": "data_read",
            "update_infobase_scheduled_job": "schedule_write",
            "run_infobase_scheduled_job": "job_run",
        }
        self.alpha = self.desk.post("/api/bases",dict(name="Jobs",kind="server",connection=r"demo\Jobs"))["id"]
        issued = self.desk.post("/api/mcp/tokens", dict(owner="Job operator", tools=list(test_cases), grants={
            self.alpha: sorted(set(test_cases.values())),
            self.beta: ["config_read"],
        }))
        access = self.access(issued)
        self.assertEqual(self.tool_names(access), set(test_cases))
        job_id = str(uuid4())
        with (
            patch("mcp_server.engine.com_credentials", return_value={"connection": "test"}),
            patch("mcp_server.com_bridge.call", return_value={"items": []}) as com,
        ):
            for name in test_cases:
                denied = self.rpc(access, "tools/call", name=name, arguments=dict(
                    base_id=self.beta, **{
                        "read_infobase_event_log": dict(start="2026-01-01T00:00:00", end="2026-01-01T01:00:00"),
                        "update_infobase_scheduled_job": dict(scheduled_job_id=job_id, enabled=True, confirm=True),
                        "run_infobase_scheduled_job": dict(scheduled_job_id=job_id, confirm=True),
                    }.get(name, {})))
                self.assertTrue(denied["isError"], name)
            for confirm in (False, 1):
                denied = self.rpc(access, "tools/call", name="run_infobase_scheduled_job",
                                  arguments=dict(base_id=self.alpha, scheduled_job_id=job_id, confirm=confirm))
                self.assertTrue(denied["isError"])
            com.assert_not_called()
            result = self.rpc(access, "tools/call", name="list_infobase_scheduled_jobs",
                              arguments=dict(base_id=self.alpha, name="Загрузка курсов валют"))
            self.assertFalse(result.get("isError"), result)
            com.assert_called_once()

    def test_data_writes_require_selected_tool_base_and_confirmation(self):
        doc = dict(source="Документ.Order", item_id=str(uuid4()))
        examples = {
            "write_infobase_object": dict(source="Документ.Order", create=True, fields={"Номер":"private"}),
            "create_document": dict(source="Документ.Order", fields={"Номер":"private"}),
            "update_document": dict(doc, fields={"Номер":"private"}),
            "post_document": doc,
            "unpost_document": doc,
            "write_tabular_section": dict(doc, table="Lines", rows=[{"Note":"private"}]),
            "write_register_records": dict(source="РегистрСведений.Status", rows=[{"Note":"private"}]),
            "set_infobase_constant": dict(source="Константа.Value", value="private"),
        }
        grants = {self.alpha:["data_write"], self.beta:["data_read"]}
        legacy = self.access(self.desk.post("/api/mcp/tokens", dict(owner="Legacy", grants=grants)))
        self.assertFalse(examples.keys() & self.tool_names(legacy))
        token = self.dispatcher_token(list(examples), grants)
        self.assertEqual(self.tool_names(token), examples.keys())
        with (
            patch("mcp_server.engine.com_credentials", return_value={"connection":"test"}),
            patch("mcp_server.com_bridge.call", return_value={"ok":True}) as com,
            patch.object(self.desk.designer, "local_operation", wraps=self.desk.designer.local_operation) as lease,
        ):
            for name, args in examples.items():
                with self.subTest(name=name):
                    self.assertFalse(mcp_server.TOOLS[name]["annotations"]["readOnlyHint"])
                    self.assertTrue(mcp_server.TOOLS[name]["annotations"]["destructiveHint"])
                    self.call_dispatcher(legacy, name, denied=True, base_id=self.alpha, confirm=True, **args)
                    self.call_dispatcher(token, name, denied=True, base_id=self.beta, confirm=True, **args)
                    for confirm in ({}, {"confirm":False}, {"confirm":1}, {"confirm":"true"}):
                        self.call_dispatcher(token, name, denied=True, base_id=self.alpha, **confirm, **args)
                    self.call_dispatcher(token, name, base_id=self.alpha, confirm=True, **args)
                    self.assertEqual(com.call_args.args[1], "mcp_" + name)
                    self.assertEqual(com.call_args.kwargs["source"], args["source"])
            self.assertEqual(lease.call_count, len(examples))
            self.assertEqual(com.call_count, len(examples))
        with self.desk.db() as db:
            targets = {row[0] for row in db.execute("SELECT target FROM mcp_journal WHERE status='success' AND target<>''")}
        self.assertEqual(targets, {args["source"] for args in examples.values()})

    def test_post_permission_is_separate_and_does_not_allow_edits(self):
        token = self.dispatcher_token(["post_document"], {self.alpha:["data_write"]})
        self.assertEqual(self.tool_names(token), {"post_document"})
        args = dict(base_id=self.alpha, source="Документ.Order", item_id=str(uuid4()), confirm=True)
        with patch("mcp_server.com_bridge.call") as com:
            for name, extra in [
                ("update_document", dict(fields={"Номер":"001"})),
                ("unpost_document", {}),
                ("write_tabular_section", dict(table="Lines", rows=[])),
                ("post_document", dict(fields={"Номер":"001"})),
                ("post_document", dict(source="Справочник.Order")),
                ("post_document", dict(posting_mode="invalid")),
            ]:
                self.call_dispatcher(token, name, denied=True, **(args | extra))
            com.assert_not_called()

    def test_uncertain_create_reports_generated_uuid_and_releases_base(self):
        name = "write_infobase_object"
        token = self.dispatcher_token([name], {self.alpha:["data_write"]})
        with (
            patch("mcp_server.engine.com_credentials", return_value={"connection":"test"}),
            patch("mcp_server.com_bridge.call", side_effect=mcp_server.com_bridge.OutcomeUnknown("timeout")) as com,
        ):
            error = self.call_dispatcher(token, name, denied=True, base_id=self.alpha, confirm=True,
                                         source="Документ.Order", create=True, fields={"Номер":"private"})
            self.assertIn(com.call_args.kwargs["item_id"], error)
            self.assertNotIn("private", error)
            com.assert_called_once()
        with self.desk.db() as db:
            self.assertEqual(db.execute("SELECT status FROM mcp_journal WHERE action=?", (name,)).fetchone()[0],
                             "uncertain")
            self.assertIsNone(db.execute("SELECT 1 FROM designer_reservations WHERE base_id=?", (self.alpha,)).fetchone())

    def test_scopes_are_checked_for_each_base_and_audited(self):
        issued = self.desk.post("/api/mcp/tokens", dict(owner="Analyst", grants={
            self.alpha: ["data_read", "config_write"],
            self.beta: ["data_write", "config_read"],
        }))
        access = self.access(issued)
        tools = {item["name"] for item in self.rpc(access, "tools/list")["tools"]}
        self.assertTrue({"query_infobase", "write_catalog_item", "describe_infobase", "config_load_from_file"} <= tools)
        self.assertFalse({"config_dump_ib", "config_restore_ib", "agent_command"} & tools)
        def call(name, **args):
            return self.rpc(access, "tools/call", name=name, arguments=args)

        self.assertEqual({row["id"] for row in json.loads(call("list_infobases")["content"][0]["text"])["infobases"]},
                         {self.alpha, self.beta})
        with (
            patch("mcp_server.engine.com_credentials", return_value={"connection": "test"}),
            patch("mcp_server.com_bridge.call", return_value={"ok": True}) as com,
            patch.object(self.desk.designer, "for_base", return_value={"ok": True}) as designer,
        ):
            self.assertNotIn("isError", call("query_infobase", base_id=self.alpha, query="SELECT 1"))
            self.assertTrue(call("query_infobase", base_id=self.beta, query="SELECT 1")["isError"])
            self.assertTrue(call("describe_infobase", base_id=self.alpha)["isError"])
            self.assertNotIn("isError", call("describe_infobase", base_id=self.beta))
            args = dict(catalog="Probe", item_id=str(uuid4()), fields={"Description": "private"}, confirm=True)
            self.assertTrue(call("write_catalog_item", base_id=self.alpha, **args)["isError"])
            self.assertNotIn("isError", call("write_catalog_item", base_id=self.beta, **args))
            self.assertEqual(com.call_count, 3)
            self.assertEqual(com.call_args.args[1], "mcp_write_catalog")
            args = dict(file_name="config.cf", confirm=True)
            self.assertNotIn("isError", call("config_load_from_file", base_id=self.alpha, **args))
            self.assertTrue(call("config_load_from_file", base_id=self.beta, **args)["isError"])
            self.assertTrue(call("agent_command", base_id=self.alpha, command="help", confirm=True)["isError"])
            designer.assert_called_once()

        other = self.desk.post("/api/mcp/tokens", dict(owner="Reviewer", grants={self.alpha: ["config_read"]}))
        self.desk.post("/api/mcp/tokens/revoke", dict(id=issued["id"]))
        self.assertIsNone(self.access(issued))
        self.assertIsNotNone(self.access(other))
        self.assertTrue(call("describe_infobase", base_id=self.beta)["isError"])
        with self.desk.db() as db:
            snapshot = mcp_access.snapshot(db)
        self.assertEqual([token["id"] for token in snapshot["tokens"]], [other["id"]])
        self.assertEqual((snapshot["events"][0]["owner"], snapshot["events"][0]["base_name"],
                          snapshot["events"][0]["status"]), ("Analyst", "Beta", "denied"))
        serialized = json.dumps(snapshot)
        for secret in (issued["token"], other["token"], "private", access["digest"]):
            self.assertNotIn(secret, serialized)

    def test_legacy_token_survives_migration_and_cli_rotation_leaves_web_tokens(self):
        token = "A" * 43
        old = dict(digest=mcp_access.token_digest(token), base_ids=[self.alpha], designer="read")
        with self.desk.db() as db:
            db.execute("INSERT INTO settings VALUES ('mcp_access',?)", (json.dumps(old),))
        self.desk = Desk(self.desk.root)
        access = self.access({"token": token})
        self.assertEqual(access["legacy"], "read")
        self.assertEqual(access["grants"][self.alpha], ["data_read", "config_read"])
        web = self.desk.post("/api/mcp/tokens", dict(owner="Analyst", grants={self.beta: ["data_read"]}))
        cli = mcp_server.configure_token(self.desk.root, [self.beta])
        self.assertIsNotNone(self.access(cli))
        self.assertIsNone(self.access({"token": token}))
        self.assertEqual(mcp_server.configure_token(self.desk.root, [], revoke=True), {"revoked": True})
        self.assertIsNone(self.access(cli))
        self.assertIsNotNone(self.access(web))

    def test_journal_pages_and_interrupted_calls(self):
        issued = self.desk.post("/api/mcp/tokens", dict(owner="Analyst", grants={self.alpha: ["data_read"]}))
        with self.desk.db() as db:
            for _ in range(52):
                mcp_access.start_event(db, issued, "query_infobase", self.alpha)
        self.desk = Desk(self.desk.root)
        with self.desk.db() as db:
            latest = mcp_access.snapshot(db)
            earlier = mcp_access.snapshot(db, str(latest["next_before"]))
        self.assertEqual(len(latest["events"]), 50)
        self.assertEqual({event["status"] for event in latest["events"]}, {"interrupted"})
        self.assertEqual(len(earlier["events"]), 3)
        self.assertIsNone(earlier["next_before"])
