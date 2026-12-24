import base64
import hashlib
import tempfile
import json
import sys
import threading
import time
import unittest
from concurrent.futures import ThreadPoolExecutor
from contextlib import nullcontext
from pathlib import Path
from subprocess import TimeoutExpired
from types import SimpleNamespace
from unittest.mock import Mock, patch

from app import Desk, package_file_present, uid
from engine import compatible, designer, package_info, sha
import job_control
import job_reports
import releases
import update_policy
from job_reports import read_log


class DispatcherTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        with patch("engine.discover", return_value=[]):
            self.desk = Desk(self.root)
        self.base = self.desk.post("/api/bases", {
            "name": "Учебная база", "kind": "file", "connection": str(self.root / "demo")})["id"]

    def test_delivery_notice_tracks_failed_and_delayed_jobs(self):
        old=time.time()-49*3600
        with self.desk.db() as db:
            db.executemany("""INSERT INTO deliveries(job_id,path,destination,status,attempts,created,due,message)
                VALUES (?, '', '', ?, 0, ?, ?, '')""",
                [(name,status,created,time.time()+3600) for name,status,created in (
                    ("cancelled","cancelled",old),
                    ("done","delivered",old),
                    ("delayed","pending",old),
                    ("failed","error",time.time()),
                    ("new","pending",time.time()))])
        for live in (False,True):
            state=self.desk.state(live=live)
            self.assertTrue(state["cloud_problem"])
            self.assertEqual(state["delivery_problems"],["delayed","failed"])

    def test_journal_filters_the_whole_history_before_pagination(self):
        other = self.desk.post("/api/bases", dict(name="Вторая база", kind="file",
                               connection=str(self.root/"other")))["id"]
        rows = [(f"{i:032x}", self.base, "error" if i % 2 else "success") for i in range(604)]
        rows.extend([(f"{604:032x}", other, "interrupted"), (f"{605:032x}", self.base, "warning")])
        with self.desk.db() as db:
            db.executemany("INSERT INTO jobs(id,base_id,action,status,args) VALUES (?,?,'check',?,'{}')",rows)
        first = self.desk.history(base_id=self.base,status="failed")
        self.assertEqual(first["total"],302)
        self.assertTrue(first["more"])
        older = self.desk.history(first["jobs"][-1]["id"],base_id=self.base,status="failed")
        self.assertFalse(older["more"])
        ids = [row["id"] for row in first["jobs"] + older["jobs"]]
        self.assertEqual(ids,[f"{i:032x}" for i in range(603,0,-2)])
        self.assertEqual(self.desk.history(status="failed")["total"],303)
        self.assertEqual(self.desk.history(base_id=self.base,status="warning")["total"],1)

    def test_registry_shows_only_the_running_version_transition(self):
        running=uid()
        self.desk.remember_configuration(self.base,dict(Name="УчебнаяКонфигурация",Version="3.0.1.2"))
        with self.desk.db() as db:
            db.execute("INSERT INTO jobs(id,base_id,action,status,args) VALUES (?,?,'update','running','{}')",
                       (running,self.base))
            db.executemany("INSERT INTO jobs(id,base_id,action,status,args) VALUES (?,?,'check','success','{}')",
                           [(uid(),self.base) for _ in range(301)])
        self.desk.remember_update_transition(running,"3.0.2.1","3.0.3.4")
        state=self.desk.state(live=True)
        self.assertNotIn(running,[job["id"] for job in state["jobs"]])
        base=state["bases"][0]
        self.assertEqual((base["config_version"],base["update_from_version"],base["update_to_version"]),
                         ("3.0.1.2","3.0.2.1","3.0.3.4"))
        with self.desk.db() as db:
            db.execute("UPDATE jobs SET status='success' WHERE id=?",(running,))
        base=self.desk.state(live=True)["bases"][0]
        self.assertEqual((base["update_from_version"],base["update_to_version"]),(None,None))

    def test_maintenance_defaults_and_explicit_exceptions(self):
        platform = self.root / "1cv8.exe"
        platform.touch()
        self.desk.default = str(platform)
        card = dict(name="Серверная база", kind="server", connection=r"server\demo")
        base_id = self.desk.post("/api/bases", card)["id"]
        row = lambda: next(base for base in self.desk.state()["bases"] if base["id"] == base_id)
        self.desk.post("/api/bases/edit", dict(card, id=base_id))
        self.assertTrue(row()["force_terminate_sessions"])
        self.assertTrue(row()["run_bsp"])
        with patch("maintenance.session_guard") as guard, patch("app.Desk.apply_release", return_value=("success","")) as apply:
            self.desk.execute(dict(id="update", base_id=base_id, action="commit_config", args='{"override":{"session_mode":"wait"}}'))
            policy = apply.call_args.args[4]
            self.assertFalse(policy["force_terminate_sessions"])
            self.assertEqual(policy["session_mode"],"wait")
            self.assertEqual(policy["bsp_mode"],"com")
            self.assertIn("server_1c", policy)
            self.assertNotEqual(
                self.desk.plan_context(row(), str(platform), {}, policy, ""),
                self.desk.plan_context(row(), str(platform), {}, dict(policy, session_mode="terminate",force_terminate_sessions=True), ""))
            with patch("engine.try_com", return_value=True):
                self.desk.execute(dict(id="read", base_id=base_id, action="check", args="{}"))
            apply.assert_called_once()
            guard.assert_not_called()
            drain=Mock()
            guard.return_value=nullcontext({"drain_sessions":drain,"permission_code":"fixture"})
            for action in ("update_latest","verify_db","backup","publication_publish"):
                queued=dict(id=action,base_id=base_id,action=action,args="{}")
                with self.desk.job_sessions(queued,self.root/action) as active:
                    self.assertTrue(active["sessions_prepared"])
                    self.assertTrue(guard.call_args.args[2]["force_terminate_sessions"])
                    self.assertTrue(guard.call_args.kwargs["block_only"])
            self.assertEqual(drain.call_count,4)
        self.desk.post("/api/bases/edit", dict(card,id=base_id,force_terminate_sessions=False,run_bsp=False))
        with patch("app.Desk.apply_release",return_value=("success","")) as apply:
            self.desk.execute(dict(id="opt-out",base_id=base_id,action="commit_config",args='{"override":{"bsp_mode":"client","session_mode":"terminate"}}'))
            self.assertEqual(apply.call_args.args[4]["session_mode"],"platform")
            self.assertEqual(apply.call_args.args[4]["bsp_mode"],"none")
        self.assertFalse(row()["force_terminate_sessions"])

    def test_settings_save_while_operations_are_pending_or_running(self):
        cluster=dict(name="Сервер 1С",host="server")
        dbms=dict(name="PostgreSQL",kind="postgres",host="db")
        server_id=self.desk.post("/api/servers",cluster)["id"]
        sql_id=self.desk.post("/api/sql-profiles",dbms)["id"]
        card=dict(name="Серверная база",kind="server",connection=r"server\demo",
                  server_id=server_id,sql_profile_id=sql_id)
        base_id=self.desk.post("/api/bases",card)["id"]
        with self.desk.db() as db:
            db.execute("INSERT INTO jobs(id,base_id,action,status,args) VALUES ('job',?,'check','queued','{}')",(base_id,))
        for status in ("queued","running"):
            with self.subTest(status=status):
                with self.desk.db() as db:
                    db.execute("UPDATE jobs SET status=? WHERE id='job'",(status,))
                self.desk.post("/api/bases/edit",dict(card,id=base_id,name=status,force_terminate_sessions=False))
                self.desk.post("/api/update/policy",dict(scope="base",owner=base_id,values=dict(check_before="logical")))
                with self.assertRaisesRegex(ValueError,"завершите задания"):
                    self.desk.post("/api/bases/edit",dict(card,id=base_id,connection=r"server\other"))
                preview=self.desk.post("/api/bases/remove-preview",dict(id=base_id))
                self.assertTrue(preview["allowed"])
                self.assertEqual(preview["jobs"][0]["id"],"job")
                archive=dict(id=base_id,confirm=True,connection=card["connection"])
                self.desk.post("/api/bases/remove",archive)
                self.assertNotIn(base_id,[row["id"] for row in self.desk.state()["bases"]])
                with self.desk.db() as db:
                    self.assertEqual(db.execute("SELECT status FROM jobs WHERE id='job'").fetchone()[0],status)
                restarted=Desk(self.root) if status!="running" else self.desk
                self.assertNotIn(base_id,[row["id"] for row in restarted.state()["bases"]])
                if status=="queued":
                    self.assertEqual(restarted.claim_job()[0]["id"],"job")
                with self.assertRaisesRegex(ValueError,"в архиве"):
                    self.desk.post("/api/jobs",dict(base_id=base_id,action="inspect"))
                self.desk.post("/api/bases/restore-card",archive)
        with self.desk.db() as db:
            db.execute("INSERT INTO designer_reservations VALUES (?)",(base_id,))
        self.desk.post("/api/bases/edit",dict(card,id=base_id,name="Новое имя",force_terminate_sessions=False))
        self.desk.post("/api/servers/edit",dict(cluster,id=server_id,name="Новый профиль 1С"))
        self.desk.post("/api/sql-profiles/edit",dict(dbms,id=sql_id,name="Новый профиль СУБД"))
        self.desk.post("/api/backup-policy",dict(backup_method="sql"))
        with self.desk.db() as db:
            row=db.execute("SELECT * FROM bases WHERE id=?",(base_id,)).fetchone()
            self.assertEqual((row["name"],row["force_terminate_sessions"]),("Новое имя",0))
            self.assertEqual(update_policy.settings(db,"base",base_id)["check_before"],"logical")
            self.assertEqual(db.execute("SELECT name FROM servers_1c WHERE id=?",(server_id,)).fetchone()[0],"Новый профиль 1С")
            self.assertEqual(db.execute("SELECT name FROM sql_profiles WHERE id=?",(sql_id,)).fetchone()[0],"Новый профиль СУБД")
            self.assertEqual(db.execute("SELECT value FROM settings WHERE key='backup_method'").fetchone()[0],"sql")

    def test_existing_bases_switch_defaults_once_and_preserve_explicit_policies(self):
        card=dict(name="Унаследованная",kind="server",connection=r"cluster\olddb",update_group="Группа")
        base_id=self.desk.post("/api/bases",card)["id"]
        self.desk.post("/api/update/policy",dict(scope="group",owner="Группа",values={"session_mode":"wait","bsp_mode":"none"}))
        with self.desk.db() as db:
            db.execute("UPDATE bases SET run_bsp=0,force_terminate_sessions=0")
            db.execute("DELETE FROM settings WHERE key='maintenance_defaults_v2'")
        self.desk=Desk(self.root)
        with self.desk.db() as db:
            row=db.execute("SELECT * FROM bases WHERE id=?",(base_id,)).fetchone()
            self.assertEqual((row["run_bsp"],row["force_terminate_sessions"]),(1,1))
            policy=update_policy.effective(db,row)
            self.assertEqual((policy["session_mode"],policy["bsp_mode"]),("wait","none"))
        self.desk.post("/api/bases/edit",dict(card,id=base_id,force_terminate_sessions=False,run_bsp=False))
        updated=next(b for b in Desk(self.root).state()["bases"] if b["id"]==base_id)
        self.assertEqual((updated["run_bsp"],updated["force_terminate_sessions"]),(0,0))

    def test_occupied_file_base_does_not_start_backup_and_releases_gate(self):
        location=self.root/"demo"
        location.mkdir()
        (location/"1Cv8.1CD").touch()
        self.desk.post("/api/update/policy",dict(scope="base",owner=self.base,values={"session_wait":0}))
        job=self.desk.post("/api/jobs",dict(base_id=self.base,action="backup"))["id"]
        busy=OSError("sharing violation")
        busy.winerror=32
        with patch("maintenance.hold_readonly",side_effect=busy) as probe, patch("engine.make_dump") as dump:
            self.desk.tick()
        probe.assert_called_once_with(location/"1Cv8.1CD",exclusive=True)
        dump.assert_not_called()
        self.assertIn("подтвердить выход",self.desk.detail(job)["job"]["message"])
        self.assertFalse((location/"1Cv8.cdn").exists())

    def test_registry_its_refresh_deduplicates_and_preserves_checked_releases(self):
        platform=str(self.root/"8.5.1.1343"/"bin"/"1cv8.exe")
        self.desk.platforms=[platform]
        self.desk.default=platform
        matching=self.desk.post("/api/bases",dict(name="Вторая база",kind="file",
                               connection=str(self.root/"second"),platform=platform))["id"]
        unpublished=self.desk.post("/api/bases",dict(name="Третья база",kind="file",
                                  connection=str(self.root/"third")))["id"]
        unknown=self.desk.post("/api/bases",dict(name="Без метаданных",kind="file",
                              connection=str(self.root/"unknown")))["id"]
        meta=dict(Name="БухгалтерияПредприятия",Version="3.0.202.14")
        for base in (self.base,matching):
            self.desk.remember_configuration(base,meta)
        self.desk.remember_configuration(unpublished,dict(Name="ЗарплатаИУправлениеПерсоналом",Version="3.1.36.45"))
        offer=dict(configurationVersion="3.0.213.17",upgradeSequence=["first","second","target"])
        with patch("releases.latest",side_effect=lambda p: offer if p["product"]=="Accounting" else {}) as lookup:
            result=self.desk.post("/api/releases/refresh-registry",{})
        self.assertEqual((result["found"],result["no_offer"],result["missing"],result["failed"]),(2,1,1,0))
        self.assertEqual(lookup.call_count,2)
        self.assertTrue(all(call.args[0]["current_branch"] for call in lookup.call_args_list))

        with patch("releases.latest",side_effect=TimeoutError("timeout")):
            self.assertEqual(self.desk.post("/api/releases/refresh-registry",{})["failed"],3)
        self.desk=Desk(self.root)
        self.desk.default=platform
        by_id={row["id"]:row for row in self.desk.state()["bases"]}
        self.assertEqual(by_id[self.base]["its_release_version"],"3.0.213.17")
        self.assertEqual(by_id[matching]["its_release_version"],"3.0.213.17")
        self.assertEqual([by_id[b]["its_release_steps"] for b in (self.base,matching,unpublished,unknown)],[3,3,0,None])
        self.assertEqual(by_id[unpublished]["its_release_version"],"")
        self.assertIsNotNone(by_id[unpublished]["its_release_checked_at"])
        self.assertIsNone(by_id[unknown]["its_release_checked_at"])
        self.assertEqual(self.desk.state()["jobs"],[])
        self.desk.remember_configuration(self.base,{**meta,"Version":"3.0.213.17"})
        self.assertIsNone(next(row for row in self.desk.state()["bases"] if row["id"]==self.base)["its_release_checked_at"])

    def test_registry_counts_only_known_catalog_transitions(self):
        target=dict(configurationVersion="3.0.213.17")
        for sequence in (None,[],[""],"identifier",["one","one"]):
            self.assertEqual(releases.registry_offer(dict(target,upgradeSequence=sequence),"3.0.202.14"),("3.0.213.17",None))
        self.assertEqual(releases.registry_offer(dict(target,upgradeSequence=["direct"]),"3.0.202.14"),("3.0.213.17",1))
        self.assertEqual(releases.registry_offer(target,"3.0.213.17"),("3.0.213.17",0))

    def test_platform_output_reaches_text_log_before_exit_with_secrets_redacted(self):
        platform=self.root/"1cv8.exe"
        platform.touch()
        password="test_design_password"

        def wait_for_text(text):
            deadline=time.monotonic()+2
            while time.monotonic()<deadline and text not in read_log(self.root):
                time.sleep(.025)
            return read_log(self.root)

        def platform_process(command,**kwargs):
            log=Path(command[command.index("/Out")+1])
            log.write_bytes("Платформа начала работу\r\nПароль: test_design".encode("utf-16"))
            before_exit=wait_for_text("Платформа начала работу")
            self.assertIn("Платформа начала работу",before_exit)
            self.assertNotIn("test_design",before_exit)
            with log.open("ab") as stream:
                stream.write("_password\r\n".encode("utf-16-le"))
            before_exit=wait_for_text("Пароль: ••••")
            self.assertIn("Пароль: ••••",before_exit)
            self.assertNotIn(password,before_exit)
            Path(command[command.index("/DumpResult")+1]).write_text("0",encoding="utf-8")
            return SimpleNamespace(returncode=0)

        with (patch("engine.platform_login",return_value=([str(platform),"DESIGNER"],password)),
              patch("engine.subprocess.run",side_effect=platform_process)):
            designer({"kind":"server"},str(platform),["/DumpDBCfgList"],self.root,"listing")
        journal=read_log(self.root)
        self.assertIn("результат платформы 0",journal)
        self.assertEqual(journal.count("Платформа начала работу"),1)

    def test_schedule_enqueues_once_after_restart(self):
        self.desk.post("/api/schedules", {"base_id": self.base, "action": "backup", "time": "00:00"})
        with self.desk.db() as db:
            db.execute("UPDATE schedules SET last_day=''")
        self.desk.tick()
        Desk(self.root).tick()
        self.assertEqual(len(self.desk.state()["jobs"]), 1)

    def test_only_one_concurrent_submission_is_admitted_for_the_same_base_and_action(self):
        order={"base_id":self.base,"action":"check"}
        def submit(_):
            try:
                return self.desk.post("/api/jobs",order)["id"]
            except ValueError as exc:
                self.assertIn("уже в очереди или выполняется",str(exc))
                return None

        with ThreadPoolExecutor(max_workers=6) as pool:
            admitted=[job for job in pool.map(submit,range(6)) if job]
        self.assertEqual(len(admitted),1)
        with self.desk.db() as db:
            db.execute("UPDATE jobs SET status='running' WHERE id=?",(admitted[0],))
        with self.assertRaisesRegex(ValueError,"уже в очереди или выполняется"):
            self.desk.post("/api/jobs",order)
        self.assertIn("id",self.desk.post("/api/jobs",{**order,"action":"inspect"}))

    def test_cancelled_job_stays_in_history_and_can_be_queued_again(self):
        order={"base_id":self.base,"action":"check"}
        queued=self.desk.post("/api/jobs",order)["id"]
        result=self.desk.post("/api/jobs/cancel",{"id":queued})
        self.assertEqual(self.desk.post("/api/jobs/cancel",{"id":queued}),result)
        detail=self.desk.detail(queued)
        self.assertEqual(detail["job"]["status"],"cancelled")
        self.assertTrue(detail["job"]["finished"])
        self.assertIn("отменена до запуска",detail["log"])
        with patch.object(self.desk,"run_job") as run:
            self.assertFalse(self.desk.tick())
        run.assert_not_called()
        running=self.desk.post("/api/jobs",order)["id"]
        with self.desk.db() as db:
            db.execute("UPDATE jobs SET status='running' WHERE id=?",(running,))
        with self.assertRaisesRegex(ValueError,"ещё ожидает запуска"):
            self.desk.post("/api/jobs/cancel",{"id":running})
        self.assertEqual(self.desk.detail(running)["job"]["status"],"running")

    def test_force_stop_kills_job_process_and_releases_the_file_lock(self):
        location=self.root/"demo"
        location.mkdir()
        (location/"1Cv8.1CD").touch()
        self.desk.default=str(Path(__file__).resolve())
        ready=self.root/"process-ready"
        lock=location/"1Cv8.cdn"
        job=self.desk.post("/api/jobs",dict(base_id=self.base,action="backup"))["id"]

        def dump(*args):
            self.assertTrue(lock.is_file())
            command=f"from pathlib import Path; import time; Path({str(ready)!r}).touch(); time.sleep(20)"
            job_control.run([sys.executable,"-c",command],timeout=25)
            self.fail("Process continued after a stop request")

        with patch("engine.make_dump",side_effect=dump), ThreadPoolExecutor(1) as pool:
            worker=pool.submit(self.desk.tick)
            deadline=time.monotonic()+8
            while not ready.is_file() and not worker.done() and time.monotonic()<deadline:
                time.sleep(.025)
            self.assertTrue(ready.is_file(),self.desk.detail(job)["log"])
            with self.assertRaisesRegex(ValueError,"Подтвердите"):
                self.desk.post("/api/jobs/stop",{"id":job})
            self.assertTrue(self.desk.post("/api/jobs/stop",{"id":job,"confirm":True})["ok"])
            self.assertTrue(worker.result(timeout=8))
        report=self.desk.detail(job)
        self.assertEqual(report["job"]["status"],"interrupted")
        self.assertIn("принудительно остановлена",report["job"]["message"])
        self.assertIn("Исходное состояние блокировки сеансов подтверждено",report["log"])
        self.assertFalse(lock.exists())
        self.assertFalse((self.root/"jobs"/job/"session-recovery.json").exists())
        self.assertFalse(report["artifacts"])

    def test_force_stop_after_admission_is_seen_before_worker_starts(self):
        job=self.desk.post("/api/jobs",dict(base_id=self.base,action="check"))["id"]
        claimed=self.desk.claim_job()
        self.assertTrue(self.desk.post("/api/jobs/stop",{"id":job,"confirm":True})["ok"])
        with patch.object(self.desk,"execute") as execute:
            self.desk.run_queued_job(*claimed)
        execute.assert_not_called()
        self.assertEqual(self.desk.detail(job)["job"]["status"],"interrupted")

    def test_due_schedule_does_not_duplicate_a_job_already_queued(self):
        order={"base_id":self.base,"action":"backup"}
        self.desk.post("/api/schedules",{**order,"time":"00:00"})
        with self.desk.db() as db:
            db.execute("UPDATE schedules SET last_day=''")
        queued=self.desk.post("/api/jobs",order)["id"]
        with patch.object(self.desk,"run_job",return_value=("success","",None)) as run:
            self.assertTrue(self.desk.tick())
            self.assertFalse(self.desk.tick())
        self.assertEqual(run.call_args.args[0]["id"],queued)
        self.assertEqual(self.desk.state()["jobs_total"],1)

    def test_base_activity_uses_the_entire_queue_and_prefers_running_jobs(self):
        queued=self.desk.post("/api/jobs",dict(base_id=self.base,action="check"))["id"]
        running=self.desk.post("/api/jobs",dict(base_id=self.base,action="inspect"))["id"]
        with self.desk.db() as db:
            db.execute("UPDATE jobs SET status='running' WHERE id=?",(running,))
            db.executemany("""INSERT INTO jobs(id,base_id,action,status,args) VALUES (?,?,'backup','success','{}')""",
                           [(f"history-{i}",self.base) for i in range(300)])
        state=self.desk.state()
        self.assertNotIn(queued,{job["id"] for job in state["jobs"]})
        self.assertEqual(state["bases"][0]["last_status"],"success")
        self.assertEqual(state["bases"][0]["active_job_status"],"running")
        with self.desk.db() as db:
            db.execute("UPDATE jobs SET status='success' WHERE id=?",(running,))
        self.assertEqual(self.desk.state()["bases"][0]["active_job_status"],"queued")
        self.desk.post("/api/jobs/cancel",dict(id=queued))
        self.assertIsNone(self.desk.state()["bases"][0]["active_job_status"])

    def test_workers_overlap_different_bases_but_serialize_jobs_of_one_base(self):
        other=self.desk.post("/api/bases",dict(name="Вторая база",kind="file",connection=str(self.root/"other")))["id"]
        self.desk.post("/api/settings",dict(job_workers=2))
        first,parallel=self.desk.post("/api/jobs/batch",dict(base_ids=[self.base,other],action="check"))["ids"]
        next_on_same=self.desk.post("/api/jobs",dict(base_id=self.base,action="inspect"))["id"]
        started={job:threading.Event() for job in (first,next_on_same,parallel)}
        allow={job:threading.Event() for job in (first,parallel)}
        def execute(job):
            started[job["id"]].set()
            if job["id"] in allow:
                allow[job["id"]].wait(8)
            self.desk.finish_job(job,"success","Готово")
            return "success","Готово",None
        with patch.object(self.desk,"run_job",side_effect=execute):
            supervisor=threading.Thread(target=self.desk.worker)
            supervisor.start()
            try:
                self.assertTrue(started[first].wait(5))
                self.assertTrue(started[parallel].wait(5))
                self.assertFalse(started[next_on_same].is_set())
                allow[parallel].set()
                self.assertFalse(started[next_on_same].wait(.2))
                allow[first].set()
                self.assertTrue(started[next_on_same].wait(5))
            finally:
                for event in allow.values():
                    event.set()
                self.desk.stopping.set()
                self.desk.wake.set()
                supervisor.join(12)
        self.assertFalse(supervisor.is_alive())
        self.assertEqual(self.desk.state()["job_workers"],2)

    def test_interrupted_operation_does_not_block_retry_after_restart(self):
        job=self.desk.post("/api/jobs",dict(base_id=self.base,action="check"))["id"]
        self.assertEqual(self.desk.claim_job()[0]["id"],job)
        restarted=Desk(self.root)
        retry=restarted.post("/api/jobs/requeue",dict(id=job))["id"]
        self.assertEqual(restarted.claim_job()[0]["id"],retry)
        self.assertEqual(restarted.detail(job)["job"]["status"],"interrupted")
        self.assertIsNone(restarted.detail(job)["job"].get("interruption"))
        with self.assertRaisesRegex(ValueError,"Неизвестная операция"):
            restarted.post("/api/jobs/review",dict(id=job,confirm=True))

    def test_interrupted_update_does_not_block_batch_maintenance(self):
        other=self.desk.post("/api/bases",dict(name="Другая база",kind="file",
                                             connection=str(self.root/"other")))["id"]
        failed="a"*32
        with self.desk.db() as db:
            db.execute("INSERT INTO jobs VALUES (?,?,?,'update_latest','interrupted',NULL,NULL,'Тайм-аут','{}')",
                       (failed,self.base,"Учебная база"))
        ids=self.desk.post("/api/jobs/batch",dict(base_ids=[self.base,other],action="verify_db"))["ids"]
        for identifier in ids:
            job=self.desk.claim_job()[0]
            self.assertEqual(job["id"],identifier)
            self.desk.finish_job(job,"success","Готово")
        self.assertEqual(self.desk.detail(failed)["job"]["status"],"interrupted")
        self.assertIsNone(self.desk.claim_job())

    def test_restore_cannot_select_another_base(self):
        with self.desk.db() as db:
            db.execute("INSERT INTO artifacts VALUES('copy','job','other','base.dt','unused','dt')")
        with self.assertRaises(ValueError):
            self.desk.post("/api/jobs", {"base_id": self.base, "action": "restore",
                                          "artifact_id": "copy", "confirm": True})

    def test_update_requires_confirmation_before_admission(self):
        for action in ("update_latest", "update", "auto_update", "restore", "apply_patch", "revoke_patch"):
            with self.subTest(action=action), self.assertRaisesRegex(ValueError, "Подтвердите"):
                self.desk.post("/api/jobs", {"base_id": self.base, "action": action})

    def test_check_refreshes_configuration_even_with_recent_cached_version(self):
        self.desk.default=str(Path(__file__).resolve())
        self.base=self.desk.post("/api/bases",dict(name="Серверная база",kind="server",connection=r"server\demo"))["id"]
        self.desk.remember_configuration(self.base,dict(Name="Прежняя конфигурация",Version="1.0"))
        job=self.desk.post("/api/jobs",dict(base_id=self.base,action="check"))["id"]
        current=dict(Name="УчебнаяКонфигурация",Version="1.1",Vendor="Test")

        def delayed_com(platform, operation, *, timeout=60, **credentials):
            self.assertFalse(credentials.get("permission_code"))
            if timeout < 78:
                raise TimeoutExpired("COM 1С", timeout)
            return True if operation=="ping" else current

        with patch("com_bridge.call",side_effect=delayed_com) as connector:
            self.desk.tick()
        self.assertEqual([call.args[1] for call in connector.call_args_list],
                         ["ping","metadata"])
        base=next(base for base in self.desk.state()["bases"] if base["id"]==self.base)
        self.assertEqual((base["config_name"],base["config_version"]),(current["Name"],current["Version"]))
        detail=self.desk.detail(job)
        self.assertEqual(detail["job"]["status"],"success")
        self.assertEqual(detail["facts"]["applied_version"],current["Version"])

    def test_metadata_read_failure_warns_and_keeps_last_known_version(self):
        self.desk.default=str(Path(__file__).resolve())
        folder=self.root/"demo"
        folder.mkdir()
        (folder/"1Cv8.1CD").touch()
        self.desk.remember_configuration(self.base,dict(Name="УчебнаяКонфигурация",Version="1.1"))
        job=self.desk.post("/api/jobs",dict(base_id=self.base,action="check"))["id"]
        with patch("engine.try_com",return_value=True), patch("engine.applied_configuration",side_effect=ValueError("База занята")):
            self.desk.tick()
        detail=self.desk.detail(job)
        self.assertEqual(detail["job"]["status"],"warning")
        self.assertIn("подключился",detail["job"]["message"])
        self.assertIn("Не удалось прочитать",detail["job"]["message"])
        self.assertEqual(detail["facts"]["configuration_error"],"База занята")
        self.assertEqual(self.desk.state()["bases"][0]["config_version"],"1.1")
        self.assertFalse((folder/"1Cv8.cdn").exists())

    def test_backup_replaces_existing_file_lock_and_releases_it_on_error(self):
        self.desk.default=str(Path(__file__).resolve())
        location=self.root/"demo"
        location.mkdir()
        (location/"1Cv8.1CD").touch()
        lock=location/"1Cv8.cdn"

        def fail_dump(base,*_):
            self.assertIn(base["permission_code"],lock.read_text(encoding="utf-8-sig"))
            raise ValueError("Ошибка выгрузки")

        job=self.desk.post("/api/jobs",dict(base_id=self.base,action="backup"))["id"]
        with patch("engine.make_dump",side_effect=fail_dump) as dump, patch.object(self.desk,"read_job_configuration"):
            self.desk.tick()
        dump.assert_called_once()
        self.assertEqual(self.desk.detail(job)["job"]["status"],"error")
        self.assertFalse(lock.exists())
        self.assertFalse((self.root/"jobs"/job/"session-recovery.json").exists())

        lock.write_bytes(b"manual lock")
        job=self.desk.post("/api/jobs",dict(base_id=self.base,action="backup"))["id"]
        with patch("engine.make_dump",side_effect=fail_dump) as dump, patch.object(self.desk,"read_job_configuration"):
            self.desk.tick()
        dump.assert_called_once()
        self.assertFalse(lock.exists())
        self.assertIn("Исходная блокировка сеансов заменена",self.desk.detail(job)["log"])
        self.assertEqual(self.desk.detail(job)["job"]["status"],"error")

    def test_interrupted_file_job_can_restore_its_session_lock(self):
        self.desk.default=str(Path(__file__).resolve())
        location=self.root/"demo"
        location.mkdir()
        (location/"1Cv8.1CD").touch()
        lock=location/"1Cv8.cdn"
        job=self.desk.post("/api/jobs",dict(base_id=self.base,action="verify_db"))["id"]
        with (patch("engine.designer",return_value=""),patch.object(self.desk,"read_job_configuration"),
              patch("maintenance.restore_sessions",side_effect=OSError("Файл временно недоступен")) as restore,
              patch("maintenance.time.sleep")):
            self.desk.tick()
        self.assertEqual(restore.call_count,3)
        self.assertEqual(self.desk.detail(job)["job"]["status"],"interrupted")
        self.assertTrue(lock.is_file())
        self.assertTrue(self.desk.detail(job)["job"]["maintenance_recovery"])
        with patch.object(self.desk,"read_job_configuration") as check:
            self.desk.post("/api/jobs/restore-maintenance",{"id":job})
        check.assert_not_called()
        self.assertFalse(lock.exists())
        self.assertFalse(self.desk.detail(job)["job"]["maintenance_recovery"])
        self.assertEqual(self.desk.detail(job)["job"]["status"],"interrupted")

    def test_package_check_deletes_missing_rows_and_keeps_unverified_files(self):
        present,missing,unverified=(self.root/name for name in ("present.cf","missing.cfu","EF_hidden.cfe"))
        for path in (present,missing,unverified):
            path.write_bytes(b"fixture")
        self.desk.post("/api/packages",dict(path=str(present)))
        self.desk.post("/api/packages",dict(path=str(unverified)))
        with self.desk.db() as db:
            self.desk.save_package(db,package_info(missing),"scan")
            db.execute("UPDATE packages SET available=0 WHERE path=?",(str(missing),))
        missing.unlink()

        def stat_package(path):
            if path==unverified:
                raise PermissionError(path)
            return package_file_present(path)

        with patch("app.package_file_present",side_effect=stat_package):
            result=self.desk.post("/api/packages/check",{})
        self.assertEqual((result["checked"],result["removed"],result["unverified"]),(2,1,1))
        with self.desk.db() as db:
            self.assertEqual({row[0] for row in db.execute("SELECT path FROM packages")},
                             {str(present),str(unverified)})
        self.assertEqual(self.desk.post("/api/packages/check",{})["removed"],0)

    def test_package_registered_again_during_check_is_kept(self):
        path=self.root/"restored.cfu"
        path.write_bytes(b"fixture")
        package=self.desk.post("/api/packages",dict(path=str(path)))["id"]
        path.unlink()

        def restore_after_stat(candidate):
            present=package_file_present(candidate)
            path.write_bytes(b"fixture")
            self.assertEqual(self.desk.post("/api/packages",dict(path=str(path)))["id"],package)
            return present

        with patch("app.package_file_present",side_effect=restore_after_stat):
            self.assertEqual(self.desk.post("/api/packages/check",{})["removed"],0)
        self.assertEqual(self.desk.state()["packages"][0]["id"],package)

    def test_update_removes_a_package_that_disappeared_while_queued(self):
        path=self.root/"queued.cfu"
        path.write_bytes(b"fixture")
        package=self.desk.post("/api/packages",dict(path=str(path)))["id"]
        order=dict(base_id=self.base,action="update",package_id=package,confirm=True)
        job=self.desk.post("/api/jobs",order)["id"]
        path.unlink()

        with patch.object(self.desk,"job_sessions") as sessions:
            self.assertTrue(self.desk.tick())
            sessions.assert_not_called()
        report=self.desk.detail(job)
        self.assertEqual(report["job"]["status"],"error")
        self.assertIn("Файл пакета не найден",report["job"]["message"])
        self.assertIn("Удалено записей: 1",report["log"])
        self.assertEqual(self.desk.state()["packages"],[])

    def test_stale_package_is_removed_when_a_manual_update_is_submitted(self):
        path=self.root/"gone.cfu"
        path.write_bytes(b"fixture")
        package=self.desk.post("/api/packages",dict(path=str(path)))["id"]
        path.unlink()

        with self.assertRaisesRegex(ValueError,"Обновите список"):
            self.desk.post("/api/jobs",dict(base_id=self.base,action="update",package_id=package,confirm=True))
        self.assertEqual(self.desk.state()["packages"],[])

    def test_deleted_package_in_saved_schedules_does_not_block_the_queue(self):
        path=self.root/"schedule.cfu"
        path.write_bytes(b"fixture")
        package=self.desk.post("/api/packages",dict(path=str(path)))["id"]
        other=self.desk.post("/api/bases",dict(name="Другая база",kind="file",
                                             connection=str(self.root/"other")))["id"]
        with self.desk.db() as db:
            db.execute("INSERT INTO schedules VALUES (?,?,?,?,?,?,?,1)",
                       ("daily",self.base,"update","00:00",package,sha(path),""))
        group=self.desk.post("/api/group-schedules/edit",dict(id="daily",name="Группа",time="00:00",
                             base_ids=[self.base],days=list(range(7)),actions=["update"],
                             package_ids={"0":package},confirm=True))["id"]
        with self.desk.db() as db:
            db.execute("UPDATE group_schedules SET last_day='' WHERE id=?",(group,))
            db.execute("INSERT INTO schedules VALUES (?,?,?,?,?,?,?,1)",
                       ("daily",other,"update","00:00",package,sha(path),""))
        path.unlink()
        self.desk.post("/api/packages/check",{})

        for trigger in ("group_schedule","schedule"):
            job,current=self.desk.claim_job()
            self.assertEqual(json.loads(job["args"])["trigger"],trigger)
            self.desk.run_queued_job(job,current)
            saved=self.desk.detail(job["id"])["job"]
            self.assertEqual(saved["status"],"error")
            self.assertIn("Пакет обновления удалён из списка",saved["message"])
        followup=self.desk.post("/api/jobs",dict(base_id=self.base,action="check"))["id"]
        self.assertEqual(self.desk.claim_job()[0]["id"],followup)

    def test_changed_package_blocks_execution(self):
        file = self.root / "release.cfu"
        file.write_bytes(b"first")
        self.desk.post("/api/packages", {"path": str(file)})
        package = self.desk.state()["packages"][0]
        job = self.desk.post("/api/jobs", {"base_id": self.base, "action": "update",
                                            "package_id": package["id"], "confirm": True})["id"]
        file.write_bytes(b"replaced")
        self.desk.default = str(Path(__file__).resolve())
        self.desk.tick()
        report=self.desk.detail(job)
        self.assertIn("изменилось", report["job"]["message"])
        self.assertEqual(report["facts"]["input_file"],"release.cfu")
        self.assertEqual([(step["method"],step["status"]) for step in report["steps"]],[("SHA-256","error")])
        self.assertEqual(report["context"]["trigger"],"manual")

    def test_automatic_selection_requires_compatible_supplier_and_version(self):
        good = dict(product="Demo", kind="CFU", version="2.0", from_versions=["1.0"],
                    app_version="8.3", vendor="Publisher")
        incompatible = [{**good, **change} for change in (
            {"product": "Other"}, {"vendor": "Other"}, {"from_versions": ["1.1"]}, {"app_version": "8.5"}, {"kind": "CF"})]
        result = compatible([*incompatible, good], dict(Name="Demo", Version="1.0", Vendor="Publisher"),
                            Path("C:/Platform/8.3.27.1/bin/1cv8.exe"))
        self.assertEqual(result, [good])

    def release(self, version, previous, *, register=True):
        folder=self.root/version
        folder.mkdir()
        path=folder/"1cv8.cfu"
        path.write_bytes(version.encode())
        (folder/"1cv8.mft").write_text("Name=Demo\nVendor=Publisher\n")
        (folder/"UpdInfo.txt").write_text(f"Version={version}\nFromVersions={previous};\n")
        if register:
            self.desk.post("/api/packages",dict(path=str(path)))
        return package_info(path)

    def execute_latest(self):
        self.desk.default=str(self.root/"8.3.27.2074"/"bin"/"1cv8.exe")
        self.desk.post("/api/settings",dict(release_source=str(self.root/"missing-templates")))
        job=self.desk.post("/api/jobs",dict(base_id=self.base,action="update_latest",confirm=True))["id"]
        with patch("engine.applied_configuration",return_value=dict(Name="Demo",Version="1.0.0.0",Vendor="Publisher")), \
             patch.object(self.desk,"run_chain",return_value=("success","Переход подтверждён.")) as chain:
            self.desk.tick()
        route=chain.call_args.args[3] if chain.called else []
        return self.desk.detail(job)["job"],route

    def test_batch_update_creates_one_backup_in_the_format_required_for_the_chain(self):
        self.desk.post("/api/settings",dict(dt_zip=False))
        import archive_storage
        initial, first, final="1.0.0.0","1.0.1.0","1.0.2.0"
        self.release(first,initial)
        self.release(final,first)
        platform=self.root/"8.3.27.2074"/"bin"/"1cv8.exe"
        platform.parent.mkdir(parents=True)
        platform.touch()
        self.desk.default=str(platform)
        profile=self.desk.post("/api/sql-profiles",dict(name="Тест",kind="postgres",host="db"))["id"]
        server=self.desk.post("/api/bases",dict(name="Серверная",kind="server",connection=r"cluster\demo",
                                               sql_profile_id=profile,run_bsp=False,force_terminate_sessions=False))["id"]
        self.desk.post("/api/backup-policy",dict(backup_method="sql"))
        file_base=self.root/"demo"
        file_base.mkdir()
        (file_base/"1Cv8.1CD").touch()
        self.desk.post("/api/bases/edit",dict(id=self.base,name="Учебная база",kind="file",
                                             connection=str(file_base),run_bsp=False))
        with self.desk.db() as db:
            db.execute("UPDATE settings SET value=? WHERE key='delivery'",(str(self.root/"delivery"),))
        for rollback in (False,True):
            with self.subTest(rollback=rollback):
                versions={server:initial,self.base:initial}
                phases=[]
                def metadata(base,*args,**kwargs):
                    return dict(Name="Demo",Version=versions[base["id"]],Vendor="Publisher")
                def native(base,folder):
                    self.assertEqual((base["sql_kind"],base["sql_database"]),("postgres","verified_db"))
                    phases.append((base["id"],"sql",versions[base["id"]]))
                    target=folder/"database.pgdump"
                    target.write_bytes(b"fixture")
                    return target
                def dump(base,platform,folder,tag,kind="dt"):
                    phases.append((base["id"],"dt",versions[base["id"]]))
                    target=folder/(tag+"."+kind)
                    target.write_bytes(b"fixture")
                    return target
                def designer(base,platform,options,folder,step):
                    self.assertEqual(step,"update")
                    version=Path(options[1]).read_text()
                    versions[base["id"]]=version
                    phases.append((base["id"],"update",version))
                ids=self.desk.post("/api/jobs/batch",dict(base_ids=[server,self.base],action="update_chain",
                    confirm=True,override=dict(backup_before=True,rollback=rollback)))["ids"]
                with (patch("engine.applied_configuration",side_effect=metadata),
                      patch("maintenance.registered_database",return_value="verified_db") as registered,
                      patch("native_backups.database_backup",side_effect=native),
                      patch("engine.pending_changes",return_value=False),
                      patch("engine.make_dump",side_effect=dump),
                      patch("engine.designer",side_effect=designer)):
                    for identifier in ids:
                        job,_=self.desk.claim_job()
                        self.assertEqual(job["id"],identifier)
                        status,message,_=self.desk.run_job(job,session={"sessions_prepared":True})
                        self.assertEqual(status,"success",message)
                self.assertEqual(registered.call_count,int(not rollback))
                self.assertEqual(phases,[(server,"dt" if rollback else "sql",initial)]+
                    [(server,"update",first),(server,"update",final),(self.base,"dt",initial),
                     (self.base,"update",first),(self.base,"update",final)])
                summary=self.desk.detail(ids[0])
                kind="dt" if rollback else "pgdump"
                self.assertEqual([row["kind"] for row in summary["artifacts"]],[kind])
                self.assertEqual(len(summary["deliveries"]),1)
                self.assertTrue(summary["deliveries"][0]["file"].endswith("."+kind))
                with self.desk.db() as db:
                    rows=archive_storage.archives(db,[server],job_id=ids[0],latest=True).fetchall()
                self.assertEqual([row["kind"] for row in rows],[kind])

    def test_update_chain_archives_once_and_rolls_back_to_its_initial_version(self):
        initial, first, final = "1.0.0.0", "1.0.1.0", "1.0.2.0"
        self.release(first,initial)
        self.release(final,first)
        platform=self.root/"8.3.27.2074"/"bin"/"1cv8.exe"
        platform.parent.mkdir(parents=True)
        platform.touch()
        self.desk.default=str(platform)
        database=self.root/"demo"/"1Cv8.1CD"
        database.parent.mkdir()
        database.touch()
        for archive,rollback,fail,packed in ((True,False,False,True),(False,False,False,False),
                                             (False,True,True,False),(False,True,True,True)):
            with self.subTest(archive=archive,rollback=rollback,fail=fail,packed=packed):
                self.desk.post("/api/settings",dict(dt_zip=packed))
                installed=initial
                actions=[]

                def dump(base,platform,folder,tag,kind="dt"):
                    actions.append(("archive",installed))
                    target=folder/(tag+"."+kind)
                    target.write_bytes(b"1CIBDmp"+bytes(9)+installed.encode())
                    return target

                def designer(base,platform,options,folder,step):
                    nonlocal installed
                    if step=="update":
                        target=Path(options[1]).read_text()
                        actions.append(("update",target))
                        if fail and target==final:
                            raise ValueError("Ошибка второго пакета.")
                        installed=target
                        if archive and target==first:
                            self.desk.post("/api/bases/edit",dict(id=self.base,name="Учебная база",kind="file",
                                           connection=str(database.parent),max_version=first,run_bsp=False))
                    elif step=="auto-rollback":
                        self.assertEqual(Path(options[1]).suffix,".dt")
                        installed=Path(options[1]).read_bytes()[16:].decode()
                        actions.append(("rollback",installed))
                    else:
                        self.fail(step)

                def com_bsp(base,platform,folder,expected_version):
                    self.assertEqual(expected_version,final)
                    actions.append(("bsp",installed))

                data=dict(base_id=self.base,action="update_chain",confirm=True,
                          override=dict(backup_before=archive,rollback=rollback))
                job=self.desk.post("/api/jobs",data)["id"]
                with (patch("engine.applied_configuration",side_effect=lambda *a,**kw:
                            dict(Name="Demo",Version=installed,Vendor="Publisher")),
                      patch("engine.pending_changes",return_value=False),
                      patch("engine.make_dump",side_effect=dump), patch("engine.designer",side_effect=designer),
                      patch("engine.bsp_com_update",side_effect=com_bsp),
                      patch("engine.bsp_session",side_effect=AssertionError("Unexpected client startup"))):
                    self.assertTrue(self.desk.tick())
                detail=self.desk.detail(job)
                expected=([("archive",initial)] if archive or rollback else [])+[("update",first),("update",final)]
                if fail:
                    expected.append(("rollback",initial))
                else:
                    expected.append(("bsp",final))
                self.assertEqual(actions,expected,detail["job"]["message"])
                self.assertEqual(installed,initial if fail else final)
                self.assertEqual(detail["job"]["status"],"error" if fail else "success")
                self.assertEqual(len(detail["artifacts"]),int(archive or rollback))
                if detail["artifacts"]:
                    extension="zip" if packed else "dt"
                    self.assertRegex(detail["artifacts"][0]["name"],rf"^Учебная база_.*_before-change_{job[:12]}\.{extension}$")
                if archive:
                    with self.desk.db() as db:
                        row=db.execute("SELECT max_version,run_bsp FROM bases WHERE id=?",(self.base,)).fetchone()
                        self.assertEqual(tuple(row),(first,0))
                    self.desk.post("/api/bases/edit",dict(id=self.base,name="Учебная база",kind="file",
                                   connection=str(database.parent),max_version="",run_bsp=True))

    def its_item(self,package):
        digest=hashlib.md5(Path(package["path"]).read_bytes()).digest()
        return dict(templatePath="1c/demo/"+package["version"].replace(".","_"),updateFileName="1cv8.cfu",
                    hashSum=base64.b64encode(digest).decode())

    def enable_its(self):
        self.desk.post("/api/update/policy",dict(scope="global",values=dict(its_login="test",its_password="test")))

    def test_latest_uses_local_files_matching_the_its_route_without_downloading(self):
        earlier=self.release("1.0.1.0","1.0.0.0")
        target=self.release("1.0.2.0","1.0.1.0")
        self.release("1.0.3.0","1.0.2.0")
        self.enable_its()
        update=dict(configurationVersion="1.0.2.0",programVersionUin="target",upgradeSequence=["step"])
        with patch("releases.latest",return_value=update) as lookup, \
             patch("releases.request",return_value=dict(configurationUpdateDataList=[self.its_item(earlier),self.its_item(target)])), \
             patch("releases.fetch_package") as download:
            job,route=self.execute_latest()
        lookup.assert_called_once()
        self.assertEqual(lookup.call_args.args[0]["version"],"1.0.0.0")
        download.assert_not_called()
        self.assertEqual(job["status"],"success")
        self.assertEqual(route,[earlier,target])

    def rejected_update(self,package,*,applied="1.0.0.0",platform=None):
        error="Ошибка формата потока\nНевозможно выполнение обновления конфигурации в командном режиме"
        with self.desk.db() as db:
            base=dict(db.execute("SELECT * FROM bases WHERE id=?",(self.base,)).fetchone())
            job_id=self.desk.enqueue(db,base,"update",{})
            db.execute("UPDATE jobs SET status='error', message=? WHERE id=?",(error,job_id))
        folder=self.root/"jobs"/job_id
        folder.mkdir(parents=True)
        job_reports.event(folder,"start",location=base["connection"],
                          platform=str(platform or self.root/"8.3.27.2074"/"bin"/"1cv8.exe"))
        with job_reports.step(folder,"Загрузка обновления",method="Конфигуратор",code="update") as step:
            step.update(status="error",exit_code=0,platform_result="1",output=error)
        job_reports.event(folder,"facts",configuration="Demo",supplier="Publisher",package_kind="CFU",
                          applied_version=applied,source_version="1.0.0.0",target_version=package["version"],
                          input_sha256=sha(Path(package["path"])))
        return job_id

    def test_latest_bypasses_rejected_cfu_only_for_the_failing_source_release(self):
        interim=self.release("1.0.1.0","1.0.0.0")
        target=self.release("1.0.2.0","1.0.0.0;1.0.1.0")
        self.rejected_update(target)
        self.enable_its()
        offered=dict(configurationVersion=target["version"],programVersionUin="target",upgradeSequence=["direct"])
        with (patch("releases.latest",return_value=offered),
              patch("releases.request",return_value=dict(configurationUpdateDataList=[self.its_item(target)])),
              patch("engine.pending_changes",return_value=False)):
            job,route=self.execute_latest()
        self.assertEqual(job["status"],"success")
        self.assertEqual(route,[interim,target])
        self.assertIn("обходной маршрут",job["message"])
        self.assertEqual(self.desk.detail(job["id"])["facts"]["skipped_update_transitions"],"1.0.0.0 → 1.0.2.0")

    def test_latest_without_a_bypass_warns_and_does_not_repeat_the_same_cfu(self):
        target=self.release("1.0.2.0","1.0.0.0")
        self.rejected_update(target)
        copy=Path(target["path"]).parent.with_name("fresh")
        copy.mkdir()
        for path in Path(target["path"]).parent.iterdir():
            (copy/path.name).write_bytes(path.read_bytes())
        self.desk.post("/api/packages",dict(path=str(copy/"1cv8.cfu")))
        with patch("releases.latest",return_value={}):
            job,route=self.execute_latest()
        self.assertEqual(job["status"],"warning")
        self.assertEqual(route,[])
        self.assertIn("Обходного маршрута",job["message"])
        Path(target["path"]).write_bytes(b"Replacement with a different checksum")
        with patch("releases.latest",return_value={}), patch("engine.pending_changes",return_value=False):
            job,route=self.execute_latest()
        self.assertEqual(job["status"],"success")
        self.assertEqual(route,[target])

    def test_latest_does_not_use_failure_history_from_a_different_applied_state(self):
        target=self.release("1.0.2.0","1.0.0.0")
        self.rejected_update(target,applied="")
        self.rejected_update(target,platform=self.root/"other-platform"/"1cv8.exe")
        with patch("releases.latest",return_value={}):
            job,route=self.execute_latest()
        self.assertEqual(job["status"],"success")
        self.assertEqual(route,[target])

    def test_latest_does_not_start_a_bypass_when_the_base_has_pending_changes(self):
        self.release("1.0.1.0","1.0.0.0")
        target=self.release("1.0.2.0","1.0.0.0;1.0.1.0")
        self.rejected_update(target)
        with patch("releases.latest",return_value={}), patch("engine.pending_changes",return_value=True):
            job,route=self.execute_latest()
        self.assertEqual(job["status"],"error")
        self.assertEqual(route,[])
        self.assertIn("неприменённые изменения",job["message"])

    def test_its_route_wins_over_a_complete_shorter_local_chain(self):
        self.release("1.0.1.0","1.0.0.0")
        official_first=self.release("1.0.2.0","1.0.0.0",register=False)
        official_second=self.release("1.0.3.0","1.0.2.0",register=False)
        target=self.release("1.0.4.0","1.0.1.0;1.0.2.0;1.0.3.0")
        conflicting_file=self.root/"other-release"/"1cv8.cfu"
        conflicting_file.parent.mkdir()
        for path in Path(official_first["path"]).parent.iterdir():
            (conflicting_file.parent/path.name).write_bytes(path.read_bytes())
        conflicting_file.write_bytes(b"Different package, same advertised version.")
        self.desk.post("/api/packages",dict(path=str(conflicting_file)))
        self.enable_its()
        update=dict(configurationVersion=target["version"],programVersionUin="target",upgradeSequence=["step"])
        catalog=[self.its_item(row) for row in (official_first,official_second,target)]
        with patch("releases.latest",return_value=update), \
             patch("releases.request",return_value=dict(configurationUpdateDataList=catalog)), \
             patch("releases.fetch_package",side_effect=[official_first,official_second]) as download:
            job,route=self.execute_latest()
        self.assertEqual(job["status"],"success")
        self.assertEqual(route,[official_first,official_second,target])
        self.assertEqual([call.args[0] for call in download.call_args_list],catalog[:2])
        self.assertEqual(self.desk.detail(job["id"])["facts"]["its_route"],"1.0.0.0 → 1.0.2.0 → 1.0.3.0 → 1.0.4.0")

    def test_latest_downloads_only_missing_package_and_registers_it(self):
        earlier=self.release("1.0.1.0","1.0.0.0")
        target=self.release("1.0.2.0","1.0.1.0",register=False)
        update=dict(configurationVersion="1.0.2.0",programVersionUin="target",upgradeSequence=["step"])
        cached=self.its_item(earlier)
        missing=self.its_item(target)
        self.enable_its()
        with patch("releases.latest",return_value=update), \
             patch("releases.request",return_value=dict(configurationUpdateDataList=[cached,missing])), \
             patch("releases.fetch_package",return_value=target) as fetch:
            job,route=self.execute_latest()
        fetch.assert_called_once()
        self.assertEqual(fetch.call_args.args[0],missing)
        self.assertEqual(job["status"],"success")
        self.assertEqual(route,[earlier,target])
        with self.desk.db() as db:
            self.assertEqual(db.execute("SELECT origin FROM packages WHERE path=?",(target["path"],)).fetchone()[0],"download")

    def test_latest_uses_only_local_packages_when_its_is_unavailable(self):
        package=self.release("1.0.1.0","1.0.0.0")
        missing=self.release("1.0.2.0","1.0.1.0")
        Path(missing["path"]).unlink()
        self.release("1.0.3.0","1.0.2.0")
        with patch("releases.latest",side_effect=TimeoutError("timeout")), patch("releases.resolve_release") as download:
            job,route=self.execute_latest()
        download.assert_not_called()
        self.assertEqual(job["status"],"success")
        self.assertIn("Используются локальные пакеты",job["message"])
        self.assertEqual(route,[package])
        self.assertNotIn(missing["path"],{row["path"] for row in self.desk.state()["packages"]})

    def test_latest_keeps_verified_downloads_when_a_file_is_unavailable(self):
        first=self.release("1.0.1.0","1.0.0.0")
        second=self.release("1.0.2.0","1.0.1.0",register=False)
        last=self.release("1.0.4.0","1.0.3.0",register=False)
        update=dict(configurationVersion="1.0.4.0",programVersionUin="target",upgradeSequence=["step"])
        items=[dict(templatePath=f"1c/demo/1_0_{n}_0",updateFileName="1cv8.cfu") for n in (2,3,4)]
        self.enable_its()
        with patch("releases.latest",return_value=update), \
             patch("releases.request",return_value=dict(configurationUpdateDataList=items)), \
             patch("releases.fetch_package",side_effect=[second,ValueError("HTTP 404"),last]) as fetch:
            job,route=self.execute_latest()
        self.assertEqual([call.args[0] for call in fetch.call_args_list],items)
        self.assertEqual(job["status"],"warning")
        self.assertIn("1.0.4.0",job["message"])
        self.assertEqual(route,[first,second])
        with self.desk.db() as db:
            self.assertEqual({r[0] for r in db.execute("SELECT path FROM packages WHERE origin='download'")},
                             {second["path"],last["path"]})
        with patch("releases.latest",side_effect=TimeoutError("timeout")):
            offline_job,offline_route=self.execute_latest()
        self.assertEqual(offline_job["status"],"success")
        self.assertEqual(offline_route,[first,second])

    def test_latest_reports_unreached_target_after_download_failure(self):
        package=self.release("1.0.1.0","1.0.0.0")
        with patch("releases.latest",return_value=dict(configurationVersion="1.0.2.0")), \
             patch("releases.resolve_release",side_effect=ValueError("HTTP 403")):
            job,route=self.execute_latest()
        self.assertEqual(job["status"],"warning")
        self.assertIn("1.0.2.0",job["message"])
        self.assertIn("Используются локальные пакеты",job["message"])
        self.assertEqual(route,[package])

    def test_preview_keeps_saved_ceiling_and_rejects_replaced_package(self):
        earlier=self.release("1.0.1.0","1.0.0.0")
        self.release("1.0.2.0","1.0.1.0")
        with self.desk.db() as db:
            db.execute("UPDATE bases SET max_version=? WHERE id=?",("1.0.1.0",self.base))
        preview=self.desk.post("/api/jobs",dict(base_id=self.base,action="plan_update",prepare=True,
                               override={"max_version":"1.0.2.0"}))["id"]
        installed=dict(Name="Demo",Version="1.0.0.0",Vendor="Publisher")
        with (patch("engine.applied_configuration",return_value=installed),
              patch("releases.latest",return_value={"configurationVersion":"1.0.2.0"})):
            self.desk.tick()
        self.assertEqual(self.desk.detail(preview)["facts"]["update_preview"]["route"],["1.0.1.0"])
        job=self.desk.post("/api/jobs",dict(base_id=self.base,action="update_latest",confirm=True,preview_id=preview))["id"]
        Path(earlier["path"]).write_bytes(b"changed")
        with patch("engine.applied_configuration",return_value=installed), patch.object(self.desk,"run_chain") as chain:
            self.desk.tick()
        chain.assert_not_called()
        detail=self.desk.detail(job)
        self.assertEqual(detail["job"]["status"],"error")
        self.assertIn("подтверждённого плана изменился",detail["job"]["message"])

    def test_preview_from_a_previous_route_planner_requires_a_new_plan(self):
        self.release("1.0.1.0","1.0.0.0")
        preview=self.desk.post("/api/jobs",dict(base_id=self.base,action="plan_update",prepare=True))["id"]
        installed=dict(Name="Demo",Version="1.0.0.0",Vendor="Publisher")
        with patch("engine.applied_configuration",return_value=installed), \
             patch("releases.latest",side_effect=TimeoutError("timeout")):
            self.desk.tick()
        plan_file=self.root/"jobs"/preview/"update-plan.json"
        plan=json.loads(plan_file.read_text(encoding="utf-8"))
        del plan["format"]
        plan_file.write_text(json.dumps(plan),encoding="utf-8")
        job=self.desk.post("/api/jobs",dict(base_id=self.base,action="update_latest",confirm=True,preview_id=preview))["id"]
        with patch("engine.applied_configuration",return_value=installed), patch.object(self.desk,"run_chain") as chain:
            self.desk.tick()
        chain.assert_not_called()
        self.assertIn("Подготовьте новый план",self.desk.detail(job)["job"]["message"])

    def test_new_restore_refuses_target_created_after_admission(self):
        source=self.root/"source.dt"
        source.write_bytes(b"1CIBDmp"+bytes(20))
        backup=self.desk.post("/api/backups/import",dict(base_id=self.base,path=str(source)))
        target=self.root/"target"
        job=self.desk.post("/api/backups/restore-new",dict(base_id=self.base,artifact_id=backup["id"],
                           name="Restored",connection=str(target),confirm=True))["id"]
        target.mkdir()
        with patch("engine.make_dump") as dump, patch("engine.restore_new") as restore:
            self.desk.tick()
        self.assertEqual(self.desk.detail(job)["job"]["status"],"error")
        dump.assert_not_called()
        restore.assert_not_called()


if __name__ == "__main__":
    unittest.main()
