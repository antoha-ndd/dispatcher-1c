"""Local data and protocol tests for cluster and archive overviews."""
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch, Mock, MagicMock
from uuid import uuid4

import accounts
import backup_center
import engine
import ibcmd_export
import native_backups
import sql_profiles
import job_reports
import mcp_cluster
import rac_io
import server_profiles
import test_cluster_admin


class Protocol(unittest.TestCase):
    def test_mssql_relocation(self):
        statements=[]
        def sql(args,env,**kwargs):
            statement=args[-1]
            statements.append(statement)
            if "FILELISTONLY" in statement:
                return "Trade|X:\\old.mdf|D|PRIMARY|1\nO'Brien|X:\\old.ldf|L|NULL|2\n"
            if "InstanceDefaultDataPath" in statement:
                return "D:\\Data\\|E:\\Log\\\n"
            return ""
        with tempfile.TemporaryDirectory() as temp,patch("native_backups.run",side_effect=sql), \
                patch("native_backups.utility",return_value="sqlcmd"),patch("native_backups.sql_share_directory",return_value=Path(temp)):
            path=Path(temp)/"copy.bak"
            path.write_bytes(b"backup")
            def restore(digest):
                backup_center.restore_mssql(dict(sql_share=temp),path,"New_DB",{},[],"",digest)
            with self.assertRaises(ValueError):
                restore("wrong")
            self.assertFalse(statements)
            restore(engine.sha(path))
            self.assertEqual(list(Path(temp).iterdir()),[path])
        self.assertIn("RESTORE VERIFYONLY",statements[0])
        self.assertIn("DB_ID(N'New_DB')",statements[-1])
        self.assertIn("MOVE N'Trade' TO N'D:\\Data\\New_DB_0.mdf'",statements[-1])
        self.assertIn("MOVE N'O''Brien' TO N'E:\\Log\\New_DB_1.ldf'",statements[-1])
        self.assertNotIn("REPLACE",statements[-1])

    def test_progress(self):
        self.assertEqual(native_backups.progress_values("5 percent processed.\n10 процентов\n20 %\n110%\n100 percent"),[5,10,20,100])
        def run(*args,stderr,on_poll,**kwargs):
            for pct in (5,10,10,100):
                stderr.write(f"{pct} percent processed.\n".encode())
                stderr.flush()
                on_poll()
            return Mock(returncode=0,stderr=None)
        with tempfile.TemporaryDirectory() as temp,patch("job_control.run",side_effect=run),patch("job_reports.log") as log:
            native_backups.run(["sqlcmd"],progress=Path(temp))
            self.assertEqual(log.call_count,3)
            self.assertTrue(log.call_args.args[1].endswith("100%"))

    def test_text_continuation(self):
        text = 'name: North\r\ndescr: "Отгрузка:\r\n\r\n  ""цех""\r\nкод: 15"\r\ndbms: PostgreSQL\r\n\r\nname: South\ndescr: ""'
        self.assertEqual(list(rac_io.records(text)),[dict(name="North",descr='Отгрузка:\n\n  "цех"\nкод: 15',dbms="PostgreSQL"),
                                                     dict(name="South",descr="")])
        with self.assertRaises(ValueError):
            list(rac_io.records('name: "unclosed'))

    def test_continuations(self):
        ident=str(uuid4())
        text=f'session: {ident}\nhost: myPC\n\nlicense-type: HASP\n\nlicense-type: soft'
        self.assertEqual(len(rac_io.parse(text,"session","list")),1)
        licenses=rac_io.parse(text,"session","list",["--licenses"])
        self.assertEqual([r["session"] for r in licenses],[ident,ident])
        self.assertEqual(len(rac_io.parse(text+"\n\nhost: extra","session","list")),2)

    def test_selection(self):
        a,b=[f"C:/temp/{v}/bin/1cv8.exe" for v in ("8.3.15.101","8.5.11.20")]
        with patch.object(Path,"is_file",return_value=True),patch("job_control.run",return_value=Mock(returncode=0,stdout=b"8.5.11.20\n")):
            self.assertEqual(rac_io.choose(a,[a,b],dict(ras="lab:1580")),(b,"8.5.11.20",""))
            self.assertTrue(rac_io.choose(a,[a,b],dict(ras="lab:1580"),True)[2])

    def test_components(self):
        platform=Path(r"C:\test\8.5.1.1234\bin\1cv8.exe")
        items=[dict(kind="service",name="A",binary=str(platform.with_name("ragent.exe")))]
        with patch("server_windows.snapshot",return_value=items),patch.object(Path,"is_file",return_value=True), \
                patch.object(Path,"glob",return_value=[]):
            import cluster_monitor
            found=cluster_monitor.windows_inventory([str(platform)])["rows"]
        self.assertEqual(len(found),2)
        self.assertNotIn("binary",found[0])
        self.assertEqual(found[1]["name"],"ras.exe")
        self.assertEqual(found[1]["version"],"8.5.1.1234")

    def test_pool_lifecycle(self):
        entry=dict(proc=Mock(),kill=Mock(),tree=MagicMock(),address="127.0.0.1:15",leases=0,timer=None)
        entry["proc"].poll.return_value=None
        access=dict(temporary=True,agent="localhost:1")
        with patch("rac_io._start",return_value=entry) as start:
            with rac_io.endpoint("C:/tmp/1cv8.exe",access) as address:
                with rac_io.endpoint("C:/tmp/1cv8.exe",access) as other:
                    self.assertEqual(address,other)
                    self.assertEqual(entry["leases"],2)
            self.assertEqual(start.call_count,1)
            rac_io.close()
            entry["kill"].assert_called_once()

    def test_permissions(self):
        operator=dict(peer="",admin=False,rights=["backups","read"])
        self.assertTrue(accounts.allowed(operator,"GET","/api/backups/overview"))
        for path in ("/api/backups/check","/api/cluster/monitor","/api/cluster/windows"):
            self.assertFalse(accounts.allowed(operator,"POST",path))


