"""Independent Dispatcher instances with real HTTP, WSS, DPAPI and SQLite."""
from concurrent.futures import ThreadPoolExecutor
import hashlib
import http.client
import json
from pathlib import Path
import socket
import tempfile
import threading
import time
import unittest
from unittest.mock import patch

import app
import nodes
import test_panel_login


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
                     {"Content-Type":"application/json", "Cookie":server.cookie, **(headers or {})})
        response = conn.getresponse()
        body = response.read()
        return response.status, body if raw else (json.loads(body) if body else {})
    finally:
        conn.close()


class RetryTests(unittest.TestCase):
    def test_deadlines_and_limit(self):
        retry = nodes.Retry()
        policy = dict(nodes.DEFAULT_RECOVERY, initial_delay=3, max_delay=10)
        with patch.object(nodes.time, "monotonic", return_value=100), patch.object(nodes.time, "time", return_value=500):
            for count, delay in [(0,3), (1,6), (2,10), (100000,10)]:
                retry.attempts = count
                retry.schedule(policy)
                self.assertEqual((retry.due, retry.next_at), (100+delay, 500+delay))
            retry.schedule(dict(policy, max_attempts=1))
            self.assertIsNone(retry.due)
            self.assertIsNone(retry.next_at)
            retry.schedule(dict(policy, enabled=False))
            self.assertIsNone(retry.due)


