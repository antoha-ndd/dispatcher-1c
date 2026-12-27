from contextlib import contextmanager
import base64
from http.client import HTTPConnection
from io import BytesIO
import json
import socket
from types import SimpleNamespace
import threading
import time
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
import zipfile
from unittest.mock import patch

import server_files as files
import server_panel
import server_windows as windows


@contextmanager
def panel_listener(control):
    from app import Handler, LocalServer
    with LocalServer(("127.0.0.1", 0), Handler) as server:
        from unittest.mock import Mock
        control.desk.accounts=Mock()
        control.desk.accounts.resolve.return_value=dict(peer="",id="test",revision="1",admin=True,rights=["windows"])
        server.control = control
        server.desk = control.desk
        server.hosts = {"localhost", "127.0.0.1:" + str(server.server_port)}
        thread = threading.Thread(target=server.serve_forever, args=(.05,))
        thread.start()
        try:
            yield server.server_address
        finally:
            server.shutdown()
            thread.join()


@unittest.skipUnless(os.name == "nt", "Windows")
class ServerPanelTests(unittest.TestCase):
    def setUp(self):
        home = tempfile.TemporaryDirectory()
        self.addCleanup(home.cleanup)
        self.root = Path(home.name)
        self.panel = server_panel.Panel(self.root)
        self.addCleanup(self.panel.reap, True)

    def test_session_scope_and_expiry(self):
        token = self.panel.login(b"local")["session"]
        with self.assertRaises(server_panel.Locked):
            self.panel.call(token, b"another-node", "services", {})
        session = self.panel.authorize(token, b"local")
        session.touched -= server_panel.SESSION_TTL + 1
        with self.assertRaises(server_panel.Locked):
            self.panel.authorize(token, b"local")

    def test_interactive_terminal(self):
        token = self.panel.login(b"local")["session"]
        session = self.panel.sessions[token]
        def call(action, **data):
            return self.panel.call(token, b"local", "terminal-"+action, data)

        with self.assertRaises(ValueError):
            call("start", shell="cmd", cols=0, rows=25)
        tid = call("start", shell="cmd", cols=90, rows=25)["id"]
        with self.assertRaises(ValueError):
            call("start", shell="powershell", cols=90, rows=25)
        with self.assertRaises(ValueError):
            call("stop", id="wrong")
        with self.assertRaises(ValueError):
            call("send", id=tid, data="%%%")
        with self.assertRaises(ValueError):
            call("resize", id=tid, cols=True, rows=30)
        with self.assertRaises(ValueError):
            call("read", id=tid, offset=-1)
        touched = session.touched
        first = call("read", id=tid)
        replay = call("read", id=tid)
        self.assertTrue(base64.b64decode(replay["data"]).startswith(base64.b64decode(first["data"])))
        call("resize", id=tid, cols=110, rows=30)
        self.assertEqual(touched, session.touched)
        # Edit a command before submitting it, using a left arrow and Delete.
        raw = "echo Привех\x1b[D\x1b[3~т\rexit 17\r".encode()
        call("send", id=tid, data=base64.b64encode(raw).decode())
        output = bytearray()
        deadline = time.monotonic()+10
        while time.monotonic()<deadline:
            part = call("read", id=tid, offset=len(output))
            output.extend(base64.b64decode(part["data"]))
            self.assertEqual(len(output), part["offset"])
            if part["eof"]:
                break
        self.assertTrue(part["eof"])
        self.assertIsNone(part["error"])
        self.assertEqual(part["exit_code"], 17)
        self.assertIn("Привет".encode(), output)
        audit = (self.root/"server-panel.jsonl").read_text("utf8")
        self.assertNotIn("Приве", audit)
        self.assertNotIn(base64.b64encode(raw).decode(), audit)

    def test_terminal_expiration_stops_child(self):
        import _winapi
        token = self.panel.login(b"local")["session"]
        session = self.panel.sessions[token]
        start = self.panel.call(token, b"local", "terminal-start", dict(shell="cmd", cols=100, rows=30))
        process = session.process
        script = self.root/"child.py"
        script.write_text("import os,time\nwith open('pid','w') as f: f.write(str(os.getpid()))\ntime.sleep(30)\n")
        data = base64.b64encode(f'"{sys.executable}" -B child.py\r'.encode()).decode()
        self.panel.call(token, b"local", "terminal-send", dict(id=start["id"], data=data))
        pid = self.root/"pid"
        deadline = time.monotonic()+8
        while not (pid.exists() and pid.stat().st_size) and time.monotonic()<deadline:
            time.sleep(.05)
        handle = _winapi.OpenProcess(0x100000, False, int(pid.read_text()))
        try:
            self.assertEqual(_winapi.WaitForSingleObject(handle, 0), 258)
            session.touched -= server_panel.SESSION_TTL+1
            self.panel.reap()
            self.assertTrue(process.done.wait(5))
            self.assertEqual(_winapi.WaitForSingleObject(handle, 2000), 0)
        finally:
            _winapi.CloseHandle(handle)

    def test_early_rejection_keeps_response_while_body_arrives(self):
        desk = SimpleNamespace(server_panel=self.panel, token="test-csrf", stopping=threading.Event())
        control = SimpleNamespace(desk=desk, startup_gate=None, request_lock=threading.Lock(), active_posts=0)
        with panel_listener(control) as address:
            with socket.create_connection(address, timeout=5) as conn, conn.makefile("rb") as stream:
                conn.sendall(b"POST /api/server/login HTTP/1.1\r\nHost: localhost\r\n"
                             b"Content-Type: application/json\r\nContent-Length: 2\r\n\r\n")
                self.assertIn(b" 403 ", stream.readline())
                conn.sendall(b"{}")
                conn.shutdown(socket.SHUT_WR)
                headers, body = stream.read().split(b"\r\n\r\n", 1)
                self.assertIn(b"Content-Length:", headers)
                self.assertIn("error", json.loads(body))

    def test_panel_listener_checks_host_csrf_and_session(self):
        desk = SimpleNamespace(server_panel=self.panel, token="test-csrf", stopping=threading.Event())
        control = SimpleNamespace(desk=desk, startup_gate=None, request_lock=threading.Lock(), active_posts=0)
        with panel_listener(control) as address:
            def post(action="login", *, password="", token="", csrf=desk.token, host="localhost", data=None):
                headers = {"Content-Type": "application/json", "X-CSRF": csrf,
                           "Host": host, "X-Server-Session": token}
                if password:
                    headers["Authorization"] = password
                conn = HTTPConnection(*address, timeout=5)
                try:
                    body = json.dumps(data or {}).encode()
                    conn.request("POST", "/api/server/"+action, body, headers)
                    response = conn.getresponse()
                    payload = response.read()
                    return response.status, json.loads(payload) if response.status == 200 else {}
                finally:
                    conn.close()
            self.assertEqual(post(csrf="")[0], 403)
            self.assertEqual(post(host="unknown.example")[0], 403)
            status, state = post()
            self.assertEqual(status, 200)
            token = state["session"]
            self.panel.authorize(token, b"local:test:1")
            with self.assertRaises(server_panel.Locked):
                self.panel.authorize(token,b"local:another:1")
            with patch.object(windows, "processes", return_value=[]), patch.object(windows, "services", return_value=[]):
                for action in ("processes", "services"):
                    self.assertEqual(post(action)[0], 403)
                    self.assertEqual(post(action, token=token), (200, {"rows": []}))
            self.assertEqual(post("terminal-start", token=token, csrf="")[0], 403)
            with patch.object(windows, "terminal") as terminal:
                status, result = post("terminal-start", token=token, data={"shell":"cmd","cols":80,"rows":25})
                self.assertEqual(status, 200)
                terminal.assert_called_once()
                self.assertEqual(post("terminal-stop", token=token, data={"id":result["id"]})[0], 200)
        self.assertEqual(control.active_posts, 0)

    def test_commander_uses_panel_access_only(self):
        desk = SimpleNamespace(server_panel=self.panel, token="test-csrf", stopping=threading.Event())
        control = SimpleNamespace(desk=desk, startup_gate=None, request_lock=threading.Lock(), active_posts=0)
        with panel_listener(control) as address:
            def post(action, *, password="", csrf=desk.token, host="localhost"):
                headers = {"Host":host, "Content-Type":"application/json", "X-CSRF":csrf}
                if password:
                    headers["Authorization"] = password
                conn = HTTPConnection(*address, timeout=5)
                try:
                    conn.request("POST", "/api/server/"+action, json.dumps({"path":str(self.root)}), headers)
                    response = conn.getresponse()
                    response.read()
                    return response.status
                finally:
                    conn.close()
            self.assertEqual(post("list"), 200)
            self.assertEqual(post("list", csrf=""), 403)
            self.assertEqual(post("list", host="unknown.example"), 403)
            self.assertEqual(post("terminal-start"), 403)
        self.assertEqual(control.active_posts, 0)
        self.assertFalse(self.panel.sessions)

    def test_paths(self):
        for path in (self.root.anchor, "file", r"\\server\share", r"C:\..\x", r"C:\x:y", r"C:\CON"):
            with self.subTest(path=path), self.assertRaises(ValueError):
                files.local(path)

    def test_transfer_atomic_and_conflict(self):
        path = self.root / "sample.txt"
        path.write_bytes(b"old")
        rev = files.listing(str(self.root))["rows"][0]["revision"]
        with self.assertRaises(ValueError):
            files.upload(str(path), BytesIO(b"ab"), 4, rev, lambda: None)
        with self.assertRaises(ValueError):
            files.upload(str(path), BytesIO(b"ab"), 2, None, lambda: None)
        self.assertEqual(path.read_bytes(), b"old")
        self.assertEqual(list(self.root.iterdir()), [path])
        files.upload(str(path), BytesIO(b"ab"), 2, rev, lambda: None)
        self.assertEqual(path.read_bytes(), b"ab")
        with self.assertRaises(ValueError):
            files.file_action("delete", dict(path=str(path), revision=rev, confirm=True))

    def test_editor_encoding_and_concurrent_write(self):
        path = self.root / "пример.ini"
        path.write_bytes("Привет\r\n".encode("cp1251"))
        ref = dict(path=str(path), revision=files.revision(path.stat()), encoding="cp1251")
        text = files.file_action("read", ref)
        data = dict(**ref, text="мир\n", digest=text["digest"])
        with self.assertRaises(ValueError):
            files.file_action("write", {**data, "text": "😀"})
        files.file_action("write", data)
        self.assertEqual(path.read_bytes(), "мир\r\n".encode("cp1251"))
        with self.assertRaises(ValueError):
            files.file_action("write", data)

    def test_zip_selection_and_changed_descendant(self):
        folder = self.root / "Отчёты"
        (folder / "Пусто").mkdir(parents=True)
        nested = folder / "итог.bin"
        nested.write_bytes(b"\x00\xff")
        sibling = self.root / "a.txt"
        sibling.write_bytes(b"abc")

        def ref(path):
            return dict(path=str(path), revision=files.revision(path.stat()))

        for invalid in ([], [ref(folder), ref(nested)], [ref(folder)] * 2,
                        [dict(ref(folder), revision="stale")], [dict(path="C:\\", revision="bad")]):
            with self.assertRaises(ValueError):
                files.archive_entries(invalid)
        entries = files.archive_entries([ref(folder), ref(sibling)])
        out = BytesIO()
        files.write_archive(out, entries)
        with zipfile.ZipFile(out) as archive:
            self.assertTrue(archive.getinfo("Отчёты/Пусто/").is_dir())
            self.assertEqual(archive.read("Отчёты/итог.bin"), nested.read_bytes())
            self.assertEqual(archive.read("a.txt"), b"abc")
        nested.write_bytes(b"changed")
        with self.assertRaises(ValueError):
            files.write_archive(BytesIO(), entries)

    def test_zip_rejects_nested_junction(self):
        import _winapi
        folder = self.root / "download"
        outside = self.root / "outside"
        folder.mkdir()
        outside.mkdir()
        (outside / "other.txt").write_bytes(b"other")
        link = folder / "junction"
        _winapi.CreateJunction(str(outside), str(link))
        try:
            with self.assertRaisesRegex(ValueError, "ссылку"):
                files.archive_entries([dict(path=str(folder), revision=files.revision(folder.stat()))])
        finally:
            link.rmdir()

    def test_folder_lifecycle(self):
        a, b = self.root/"a", self.root/"b"
        files.file_action("mkdir", {"path":str(a)})
        files.file_action("create", {"path":str(a/"test")})
        def ref(path):
            return dict(path=str(path), revision=files.revision(path.stat()))
        with self.assertRaises(ValueError):
            files.file_action("copy", dict(ref(a), destination=str(a/"inner")))
        files.file_action("copy", dict(ref(a), destination=str(b)))
        files.file_action("rename", dict(ref(b/"test"), destination=str(b/"renamed")))
        files.file_action("move", dict(ref(b/"renamed"), destination=str(a/"moved")))
        self.assertTrue((a/"moved").is_file())
        with self.assertRaises(ValueError):
            files.file_action("delete", ref(a))
        files.file_action("delete", dict(ref(a), confirm=True))
        self.assertFalse(a.exists())

    def test_terminate_only_test_child(self):
        with subprocess.Popen([sys.executable, "-c", "import time;time.sleep(40)"],
                              creationflags=subprocess.CREATE_NO_WINDOW) as child:
            try:
                rows = windows.processes()
                row = next(p for p in rows if p["pid"] == child.pid)
                self.assertTrue(next(p for p in rows if p["pid"] == os.getpid())["protected"])
                with patch.object(windows, "processes", return_value=rows):
                    with self.assertRaises(ValueError):
                        windows.terminate(dict(pid=child.pid, started="stale", confirm=True))
                    with self.assertRaises(ValueError):
                        windows.terminate(row)
                    windows.terminate(dict(row, confirm=True))
                    self.assertEqual(child.wait(timeout=5), 1)
            finally:
                if child.poll() is None:
                    child.kill()

    def test_service_state_and_protection(self):
        service = dict(name="Fixture", protected=False, state="Running", mode="Auto")
        request = dict(name="Fixture", action="restart", confirm=True)
        with patch.object(windows, "services", return_value=[service]), patch.object(windows.mcp_os, "manage_service") as call:
            windows.service(request)
            call.assert_called_once_with({"services":{"Fixture":["restart"]}}, "Fixture", "restart", True, wait_for_state=True)
            for change in (dict(protected=True), dict(mode="Disabled"), dict(state="Stopped")):
                with patch.object(windows, "services", return_value=[{**service, **change}]), self.assertRaises(ValueError):
                    windows.service(request)
            self.assertEqual(call.call_count, 1)
