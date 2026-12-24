from datetime import datetime, timedelta, timezone
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
from uuid import uuid4

from app import Desk
import mcp_access
import mcp_server
import mcp_techlog


ORIGINAL = (b'<?xml version="1.0"?>\r\n'
            b'<config xmlns="http://v8.1c.ru/v8/tech-log">\r\n'
            b'  <dump create="true"/>\r\n</config>\r\n')


class TechLogTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        root = Path(temp.name)
        self.config = root / "logcfg.xml"
        self.config.write_bytes(ORIGINAL)
        self.logs = root / "logs"
        self.logs.mkdir()
        self.desk = Desk(root / "profile")
        self.manager = self.desk.techlog
        self.addCleanup(self.stop_monitor)
        self.manager.settings_path.write_text(json.dumps({
            "config": str(self.config), "logs": str(self.logs), "servers": ["server1c", "server1c:1541"],
        }), encoding="utf-8")
        self.base_id = self.add_base("server1c:1541\\buhtest")
        self.admin = self.token(super_access=True)

    def stop_monitor(self):
        self.desk.stopping.set()
        if self.manager.worker:
            self.manager.worker.join(timeout=3)

    def add_base(self, connection):
        base_id = uuid4().hex
        with self.desk.db() as db:
            db.execute("INSERT INTO bases(id,name,kind,connection) VALUES (?,?,?,?)",
                       (base_id, connection, "server", connection))
        return base_id

    def token(self, **args):
        with self.desk.db() as db:
            issued = mcp_access.issue(db, "TechLog test", args.pop("grants", {}), **args)
            return mcp_access.lookup(db, mcp_access.token_digest(issued["token"]))

    def call(self, operation, *, deny=False, token=None, **args):
        reply = mcp_server.invoke_tool(self.desk, token or self.admin,
                                       dict(name="techlog_" + operation, arguments=args), "2025-11-25", False)
        self.assertEqual(bool(reply.get("isError")), deny, reply)
        return reply.get("structuredContent")

    def start(self, **args):
        options = dict(base_id=self.base_id, profile="slow_sql", minutes=5, confirm=True, min_duration_ms=3000)
        return self.call("start", **(options | args))

    def test_failed_rollback_record_does_not_leave_an_empty_capture(self):
        with patch.object(self.manager, "save", side_effect=OSError("disk full")), self.assertRaises(OSError):
            self.manager.start(self.base_id, "slow_sql", 5, True)
        self.assertEqual(list(self.logs.iterdir()), [])
        self.assertEqual(self.config.read_bytes(), ORIGINAL)

    def test_scoped_capture_reads_multiline_and_restores_exact_config(self):
        session_id = self.start()["id"]
        xml = self.config.read_bytes()
        self.assertIn(b'<dump create="true"/>', xml)
        self.assertIn(b'property="p:processName" value="buhtest"', xml)
        self.assertIn(b'property="Durationus" value="3000000"', xml)
        self.start(deny=True)
        process = self.logs / session_id / "rphost_42"
        process.mkdir()
        (process / "26121310.log").write_text(
            "00:55.012345-3200000,DBMSSQL,3,process=rphost,p:processName=buhtest,"
            "Sql='SELECT 1, ''x''\nFROM a',Context='ОбщийМодуль.Тест(5)'\n"
            "01:01.101010-8000000,DBMSSQL,3,p:processName=other\n"
            "02:22.000002-7000000,DBMSSQL,3,p:processName=buhtest,Context='ОбщийМодуль.Тест(9)'\n",
            encoding="utf-8-sig", newline="\n",
        )
        page = self.call("read", session_id=session_id, limit=1, include_details=True)
        self.assertEqual(page["events"][0]["properties"]["sql"], "SELECT 1, 'x'\nFROM a")
        self.assertEqual(page["events"][0]["time"], "2026-12-13T10:00:55.012345")
        page = self.call("read", session_id=session_id, limit=1, cursor=page["next_cursor"])
        self.assertEqual(page["events"][0]["duration_us"], 7_000_000)
        self.assertFalse(page["truncated"])
        stats = self.call("analyze", session_id=session_id)
        self.assertEqual(stats["event_counts"], {"DBMSSQL": 2})
        self.assertEqual(stats["longest"][0]["properties"]["context"], "ОбщийМодуль.Тест(9)")
        self.call("cleanup", session_id=session_id, confirm=True, deny=True)
        self.call("stop", session_id=session_id, confirm=True)
        self.assertEqual(self.config.read_bytes(), ORIGINAL)
        self.call("cleanup", session_id=session_id, confirm=True, deny=True)
        session = self.manager.load(session_id)
        session["finished_at"] = (datetime.now(timezone.utc) - timedelta(minutes=2)).isoformat()
        self.manager.save(session)
        self.assertEqual(self.call("cleanup", session_id=session_id, confirm=True)["state"], "cleaned")
        self.assertFalse(process.exists())

    def test_super_only_local_only_and_preserves_external_config_change(self):
        limited = self.token(grants={self.base_id: ["data_read"]})
        self.assertFalse(mcp_server.available_tool(limited, "techlog_status", None))
        self.call("status", token=limited, deny=True)
        self.start(base_id=self.add_base("remote\\buhtest"), deny=True)
        self.start(confirm=False, deny=True)
        session_id = self.start()["id"]
        changed = self.config.read_bytes().replace(b"</config>", b"<!--external--></config>")
        self.config.write_bytes(changed)
        self.call("stop", session_id=session_id, confirm=True)
        self.assertIn(b"<!--external-->", self.config.read_bytes())
        self.assertNotIn(session_id.encode(), self.config.read_bytes())

    def test_expired_capture_restored_on_startup(self):
        self.config.unlink()
        session = self.manager.load(self.start()["id"])
        self.stop_monitor()
        session["expires_at"] = (datetime.now(timezone.utc) - timedelta(minutes=1)).isoformat()
        self.manager.save(session)
        # Run the first recovery cycle without waiting for the background timer.
        self.desk.stopping.clear()
        with patch.object(self.desk.stopping, "wait", side_effect=lambda seconds: self.desk.stopping.set()):
            self.manager.monitor()
        self.assertFalse(self.config.exists())
        self.assertEqual(self.manager.load(session["id"])["reason"], "expired")

    def test_retention_removes_stopped_capture_and_keeps_active_capture(self):
        stopped = self.start()["id"]
        (self.logs / stopped / "26121310.log").write_text("capture", encoding="utf-8")
        self.call("stop", session_id=stopped, confirm=True)
        finished = self.manager.load(stopped)
        finished["finished_at"] = (datetime.now(timezone.utc) - timedelta(days=8)).isoformat()
        self.manager.save(finished)
        active = self.start()["id"]
        current_config = self.config.read_bytes()

        self.manager.expire_captures(datetime.now(timezone.utc).timestamp())

        self.assertEqual(self.manager.load(stopped)["state"], "cleaned")
        self.assertFalse((self.logs / stopped).exists())
        self.assertTrue((self.logs / active).is_dir())
        self.assertEqual(self.config.read_bytes(), current_config)


if __name__ == "__main__":
    unittest.main()
