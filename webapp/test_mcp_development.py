"""MCP role and BSL index regression tests. Optional integration uses a disposable file infobase."""
from datetime import datetime
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from app import Desk
import code_rag
import designer_agent
import designer_roles
import mcp_access
import mcp_designer
import mcp_server


class DevelopmentTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.desk = Desk(self.root/"profile")
        self.addCleanup(self.desk.designer.reap, shutdown=True)
        self.card = dict(kind="file",name="A",connection=str(self.root/"A"))
        self.base = self.desk.post("/api/bases",self.card)["id"]
        self.access = self.token(dict(super_access=True))

    def token(self, data):
        issued = self.desk.post("/api/mcp/tokens",dict(owner="Probe", **data))
        with self.desk.db() as db:
            return mcp_access.lookup(db,mcp_access.token_digest(issued["token"]))

    def call(self, tool, *, error=False, **args):
        data = dict(name=tool,arguments=dict(base_id=self.base,**args))
        result = mcp_server.invoke_tool(self.desk,self.access,data,"2025-11-25",False)
        self.assertEqual(bool(result.get("isError")), error, result)
        return json.loads(result["content"][0]["text"]) if not error else result

    def enable(self, **args):
        self.call("set_infobase_settings",rag=dict(enabled=True,**args),confirm=True)

    def fake_export(self, desk, base, folder):
        path = folder / "CommonModules/Пример/Ext/Module.bsl"
        path.parent.mkdir(parents=True)
        path.write_text("// Текст\nПроцедура РассчитатьОплату() Экспорт\nВозврат;\nКонецПроцедуры\n",
                        encoding="utf-8-sig")
        return [("",folder)]

    def test_schedule_scope_failure_and_reset(self):
        self.assertFalse(self.call("rag_status")["enabled"])
        self.assertFalse(code_rag.refresh_one(self.desk))
        self.call("rag_search",query="код",error=True)
        self.call("set_infobase_settings",rag={"time":"24:55"},confirm=True,error=True)
        self.enable(time="02:17")
        self.assertEqual(self.call("get_infobase_settings")["base"]["rag"]["state"],"queued")
        with self.desk.db() as db:
            db.execute("INSERT INTO designer_reservations VALUES (?)",(self.base,))
        self.assertFalse(code_rag.refresh_one(self.desk))
        self.desk.designer.release(self.base)
        with patch("code_rag.export",self.fake_export):
            self.desk.background_refresh()
        status = self.call("rag_status")
        self.assertEqual(status["state"],"ready")
        self.assertIn("T02:17",status["next_at"])
        self.assertFalse(code_rag.refresh_one(self.desk))
        item = self.call("rag_search",query="рассчитать оплату")["items"][0]
        self.assertEqual((item["symbol"],item["start_line"],item["end_line"]),("РассчитатьОплату",2,4))
        self.assertEqual(self.call("rag_search",query="рассчитать",extension="Other")["items"],[])
        self.call("rag_search",query='"() * /',error=True)
        self.call("rag_reindex",error=True)
        with patch.object(self.desk.designer,"for_base",return_value=dict(ok=True)):
            self.call("metadata_write_module",path=item["path"],code="Строка\n\tТекст",create=True,confirm=True)
        self.assertTrue(self.call("rag_search",query="оплату")["stale"])
        with patch("code_rag.export",side_effect=ValueError("private")):
            self.assertTrue(code_rag.refresh_one(self.desk))
        status = self.call("rag_status")
        self.assertNotIn("private",status["error"])
        self.assertEqual(status["state"],"error")
        self.assertTrue(self.call("rag_search",query="оплату")["items"])
        self.call("rag_reindex",confirm=True)
        with patch("code_rag.export",self.fake_export):
            self.assertTrue(code_rag.refresh_one(self.desk))
        other = self.desk.post("/api/bases",dict(self.card,name="B",connection=str(self.root/"B")))["id"]
        self.access = self.token(dict(grants={self.base:["config_read"]},tools=["rag_search"]))
        old = self.base
        self.base = other
        self.call("rag_search",query="оплату",error=True)
        self.base = old
        self.desk.post("/api/bases/edit",dict(self.card,id=old,connection=str(self.root/"A2")))
        self.call("rag_search",query="оплату",error=True)
        code_rag.cleanup(self.desk)
        self.assertFalse(list((self.desk.root/"code-rag").glob("*.sqlite3")))

    def test_disable_while_indexing(self):
        self.enable()
        def disable(desk,base,folder):
            result = self.fake_export(desk,base,folder)
            self.call("set_infobase_settings",rag=dict(enabled=False),confirm=True)
            return result
        with patch("code_rag.export",disable):
            self.assertTrue(code_rag.refresh_one(self.desk))
        self.assertFalse(self.call("rag_status")["enabled"])
        self.assertFalse(list((self.desk.root/"code-rag").glob("*.sqlite3")))
        self.assertEqual(code_rag.following("03:00",datetime(2026,1,1,3,0).timestamp()),
                         datetime(2026,1,2,3,0).timestamp())

    def test_account_change_and_interrupted_update(self):
        self.enable(time="09:12")
        with patch("code_rag.export",self.fake_export):
            self.assertTrue(code_rag.refresh_one(self.desk))
        with patch.object(self.desk.designer,"for_base",side_effect=designer_agent.AgentError("partial")):
            self.call("metadata_write_module",path="Ext/Module.bsl",code="Тест",confirm=True,error=True)
        self.assertEqual(self.call("rag_status")["state"],"queued")
        self.desk.post("/api/bases/edit",dict(self.card,id=self.base,user="NewUser"))
        self.call("rag_search",query="Оплату",error=True)
        self.assertEqual(self.call("rag_status")["time"],"09:12")
        self.assertIsNone(self.call("rag_status")["indexed_at"])

    def test_daily_run_while_other_base_busy_and_recovery(self):
        self.enable(time="23:15")
        with patch("code_rag.export",self.fake_export):
            self.desk.background_refresh(allow_login=False)
        with self.desk.db() as db:
            row = db.execute("SELECT snapshot,due FROM code_rag WHERE base_id=?",(self.base,)).fetchone()
        first = self.desk.root/"code-rag"/row["snapshot"]
        self.assertTrue(first.is_file())
        with patch("code_rag.export",self.fake_export), patch("code_rag.time.time",return_value=row["due"]+1):
            self.desk.background_refresh(allow_login=False)
            self.assertFalse(code_rag.refresh_one(self.desk))
        self.assertFalse(first.exists())
        with self.desk.db() as db:
            db.execute("UPDATE code_rag SET running=1")
            code_rag.prepare(db)
        self.assertEqual(self.call("rag_status")["state"],"queued")
        with patch("code_rag.export",side_effect=InterruptedError):
            self.assertTrue(code_rag.refresh_one(self.desk))
        self.assertEqual(self.call("rag_status")["state"],"queued")
        self.assertTrue(self.call("rag_search",query="Оплату")["stale"])
        with self.desk.db() as db:
            self.assertFalse(db.execute("SELECT 1 FROM designer_reservations").fetchone())

    def test_scopes_and_validation(self):
        token = self.token(dict(grants={self.base:["config_write","config_read"]}))
        for name in mcp_designer.GROUPS:
            self.assertFalse(mcp_server.available_tool(token,name,None))
        self.access = self.token(dict(grants={self.base:["config_read"]},tools=["role_read"]))
        with patch.object(self.desk.designer,"start_agent") as start:
            self.call("role_delete",name="Read",expected_sha256="0"*64,confirm=True,error=True)
            self.access = self.token(dict(super_access=True))
            self.call("role_create",name="Probe",rights=[dict(object="Catalog.X",right="Read",value=1)],
                      confirm=True,error=True)
            self.call("role_create",name="Probe",error=True)
            self.call("metadata_write_module",path="x",code="bad\0code",confirm=True,error=True)
            start.assert_not_called()

    def test_roles_patch_and_rls(self):
        (self.root/"Configuration.xml").write_text(
            '<MetaDataObject version="2.20"><Configuration><Properties/><ChildObjects/></Configuration></MetaDataObject>')
        rights = [dict(object="Catalog.Test",right="Read",value=True)]
        for name in ("Reader","Manager"):
            designer_roles.patch(self.root,"role_create",dict(name=name,rights=rights))
        _,permissions = designer_roles.role_paths(self.root,"Reader")
        permissions.write_bytes(permissions.read_bytes().replace(b"</right>",b"<restrictionByCondition>Filter</restrictionByCondition></right>"))
        info = designer_roles.details(self.root,dict(name="Reader"))
        self.assertIn("Filter",info["items"][0]["rls"])
        change = dict(name="Reader",expected_sha256=info["sha256"],rights=[dict(object="Catalog.Test",right="Update",value=True)])
        designer_roles.patch(self.root,"role_update",change)
        with self.assertRaisesRegex(ValueError,"изменилась"):
            designer_roles.patch(self.root,"role_delete",change)
        model = designer_roles.analyze(self.root,["Reader","Manager"],dict(right="Read"))
        self.assertIn("unrestricted_alongside_rls",model["items"][0]["flags"])
        self.assertEqual(model["items"][0]["restricted"],["Reader"])

    def test_json_stream(self):
        agent = object.__new__(designer_agent.DesignerAgent)
        agent.base = dict(secret=b"")
        agent.open_channel = lambda:None
        agent.send = lambda *a,**kw:'[{"type":"progress"}]\r\n[{"type":"error","body":[{"message":"Проба"}]}]'
        result = agent.run("test",10)
        self.assertFalse(result["ok"])
        self.assertEqual(result["output"],"Проба")

    @unittest.skipUnless(os.environ.get("TEST_DEV_1CV8"),"Set TEST_DEV_1CV8 for a new temporary 1C infobase")
    def test_live_development(self):
        from test_platform_e2e import create_database
        from test_mcp_users import install_roles
        platform = str(Path(os.environ["TEST_DEV_1CV8"]))
        base = create_database(self.root,"A",platform)
        install_roles(self.root,base,platform)
        self.desk.post("/api/bases/edit",dict(self.card,id=self.base,platform=platform))
        self.enable(extensions=True)
        self.call("agent_start")
        config = self.call("metadata_list_objects")["configuration"]
        obj = "Configuration."+config
        role = self.call("role_create",name="Пробная",rights=[dict(object=obj,right="ThinClient",value=True)],confirm=True)
        self.assertTrue(role["verified"])
        self.assertIn("Пробная",self.call("role_list")["items"])
        self.assertEqual(self.call("role_read",name="Пробная")["sha256"],role["sha256"])
        changed = self.call("role_update",name="Пробная",comment="Проверка",expected_sha256=role["sha256"],confirm=True)
        self.call("role_delete",name="Пробная",expected_sha256=role["sha256"],confirm=True,error=True)
        self.assertEqual(self.call("role_analyze",names=["Пробная"])["grants_by_role"]["Пробная"],1)
        self.call("role_delete",name="Пробная",expected_sha256=changed["sha256"],confirm=True)
        self.call("extension_create",name="ProbeExtension",name_prefix="Проба_",confirm=True)
        ext = dict(extension="ProbeExtension",name="Проба_Роль")
        role = self.call("role_create",**ext,confirm=True)
        self.assertEqual(self.call("role_read",**ext)["uuid"],role["uuid"])
        self.call("role_delete",**ext,expected_sha256=role["sha256"],confirm=True)
        code = "Процедура РассчитатьОплату() Экспорт\n\tВозврат;\nКонецПроцедуры"
        self.call("metadata_create_object",object="CommonModule.Проба_Тест",extension="ProbeExtension",code=code,confirm=True)
        module = self.call("metadata_create_object",object="CommonModule.Тест",code=code,confirm=True)
        self.assertFalse(code_rag.refresh_one(self.desk))
        self.call("agent_stop")
        self.assertTrue(code_rag.refresh_one(self.desk))
        self.assertEqual(self.call("rag_status")["modules"],2)
        self.assertEqual(len(self.call("rag_search",query="оплату")["items"]),2)
        self.call("metadata_write_module",path=module["path"],code=code.replace("Оплату","Налог"),
                  expected_sha256=module["sha256"],confirm=True)
        self.assertEqual(self.call("rag_status")["state"],"queued")
        self.assertTrue(code_rag.refresh_one(self.desk))
        self.assertEqual(self.call("rag_search",query="налог")["items"][0]["symbol"],"РассчитатьНалог")
        self.assertEqual(len(self.call("rag_search",query="оплату",extension="")["items"]),0)
        for active in (False,True):
            self.assertEqual(self.call("set_infobase_extensions_active",names=["ProbeExtension"],active=active,
                                       confirm=True)["items"][0]["active"],active)
        self.assertTrue(self.call("check_infobase_extension_applicability",name="ProbeExtension")["applicable"])
