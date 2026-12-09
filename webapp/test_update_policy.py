import json
from datetime import datetime
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from app import Desk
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
        data=dict(name="Группа",time="08:00",base_ids=[self.base],actions=["update_chain"],days=[0],retries=1)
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

    def test_release_profile_has_explicit_edition_transition(self):
        data=dict(product="Accounting",version="2.0.60.1",platform="8.3.27.2074",target_product="Accounting",target_edition="3.0")
        profile=releases.profile(data)
        self.assertEqual(profile["programNewName"],"Accounting")
        self.assertEqual(profile["updateType"],"NewProgramOrRedaction")
        self.assertEqual(profile["redactionNumber"],"3.0")