def seed(test):
    desk=test.desk
    with desk.db() as db:
        b=db.execute("SELECT * FROM bases WHERE id=?",(test.card,)).fetchone()
        job_id=desk.enqueue(db,b,"backup",{})
        db.execute("UPDATE jobs SET status='success',finished=? WHERE id=?",(job_reports.timestamp(),job_id))
        job=db.execute("SELECT * FROM jobs WHERE id=?",(job_id,)).fetchone()
    (desk.root/"jobs"/job_id).mkdir(parents=True,exist_ok=True)
    path=desk.root/"test.dt"
    path.write_bytes(b"demo"*32768)
    desk.record(job,path,"dt")
    return path


def second_cluster(t):
    target=t.desk.post("/api/servers",dict(name="Новый",host="new.test",ras_port=1545))["id"]
    cluster=str(uuid4())
    rows=[]
    def route(platform,access,kind,action,*args,**kw):
        if access["ras"]!="new.test:1545":
            return t.rac(platform,access,kind,action,*args,**kw)
        if kind=="cluster":
            return [dict(cluster=cluster,port="1541",host="new.test",name="Другой кластер")]
        if kind=="infobase" and action=="create":
            t.writes.append((kind,action,args))
            options=dict(v[2:].split("=",1) for v in args if "=" in v and not v.startswith("--db-pwd="))
            rows.append(dict(options,infobase=str(uuid4())))
            return []
        return rows.copy() if kind=="infobase" else []
    t.rows["infobase"][0].update({"sessions-deny":"on","scheduled-jobs-deny":"on","locale":"ru_RU",
                                 "dbms":"PostgreSQL","db-name":"Test","db-server":"postgres.test","db-user":"dbuser"})
    fake=patch("maintenance.rac",side_effect=route)
    fake.start()
    t.addCleanup(fake.stop)
    return target


