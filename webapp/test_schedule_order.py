"""Scheduled operations must keep their per-base order across workers and restarts."""
from datetime import datetime
import json
from pathlib import Path
import tempfile
import threading
import unittest
from unittest.mock import patch

from app import Desk


class ScheduleOrderTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        with patch("engine.discover", return_value=[]):
            self.desk = Desk(Path(temp.name))
        self.bases = [self.desk.post("/api/bases", dict(
            name=name, kind="file", connection=str(self.desk.root / name)))["id"] for name in ("A", "B")]
        self.a, self.b = self.bases
        self.desk.post("/api/settings", dict(job_workers=2))

    def schedule(self, actions, *, bases=None, retries=0):
        identifier = self.desk.post("/api/group-schedules", dict(
            name="Обслуживание", time="00:00", days=list(range(7)), base_ids=bases or self.bases,
            actions=actions, retries=retries, confirm=True))["id"]
        with self.desk.db() as db:
            db.execute("UPDATE group_schedules SET last_day='' WHERE id=?", (identifier,))
            self.desk.queue_group_schedules(db, datetime.now())
            return [row[0] for row in db.execute(
                "SELECT id FROM jobs WHERE json_extract(args,'$.group_schedule')=? ORDER BY rowid", (identifier,))]

    def statuses(self, ids):
        return [self.desk.detail(i)["job"]["status"] for i in ids]

    def test_journal_groups_runs_and_previews_only_the_selected_base(self):
        ids = self.schedule(["backup", "repair_db"])
        self.assertEqual(self.desk.cancellation_preview(ids[0])["actions"], ["backup", "repair_db"])
        self.assertEqual(self.desk.cancellation_preview(ids[1])["actions"], ["repair_db"])
        self.assertEqual(self.statuses(ids), ["queued"] * 4)
        state = self.desk.state()
        self.assertEqual({j["id"] for j in state["group_schedules"][0]["last_jobs"]}, set(ids))
        self.assertEqual(len({j["run_id"] for j in state["jobs"]}), 1)
        self.assertTrue(all(j["run_id"] and not j["started"] for j in state["jobs"]))
        job, _ = self.desk.claim_job()
        with self.assertRaises(ValueError):
            self.desk.cancellation_preview(job["id"])
        self.desk.finish_job(job, "error", "Ошибка доступа к каталогу")
        day = state["jobs"][-1]["created"][:10]
        result = self.desk.history(action="backup", search="ОШИБКА ДОСТУПА", since=day, until=day, status="failed")
        self.assertEqual(result["total"], 1)
        self.assertEqual(result["jobs"][0]["id"], job["id"])
        self.assertTrue(result["jobs"][0]["started"])
        self.assertEqual(self.desk.history(until="2000-01-01")["total"], 0)
        with self.assertRaises(ValueError):
            self.desk.history(since="2026-03-01", until="2026-02-01")

    def release_retry(self):
        with self.desk.db() as db:
            changed = db.execute("""UPDATE jobs SET args=json_set(args,'$.retry_at','2000-01-01T00:00:00')
                WHERE status='queued' AND json_extract(args,'$.retry_at') IS NOT NULL""")
            self.assertEqual(changed.rowcount, 1)

    def test_retry_reserves_only_its_base_even_on_last_step_and_after_restart(self):
        first, last = self.schedule(["reindex_db", "backup"], bases=[self.a], retries=1)
        manual = self.desk.post("/api/jobs", dict(base_id=self.a, action="check"))["id"]
        later = self.schedule(["backup", "repair_db"], bases=[self.a])
        other = self.desk.post("/api/jobs", dict(base_id=self.b, action="check"))["id"]
        job, _ = self.desk.claim_job()
        self.assertEqual(job["id"], first)
        self.desk.finish_job(job, "success", "Готово")
        job, _ = self.desk.claim_job()
        self.assertEqual(job["id"], last)
        self.desk.finish_job(job, "error", "Ошибка копирования")
        self.desk = Desk(self.desk.root)
        parallel, _ = self.desk.claim_job()
        self.assertEqual(parallel["id"], other)
        self.assertIsNone(self.desk.claim_job())
        self.release_retry()
        retry, _ = self.desk.claim_job()
        self.assertEqual(json.loads(retry["args"])["retry_of"], last)
        self.desk.finish_job(retry, "success", "Готово")
        for expected in [manual, *later]:
            job, _ = self.desk.claim_job()
            self.assertEqual(job["id"], expected)
            self.desk.finish_job(job, "success", "Готово")

    def test_exhausted_retries_cancel_only_later_steps_of_this_run(self):
        ids = self.schedule(["backup", "repair_db", "backup"], retries=1)
        future = self.schedule(["backup", "reindex_db"], bases=[self.a])
        first, _ = self.desk.claim_job()
        self.desk.finish_job(first, "error", "Первая попытка")
        self.desk = Desk(self.desk.root)
        self.assertEqual(self.statuses(ids[:3]), ["error", "queued", "queued"])
        other, _ = self.desk.claim_job()
        self.assertEqual(other["id"], ids[3])
        self.assertIsNone(self.desk.claim_job())
        self.release_retry()
        retry, _ = self.desk.claim_job()
        self.assertEqual(json.loads(retry["args"])["retry_of"], first["id"])
        self.desk.finish_job(retry, "error", "Последняя попытка")
        self.assertEqual(self.statuses(ids), ["error", "cancelled", "cancelled", "running", "queued", "queued"])
        self.assertEqual(self.statuses(future), ["queued", "queued"])
        self.assertEqual(self.desk.claim_job()[0]["id"], future[0])
        self.desk.finish_job(other, "warning", "Предупреждение")
        self.assertEqual(self.desk.claim_job()[0]["id"], ids[4])

    def test_cancelling_a_pending_step_keeps_the_prefix_and_reports_the_cause(self):
        ids = self.schedule(["backup", "repair_db", "backup"], bases=[self.a])
        first, _ = self.desk.claim_job()
        self.desk.post("/api/jobs/cancel", dict(id=ids[1]))
        self.assertEqual(self.statuses(ids), ["running", "cancelled", "cancelled"])
        self.desk.finish_job(first, "success", "Готово")
        self.assertIsNone(self.desk.claim_job())
        report = json.loads((self.desk.root / "jobs" / ids[2] / "report.json").read_text(encoding="utf-8"))
        self.assertIn("шаг 2", report["job"]["message"].lower())
        self.assertEqual(report["job"]["cancelled_by"], ids[1])

    def test_restart_does_not_resume_steps_from_an_interrupted_run(self):
        ids = self.schedule(["backup", "repair_db"])
        self.assertEqual(self.desk.claim_job()[0]["id"], ids[0])
        self.desk = Desk(self.desk.root)
        self.assertEqual(self.statuses(ids), ["interrupted", "cancelled", "queued", "queued"])
        self.assertEqual(self.desk.claim_job()[0]["id"], ids[2])
        self.assertIsNone(self.desk.claim_job())

    def test_group_schedule_runs_with_historical_interruption(self):
        failed=self.desk.post("/api/jobs",dict(base_id=self.a,action="backup"))["id"]
        self.desk.finish_job(self.desk.claim_job()[0],"interrupted","Ответ потерян")
        self.assertEqual(self.desk.detail(failed)["job"]["status"],"interrupted")
        ids=self.schedule(["backup"],bases=[self.a])
        self.assertEqual(self.desk.claim_job()[0]["id"],ids[0])

    def test_upgrade_cancels_old_failed_run_but_keeps_successful_retry(self):
        ids = self.schedule(["backup", "reindex_db"], retries=1)
        first, _ = self.desk.claim_job()
        other, _ = self.desk.claim_job()
        self.desk.finish_job(first, "error", "Первая попытка")
        self.release_retry()
        retry, _ = self.desk.claim_job()
        self.assertEqual(json.loads(retry["args"])["retry_of"], first["id"])
        self.desk.finish_job(retry, "success", "Копия готова")
        # A previous version left the next step queued after a final error.
        with self.desk.db() as db:
            db.execute("UPDATE jobs SET status='error' WHERE id=?", (other["id"],))
        self.desk = Desk(self.desk.root)
        self.assertEqual(self.statuses(ids), ["error", "queued", "error", "cancelled"])
        self.assertEqual(self.desk.claim_job()[0]["id"], ids[1])
        self.assertIsNone(self.desk.claim_job())

    def test_cancel_retry_and_repeat_manually_does_not_reopen_the_run(self):
        ids = self.schedule(["backup", "reindex_db"], bases=[self.a], retries=2)
        first, _ = self.desk.claim_job()
        self.desk.finish_job(first, "error", "Первая попытка")
        self.release_retry()
        retry, _ = self.desk.claim_job()
        self.desk.finish_job(retry, "error", "Вторая попытка")
        pending = self.desk.history(base_id=self.a, status="active")["jobs"]
        self.assertEqual([row["schedule_step"] for row in pending], [0, 1])
        self.assertIsNotNone(pending[0]["retry_at"])
        self.desk.post("/api/jobs/cancel", dict(id=pending[0]["id"]))
        self.assertEqual(self.statuses(ids), ["error", "cancelled"])
        manual = self.desk.post("/api/jobs/requeue", dict(id=retry["id"]))["id"]
        job, _ = self.desk.claim_job()
        self.assertEqual(job["id"], manual)
        self.assertEqual(json.loads(job["args"]), dict(trigger="retry", retry_of=retry["id"]))
        self.desk.finish_job(job, "success", "Готово")
        self.assertIsNone(self.desk.claim_job())

    def test_forced_stop_cancels_remaining_steps_for_one_base(self):
        ids = self.schedule(["backup", "repair_db"])
        claimed = self.desk.claim_job()
        self.desk.post("/api/jobs/stop", dict(id=ids[0], confirm=True))
        with patch.object(self.desk, "execute") as execute:
            self.desk.run_queued_job(*claimed)
        execute.assert_not_called()
        self.assertEqual(self.statuses(ids), ["interrupted", "cancelled", "queued", "queued"])
        self.assertEqual(self.desk.claim_job()[0]["id"], ids[2])
        base = next(b for b in self.desk.state()["bases"] if b["id"] == self.a)
        self.assertEqual(base["last_status"], "interrupted")

    def test_pool_finishes_other_base_while_first_is_busy_then_stops_on_error(self):
        ids = self.schedule(["backup", "reindex_db", "backup"])
        busy, release, completed = threading.Event(), threading.Event(), threading.Event()
        started = {base: [] for base in self.bases}
        errors = []

        def run(job):
            base = job["base_id"]
            started[base].append(job["id"])
            if job["id"] == ids[0]:
                busy.set()
                if not release.wait(10):
                    errors.append("Первая база не разблокирована")
            elif base == self.b and not busy.wait(10):
                errors.append("Нет параллельного запуска")
            status = "error" if job["id"] == ids[1] else "success"
            self.desk.finish_job(job, status, status)
            if job["id"] == ids[5]:
                release.set()
            if status == "error":
                completed.set()
            return status, status, None

        with patch.object(self.desk, "run_job", side_effect=run), patch.object(
                self.desk, "refresh_configuration", return_value=False):
            worker = threading.Thread(target=self.desk.worker)
            worker.start()
            try:
                self.assertTrue(completed.wait(15))
                self.assertEqual(self.statuses(ids), ["success", "error", "cancelled"] + ["success"] * 3)
            finally:
                release.set()
                self.desk.stopping.set()
                self.desk.wake.set()
                worker.join(10)
        self.assertFalse(worker.is_alive())
        self.assertFalse(errors)
        self.assertEqual(started, {self.a: ids[:2], self.b: ids[3:]})
