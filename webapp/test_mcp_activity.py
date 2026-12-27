"""Live MCP calls, identity isolation and upgrades on a temporary dispatcher."""
from concurrent.futures import ThreadPoolExecutor
from http.client import HTTPConnection
import json
from pathlib import Path
import tempfile
import threading
import unittest
from unittest.mock import patch

import app
import mcp_access
import mcp_server
import test_panel_login


class ActivityTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        with patch("engine.discover", return_value=[]):
            self.desk = app.Desk(Path(tmp.name))
        server = self.server = app.LocalServer(("127.0.0.1", 0), app.Handler)
        server.desk = self.desk
        server.hosts = {f"127.0.0.1:{server.server_port}"}
        server.active_posts = 0
        server.request_lock = threading.Lock()
        threading.Thread(target=server.serve_forever, args=(.05,), daemon=True).start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        self.addCleanup(self.desk.os_management.close)
        self.auth = {"Cookie":test_panel_login.cookie(self.desk, server.server_port), "X-CSRF":self.desk.token}
        self.issued = self.desk.post("/api/mcp/tokens", dict(owner="Анна", super_access=True))

    def http(self, path, headers, body=None, method=None):
        conn = HTTPConnection(*self.server.server_address, timeout=10)
        try:
            conn.request(method or ("POST" if body else "GET"), path, json.dumps(body) if body else None,
                         {"Content-Type":"application/json", **headers})
            response = conn.getresponse()
            return response.status, response.headers, json.loads(response.read() or b"{}")
        finally:
            conn.close()

    def rpc(self, method, params, session="", issued=None, **headers):
        headers["Authorization"] = "Bearer "+(issued or self.issued)["token"]
        if session:
            headers["Mcp-Session-Id"] = session
        return self.http("/mcp", headers, dict(jsonrpc="2.0", id=1, method=method, params=params))

    def initialize(self, name, version):
        status, headers, result = self.rpc("initialize", dict(protocolVersion="2025-11-25",
                                                clientInfo=dict(name=name, version=version)))
        self.assertEqual(status, 200, result)
        return headers.get("Mcp-Session-Id")

    def snapshot(self):
        return self.http("/api/mcp", self.auth)[2]

    def live(self):
        status, _, data = self.http("/api/mcp/activity", self.auth)
        self.assertEqual(status, 200, data)
        return data["calls"]

    def test_two_clients_on_one_token_and_no_guessing(self):
        a = self.initialize("Codex", "1.2")
        b = self.initialize("Клиент 2", "3.4")
        self.assertTrue(a and b and a != b)
        params = dict(name="list_infobases")
        other = self.desk.post("/api/mcp/tokens", dict(owner="Другой", super_access=True))
        self.assertEqual(self.rpc("tools/call", params, a, other)[0], 404)
        for session in (a, b, a, ""):
            self.assertEqual(self.rpc("tools/call", params, session)[0], 200)
        data = self.snapshot()
        calls = data["events"][:4]
        self.assertEqual([(x["owner"],x["client_name"],x["client_version"]) for x in calls],
                         [("Анна","",""),("Анна","Codex","1.2"),("Анна","Клиент 2","3.4"),("Анна","Codex","1.2")])
        clients = next(t for t in data["tokens"] if t["owner"]=="Анна")["clients"]
        self.assertEqual(clients, [dict(name="Codex",version="1.2"),dict(name="Клиент 2",version="3.4")])
        for secret in (a, b, self.issued["token"], other["token"]):
            self.assertNotIn(secret, json.dumps(data))
        self.assertEqual(self.http("/mcp", {"Authorization":"Bearer "+self.issued["token"],
                                            "Mcp-Session-Id":a}, method="DELETE")[0], 204)
        self.assertEqual(self.rpc("tools/call", params, a)[0], 404)
        self.desk.post("/api/mcp/tokens/revoke", dict(id=self.issued["id"]))
        self.assertEqual(self.rpc("tools/call", params, b)[0], 401)
        self.assertEqual(self.snapshot()["events"][1:5], calls)

    def test_live_modern_call_during_execution(self):
        self.assertEqual(self.http("/api/mcp/activity", {})[0], 401)
        self.assertEqual(self.http("/api/mcp/activity", {"Cookie":self.auth["Cookie"]})[0], 403)
        entered, release = threading.Event(), threading.Event()

        def run(*args):
            entered.set()
            release.wait(8)
            return {"infobases":[]}

        version = mcp_server.MODERN
        headers = {"MCP-Protocol-Version":version,"Mcp-Method":"tools/call","Mcp-Name":"list_infobases"}
        meta = {mcp_server.PROTOCOL_KEY:version,mcp_server.CAPABILITIES_KEY:{},
                mcp_server.CLIENT_KEY:dict(name="Аналитика",version="2.0",owner="Чужой")}
        self.assertEqual(self.rpc("server/discover", {"_meta":meta}, **{
            "MCP-Protocol-Version":version,"Mcp-Method":"server/discover"})[0], 200)
        self.assertEqual(self.snapshot()["tokens"][0]["clients"], [dict(name="Аналитика",version="2.0")])
        self.assertEqual(self.live(), [])
        params = dict(name="list_infobases", _meta=meta)
        with patch("mcp_server.call_tool", side_effect=run), ThreadPoolExecutor(1) as pool:
            result = pool.submit(self.rpc, "tools/call", params, **headers)
            try:
                self.assertTrue(entered.wait(4))
                call, = self.live()
                self.assertEqual((call["client_name"], call["client_version"], call["owner"]),
                                 ("Аналитика", "2.0", "Анна"))
                self.assertEqual(call["token_id"], self.issued["id"][:8])
                self.assertEqual(call["service"], "Карточки баз")
                self.assertNotIn("target", call)
                self.assertNotIn("arguments", call)
            finally:
                release.set()
            self.assertEqual(result.result()[0], 200)
        self.assertEqual(self.live(), [])
        self.assertEqual(self.snapshot()["events"][0]["client_version"], "2.0")

    def test_all_running_calls_no_panel_requests_and_no_transfer_chunks(self):
        with self.desk.db() as db:
            for i in range(55):
                mcp_access.start_event(db, self.issued, "query_infobase", client=("Codex",str(i)))
            mcp_access.start_event(db, self.issued, "os_transfer_http_get")
            mcp_access.start_event(db, dict(id="web",owner="Веб"), "query_infobase")
            mcp_access.start_event(db, self.issued, "get_cluster_infobase_settings")
            mcp_access.start_event(db, self.issued, "get_cluster_infobase_settings", "a"*32)
        rows = self.live()
        self.assertEqual(len(rows), 57)
        self.assertEqual([x["service"] for x in rows[-2:]], ["Базы и процессы кластеров","Сеансы и блокировки"])
        self.assertEqual(len(self.snapshot()["tokens"][0]["clients"]), 10)

    def test_legacy_journal_and_invalid_labels(self):
        with self.desk.db() as db:
            for column in ("client_name","client_version"):
                db.execute("ALTER TABLE mcp_journal DROP COLUMN "+column)
            mcp_access.prepare(db)
            mcp_access.prepare(db)
        self.assertEqual(self.snapshot()["events"][0]["client_name"], "")
        for name in (self.issued["token"], "x\nbad", [], "a"*101, "x\u202e", None):
            self.assertIsNone(self.initialize(name, "1"))
        session = self.initialize("Editor", self.issued["token"])
        self.rpc("tools/call", dict(name="list_infobases"), session)
        data = self.snapshot()
        self.assertEqual(data["events"][0]["client_version"], "")
        self.assertNotIn(self.issued["token"], json.dumps(data))
