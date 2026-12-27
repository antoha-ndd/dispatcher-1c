"""The browser must receive server wall times even for records stored in UTC."""
from datetime import datetime, timezone
from http.client import HTTPMessage
import json
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from app import Desk, Handler, uid
import job_reports


class ServerTimeTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        with patch("engine.discover", return_value=[]):
            self.desk = Desk(Path(temp.name))
        self.local = datetime(2026, 12, 13, 3, 0, 25, 201000).astimezone()
        self.utc = self.local.astimezone(timezone.utc).isoformat()

    def get(self, path):
        request = Handler.__new__(Handler)
        request.path = path
        request.command = "GET"
        request.server = SimpleNamespace(desk=self.desk, hosts={"127.0.0.1:8791"})
        import test_panel_login
        request.server.server_port=8791
        request.headers = HTTPMessage()
        request.headers["Cookie"]=test_panel_login.cookie(self.desk,8791)
        request.headers["Host"] = "127.0.0.1:8791"
        request.headers["X-CSRF"] = self.desk.token
        request.answer = lambda data: data
        return request.do_GET()

    def test_journal_history_and_retry_keep_server_time(self):
        base = self.desk.post("/api/bases", dict(name="Test", kind="file",
                             connection=str(self.desk.root / "empty")))["id"]
        retry = "2026-12-13T03:05:25"
        with self.desk.db() as db:
            db.execute("INSERT INTO jobs VALUES (?,?,?,?,?,?,?,?,?)", (
                uid(), base, "Test", "backup", "queued", self.utc, None, "", json.dumps(dict(retry_at=retry))))
        for path in ("/api/state", "/api/state?view=live", "/api/history?base_id="+base):
            response = self.get(path)
            if path.startswith("/api/state"):
                stamp = datetime.fromisoformat(response["server_now"])
                self.assertEqual(stamp.utcoffset(), datetime.now().astimezone().utcoffset())
                self.assertEqual(response["server_weekday"], stamp.weekday())
            job = response["jobs"][0]
            self.assertEqual(job["created"], self.local.isoformat())
            self.assertEqual(job["retry_at"], datetime.fromisoformat(retry).astimezone().isoformat())
            self.assertIsNone(job["finished"])
        with self.desk.db() as db:
            original = db.execute("SELECT created,json_extract(args,'$.retry_at') FROM jobs").fetchone()
        self.assertEqual(tuple(original), (self.utc, retry))

    def test_backup_card_and_report_agree(self):
        base = self.desk.post("/api/bases", dict(name="Test", kind="file",
                             connection=str(self.desk.root / "empty")))["id"]
        job = uid()
        with self.desk.db() as db:
            db.execute("INSERT INTO jobs VALUES (?,?,?,?,?,?,?,?,?)", (
                job, base, "Test", "backup", "success", self.utc, self.utc, "", "{}"))
            db.execute("INSERT INTO artifacts VALUES (?,?,?,?,?,?)", (
                uid(), job, base, "example.dt", str(self.desk.root / "example.dt"), "dt"))
        copy = self.get("/api/backups?base_id="+base)["items"][0]
        self.assertEqual(copy["created"], self.local.isoformat())
        self.assertEqual(copy["name"], self.local.isoformat()+" · example.dt")
        self.assertEqual(copy["file_name"], "example.dt")
        self.assertEqual(self.get("/api/state")["bases"][0]["last_backup"], self.local.isoformat())
        report = self.get("/api/jobs/"+job+"?view=journal")
        expected = "13.12.2026 03:00:25 UTC"+self.local.isoformat()[-6:]
        self.assertIn(expected, report["content"])
        report = self.get("/api/jobs/"+job+"/report.json")
        self.assertEqual(report["job"]["created"], self.local.isoformat())
        self.assertEqual(report["timing"]["finished"], self.local.isoformat())
        self.assertEqual(job_reports.formatted_time("2026-12-13T03:00:25"), expected)

    def test_utc_sources_follow_server_time(self):
        snapshot = dict(tokens=[dict(created=self.utc)], events=[dict(started=self.utc, finished=None)])
        with patch("mcp_access.snapshot", return_value=snapshot):
            result = self.get("/api/mcp")
        self.assertEqual(result["tokens"][0]["created"], self.local.isoformat())
        self.assertEqual(result["events"][0]["started"], self.local.isoformat())
        with patch("platform_ops.thin_clients", return_value=[dict(saved=self.utc)]):
            self.assertEqual(self.get("/api/platform/thin-client")["clients"][0]["saved"], self.local.isoformat())