class NodeTests(unittest.TestCase):
    def start(self, root, setup=True):
        server = app.LocalServer(("127.0.0.1", 0), app.Handler)
        server.hosts = {f"127.0.0.1:{server.server_port}"}
        server.active_posts = 0
        server.request_lock = threading.Lock()
        server.desk = app.Desk(root)
        server.cookie = test_panel_login.cookie(server.desk,server.server_port) if setup else ''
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

    def test_join_peer_closes_after_acknowledgement(self):
        receive = nodes.receive
        replies = []
        def close_after_reply(ws):
            data = receive(ws)
            if "submitted" in data:
                replies.append(data["submitted"])
                ws.close()
            return data

        with patch.object(nodes, "receive", close_after_reply):
            self.join(self.b)
        self.assertEqual(len(replies), 1)
        for server in (self.a, self.b):
            peer, = server.desk.nodes.peers.values()
            self.assertEqual(peer["pairing"], replies[0])
            self.assertEqual(peer["ip"], "127.0.0.1")
            self.assertEqual(peer["state"], "pending")
            self.assertFalse(peer["grant"])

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
        user=self.a.desk.accounts.resolve(self.a.cookie.split("=",1)[1])
        scope=":".join((b["id"],user["id"],user["revision"])).encode()
        self.b.desk.server_panel.authorize(login["session"],scope)
        with self.assertRaises(ValueError):
            self.b.desk.server_panel.authorize(login["session"],b["id"].encode())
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
        conn = http.client.HTTPConnection(*self.a.server_address, timeout=10)
        try:
            init = dict(rpc, method="initialize", params=dict(protocolVersion="2025-11-25",
                        clientInfo=dict(name="Node client", version="2.1")))
            conn.request("POST", root+"/mcp", json.dumps(init), {**auth, "Content-Type":"application/json"})
            response = conn.getresponse()
            self.assertEqual(response.status, 200, response.read())
            session = response.getheader("Mcp-Session-Id")
            self.assertTrue(session)
        finally:
            conn.close()
        call = dict(rpc, method="tools/call", params={"name":"list_infobases"})
        self.assertEqual(request(self.a, root+"/mcp", call, {**auth, "Mcp-Session-Id":session})[0], 200)
        event = request(self.a, root+"/api/mcp", headers=csrf)[1]["events"][0]
        self.assertEqual((event["owner"], event["client_name"], event["client_version"]), ("Node","Node client","2.1"))
        self.assertEqual(request(self.a, root+"/api/mcp/activity", headers=csrf)[1]["calls"], [])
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

    def recovery(self):
        return self.row(self.b, self.a)["recovery"]

    def test_recovery_settings_and_manual_mode(self):
        self.link(self.b)
        a, b = self.row(self.a,self.b), self.row(self.b,self.a)
        self.assertIsNone(a["recovery"])
        self.assertEqual(b["recovery"], dict(nodes.DEFAULT_RECOVERY, status="online", attempts=0, next_at=None))
        settings = dict(b, enabled=False, initial_delay=5, max_delay=90, max_attempts=3)
        for invalid in [dict(enabled=1), dict(code="wrong"), dict(initial_delay=0), dict(initial_delay=True),
                        dict(max_delay=4), dict(max_delay=3601), dict(max_attempts=3.5),
                        dict(max_attempts=-1), dict(max_attempts=1001)]:
            self.action(self.b, "recovery", dict(settings, **invalid), 400)
        self.action(self.a, "recovery", dict(settings,id=a["id"]), 400)
        self.action(self.a, "reconnect", a, 400)
        self.action(self.b, "reconnect", b, 400)
        socket = self.b.desk.nodes.connected[b["id"]]
        self.action(self.b, "recovery", settings)
        self.assertIs(self.b.desk.nodes.connected[b["id"]], socket)
        # Neither side's intentional changes of role count as a link failure.
        self.manage(self.a, self.b)
        self.stop(self.b)
        until(lambda: not self.row(self.a,self.b)["online"])
        self.b = self.start(self.root / "b")
        until(lambda: a["id"] in self.a.desk.nodes.controllers)
        self.assertEqual(self.recovery(), dict(enabled=False, initial_delay=5, max_delay=90,
                                              max_attempts=3, attempts=0, status="online", next_at=None))
        self.action(self.a, "save", dict(self.settings, enabled=False))
        until(lambda: self.recovery()["status"] == "manual")
        self.assertIsNone(self.recovery()["next_at"])
        self.action(self.a, "save", self.settings)
        self.assertEqual(request(self.a, self.prefix+"/api/state")[0], 503)
        self.action(self.b, "reconnect", b)
        until(lambda: a["id"] in self.a.desk.nodes.controllers)
        self.assertEqual(request(self.a, self.prefix+"/api/state")[1]["token"], self.b.desk.token)
        self.action(self.a, "end", self.row(self.a,self.b))
        until(lambda: self.row(self.b,self.a)["online"] and not self.row(self.b,self.a)["managed"])

    def test_recovery_limit_and_reconfiguration(self):
        a, b = self.pair()
        settings = dict(b, enabled=True, initial_delay=1, max_delay=1, max_attempts=1)
        self.action(self.b, "recovery", settings)
        with patch.object(self.b.desk.nodes, "open", side_effect=ConnectionRefusedError) as attempt:
            self.action(self.a, "save", dict(self.settings, enabled=False))
            until(lambda: self.recovery()["status"] == "waiting")
            self.assertEqual(self.recovery()["attempts"], 0)
            self.assertAlmostEqual(self.recovery()["next_at"], time.time()+1, delta=.5)
            until(lambda: self.recovery()["status"] == "exhausted")
            self.assertEqual(self.recovery()["attempts"], 1)
            self.assertIsNone(self.recovery()["next_at"])
            self.action(self.a, "save", self.settings)
            self.action(self.b, "recovery", dict(settings, initial_delay=120, max_delay=120))
            self.assertEqual(self.recovery()["status"], "waiting")
            self.assertAlmostEqual(self.recovery()["next_at"], time.time()+120, delta=1)
            self.action(self.b, "recovery", dict(settings, enabled=False))
            self.assertEqual(self.recovery()["status"], "manual")
            self.assertEqual(attempt.call_count, 1)
        self.action(self.b, "recovery", settings)
        until(lambda: a["id"] in self.a.desk.nodes.controllers)
        self.assertEqual(self.recovery()["attempts"], 0)
        self.assertIsNone(self.recovery()["next_at"])

    def test_recovery_manual_override_and_delete_offline(self):
        self.link(self.b)
        b = self.row(self.b,self.a)
        self.action(self.b, "recovery", dict(b, enabled=True, initial_delay=3600, max_delay=3600, max_attempts=0))
        self.action(self.a, "save", dict(self.settings, enabled=False))
        until(lambda: self.recovery()["status"] == "waiting")
        self.action(self.a, "save", self.settings)
        with self.b.desk.nodes.lock:
            self.b.desk.nodes.action("reconnect", b)
            with self.assertRaises(ValueError):
                self.b.desk.nodes.action("reconnect", b)
        until(lambda: self.recovery()["status"] == "online")
        self.action(self.b, "recovery", b | nodes.DEFAULT_RECOVERY | {"enabled":False})
        self.action(self.a, "save", dict(self.settings, enabled=False))
        until(lambda: self.recovery()["status"] == "manual")
        self.action(self.b, "remove", b)
        self.action(self.b, "reconnect", b, 400)
        self.action(self.a, "save", self.settings)
        until(lambda: not self.row(self.a,self.b))
        self.assertNotIn(b["id"], self.b.desk.nodes.retries)

    def test_recovery_abrupt_disconnect_isolated_per_peer(self):
        a, b = self.pair()
        other = self.start(self.root / "other")
        with socket.socket() as sock:
            sock.bind(("127.0.0.1", 0))
            port = sock.getsockname()[1]
        self.action(other, "save", dict(self.settings, name="Other", port=port))
        self.action(self.b, "join", dict(host="127.0.0.1", port=port))
        self.action(other, "accept", self.row(other,self.b))
        until(lambda: self.row(self.b,other)["state"] == "linked" and self.row(self.b,other)["online"])
        second = self.row(self.b,other)
        self.action(self.b, "recovery", second | nodes.DEFAULT_RECOVERY | {"enabled":False})
        connections = self.b.desk.nodes.connected
        previous, unchanged = connections[b["id"]], connections[second["id"]]
        previous.socket.shutdown(socket.SHUT_RDWR)
        until(lambda: self.recovery()["status"] == "waiting")
        until(lambda: self.recovery()["status"] == "online" and a["id"] in self.a.desk.nodes.controllers)
        self.assertIsNot(connections[b["id"]], previous)
        self.assertIs(connections[second["id"]], unchanged)
        self.assertEqual(self.row(self.b,self.a)["code"], b["code"])
        self.assertEqual(request(self.a, self.prefix+"/api/state")[1]["token"], self.b.desk.token)
        unchanged.socket.shutdown(socket.SHUT_RDWR)
        until(lambda: self.row(self.b,other)["recovery"]["status"] == "manual")
        self.assertEqual(self.recovery()["status"], "online")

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
        def sources():
            return {u["peer"] for u in request(self.a,"/api/users")[1]["imported"]}
        until(lambda:sources()=={self.b.desk.nodes.id,third.desk.nodes.id})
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
        self.assertEqual(sources(),{third.desk.nodes.id})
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
        owner = desk.server_panel.sessions[login["session"]].scope.decode()
        self.assertTrue(owner.startswith(b["id"]+":"))
        job = desk.server_panel.operations.get(op["id"],owner)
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
            log.request("GET", self.prefix+"/api/jobs/"+job+"/log",headers={"Cookie":self.a.cookie})
            events = log.getresponse()
            self.assertEqual(events.status, 200)
            self.assertEqual(events.readline(), b"retry: 1000\n")
            conn.request("POST", self.prefix+"/api/server/download", data,
                         {"Content-Type":"application/x-www-form-urlencoded","Cookie":self.a.cookie})
            response = conn.getresponse()
            self.assertEqual(response.status, 200)
            self.assertTrue(response.chunked)
            with zipfile.ZipFile(BytesIO(response.read())) as archive:
                self.assertEqual(archive.read(path.name), payload)
            events.close()
        finally:
            log.close()
            conn.close()
