"""Regressions for backup provenance, update recovery and scheduled maintenance."""
from datetime import datetime, timedelta
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
from zipfile import ZIP_STORED, ZipFile

from app import Desk, now, require, uid
import maintenance
import platform_ops
import release_update


class AuditRegressions(unittest.TestCase):
    def setUp(self):
        temp=tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root=Path(temp.name)
        with patch("engine.discover",return_value=[]):
            self.desk=Desk(self.root/"profile")
        self.base=self.card("A")

    def card(self,name):
        return self.desk.post("/api/bases",dict(name=name,kind="file",connection=str(self.root/name),
                                                run_bsp=False))["id"]

    def artifact(self,kind="dt",action="backup",base=None):
        base=base or self.base
        identifier=uid()
        folder=self.desk.root/"jobs"/identifier
        folder.mkdir(parents=True)
        path=folder/("backup.dt" if kind=="dt" else "database.pgdump")
        path.write_bytes(b"1CIBDmp"+bytes(30))
        with self.desk.db() as db:
            db.execute("INSERT INTO jobs VALUES (?,?,?,?,?,?,?,?,?)",
                       (identifier,base,"A",action,"success",now(),now(),"","{}"))
        self.desk.record(dict(id=identifier,base_id=base),path,kind)
        with self.desk.db() as db:
            artifact=db.execute("SELECT id FROM artifacts WHERE job_id=?",(identifier,)).fetchone()[0]
        return identifier,artifact,path

    def test_backup_identity_and_integrity(self):
        _,arch,path=self.artifact()
        data=dict(base_id=self.base,action="restore",artifact_id=arch,confirm=True)
        saved=path.read_bytes()
        path.write_bytes(saved[:-1]+b"x")
        with self.assertRaisesRegex(ValueError,"контрольной суммой"):
            self.desk.post("/api/jobs",data)
        path.write_bytes(saved)
        self.desk.post("/api/bases/edit",dict(id=self.base,name="B",kind="file",connection=str(self.root/"B")))
        with self.assertRaisesRegex(ValueError,"прежнему подключению"):
            self.desk.post("/api/jobs",data)
        self.assertIn("id",self.desk.post("/api/backups/restore-new",
            dict(data,name="Исследование",connection=str(self.root/"Recovered"))))

    def test_retarget_clears_old_sql_and_removes_only_affected_mcp_grant(self):
        sql=self.desk.post("/api/sql-profiles",dict(name="SQL",kind="postgres",host="localhost"))["id"]
        server=self.desk.post("/api/bases",dict(name="Кластер",kind="server",connection=r"localhost\Demo",
                    backup_method="sql",sql_profile_id=sql,sql_database="old_db"))["id"]
        issued=self.desk.post("/api/mcp/tokens",dict(owner="Fixture",grants={server:["data_read"],self.base:["data_read"]}))
        self.desk.post("/api/bases/edit",dict(id=server,name="Переименована",kind="server",connection=r"localhost\Demo"))
        with self.desk.db() as db:
            self.assertIn(server,json.loads(require(db,"mcp_tokens",issued["id"])["grants"]))
        self.desk.post("/api/bases/edit",dict(id=server,name="Другая",kind="server",connection=r"localhost\New",
                    backup_method="sql",sql_profile_id=sql,sql_database="old_db"))
        with self.desk.db() as db:
            row=require(db,"bases",server)
            self.assertEqual((row["backup_method"],row["sql_profile_id"],row["sql_database"]),("dt","",""))
            self.assertEqual(json.loads(require(db,"mcp_tokens",issued["id"])["grants"]),{self.base:["data_read"]})
            self.assertEqual(db.execute("SELECT action FROM mcp_journal ORDER BY id DESC LIMIT 1").fetchone()[0],
                             "base_grant_removed")

    def test_sql_copies_are_covered_by_retention(self):
        self.desk.post("/api/settings",dict(retain_count=1))
        first=self.artifact("pgdump","sql_backup")
        latest=self.artifact("pgdump","sql_backup")
        self.desk.prune_backups(latest[0])
        self.assertFalse(first[2].exists())
        self.assertTrue(latest[2].exists())

    def test_order_and_retries_with_two_worker_slots(self):
        second=self.card("B")
        self.desk.post("/api/settings",dict(job_workers=2))
        moment=datetime.now()+timedelta(days=1)
        self.desk.post("/api/group-schedules",dict(name="Операции",time="00:00",days=[moment.weekday()],
            base_ids=[self.base,second],actions=["backup","repair_db","backup"],confirm=True,retries=1))
        with patch("app.datetime") as clock:
            clock.now.return_value=moment.replace(hour=10,minute=0,second=0,microsecond=0)
            clock.fromtimestamp.side_effect=lambda stamp: datetime.fromtimestamp(stamp)
            first,_=self.desk.claim_job()
            other,_=self.desk.claim_job()
            self.assertEqual((first["base_id"],other["base_id"]),(self.base,second))
            self.assertEqual((first["action"],other["action"]),("backup","backup"))
            self.assertIsNone(self.desk.claim_job())
            with patch("app.time.time",return_value=clock.now.return_value.timestamp()):
                self.desk.finish_job(first,"error","Тест")
            self.assertIsNone(self.desk.claim_job())
            clock.now.return_value+=timedelta(minutes=5,seconds=1)
            retry,_=self.desk.claim_job()
            self.assertEqual(json.loads(retry["args"])["retry_of"],first["id"])
            self.desk.finish_job(retry,"success","Тест")
            repair,_=self.desk.claim_job()
            self.assertEqual(repair["action"],"repair_db")
            self.desk.finish_job(repair,"success","Тест")
            self.assertEqual(self.desk.claim_job()[0]["action"],"backup")

    def test_blocked_schedule_runs_when_base_is_released_without_repeating_other_base(self):
        other=self.card("B")
        moment=datetime.now()+timedelta(days=1)
        self.desk.post("/api/group-schedules",dict(name="Резервирование",time="00:00",days=[moment.weekday()],
            base_ids=[self.base,other],actions=["backup"]))
        with self.desk.db() as db:
            item=self.desk.enqueue(db,require(db,"bases",self.base),"check",{})
            db.execute("UPDATE jobs SET status='interrupted' WHERE id=?",(item,))
            self.desk.queue_group_schedules(db,moment)
            db.execute("UPDATE jobs SET status='error' WHERE id=?",(item,))
            self.desk.queue_group_schedules(db,moment)
            self.assertCountEqual([row[0] for row in db.execute("SELECT base_id FROM jobs WHERE action='backup'")],
                                  [self.base,other])

    def test_configuration_review_and_separate_commit(self):
        exe=self.root/"8.3.27.2074"/"bin"/"1cv8.exe"
        exe.parent.mkdir(parents=True)
        exe.touch()
        self.desk.default=str(exe)
        (self.root/"A").mkdir()
        (self.root/"A"/"1Cv8.1CD").touch()
        package=self.root/"demo.cf"
        package.write_bytes(b"fixture")
        ident=self.desk.post("/api/packages",dict(path=str(package)))["id"]
        data=dict(base_id=self.base,action="load_cf",package_id=ident,override={"modified":"review"})
        with self.assertRaises(ValueError):
            self.desk.post("/api/jobs",data)
        calls=[]
        def designer(base,platform,options,folder,step,**kwargs):
            calls.append(options)
            if options[0]=="/CompareCfg":
                Path(options[options.index("-ReportFile")+1]).write_text("difference")
        def dump(base,platform,folder,tag):
            path=folder/(tag+".dt")
            path.write_bytes(b"fixture")
            return path
        def run(**args):
            jid=self.desk.post("/api/jobs",args)["id"]
            self.assertTrue(self.desk.tick())
            return self.desk.detail(jid)
        current=dict(Name="Demo",Vendor="Vendor",Version="1.0")
        with (patch("engine.applied_configuration",return_value=current),
              patch("engine.pending_changes",side_effect=[False, True, False, False]),
              patch("engine.designer",side_effect=designer),patch("engine.make_dump",side_effect=dump)):
            result=run(**data,confirm=True)
            self.assertEqual(result["job"]["status"],"warning",result["log"])
            self.assertEqual(self.desk.state()["bases"][0]["pending_config"],result["job"]["id"])
            self.assertEqual([x[0] for x in calls],["/LoadCfg","/CompareCfg"])
            self.assertNotIn("/UpdateDBCfg",calls[0])
            report=run(action="compare_config",base_id=self.base)
            self.assertEqual(report["job"]["status"],"success")
            self.assertTrue(any(f["name"]=="configuration-differences.txt" for f in report["artifacts"]))
            with self.assertRaises(ValueError):
                self.desk.post("/api/jobs",dict(base_id=self.base,action="commit_config"))
            applied=run(action="commit_config",base_id=self.base,confirm=True)
            self.assertEqual(applied["job"]["status"],"success",applied["log"])
            self.assertIsNone(self.desk.state()["bases"][0]["pending_config"])
            empty=run(action="commit_config",base_id=self.base,confirm=True)
            self.assertEqual(empty["job"]["status"],"warning")
            self.assertEqual(sum("/UpdateDBCfg" in cmd for cmd in calls),1)

    def test_manual_update_fails_when_actual_version_remains_unchanged(self):
        exe=self.root/"8.3.27.2074"/"bin"/"1cv8.exe"
        exe.parent.mkdir(parents=True)
        exe.touch()
        self.desk.default=str(exe)
        (self.root/"A").mkdir()
        (self.root/"A"/"1Cv8.1CD").touch()
        package=self.root/"demo.cfu"
        package.write_bytes(b"fixture")
        (self.root/"1cv8.mft").write_text("Name=Demo\nVendor=Vendor\nVersion=2.0\n")
        (self.root/"UpdInfo.txt").write_text("Version=2.0\nFromVersions=1.0;\n")
        ident=self.desk.post("/api/packages",dict(path=str(package)))["id"]
        job=self.desk.post("/api/jobs",dict(base_id=self.base,action="update",package_id=ident,confirm=True))["id"]
        current=dict(Name="Demo",Vendor="Vendor",Version="1.0")
        def dump(base,platform,folder,tag):
            path=folder/(tag+".dt")
            path.write_bytes(b"fixture")
            return path
        with patch("engine.applied_configuration",return_value=current),patch("engine.pending_changes",return_value=False), \
             patch("engine.designer",return_value=""),patch("engine.make_dump",side_effect=dump):
            self.desk.tick()
        result=self.desk.detail(job)
        self.assertEqual(result["job"]["status"],"error")
        self.assertEqual(result["facts"]["expected_version"],"2.0")
        self.assertEqual(result["facts"]["verified_version"],"1.0")

    def test_read_only_plan_and_inspection_do_not_acquire_session_guard(self):
        with patch("maintenance.session_guard") as guard:
            for action in ("plan_update","inspect"):
                with self.desk.job_sessions(dict(id=uid(),base_id=self.base,action=action,args="{}"),self.root):
                    pass
        guard.assert_not_called()

    def test_maintenance_commands_keep_test_only_separate(self):
        with patch("engine.designer") as designer:
            for mode in ("refs","reindex","repair"):
                maintenance.check_database({}, "platform",self.root,mode,mode)
        commands=[c.args[2] for c in designer.call_args_list]
        self.assertEqual(commands[0],["/IBCheckAndRepair","-LogAndRefsIntegrity","-TestOnly"])
        self.assertEqual(commands[1],["/IBCheckAndRepair","-ReIndex"])
        self.assertEqual(commands[2],["/IBCheckAndRepair","-LogAndRefsIntegrity","-BadRefNone","-BadDataCreate"])

    def test_publication_resume_failure_leaves_recovery_until_retry(self):
        resume=self.root/"resume.ps1"
        resume.write_bytes(b"fixture")
        marker=self.root/"publication-recovery.json"
        with patch("maintenance.script",side_effect=[None,ValueError("Временно недоступно")]):
            with self.assertRaisesRegex(ValueError,"Временно"):
                with maintenance.publication({},self.root,dict(publication_suspend="suspend",publication_resume=str(resume))):
                    pass
        self.assertTrue(marker.is_file())
        with patch("maintenance.script") as command:
            maintenance.resume_publication({},self.root,marker)
        command.assert_called_once()
        self.assertFalse(marker.exists())

    def test_corrupt_cached_thin_client_is_not_returned(self):
        folder=platform_ops.thin_folder(self.root,"8.3.27.2074","x64")
        folder.mkdir(parents=True)
        path=folder/platform_ops.thin_zip_name("8.3.27.2074","x64")
        with ZipFile(path,"w",compression=ZIP_STORED) as archive:
            archive.writestr("setup.exe",b"MZsetup")
            archive.writestr("data.cab",b"fixture-media")
        self.assertTrue(platform_ops.verified_thin_zip(path))
        path.write_bytes(path.read_bytes().replace(b"fixture-media",b"Fixture-media"))
        self.assertFalse(platform_ops.verified_thin_zip(path))
        self.assertIsNone(platform_ops.existing_thin_client(self.root,"8.3.27.2074","x64"))
        incoming=self.root/path.name
        with ZipFile(incoming,"w",compression=ZIP_STORED) as archive:
            archive.writestr("setup.exe",b"MZsetup")
            archive.writestr("data.cab",b"fresh-fixture")
        self.assertFalse(platform_ops.import_thin_client(self.root,str(incoming))["cached"])
        self.assertTrue(platform_ops.verified_thin_zip(path))
        with ZipFile(path,"w",compression=ZIP_STORED) as archive:
            archive.writestr("setup.exe",b"MZsetup")
            archive.writestr("data.cab",b"modified-fixture")
        self.assertIsNone(platform_ops.existing_thin_client(self.root,"8.3.27.2074","x64"))

    def test_snapshot_failure_restarts_previous_process(self):
        stage=self.root/"stage"
        stage.mkdir()
        with patch("release_update.__file__",str(stage/"apply_release.py")), \
             patch("release_update.wait_exit"),patch("release_update.sqlite3.connect",side_effect=OSError("snapshot")), \
             patch("release_update.subprocess.Popen") as restart:
            release_update.apply_release(self.root,self.desk.root,8791,123,"9.0.0")
        restart.assert_called_once()
        self.assertNotIn("--startup-gate",restart.call_args.args[0])
        self.assertFalse(json.loads((self.desk.root/"application-update.json").read_text())["ok"])

    def test_interrupted_install_rolls_back_files_and_removes_pointer(self):
        app=self.root/"app"
        app.mkdir()
        stage=self.root/"stage"
        (stage/"previous").mkdir(parents=True)
        (stage/"previous"/"one.py").write_text("old")
        (app/"one.py").write_text("partial release")
        (app/"two.py").write_text("new file")
        (app/release_update.UPDATE_POINTER).write_text(str(stage),encoding="utf-8")
        state={"root":str(self.desk.root),"phase":"preparing","database_may_have_changed":False,
               "files":[{"path":"one.py","existed":True},{"path":"two.py","existed":False}]}
        release_update.write_update_json(stage/release_update.UPDATE_JOURNAL,state)
        release_update.recover_from_stage(app,stage)
        self.assertEqual((app/"one.py").read_text(),"old")
        self.assertFalse((app/"two.py").exists())
        self.assertFalse((app/release_update.UPDATE_POINTER).exists())