class Monitor(unittest.TestCase):
    def setUp(self):
        self.test=t=test_cluster_admin.ConsoleTest("test_inventory")
        t.setUp()
        self.addCleanup(t.doCleanups)
        self.desk=t.desk

    def request(self,section,**kwargs):
        return self.desk.post("/api/cluster/monitor",dict(section=section,server_id=self.test.server,**kwargs))

    def test_profiles(self):
        self.assertEqual(self.request("bases")["rows"][0]["card"],self.test.card)
        self.assertEqual(self.request("process")["rows"][0]["bases"],["Trade"])
        session=self.request("session")["rows"][0]
        self.assertEqual(session["pid"],"2244")
        cmd=dict(kind="session",action="terminate",target=session["session"],confirm=True,
                 context=session["context"],revision=session["revision"])
        self.test.rows["session"][0]["host"]="new-user"
        with self.assertRaises(ValueError):
            self.test.request(**cmd)
        self.assertFalse(self.test.writes)
        self.test.rows["session"][0]["host"]=session["host"]
        self.test.request(**cmd)
        self.assertFalse(self.test.rows["session"])

    def test_license_context(self):
        self.test.rows["session"][0].update({"full-name":"private-path","license-type":"soft","max-users-all":"20"})
        data=self.request("licenses")
        self.assertEqual(data["pools"][0]["reported"],20)
        self.assertNotIn("private-path",json.dumps(data))
        console=self.request("licenses",console=True)
        self.assertNotIn("private-path",json.dumps(console))
        self.assertEqual(console["rows"][0]["properties"]["license-type"],"soft")
        self.request("capacity",context=data["context"],pool=data["pools"][0]["pool"],places=24,expires="2029-01-03")
        self.assertEqual(self.request("licenses")["pools"][0]["places"],24)
        self.assertEqual(data["peaks"][0]["peak"],1)
        self.assertEqual(mcp_cluster.cluster_call(self.desk,mcp_cluster.LICENSES,dict(server_id=self.test.server))["total"],1)

    def test_unified_console_uses_original_rac_revision(self):
        bases=self.request("bases",console=True)
        meta=bases["console"]
        original=self.test.request(view="infobase")
        for field in ("ids","revision","commands","context","cluster","endpoint"):
            self.assertEqual(meta[field],original[field],field)
        self.assertEqual(bases["rows"][0]["card"],self.test.card)
        self.assertEqual(bases["rows"][0]["sessions"],1)
        self.assertNotIn("console",self.request("bases"))
        self.assertNotIn("sensitive",json.dumps(bases))
        self.assertEqual(self.request("process",console=True)["rows"][0]["turned-on"],"yes")
        self.test.rows["infobase"][0]["name"]="Renamed"
        with self.assertRaises(ValueError):
            self.test.request(view="infobase",action="manage",operation="detach",
                              context=meta["context"],revision=meta["revision"],
                              target=meta["ids"][0],phrase="Trade",changes={},confirm=True)
        self.assertFalse(self.test.writes)

    def test_temporary(self):
        sid=self.desk.post("/api/servers",dict(name="Temporary",host="temp.test",temporary=True))["id"]
        with self.desk.db() as db:
            profile=server_profiles.find(db,sid)
            self.assertTrue(server_profiles.profile_access(profile)["temporary"])
            self.assertIsNone(profile["ras_port"])

    def test_verification(self):
        path=seed(self.test)
        self.desk.post("/api/backups/deadline",dict(base_id=self.test.card,hours=72))
        status=backup_center.coverage(self.desk)
        self.assertEqual(status["bases"][0]["hours"],72)
        entry=status["copies"][0]
        for ok in (True,False):
            if not ok:
                path.write_bytes(b"corrupt")
            jid=self.desk.post("/api/backups/check",dict(action="verify_archive",id=entry["id"],base_id=self.test.card))["id"]
            with self.desk.db() as db:
                db.execute("UPDATE jobs SET status='running' WHERE id=?",(jid,))
                job=dict(db.execute("SELECT * FROM jobs WHERE id=?",(jid,)).fetchone())
            with patch("maintenance.session_guard",side_effect=AssertionError):
                self.desk.run_job(job)
            self.assertEqual(backup_center.coverage(self.desk)["copies"][0]["ok"],int(ok))

    def test_transfer(self):
        target=second_cluster(self.test)
        ctx=self.request("bases")["context"]
        data=dict(step="preview",context=ctx,server_id=self.test.server,destination=target,infobase=self.test.ids["infobase"])
        def post(**extra):
            return self.desk.post("/api/cluster/registration",data|extra)
        with self.assertRaisesRegex(ValueError,"сеансы"):
            post()
        self.test.rows["session"].clear()
        self.test.rows["connection"].clear()
        plan=post()
        self.assertNotIn("sensitive",json.dumps(plan))
        data.update(step="register",stamp=plan["stamp"],repeat="Trade",confirm=True,password="example")
        with self.assertRaises(ValueError):
            post(repeat="other")
        self.test.rows["infobase"][0]["db-name"]="Another"
        with self.assertRaises(ValueError):
            post()
        self.test.rows["infobase"][0]["db-name"]="Test"
        self.assertFalse(self.test.writes)
        post()
        self.assertEqual(len(self.test.writes),1)
        self.assertEqual(self.test.writes[0][1],"create")
        args=self.test.writes[0][2]
        self.assertIn("--scheduled-jobs-deny=on",args)
        self.assertNotIn("--create-database",args)
        with self.assertRaisesRegex(ValueError,"уже есть"):
            post()

    def test_ibcmd(self):
        data=dict(base_id=self.test.card,connection=r"cluster.test\Trade",confirm=True)
        with self.desk.db() as db:
            profile=sql_profiles.save(db,dict(name="Example",kind="postgres",host="db.test"))
            db.execute("UPDATE bases SET sql_profile_id=?,sql_database='Trade'",(profile,))
        with self.assertRaisesRegex(ValueError,"ibcmd.exe"):
            self.desk.post("/api/backups/ibcmd",data)
        ib=self.test.rows["infobase"][0]
        ib.update({"dbms":"PostgreSQL","db-name":"Trade","db-server":"db.test"})
        with patch("ibcmd_export.program",return_value=Path("ibcmd.exe")):
            jid=self.desk.post("/api/backups/ibcmd",data)["id"]
            with self.desk.db() as db:
                job=dict(db.execute("SELECT * FROM jobs WHERE id=?",(jid,)).fetchone())
            with self.assertRaisesRegex(ValueError,"завершите сеансы"):
                self.desk.execute(job)
            self.assertFalse(self.test.writes)
            self.test.rows["session"].clear()
            with self.assertRaisesRegex(ValueError,"Остались подключения"):
                self.desk.execute(job)
            self.assertEqual(ib["sessions-deny"],"off")
            self.test.rows["connection"].clear()
            def invoke(args,**kwargs):
                self.assertEqual(args[1:3],["infobase","dump"])
                self.assertIn("--database-name=Trade",args)
                self.assertIn("--dbms=postgresql",args)
                Path(args[-1]).write_bytes(b"dump")
                return Mock(returncode=0)
            with patch("job_control.run",side_effect=invoke):
                self.assertEqual(self.desk.execute(job)[0],"success")
            self.assertEqual(ib["sessions-deny"],"off")
            with self.desk.db() as db:
                db.execute("UPDATE jobs SET status='error' WHERE id=?",(jid,))
            with self.assertRaisesRegex(ValueError,"ibcmd"):
                self.desk.post("/api/jobs/requeue",dict(id=jid))

    def test_restore_guard(self):
        seed(self.test)
        entry=backup_center.coverage(self.desk)["copies"][0]
        with self.desk.db() as db:
            profile=sql_profiles.save(db,dict(name="Isolated",kind="postgres",host="isolated.test"))
            db.execute("UPDATE artifacts SET kind='pgdump' WHERE id=?",(entry["id"],))
        data=dict(action="restore_database_new",profile=profile,host="isolated.test",target="Demo_DEV",
                  repeat="Demo_DEV",base_id=self.test.card,id=entry["id"],confirm=True)
        for override in (dict(host="wrong"),dict(repeat="other"),dict(confirm=1),dict(target="a;b",repeat="a;b")):
            with self.assertRaises(ValueError):
                self.desk.post("/api/backups/check",data|override)
        jid=self.desk.post("/api/backups/check",data)["id"]
        with self.desk.db() as db:
            job=dict(db.execute("SELECT * FROM jobs WHERE id=?",(jid,)).fetchone())
        with patch("native_backups.run") as run,patch("native_backups.utility",side_effect=lambda n:n):
            self.assertEqual(self.desk.execute(job)[0],"success")
            self.assertIn('CREATE DATABASE "Demo_DEV"',run.call_args_list[-2].args[0][-1])
            self.assertNotIn("--clean",run.call_args.args[0])
