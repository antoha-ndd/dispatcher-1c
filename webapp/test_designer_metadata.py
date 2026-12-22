"""Unit tests and opt-in acceptance against an isolated, newly created file infobase."""
import json
import os
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

import designer_metadata as metadata
from designer_agent import AgentClosed, AgentError
import mcp_designer


CONFIG = """<MetaDataObject xmlns="http://v8.1c.ru/8.3/MDClasses"
 xmlns:xr="http://v8.1c.ru/8.3/xcf/readable" xmlns:v8="http://v8.1c.ru/8.1/data/core" version="2.20">
 <Configuration uuid="123"><Properties><Name>Проба</Name></Properties>
 <ChildObjects><Catalog>Цвет</Catalog><Catalog>Размер</Catalog></ChildObjects></Configuration>
 </MetaDataObject>"""
CODE = "Процедура Проба() Экспорт\n\tА=1;\nКонецПроцедуры\n"


class MetadataTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.files = Path(temp.name)
        self.root = self.files / (".metadata-" + "0"*32)
        self.root.mkdir()
        (self.root / "Configuration.xml").write_text(CONFIG, encoding="utf-8-sig")

    def test_select_and_create(self):
        result = metadata.list_objects(self.root, dict(prefix="Справочник.", limit=1))
        self.assertEqual((result["total"], result["items"][0]["object"], result["next_offset"]), (2, "Catalog.Цвет", 1))
        args = dict(synonym='Длина & <ширина>', fields=[dict(name="Сумма", type="number")])
        ident, files = metadata.create_files(self.root, "Catalog", "Размеры", args)
        self.assertEqual([x.as_posix() for x in files], ["Configuration.xml", "Catalogs/Размеры.xml"])
        info = metadata.read_object(self.root, "Catalog.Размеры", {})
        self.assertEqual(info["uuid"], ident)
        self.assertIn(args["synonym"], info["properties"]["Synonym"])
        self.assertEqual(info["items"][0]["name"], "Сумма")
        self.assertIn("xs:decimal", info["items"][0]["properties"]["Type"])
        self.assertEqual(metadata.list_objects(self.root, {})["total"], 3)
        with self.assertRaises(ValueError):
            metadata.create_files(self.root, "Catalog", "размеры", args)

    def test_invalid_creation(self):
        for obj, args in [("Role.Edit", {}), ("Enum.Colors", {}),
                          ("Constant.Size", {}), ("Document.X", dict(code=CODE)),
                          ("CommonModule.X", dict(server=False)), ("CommonModule.X", dict(values=["X"])),
                          ("Catalog.X", dict(fields=[dict(name="A"), dict(name="a")])),
                          ("Catalog.X", dict(fields=[dict(name="A", kind="Dimension")]))]:
            with self.subTest(obj=obj), self.assertRaises(ValueError):
                metadata.validate_creation(obj, args)

    def test_schema(self):
        tool = mcp_designer.TOOLS["metadata_create_object"]
        valid = dict(base_id="a"*32, object="ОбщийМодуль.Пример", code=CODE, confirm=True)
        mcp_designer.check_args(tool, valid)
        for change in (dict(confirm=False), dict(code="a\0b"), dict(extension="A\nB"),
                       dict(fields=[dict(name="Ab")]), dict(fields=[dict(name="Ab", type="bad")])):
            with self.assertRaises(ValueError):
                mcp_designer.check_args(tool, valid | change)
        self.assertTrue(all(mcp_designer.TOOLS[name].admin for name in metadata.WRITE_TOOLS))
        self.assertTrue(all(not mcp_designer.TOOLS[name].admin for name in metadata.READ_TOOLS))

    def test_owner(self):
        for source, target in [
                ("Ext/SessionModule.bsl", "Configuration"),
                ("CommonModules/A/Ext/Module.bsl", "CommonModule.A"),
                ("Catalogs/Цвет/Forms/Main/Ext/Form/Module.bsl", "Catalog.Цвет.Form.Main"),
                ("ChartsOfAccounts/B/Ext/ManagerModule.bsl", "ChartOfAccounts.B"),
                ("BusinessProcesses/B/Ext/ObjectModule.bsl", "BusinessProcess.B")]:
            self.assertEqual(metadata.module_owner(source), target)
        for path in ["../Ext/SessionModule.bsl", "Catalogs/File/A.bsl", "C:/x/Module.bsl",
                     "Ext/Module.bsl,A", "CommonModules/A,B/Ext/Module.bsl", "Ext/Module.bsl:stream"]:
            with self.assertRaises(ValueError):
                metadata.module_owner(path)
        with self.assertRaises(ValueError):
            metadata.validate_module_target(self.root, "CommonModules/A/Ext/Module.bsl")

    def test_edit_conflict_and_range(self):
        module = self.root / "Ext" / "SessionModule.bsl"
        metadata.edit_module(module, dict(create=True, code=CODE))
        before = metadata.digest(module)
        for invalid in [dict(create=True), {}, dict(expected_sha256="b"*64),
                        dict(expected_sha256=before, start_line=2), dict(expected_sha256=before, code=" ")]:
            with self.assertRaises(ValueError):
                metadata.edit_module(module, dict(code="bad") | invalid)
        self.assertEqual(before, metadata.digest(module))
        metadata.edit_module(module, dict(code="\tА=2;", expected_sha256=before, start_line=2, end_line=2))
        self.assertEqual(module.read_text("utf-8-sig"), CODE.replace("1", "2"))
        self.assertNotEqual(before, metadata.digest(module))
        with self.assertRaises(ValueError):
            metadata.edit_module(module, dict(code=CODE, expected_sha256=before))

    def test_load_scope_backup_and_failure(self):
        commands = []
        agent = SimpleNamespace(connected=True, files=self.files)
        def run(command, timeout):
            commands.append(command)
            if "dump-cfg" in command:
                (self.files / command.partition("--file=")[2]).write_bytes(b"backup")
                return dict(ok=True)
            return dict(ok=False, output="test")
        agent.run = run
        args = dict(extension="Проба", confirm=True)
        for files in [[], ["../Configuration.xml"], ["bad,Configuration.xml"]]:
            with self.assertRaises(ValueError):
                metadata.load(agent, args, self.root, files=files)
        self.assertFalse(commands)
        with self.assertRaisesRegex(AgentClosed, r"backups/.+\.cfe"):
            metadata.load(agent, args, self.root, files=["Configuration.xml"])
        self.assertEqual(len(commands), 2)
        self.assertIn("dump-cfg", commands[0])
        self.assertIn("--files=Configuration.xml", commands[1])
        self.assertTrue(all("--extension=Проба" in c and "update-db-cfg" not in c for c in commands))
        with patch.object(mcp_designer, "run_tool", side_effect=AgentError("backup failed")), \
                self.assertRaisesRegex(AgentError, "backup failed"):
            metadata.load(agent, args, self.root, files=["Configuration.xml"])
        self.assertEqual(len(commands), 2)


