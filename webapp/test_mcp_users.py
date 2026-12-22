"""Unit tests and an opt-in MCP round trip against a new disposable 1C infobase."""
import json
import os
from pathlib import Path
import secrets
import tempfile
import unittest
from unittest.mock import patch
from uuid import uuid4
from xml.dom import minidom

import com_bridge
import engine
import mcp_access
import mcp_users as users


class UserContractTests(unittest.TestCase):
    def test_validation(self):
        target = dict(user_id=str(uuid4()), expected_name="Мария", confirm=True)
        self.assertEqual(users.options(users.LIST, {}), dict(offset=0, limit=100))
        update = users.options(users.UPDATE, dict(target, full_name="", show_in_list=False, roles=[]))
        self.assertEqual(update["roles"], [])
        self.assertFalse(update["show_in_list"])
        self.assertNotIn("confirm", update)
        for tool, args in (
            (users.LIST, dict(offset=True)), (users.LIST, dict(limit=501)),
            (users.GET, dict(user_id="0"*36)), (users.GET, dict(user_id=target["user_id"], name="x")),
            (users.CREATE, dict(name=" x", roles=[], new_password="test", confirm=True)),
            (users.CREATE, dict(name="x", roles=[], new_password="  ", confirm=True)),
            (users.CREATE, dict(name="x", roles=[], first_user=1, new_password="test", confirm=True)),
            (users.UPDATE, target), (users.UPDATE, dict(target, name=None)),
            (users.UPDATE, dict(target, roles=["Role", "role"])), (users.UPDATE, dict(target, roles=["Роль.Имя"])),
            (users.UPDATE, dict(target, show_in_list=0)), (users.UPDATE, dict(target, new_password="test")),
            (users.PASSWORD, dict(target, new_password="a\x00b")), (users.PASSWORD, dict(target, new_password=None)),
            (users.ACTIVE, dict(target, active=True)), (users.ACTIVE, dict(target, active=True, methods=["other"])),
            (users.ACTIVE, dict(target, active=False, methods=["standard"])),
            (users.DELETE, dict(target, confirm=1)), (users.DELETE, dict(user_id=target["user_id"], confirm=True)),
        ):
            with self.subTest(tool=tool), self.assertRaises(ValueError):
                users.options(tool, args)

    def test_marker(self):
        for tool in users.WRITES:
            with self.assertRaises(com_bridge.OutcomeUnknown):
                com_bridge._failed("mcp_" + tool, b"DISPATCHER_COM_WRITE\r\n", "timeout")

    @unittest.skipUnless(os.name == "nt", "Windows COM bridge")
    def test_redaction(self):
        secret = 'private"password'
        with tempfile.TemporaryDirectory() as folder, patch("com_bridge._powershell", return_value="powershell"), \
                patch("job_control.run") as run:
            dll = Path(folder) / "comcntr.dll"
            dll.touch()
            error = secret + " " + secret.replace('"', '""')
            run.return_value.stdout = json.dumps(dict(status="uncertain", error=error)).encode()
            with self.assertRaises(com_bridge.OutcomeUnknown) as caught:
                com_bridge.call(dll, "mcp_" + users.PASSWORD, new_password=secret)
            self.assertNotIn("private", str(caught.exception))
            self.assertNotIn("private", repr(run.call_args.args))

    def test_explicit_and_scoped(self):
        import mcp_server
        access = dict(grants={"id": ["config_read", "config_write"]}, tools=None, legacy=None)
        for tool in users.SPECS:
            self.assertFalse(mcp_server.available_tool(access, tool, None))
            explicit = dict(access, tools=[tool])
            self.assertTrue(mcp_server.available_tool(explicit, tool, None))
            other = ["config_read"] if tool in users.WRITES else ["config_write"]
            self.assertFalse(mcp_server.available_tool(dict(explicit, grants={"id": other}), tool, None))
            self.assertEqual(mcp_server.TOOLS[tool]["annotations"]["readOnlyHint"], tool not in users.WRITES)


def install_roles(root, base, platform):
    source = root / "source"
    source.mkdir()
    engine.designer(base, platform, ["/DumpConfigToFiles", source], root, "users-dump", timeout=60)
    conf = source / "Configuration.xml"
    doc = minidom.parse(str(conf))
    attrs = ' '.join(f'{key}="{doc.documentElement.getAttribute(key)}"' for key in doc.documentElement.attributes.keys())
    for role in ("ManagerTest", "ReaderTest"):
        child = doc.createElement("Role")
        child.appendChild(doc.createTextNode(role))
        doc.getElementsByTagName("ChildObjects")[0].appendChild(child)
        directory = source / "Roles" / role / "Ext"
        directory.mkdir(parents=True)
        (source / "Roles" / (role + ".xml")).write_text(
            f'<MetaDataObject {attrs}><Role uuid="{uuid4()}"><Properties><Name>{role}</Name>'
            '<Synonym/><Comment/></Properties></Role></MetaDataObject>', encoding="utf-8-sig")
        if role == "ManagerTest":
            config = doc.getElementsByTagName("Name")[0].firstChild.nodeValue
            rights = "".join(f"<right><name>{r}</name><value>true</value></right>"
                             for r in ("Administration", "DataAdministration", "ExternalConnection"))
            (directory / "Rights.xml").write_text(
                f'<Rights xmlns="http://v8.1c.ru/8.2/roles" version="{doc.documentElement.getAttribute("version")}">'
                '<setForNewObjects>true</setForNewObjects><setForAttributesByDefault>true</setForAttributesByDefault>'
                '<independentRightsOfChildObjects>false</independentRightsOfChildObjects>'
                f'<object><name>Configuration.{config}</name>{rights}</object></Rights>', encoding="utf-8-sig")
    conf.write_bytes(doc.toxml(encoding="UTF-8"))
    engine.designer(base, platform, ["/LoadConfigFromFiles", source, "/UpdateDBCfg"], root, "users-load", timeout=90)


