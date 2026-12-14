import json
from datetime import datetime
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from app import Desk, uid
import engine
import update_policy
import maintenance
import releases


class UpdatePolicyTests(unittest.TestCase):
    def setUp(self):
        testdir=tempfile.TemporaryDirectory()
        self.addCleanup(testdir.cleanup)
        with patch("engine.discover",return_value=[]):
            self.desk=Desk(Path(testdir.name))
        self.base=self.desk.post("/api/bases",dict(name="Policy fixture",kind="file",
                             connection=str(Path(testdir.name)/"base"),update_group="Учебные",
                             update_policy={"max_steps":4}))["id"]

    def test_scopes_and_secret_are_preserved_across_reopening(self):
        self.desk.post("/api/update/policy",dict(scope="global",owner="",values={"max_steps":1,"its_login":"fixture","its_password":"test-only-secret"}))
        self.desk.post("/api/update/policy",dict(scope="group",owner="Учебные",values={"max_steps":2,"search_online":False}))
        state=self.desk.state()
        self.assertNotIn("test-only-secret",json.dumps(state))
        self.assertNotIn("its_password",state["update_policies"]["global:"])
        reopened=Desk(self.desk.root)
        with reopened.db() as db:
            row=db.execute("SELECT * FROM bases WHERE id=?",(self.base,)).fetchone()
            policy=update_policy.effective(db,row,{"max_steps":0},secrets=True)
            self.assertEqual(policy["max_steps"],0)
            self.assertFalse(policy["search_online"])
            self.assertEqual(policy["its_password"],"test-only-secret")
            update_policy.save(db,"base",self.base,{"max_steps":None})
            self.assertEqual(update_policy.effective(db,row)["max_steps"],2)
        with self.assertRaises(ValueError):
            update_policy.validate({"its_password":"cannot override"},"run")

    def test_platform_policy_warns_and_skips_bsp_on_an_older_platform(self):
        fixture=dict(name="update.cfu",kind="CFU",version="2.0",app_version="8.5.1.1")
        notes=[]
        policy={"platform_min":"","platform_docs":False,
                "platform_unknown":"error","platform_mismatch":"skip_bsp"}
        self.assertFalse(maintenance.check_platform(fixture,policy,r"C:\1cv8\8.3.27.2074\bin\1cv8.exe",notes.append))
        self.assertEqual(len(notes),1)

    def test_group_schedule_enqueues_once_and_mutation_requires_confirmation(self):
        data=dict(name="Группа",time="08:00",base_ids=[self.base],actions=["update_latest"],days=[0],retries=1)
        with self.assertRaisesRegex(ValueError,"Выберите операции"):
            self.desk.post("/api/group-schedules",dict(data,actions=["update_chain"],confirm=True))
        with self.assertRaisesRegex(ValueError,"Подтвердите"):
            self.desk.post("/api/group-schedules",data)
        self.desk.post("/api/group-schedules",dict(data,confirm=True))
        with self.desk.db() as db:
            self.desk.queue_group_schedules(db,datetime(2026,12,7,7,40))
            self.desk.queue_group_schedules(db,datetime(2026,12,7,7,55))
            self.assertEqual(db.execute("SELECT COUNT(*) FROM jobs").fetchone()[0],0)
            self.desk.queue_group_schedules(db,datetime(2026,12,7,8,2))
            self.desk.queue_group_schedules(db,datetime(2026,12,7,8,15))
            jobs=list(db.execute("SELECT * FROM jobs"))
        self.assertEqual(len(jobs),1)
        self.assertEqual(json.loads(jobs[0]["args"])["retries"],0)

    def test_move_skipped_schedule_to_later_today_without_repeating_a_real_run(self):
        created=datetime(2026,12,13,11,32)
        plan=dict(name="Архив",time="10:35",base_ids=[self.base],actions=["backup"],days=list(range(7)))
        with patch("app.datetime",wraps=datetime) as clock:
            clock.now.return_value=created
            identifier=self.desk.post("/api/group-schedules",plan)["id"]
            with self.desk.db() as db:
                self.desk.queue_group_schedules(db,created)
                self.assertEqual(db.execute("SELECT COUNT(*) FROM jobs").fetchone()[0],0)
            skipped=self.desk.state(live=True)["group_schedules"][0]
            self.assertEqual(skipped["last_day"],"2026-12-13")
            self.assertFalse(skipped["dispatched_today"])
            self.desk.post("/api/group-schedules/edit",dict(plan,id=identifier,time="12:00"))
            for enabled in (False,True):
                self.desk.post("/api/group-schedules/toggle",dict(id=identifier,enabled=enabled))
            with self.desk.db() as db:
                self.desk.queue_group_schedules(db,created.replace(hour=11,minute=59))
                self.assertEqual(db.execute("SELECT COUNT(*) FROM jobs").fetchone()[0],0)
                self.desk.queue_group_schedules(db,created.replace(hour=12,minute=0))
                self.assertEqual(db.execute("SELECT COUNT(*) FROM jobs").fetchone()[0],1)
            clock.now.return_value=created.replace(hour=12,minute=1)
            self.assertTrue(self.desk.state(live=True)["group_schedules"][0]["dispatched_today"])
            self.desk.post("/api/group-schedules/edit",dict(plan,id=identifier,time="13:00"))
            for enabled in (False,True):
                self.desk.post("/api/group-schedules/toggle",dict(id=identifier,enabled=enabled))
            with self.desk.db() as db:
                self.desk.queue_group_schedules(db,created.replace(hour=13,minute=0))
                self.assertEqual(db.execute("SELECT COUNT(*) FROM jobs").fetchone()[0],1)

    def test_restart_recovers_only_future_schedules_that_never_dispatched(self):
        current=datetime(2026,12,13,11,45)
        today=current.date().isoformat()
        plan=dict(name="Архив",time="12:00",base_ids=[self.base],actions=["backup"],days=list(range(7)))
        with patch("app.datetime",wraps=datetime) as clock:
            clock.now.return_value=current
            future=self.desk.post("/api/group-schedules",plan)["id"]
            past=self.desk.post("/api/group-schedules",dict(plan,name="Прошедшее время",time="10:35"))["id"]
            already_dispatched=self.desk.post("/api/group-schedules",dict(plan,name="Запущенное ранее",time="12:05"))["id"]
            with self.desk.db() as db:
                # The old implementation reused the same marker for skipped and dispatched runs.
                db.execute("UPDATE group_schedules SET last_day=?",(today,))
                db.execute("INSERT INTO group_schedule_runs VALUES (?,?,?,'scheduled')",
                           (already_dispatched,self.base,today))
            reopened=Desk(self.desk.root)
            marks={s["id"]:s["last_day"] for s in reopened.state(live=True)["group_schedules"]}
            self.assertEqual(marks,{future:"",past:today,already_dispatched:today})
            with reopened.db() as db:
                reopened.queue_group_schedules(db,current.replace(hour=12,minute=6))
                queued=db.execute("SELECT json_extract(args,'$.group_schedule') FROM jobs").fetchall()
            self.assertEqual([row[0] for row in queued],[future])

    def test_editing_daily_schedule_keeps_state_and_enqueues_ordered_steps(self):
        path=self.desk.root/"scheduled.cfu"
        path.write_bytes(b"fixture")
        package=self.desk.post("/api/packages",dict(path=str(path)))["id"]
        with self.desk.db() as db:
            db.execute("INSERT INTO schedules VALUES (?,?,?,?,?,?,?,1)",
                       (uid(),self.base,"update","23:56",package,engine.sha(path),""))
        before=self.desk.state()["schedules"][0]
        identifier=before["id"]
        self.desk.post("/api/schedules/toggle",dict(id=identifier,enabled=False))
        data=dict(id=identifier,name="Копия и обновление",time=before["time"],base_ids=[self.base],
                  days=list(range(7)),actions=["backup","update","reindex_db"],package_ids={"1":package})
        with self.assertRaisesRegex(ValueError,"Подтвердите"):
            self.desk.post("/api/group-schedules/edit",data)
        self.assertEqual(self.desk.state()["schedules"][0]["id"],identifier)
        result=self.desk.post("/api/group-schedules/edit",dict(data,confirm=True))
        self.assertEqual(result["id"],identifier)
        self.assertEqual(self.desk.state()["schedules"],[])
        plan=self.desk.state()["group_schedules"][0]
        self.assertFalse(plan["enabled"])
        self.assertEqual(plan["actions"],data["actions"])
        self.assertEqual(plan["packages"][1],dict(package_id=package,fingerprint=before["fingerprint"]))
        self.desk.post("/api/group-schedules/toggle",dict(id=identifier,enabled=True))
        with self.desk.db() as db:
            self.desk.queue_group_schedules(db,datetime(2099,12,7,23,58))
            rows=db.execute("SELECT action,args FROM jobs ORDER BY rowid").fetchall()
        self.assertEqual([row["action"] for row in rows],data["actions"])
        steps=[json.loads(row["args"]) for row in rows]
        self.assertEqual([step["schedule_step"] for step in steps],[0,1,2])
        self.assertEqual(len({step["schedule_run"] for step in steps}),1)
        self.assertEqual(steps[1]["path"],str(path))
        self.assertEqual(steps[1]["fingerprint"],before["fingerprint"])

    def test_release_profile_has_explicit_edition_transition(self):
        data=dict(product="Accounting",version="2.0.60.1",platform="8.3.27.2074",target_product="Accounting",target_edition="3.0")
        profile=releases.profile(data)
        self.assertEqual(profile["programNewName"],"Accounting")
        self.assertEqual(profile["updateType"],"NewProgramOrRedaction")
        self.assertEqual(profile["redactionNumber"],"3.0")
