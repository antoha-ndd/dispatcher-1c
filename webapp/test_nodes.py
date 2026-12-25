"""Independent Dispatcher instances with real HTTP, WSS, DPAPI and SQLite."""
from concurrent.futures import ThreadPoolExecutor
import hashlib
import http.client
import json
from pathlib import Path
import tempfile
import threading
import time
import unittest

import app
import nodes


def until(predicate, timeout=20):
    end = time.monotonic() + timeout
    while not predicate():
        if time.monotonic() >= end:
            raise AssertionError("Node state timed out")
        time.sleep(.1)


def request(server, path, data=None, headers=None, raw=False):
    conn = http.client.HTTPConnection(*server.server_address, timeout=20)
    try:
        body = data if data is None or isinstance(data, bytes) else json.dumps(data).encode()
        conn.request("GET" if data is None else "POST", path, body,
                     {"Content-Type":"application/json", **(headers or {})})
        response = conn.getresponse()
        body = response.read()
        return response.status, body if raw else (json.loads(body) if body else {})
    finally:
        conn.close()


class NodeTests(unittest.TestCase):
    def start(self, root):
        server = app.LocalServer(("127.0.0.1", 0), app.Handler)
        server.hosts = {f"127.0.0.1:{server.server_port}"}
        server.active_posts = 0
        server.request_lock = threading.Lock()
        server.desk = app.Desk(root)
        for fn, args in [(server.serve_forever, (.05,)), (server.desk.nodes.start, (server,))]:
            threading.Thread(target=fn, args=args, daemon=True).start()
        self.addCleanup(self.stop, server)
        return server

    @staticmethod
    def stop(server):
        if server.desk.stopping.is_set():
            return
        server.desk.stopping.set()
        server.desk.nodes.close()
        server.shutdown()
        server.server_close()
        server.desk.server_panel.reap(shutdown=True)
        server.desk.os_management.close()

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.a = self.start(self.root / "a")
        self.b = self.start(self.root / "b")
        with app.socket.socket() as sock:
            sock.bind(("127.0.0.1", 0))
            self.port = sock.getsockname()[1]
        self.settings = dict(name="Controller", address="127.0.0.1", port=self.port, enabled=True)
        self.action(self.a, "save", self.settings)
        self.action(self.b, "save", dict(self.settings, name="Source", enabled=False))
        self.prefix = "/nodes/" + self.b.desk.nodes.id

    def action(self, server, cmd, data=None, status=200):
        result, value = request(server, "/api/nodes/" + cmd, data or {}, {"X-CSRF":server.desk.token})
        self.assertEqual(result, status, value)
        return value

    def join(self, server, status=200):
        return self.action(server, "join", dict(host="127.0.0.1", port=self.port), status)

    @staticmethod
    def row(server, other):
        return next((p for p in server.desk.nodes.snapshot()["peers"] if p["id"] == other.desk.nodes.id), {})

    def link(self, client):
        self.join(client)
        a = self.row(self.a, client)
        b = self.row(client, self.a)
        self.assertEqual(a["code"], b["code"])
        self.assertFalse(a["outgoing"])
        self.assertTrue(b["outgoing"])
        self.assertEqual(a["state"], "pending")
        self.action(self.a, "accept", dict(a, code="wrong"), 400)
        self.action(self.a, "accept", a)
        until(lambda: self.row(client, self.a).get("state") == "linked" and self.row(self.a,client)["online"])
        self.assertEqual(request(self.a, "/nodes/"+a["id"]+"/api/state")[0], 503)

    def manage(self, source, target):
        until(lambda: self.row(source,target).get("online"))
        self.action(source, "request", self.row(source,target))
        until(lambda: self.row(target,source).get("incoming"))
        self.action(target, "allow", self.row(target,source))
        until(lambda: target.desk.nodes.id in source.desk.nodes.controllers)
        return self.row(source,target), self.row(target,source)

    def pair(self):
        self.link(self.b)
        return self.manage(self.a, self.b)

    def test_control_and_mcp(self):
        a, b = self.pair()
        root = self.prefix
        self.assertEqual(request(self.a, root+"/api/state")[1]["token"], self.b.desk.token)
        self.assertEqual(request(self.b, "/nodes/"+b["id"]+"/api/state")[0], 503)
        self.assertEqual(request(self.a, root+"/api/nodes")[0], 404)
        self.assertEqual(request(self.a, root+"/api/nodes/confirm", a)[0], 404)
        self.assertEqual(request(self.a, root+root+"/api/state")[0], 404)
        self.assertEqual(request(self.a, root+"/api/server/login", {})[0], 403)
        csrf = {"X-CSRF":self.b.desk.token}
        status, login = request(self.a, root+"/api/server/login", {}, csrf)
        self.assertEqual(status, 200, login)
        self.b.desk.server_panel.authorize(login["session"], b["id"].encode())
        status, issued = request(self.a, root+"/api/mcp/tokens", dict(owner="Node", super_access=True), csrf)
        self.assertEqual(status, 200, issued)
        rpc = dict(jsonrpc="2.0", id=1, method="tools/list")
        auth = {"Authorization":"Bearer "+issued["token"]}
        self.assertEqual(request(self.a, "/mcp", rpc, auth)[0], 401)
        self.assertEqual(request(self.a, root+"/mcp", rpc)[0], 401)
        self.assertEqual(request(self.a, root+"/mcp", rpc, dict(auth, Origin="https://invalid"))[0], 403)
        status, result = request(self.a, root+"/mcp", rpc, auth)
        self.assertEqual(status, 200, result.keys())
        self.assertTrue(result["result"]["tools"])
        self.assertEqual(request(self.b, "/mcp", rpc, auth)[0], 401)
        self.action(self.b, "end", b)
        self.assertFalse(self.b.desk.server_panel.sessions)
        with self.b.desk.db() as db:
            self.assertTrue(db.execute("SELECT revoked FROM mcp_tokens WHERE id=?", (issued["id"],)).fetchone()[0])
        until(lambda: not self.a.desk.nodes.controllers)
        self.assertEqual(request(self.a, root+"/mcp", rpc, auth)[0], 503)

    def test_reconnect_after_restart(self):
        a, b = self.pair()
        self.stop(self.b)
        until(lambda: not self.a.desk.nodes.controllers)
        self.b = self.start(self.root / "b")
        self.assertEqual(self.b.desk.nodes.id, a["id"])
        until(lambda: a["id"] in self.a.desk.nodes.controllers)
        self.stop(self.a)
        self.a = self.start(self.root / "a")
        until(lambda: a["id"] in self.a.desk.nodes.controllers)
        self.action(self.a, "remove", a)
        self.assertEqual(request(self.a, self.prefix+"/api/state")[0], 503)
        self.assertFalse(self.a.desk.nodes.snapshot()["peers"])

    def test_reject_retry_and_block(self):
        self.assertEqual(request(self.a, "/api/nodes/accept", {})[0], 403)
        self.action(self.a, "invite", status=400)
        self.join(self.b)
        row = self.row(self.a,self.b)
        self.action(self.a, "reject", row)
        until(lambda: self.row(self.b,self.a)["state"]=="rejected")
        self.join(self.b)
        self.action(self.a, "accept", row, 400)
        third = self.start(self.root / "c")
        self.link(third)
        self.manage(third,self.a)
        self.action(self.a, "block", self.row(self.a,self.b))
        until(lambda: not third.desk.nodes.controllers)
        self.assertFalse(self.row(self.a,third))
        self.assertTrue(self.row(self.a,self.b)["blocked_ip"])
        self.action(self.a, "unblock", self.row(self.a,self.b))
        until(lambda: not self.row(self.b,self.a))
        self.link(self.b)

    def test_reverse_and_revoke(self):
        a,b = self.pair()
        self.action(self.b, "request", b, 400)
        self.action(self.b, "end", b)
        until(lambda: not self.row(self.a,self.b)["managing"])
        b,a = self.manage(self.b,self.a)
        path = "/nodes/"+b["id"]+"/api/state"
        self.assertEqual(request(self.b,path)[1]["token"], self.a.desk.token)
        self.action(self.b, "end", b)
        self.assertEqual(request(self.b,path)[0],503)
        until(lambda: not self.row(self.a,self.b)["managed"])

    def test_multiple_nodes_and_large_mcp_transfer(self):
        first, _ = self.pair()
        third = self.start(self.root / "c")
        self.link(third)
        second,_ = self.manage(self.a,third)
        paths = [self.prefix, "/nodes/" + second["id"]]
        with ThreadPoolExecutor(6) as pool:
            result = list(pool.map(lambda p:request(self.a,p+"/api/state")[1]["token"], paths*5))
        self.assertEqual(result, [self.b.desk.token, third.desk.token]*5)
        token = self.b.desk.post("/api/mcp/tokens", dict(owner="Source",super_access=True))
        auth = {"Authorization":"Bearer "+token["token"]}

        def call(name, **args):
            rpc = dict(jsonrpc="2.0", id=1, method="tools/call",params=dict(name=name,arguments=args))
            status, data = request(self.a, self.prefix+"/mcp", rpc, auth)
            self.assertEqual(status, 200, data)
            self.assertFalse(data["result"].get("isError"), data)
            return json.loads(data["result"]["content"][0]["text"])

        payload = bytes(range(256))*14321
        args = dict(root="super",relative="transfer.bin")
        upload = call("os_upload_begin", **args, size=len(payload),sha256=hashlib.sha256(payload).hexdigest())
        self.assertTrue(upload["http_path"].startswith(self.prefix+"/mcp/files/"))
        status, info = request(self.a, upload["http_path"]+"?offset=0", payload,
                               {**auth, "Content-Type":"application/octet-stream"})
        self.assertEqual(status, 200)
        self.assertEqual(info["offset"], len(payload))
        call("os_upload_commit",id=upload["id"])
        download = call("os_download_begin", **args)
        status, body = request(self.a, download["http_path"], headers=auth, raw=True)
        self.assertEqual(status, 200)
        self.assertEqual(body, payload)
        self.action(self.a, "remove", first)
        self.assertEqual(request(self.a, paths[1]+"/api/state")[1]["token"], third.desk.token)

    def test_pending_restart_cancel_expire(self):
        self.join(self.b)
        row = self.row(self.a,self.b)
        self.assertAlmostEqual(row["expires"] - time.time(), 86400, delta=5)
        self.stop(self.a)
        self.a = self.start(self.root / "a")
        self.assertEqual(self.row(self.a,self.b)["code"], row["code"])
        self.action(self.b, "remove", self.row(self.b,self.a))
        until(lambda: not self.row(self.a,self.b))
        self.link(self.b)
        self.action(self.b, "request", self.row(self.b,self.a))
        until(lambda: self.row(self.a,self.b)["incoming"])
        old = self.row(self.a,self.b)
        self.stop(self.b)
        self.b = self.start(self.root / "b")
        until(lambda: self.row(self.a,self.b)["online"])
        self.assertEqual(self.row(self.b,self.a)["request"], old["request"])
        self.action(self.b,"end",self.row(self.b,self.a))
        until(lambda: not self.row(self.a,self.b)["incoming"])
        self.action(self.b,"request",self.row(self.b,self.a))
        until(lambda: self.row(self.a,self.b)["incoming"])
        self.action(self.a,"allow",old,400)
        with self.a.desk.nodes.lock:
            self.a.desk.nodes.peers[row["id"]]["offer_until"] = int(time.time()) - 1
        until(lambda: not self.row(self.b,self.a)["requested"])
        self.assertFalse(self.row(self.a,self.b)["incoming"])

    def test_offline_revoke_remove(self):
        a,b = self.pair()
        self.stop(self.a)
        self.action(self.b, "end", b)
        self.stop(self.b)
        self.b = self.start(self.root / "b")
        self.a = self.start(self.root / "a")
        until(lambda: self.row(self.a,self.b)["online"])
        self.assertFalse(self.row(self.a,self.b)["managing"])
        self.assertEqual(request(self.a,self.prefix+"/api/state")[0],503)
        self.stop(self.b)
        self.action(self.a,"remove",a)
        self.stop(self.a)
        self.a = self.start(self.root / "a")
        self.b = self.start(self.root / "b")
        until(lambda: not self.row(self.b,self.a))

    def test_parallel_controllers_and_token_isolation(self):
        self.link(self.b)
        third = self.start(self.root / "c")
        self.link(third)
        b,a = self.manage(self.b,self.a)
        self.manage(third,self.a)
        url = "/nodes/"+b["id"]
        rpc = dict(jsonrpc="2.0", id=1, method="tools/list")
        creds = dict(owner="Peer", super_access=True)
        status, issued = request(self.b, url+"/api/mcp/tokens", creds, {"X-CSRF":self.a.desk.token})
        self.assertEqual(status,200)
        auth = {"Authorization":"Bearer "+issued["token"]}
        local = {"Authorization":"Bearer "+self.a.desk.post("/api/mcp/tokens",creds)["token"]}
        self.assertEqual(request(third,url+"/mcp",rpc,auth)[0],401)
        self.assertEqual(request(self.b,url+"/mcp",rpc,auth)[0],200)
        self.action(self.a,"end",a)
        until(lambda: not self.row(self.b,self.a)["managing"])
        self.manage(self.b,self.a)
        self.assertEqual(request(self.b,url+"/mcp",rpc,auth)[0],401)
        self.assertEqual(request(third,url+"/mcp",rpc,local)[0],200)
        self.assertEqual(request(self.a,"/mcp",rpc,local)[0],200)

    def test_control_collision_and_denial(self):
        self.link(self.b)
        # Both endpoints act before either can observe the other request.
        listener, initiator = self.a.desk.nodes, self.b.desk.nodes
        with listener.lock, initiator.lock:
            initiator.action("request", self.row(self.b,self.a))
            listener.action("request", self.row(self.a,self.b))
        until(lambda: self.row(self.b,self.a)["incoming"])
        a,b = self.row(self.a,self.b),self.row(self.b,self.a)
        self.assertEqual(a["request"],b["request"])
        self.assertTrue(a["requested"])
        self.action(self.b,"end",b)
        until(lambda: not self.row(self.a,self.b)["requested"])
        self.assertFalse(listener.controllers or initiator.controllers)

    def test_remove_v1_and_expire_link(self):
        original = self.a.desk.nodes.id
        self.stop(self.a)
        with self.a.desk.db() as db:
            db.execute("CREATE TABLE node_peers(id TEXT)")
            db.execute("INSERT INTO node_peers VALUES('legacy')")
        self.a = self.start(self.root / "a")
        self.assertEqual(self.a.desk.nodes.id, original)
        self.assertFalse(self.a.desk.nodes.snapshot()["peers"])
        with self.a.desk.db() as db:
            self.assertFalse(db.execute("SELECT * FROM sqlite_master WHERE name='node_peers'").fetchone())
        until(lambda: self.a.desk.nodes.listener)
        self.join(self.b)
        row = self.row(self.a,self.b)
        with self.a.desk.nodes.lock:
            self.a.desk.nodes.peers[row["id"]]["expires"] = int(time.time()) - 1
            with self.assertRaises(ValueError):
                self.a.desk.nodes.action("accept", row)
        until(lambda: not self.row(self.b,self.a))

    def test_revoke_interrupts_sessions_and_transfers(self):
        _, b = self.pair()
        desk = self.b.desk
        headers = {"X-CSRF":desk.token}
        path = self.prefix + "/api/server/"
        status, login = request(self.a,path+"login",{},headers)
        self.assertEqual(status,200)
        headers["X-Server-Session"] = login["session"]
        status, reply = request(self.a,path+"terminal-start",dict(shell="cmd",cols=80,rows=25),headers)
        self.assertEqual(status,200,reply)
        terminal = desk.server_panel.sessions[login["session"]].process
        target = self.root / "incomplete.bin"
        status, op = request(self.a,path+"operation-start",
                             dict(action="upload",items=[dict(path=str(target),size=20000)]),headers)
        self.assertEqual(status,200,op)
        job = desk.server_panel.operations.get(op["id"],b["id"])
        self.assertFalse(desk.server_panel.operations.snapshots())
        token = desk.post("/api/mcp/tokens",dict(owner="Local",super_access=True))
        auth = {"Authorization":"Bearer "+token["token"]}
        params = dict(name="os_upload_begin",arguments=dict(root="super",relative="test.bin",
                      size=100,sha256=hashlib.sha256(bytes(100)).hexdigest()))
        rpc = dict(jsonrpc="2.0",id=1,method="tools/call",params=params)
        status,result = request(self.a,self.prefix+"/mcp",rpc,auth)
        self.assertEqual(status,200,result)
        self.assertTrue(desk.os_management.files.transfers)
        self.action(self.b,"end",b)
        self.assertTrue(terminal.stop.is_set())
        self.assertTrue(terminal.done.wait(10))
        until(lambda: job.status == "cancelled")
        self.assertFalse(target.exists())
        self.assertFalse(desk.os_management.files.transfers)

    def test_windows_zip_and_live_log(self):
        from io import BytesIO
        from urllib.parse import urlencode
        import zipfile
        import server_files

        self.pair()
        folder = self.root / "documents"
        folder.mkdir()
        payload = bytes(range(256))*12500
        path = folder / "test.bin"
        path.write_bytes(payload)
        files = [dict(path=str(path), revision=server_files.revision(path.stat()))]
        data = urlencode(dict(items=json.dumps(files), csrf=self.b.desk.token))
        job = app.uid()
        with self.b.desk.db() as db:
            db.execute("INSERT INTO jobs VALUES(?,?,?,?,?,?,?,?,?)",
                       (job,None,"Test","check","success",app.now(),app.now(),"OK","{}"))
        log = http.client.HTTPConnection(*self.a.server_address, timeout=15)
        conn = http.client.HTTPConnection(*self.a.server_address, timeout=15)
        try:
            log.request("GET", self.prefix+"/api/jobs/"+job+"/log")
            events = log.getresponse()
            self.assertEqual(events.status, 200)
            self.assertEqual(events.readline(), b"retry: 1000\n")
            conn.request("POST", self.prefix+"/api/server/download", data,
                         {"Content-Type":"application/x-www-form-urlencoded"})
            response = conn.getresponse()
            self.assertEqual(response.status, 200)
            self.assertTrue(response.chunked)
            with zipfile.ZipFile(BytesIO(response.read())) as archive:
                self.assertEqual(archive.read(path.name), payload)
            events.close()
        finally:
            log.close()
            conn.close()