@unittest.skipUnless(os.environ.get("TEST_USERS_1CV8"), "Set TEST_USERS_1CV8 to a local 1cv8.exe")
class UserRoundTrip(unittest.TestCase):
    def test_round_trip(self):
        from app import Desk
        import mcp_server
        from test_platform_e2e import create_database

        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        root = Path(temp.name)
        platform = os.environ["TEST_USERS_1CV8"]
        base = create_database(root, "base", platform)
        install_roles(root, base, platform)
        desk = Desk(root / "profile")
        card = dict(name="Test", kind="file", connection=base["connection"], platform=platform)
        bid = desk.post("/api/bases", card)["id"]
        issued = desk.post("/api/mcp/tokens", dict(owner="Tests", tools=list(users.SPECS),
                                                   grants={bid: ["config_read", "config_write"]}))
        with desk.db() as db:
            access = mcp_access.lookup(db, mcp_access.token_digest(issued["token"]))
        passwords = [secrets.token_urlsafe(24) + "bA3!" for _ in range(3)]

        def rpc(tool, denied=False, **args):
            if tool in users.WRITES:
                args["confirm"] = True
            params = dict(name=tool, arguments=dict(base_id=bid, **args))
            status, response = mcp_server.dispatch(
                desk, {}, dict(jsonrpc="2.0", id=1, method="tools/call", params=params), access)
            self.assertEqual(status, 200)
            self.assertFalse(any(password in str(response) for password in passwords))
            result = response["result"]
            self.assertEqual(bool(result.get("isError")), denied, result)
            if not denied:
                return json.loads(result["content"][0]["text"])

        self.assertFalse(rpc(users.LIST)["items"])
        admin = dict(name="Manager", new_password=passwords[0], roles=["ManagerTest"])
        rpc(users.CREATE, denied=True, **admin)
        rpc(users.CREATE, denied=True, **dict(admin, first_user=True, roles=["ReaderTest"]))
        current = rpc(users.CREATE, first_user=True, **admin)
        self.assertTrue(current["administrator"])
        desk.post("/api/bases/edit", dict(card, id=bid, user="Manager", password=passwords[0]))
        rpc(users.DELETE, denied=True, user_id=current["user_id"], expected_name="Manager")
        rpc(users.ACTIVE, denied=True, user_id=current["user_id"], expected_name="Manager", active=False)
        user = rpc(users.CREATE, name="Второй", roles=["ReaderTest"], new_password=passwords[1])
        target = dict(user_id=user["user_id"], expected_name=user["name"])
        self.assertTrue(rpc(users.LIST, limit=1)["truncated"])
        self.assertEqual(rpc(users.LIST, prefix="втор")["items"][0]["user_id"], user["user_id"])
        self.assertEqual(rpc(users.GET, user_id=user["user_id"])["roles"], ["ReaderTest"])
        rpc(users.UPDATE, denied=True, **target, roles=["Несуществующая"])
        item = rpc(users.UPDATE, **target, name="Сотрудник", show_in_list=False, full_name="Тест", roles=[])
        self.assertFalse(item["roles"])
        self.assertFalse(item["show_in_list"])
        rpc(users.DELETE, denied=True, **target)
        target["expected_name"] = item["name"]
        blocked = rpc(users.ACTIVE, **target, active=False)
        self.assertFalse(blocked["active"])
        self.assertFalse(rpc(users.PASSWORD, **target, new_password=passwords[2])["active"])
        self.assertTrue(rpc(users.ACTIVE, **target, active=True, methods=blocked["previous_methods"])["active"])
        self.assertTrue(rpc(users.UPDATE, **target, roles=["ManagerTest"])["administrator"])
        credentials = engine.com_credentials(dict(base, user=item["name"], secret=engine.protect(passwords[2].encode())))
        self.assertTrue(com_bridge.call(platform, "ping", **credentials))
        self.assertTrue(rpc(users.DELETE, **target)["deleted"])
        rpc(users.GET, denied=True, user_id=user["user_id"])
        with desk.db() as db:
            journal = [dict(row) for row in db.execute("SELECT * FROM mcp_journal")]
        self.assertFalse(any(password in str(journal) for password in passwords))
