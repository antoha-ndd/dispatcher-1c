"""Debugger contracts and failure paths. All services and debug targets are fakes."""
import json
from pathlib import Path
import tempfile
import threading
import time
import unittest
from unittest.mock import patch

import accounts
import app
import debug_platform as platform
import mcp_access
import mcp_debug
import mcp_server


class Fake:
    dead = False
    exception = ""

    def __init__(self):
        self.cv = threading.Condition()
        self.stops = {2:dict(reason="breakpoint", since=time.monotonic())}
        self.calls = []

    def paused(self):
        return self.stops.copy()

    def resume(self,t):
        self.stops.pop(t)

    def request(self,op,**args):
        self.calls.append((op,args))
        if op == "setBreakpoints":
            return {"breakpoints":[dict(verified=True) for _ in args["breakpoints"]]}
        return {}


def start(s):
    s.last = time.monotonic()
    s.dap = Fake()
    s.files = {"main/Ext/A.bsl": Path("A.bsl")}
    s.extensions = []


class DebugTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.desk = app.Desk(Path(self.tmp.name)/"profile")
        self.addCleanup(self.desk.debugger.shutdown)
        self.a,self.b = [self.desk.post("/api/bases",dict(name=n,kind="file",connection=str(Path(self.tmp.name)/n)))["id"] for n in "ab"]
        self.access = self.issue(["debug_read.read","debug_control.write"])
        self.desk.platforms=["1cv8.exe"]
        self.desk.default="1cv8.exe"
        self.enterContext(patch.object(mcp_debug.debug_dap,"ADAPTER", Path(__file__)))
        self.enterContext(patch.object(mcp_debug.Session,"start",start))

    def issue(self, keys):
        req = dict(owner="test",permissions=dict(bases={self.a:keys,self.b:["debug_evaluate.write"]}))
        result=self.desk.post("/api/mcp/tokens",req)
        with self.desk.db() as db:
            return mcp_access.lookup(db,mcp_access.token_digest(result["token"]))

    def call(self, op, *, access=None, bid=None, **kw):
        return mcp_server.invoke_tool(self.desk,access or self.access,
            dict(name="debug_"+op,arguments=dict(base_id=bid or self.a,**kw)),mcp_server.MODERN,True)

    def enable(self):
        with self.desk.db() as db:
            base=db.execute("SELECT * FROM bases WHERE id=?",(self.a,)).fetchone()
            mcp_debug.save_settings(db,base,dict(enabled=True,port=1550,pause=5,user="",parameter="",external=False))
    def begin(self):
        self.enable()
        return self.call("start",confirm=True)["structuredContent"]["session_id"]

    def test_opt_in_and_rights(self):
        self.assertTrue(self.call("start",confirm=True)["isError"])
        self.assertTrue(self.call("start",bid=self.b,confirm=True)["isError"])
        self.assertTrue(self.call("start")["isError"])
        sid=self.begin()
        other=self.issue(["debug_read.read","debug_control.write"])
        self.assertNotIn("session_id",self.call("status",access=other)["structuredContent"])
        self.assertTrue(self.call("stop",access=other,session_id=sid,confirm=True)["isError"])
        self.assertTrue(self.call("variables",session_id=sid)["isError"])
        point=dict(path="main/Ext/A.bsl",line=3,confirm=True,session_id=sid)
        self.assertTrue(self.call("breakpoint_set",condition="sensitive",**point)["isError"])
        self.assertTrue(self.call("breakpoint_set",**{**point,"path":"../A.bsl"})["isError"])
        self.assertEqual(self.call("breakpoint_set",**point)["structuredContent"]["lines"],[3])
        with self.desk.db() as db:
            self.assertNotIn("sensitive",json.dumps(mcp_access.snapshot(db)))
            self.assertTrue(db.execute("SELECT * FROM designer_reservations").fetchone())
        self.assertTrue(self.call("stop",session_id=sid,confirm=True)["structuredContent"]["closed"])
        with self.desk.db() as db:
            self.assertFalse(db.execute("SELECT * FROM designer_reservations").fetchone())

    def test_revocation_and_rebind(self):
        self.begin()
        s=self.desk.debugger.active[self.a]
        with self.desk.db() as db:
            db.execute("UPDATE mcp_tokens SET revoked='now'")
        self.assertTrue(s.finished.wait(5))
        self.assertFalse(s.dap.stops)
        with self.desk.db() as db:
            self.assertFalse(mcp_debug.settings(db,dict(s.base,connection="other"))["enabled"])

    def test_failed_start(self):
        with patch.object(mcp_debug.Session,"start",side_effect=ValueError("test")):
            self.enable()
            self.assertTrue(self.call("start",confirm=True)["isError"])
        with self.desk.db() as db:
            self.assertFalse(db.execute("SELECT * FROM designer_reservations").fetchone())
        self.assertFalse(self.desk.debugger.starting)

    def test_admin(self):
        for admin,peer in ((False,""),(True,"other")):
            self.assertFalse(accounts.allowed(dict(admin=admin,peer=peer),"POST","/api/debug"))
        for args in (dict(service="x",enabled=True,confirm=True),dict(service="x",enabled=True,restart=True)):
            with self.assertRaises(ValueError):
                mcp_debug.validate("debug_server_mode",args)

    def test_service_rollback(self):
        path=r'"C:\Program Files\1C\ragent.exe" -srvc -d "C:\a -debug b" -debugServerPort 1611'
        self.assertNotIn("-debug",platform.service_options(path)[0])
        saved=[path]
        def config(*args):
            saved.append(args[-1])
        with patch.object(platform,"service_info",side_effect=lambda _: (saved[-1],"Running")), \
                patch.object(platform.mcp_os,"execute",side_effect=config), \
                patch.object(platform.mcp_os,"manage_service"), \
                patch.object(platform.time,"sleep",return_value=None), \
                patch.object(platform,"endpoint",return_value=False):
            with self.assertRaisesRegex(ValueError,"не подтверждено"):
                platform.service("agent",True)
            self.assertEqual(saved,[path,path+" -debug -http",path])
        self.assertEqual(platform.service_options(path)[1],1611)