@unittest.skipUnless(os.environ.get("DISPATCHER_METADATA_TEST_PLATFORM"), "Requires explicit local 1cv8.exe")
class MetadataAcceptance(unittest.TestCase):
    def test_file_database(self):
        from app import Desk
        import mcp_access
        import mcp_server
        from test_platform_e2e import create_database

        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            platform = os.environ["DISPATCHER_METADATA_TEST_PLATFORM"]
            base = create_database(root, "test", platform)
            desk = Desk(root / "profile")
            bid = desk.post("/api/bases", dict(name="Test", kind="file", connection=base["connection"],
                                              platform=platform))["id"]
            tools = [*metadata.READ_TOOLS, *metadata.WRITE_TOOLS, "agent_start", "agent_stop", "extension_create"]
            token = desk.post("/api/mcp/tokens", dict(owner="Test", grants={bid:["config_read", "config_write"]},
                                                      tools=tools))
            with desk.db() as conn:
                access = mcp_access.lookup(conn, mcp_access.token_digest(token["token"]))

            def rpc(tool, expect_error=False, **args):
                if tool in metadata.WRITE_TOOLS or tool == "extension_create":
                    args["confirm"] = True
                params = dict(name=tool, arguments=dict(base_id=bid, **args))
                request = dict(jsonrpc="2.0", id=1, method="tools/call", params=params)
                status, response = mcp_server.dispatch(desk, {}, request, access)
                self.assertEqual(status, 200)
                self.assertEqual(bool(response["result"].get("isError")), expect_error, response)
                if not expect_error:
                    return json.loads(response["result"]["content"][0]["text"])

            rpc("agent_start")
            try:
                rpc("extension_create", name="Проверка", name_prefix="ПР_")
                for extra in ({}, dict(extension="Проверка")):
                    module = rpc("metadata_create_object", object="ОбщийМодуль.ПР_Проба", code=CODE, **extra)
                    self.assertTrue(module["verified"])
                    self.assertTrue(module["backup"].endswith(".cfe" if extra else ".cf"))
                    path = module["path"]
                    first = rpc("metadata_get_module", path=path, **extra)
                    changed = rpc("metadata_write_module", path=path, code="\tА=2;", start_line=2,
                                  end_line=2, expected_sha256=first["sha256"], **extra)
                    self.assertNotEqual(first["sha256"], changed["sha256"])
                    rpc("metadata_write_module", path=path, code=CODE, expected_sha256=first["sha256"],
                        expect_error=True, **extra)
                    self.assertIn("А=2;", rpc("metadata_get_module", path=path, **extra)["source"])
                    obj = "Справочник.ПР_Цвет"
                    rpc("metadata_create_object", object=obj, fields=[dict(name="Размер", type="number")], **extra)
                    rpc("metadata_write_module", path="Catalogs/ПР_Цвет/Ext/ObjectModule.bsl", create=True,
                        code=CODE, **extra)
                    current = rpc("metadata_read_object", object=obj, **extra)
                    self.assertIn("Размер", [item["name"] for item in current["items"]])
                    self.assertEqual(rpc("metadata_list_objects", prefix="ОбщийМодуль.ПР_", **extra)["total"], 1)
            finally:
                rpc("agent_stop")

