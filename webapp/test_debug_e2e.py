"""Explicit opt-in. Creates a disposable 1C file database and opens only its thin client."""
from pathlib import Path
import sys
import tempfile
import json

from app import Desk
import engine
import mcp_server
import mcp_access
from test_platform_e2e import create_database


def verify(root, platform):
    base = create_database(root, "ib", platform)
    src = root / "src"
    src.mkdir()
    engine.designer(base,platform,["/DumpConfigToFiles",src],root,"dump")
    (src/"Ext").mkdir(exist_ok=True)
    mod = "Ext/ManagedApplicationModule.bsl"
    (src/mod).write_text("""Процедура ПриНачалеРаботыСистемы()
    ПеременнаяТеста = 41;
    ПеременнаяТеста = ПеременнаяТеста + 1;
    ПеременнаяТеста = ПеременнаяТеста + 1;
    ЗавершитьРаботуСистемы(Ложь);
КонецПроцедуры
""", "utf-8-sig")
    engine.designer(base,platform,["/LoadConfigFromFiles",src,"/UpdateDBCfg"],root,"install")
    desk = Desk(root / "desk")
    bid = desk.post("/api/bases", dict(name="Test",kind="file",connection=base["connection"],platform=platform))["id"]
    actor = dict(admin=True,peer="",id="test")
    mcp_server.debug_panel(desk,actor,dict(name="debug_save",connection=base["connection"],arguments=dict(
        base_id=bid,confirm=True,settings=dict(enabled=True,user="",pause=30,port=1550,parameter="Test",external=False))))
    perms = ["debug_read.read","debug_control.write","debug_inspect.read","debug_evaluate.write","debug_modify.write"]
    token = desk.post("/api/mcp/tokens",dict(owner="debug",permissions=dict(bases={bid:perms})))
    with desk.db() as db:
        access = mcp_access.lookup(db,mcp_access.token_digest(token["token"]))
    session = {}
    def call(op, **args):
        name = "debug_"+op
        if mcp_server.mcp_debug.SPECS[name][-1]:
            args["confirm"] = True
        params = dict(name=name,arguments=dict(base_id=bid,**session,**args))
        result = mcp_server.dispatch(desk,{},dict(jsonrpc="2.0",id=1,method="tools/call",params=params),access)[1]["result"]
        assert not result.get("isError"), result
        print(op, result["content"][0]["text"][:220],flush=True)
        return json.loads(result["content"][0]["text"])
    try:
        session["session_id"] = call("start")["session_id"]
        point = dict(path="main/"+mod,line=3)
        call("auto_attach",types=["ManagedClient","ServerEmulation"])
        call("breakpoint_set",**point,condition="ПеременнаяТеста = 41")
        call("client")
        assert call("wait",timeout=25)["stops"]
        targets = call("targets")["items"]
        other = next(i for i in targets if i["kind"] == "ServerEmulation")
        call("detach",target_id=other["id"])
        call("attach",target_id=other["id"])
        assert next(i for i in call("targets")["items"] if i["id"] == other["id"])["threadId"]
        shot = call("snapshot")
        assert shot["frame"]["path"] == point["path"] and shot["variables"][0]["value"] == "41"
        assert call("evaluate",expression="ПеременнаяТеста + 1")["result"] == "42"
        call("set_variable", reference=shot["reference"],name="ПеременнаяТеста",value="50")
        call("step_over")
        assert call("wait")["stops"]
        assert call("variables")["variables"][0]["value"] == "51"
        call("breakpoint_clear")
        call("break_on_error",enabled=True,text="Test")
        call("break_on_error",enabled=False)
        call("continue")
        client = desk.debugger.active[bid].client
        client.wait(35)
        call("stop")
        session.clear()
        session["session_id"] = call("start")["session_id"]
        assert call("scenario",**point,timeout=25,variable="ПеременнаяТеста",expected="41")["matched"]
        desk.debugger.active[bid].client.wait(35)
        call("stop")
        session.clear()
        mcp_server.debug_panel(desk,actor,dict(name="debug_save",connection=base["connection"],arguments=dict(
            base_id=bid,confirm=True,settings=dict(enabled=True,user="",pause=5,port=1550,parameter="Test",external=False))))
        session["session_id"] = call("start")["session_id"]
        call("auto_attach",types=["ManagedClient"])
        call("breakpoint_set",**point)
        call("client")
        assert call("wait",timeout=25)["stops"]
        desk.debugger.active[bid].client.wait(35)
        call("stop")
        with desk.db() as db:
            assert db.execute("SELECT 1 FROM mcp_journal WHERE token_id='watchdog' AND status='success'").fetchone()
        with desk.db() as db:
            assert not db.execute("SELECT 1 FROM designer_reservations").fetchone()
        print("PASS",platform)
    finally:
        desk.debugger.shutdown()


if __name__ == "__main__":
    for exe in sys.argv[1:]:
        assert exe in engine.platforms()
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as folder:
            verify(Path(folder),exe)
