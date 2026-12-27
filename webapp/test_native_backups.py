from contextlib import nullcontext
import os
from pathlib import Path
import secrets
import shutil
import socket
import subprocess
import tempfile
import unittest
from unittest.mock import patch
import zipfile

from app import Desk
from engine import protect
import job_reports
import native_backups
from native_backups import database_backup, postgres_address, shadow_backup, sql_share_directory
import sql_profiles


def server_base(kind, **kwargs):
    return dict(dict(kind="server", sql_kind=kind, sql_host="localhost", sql_database="test",
                     sql_user="", sql_secret=b"", sql_share=""), **kwargs)


class NativeBackups(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.job = self.root / "job"
        self.job.mkdir()

    def test_compression_preference_preserves_existing_settings(self):
        desk = Desk(self.root / "desk")
        self.assertIs(desk.state()["mssql_compression"], True)
        desk.post("/api/settings", dict(mssql_compression=False))
        desk = Desk(self.root / "desk")
        self.assertIs(desk.state()["mssql_compression"], False)
        with self.assertRaises(ValueError):
            desk.post("/api/settings", dict(mssql_compression="false"))

    def test_sql_compression_editions(self):
        for version, engine, edition, expected in (
            ("10.0.6","3","Enterprise Edition",True),
            ("10.0.6","2","Standard Edition",False),
            ("10.50.6","2","Standard Edition",True),
            ("16.0","3","Developer Edition (64-bit)",True),
            ("17.0","2","Standard Developer Edition",True),
            ("16.0","2","Web Edition",False),
            ("16.0","4","Express Edition",False),
            ("16.0","5","SQL Azure",False),
            ("NULL","3","Unknown",False),
        ):
            with self.subTest(version=version, edition=edition):
                self.assertIs(native_backups.supports_compression(version,engine,edition),expected)

    def test_sql_space_plan_only_uses_recent_matching_compressed_backups(self):
        info = "D1C_INFO|16.0.1|2|Standard Edition|0\n"
        sample = "D1C_HISTORY|100000|20000\n"
        history = sample + "D1C_HISTORY|90000|19000\n"
        plan = lambda text, request: native_backups.sql_backup_plan(text,request,self.job)
        self.assertEqual(plan(info+sample,True),(True,None))
        self.assertEqual(plan(info+history,True),(True,(212,20000)))
        self.assertEqual(plan(info+history,False),(False,None))
        self.assertEqual(plan(info+"D1C_NO_HISTORY",True),(True,None))
        self.assertEqual(plan(info+sample+"D1C_HISTORY|0|NULL",True),(True,None))
        self.assertEqual(plan(info.replace("Edition|0","Edition|1")+history,False),(False,(212,20000)))
        self.assertEqual(plan("D1C_INFO|15.0|4|Express Edition|0\n"+history,True),(False,None))
        self.assertIn("backup compression default",native_backups.sql_space_guard(1000,(212,20000),False))
        self.assertNotIn("@packed",native_backups.sql_space_guard(1000,None,True))

    def test_header_metrics_without_msdb_or_header(self):
        with patch("job_reports.event") as event:
            native_backups.sql_backup_metrics("Compressed|BackupSize|CompressedBackupSize\n0|4000|4000",4096,self.job)
            facts = event.call_args.kwargs
            self.assertIs(facts["sql_compressed"],False)
            self.assertEqual(facts["sql_saved_percent"],0)
            self.assertEqual(facts["sql_compression_ratio"],1)
            self.assertEqual(facts["sql_bak_bytes"],4096)
            native_backups.sql_backup_metrics("D1C_NO_HEADER",1024,self.job)
            self.assertNotIn("sql_saved_percent",event.call_args.kwargs)
            self.assertIn("нет данных",job_reports.read_log(self.job))

    def test_sql_probe_failure_keeps_guard_and_never_retries_failed_backup(self):
        error = subprocess.CompletedProcess([],1,stdout=b"",stderr=b"denied")
        with (patch("native_backups.utility",return_value="sqlcmd.exe"),
              patch("native_backups.sql_share_directory",return_value=self.job),
              patch("native_backups.job_control.run",return_value=error) as run,
              self.assertRaisesRegex(ValueError,"denied")):
            database_backup(server_base("mssql",sql_compression=True),self.job)
        self.assertEqual(run.call_count,2)
        self.assertIn("SERVERPROPERTY",run.call_args_list[0].args[0][-1])
        batch=run.call_args.args[0][-1]
        self.assertIn("WITH COPY_ONLY,CHECKSUM,STATS=5;",batch)
        self.assertIn("@bytes+@bytes/10",batch)
        self.assertNotIn("@packed",batch)
        self.assertNotIn("VERIFYONLY",job_reports.read_log(self.job))
        self.assertFalse((self.job/"database.bak").exists())

    def test_explicit_postgres_port_and_ipv6(self):
        self.assertEqual(postgres_address("localhost:56321"), ("localhost", "56321"))
        self.assertEqual(postgres_address("[::1]:5432"), ("::1", "5432"))
        self.assertEqual(postgres_address("::1"), ("::1", None))
        for value in ("localhost:0", "[::1]:70000", "localhost:wrong", "[::1"):
            with self.subTest(value=value), self.assertRaises(ValueError):
                postgres_address(value)

    def test_postgres_failure_does_not_publish_partial_archive(self):
        def fake_run(args, env=None):
            if "--format=custom" in args:
                Path(args[args.index("--file") + 1]).write_bytes(b"partial")
            else:
                raise ValueError("archive integrity check failed")
        with patch("native_backups.utility", side_effect=lambda n: str(self.root / (n+".exe"))), \
             patch("native_backups.run", side_effect=fake_run), self.assertRaisesRegex(ValueError, "integrity"):
            database_backup(server_base("postgres"), self.job)
        self.assertEqual(list(self.job.iterdir()), [])

    def test_sql_verification_and_failed_transfer(self):
        share = self.root / "staging"
        share.mkdir()
        sql = server_base("mssql", sql_database="bracket]test", sql_trust_server_certificate=True)
        data = b"mock SQL server archive"
        def sqlcmd(args, env=None, **options):
            if "SERVERPROPERTY" in args[-1]:
                self.assertIn("USE [bracket]]test]", args[-1])
                return "D1C_INFO|16.0.1|4|Express Edition|0"
            self.assertIn("BACKUP DATABASE [bracket]]test]", args[-1])
            self.assertIn("WITH COPY_ONLY,CHECKSUM", args[-1])
            self.assertNotIn(",COMPRESSION",args[-1])
            self.assertIn("RESTORE VERIFYONLY", args[-1])
            self.assertIn("-E", args)
            self.assertIn("-C", args)
            (share / "dispatcher-job.bak").write_bytes(data)
        with patch("native_backups.utility", return_value="sqlcmd.exe"), \
             patch("native_backups.sql_share_directory", return_value=share), \
             patch("native_backups.run", side_effect=sqlcmd):
            with patch("native_backups.sha", side_effect=["a", "b"]), self.assertRaisesRegex(ValueError,"проверка"):
                database_backup(sql, self.job)
            self.assertFalse((self.job / "database.bak").exists())
            staged=share/"dispatcher-job.bak"
            self.assertEqual(staged.read_bytes(),data)
            staged.unlink()
            self.assertEqual(database_backup(sql, self.job).read_bytes(), data)
            self.assertFalse(staged.exists())

    def test_sql_rejects_non_unc_path(self):
        with self.assertRaisesRegex(ValueError,"UNC"):
            sql_share_directory(self.root)

    def test_sql_same_share_publishes_verified_file_without_working_copy(self):
        share=self.root/"backup"
        share.mkdir()
        rel=Path("base","date","archive.bak")
        def sqlcmd(args,env=None,**kwargs):
            batch=args[-1]
            if "SERVERPROPERTY" in batch:
                for condition in ("TOP (5)","database_guid","is_compressed=1","DATEADD(day,-30","b.type=''D''"):
                    self.assertIn(condition,batch)
                return "D1C_INFO|16.0.1|2|Standard Edition|0\nD1C_HISTORY|1000|250\nD1C_HISTORY|2000|300"
            self.assertLess(batch.index("sys.database_files"),batch.index("BACKUP DATABASE"))
            self.assertIn("@bytes*250.0",batch)
            self.assertIn("IF @packed<300",batch)
            self.assertIn("RETURN",batch)
            self.assertIn("WITH COPY_ONLY,CHECKSUM,COMPRESSION,STATS=5;",batch)
            self.assertLess(batch.index("RESTORE VERIFYONLY"),batch.index("RESTORE HEADERONLY"))
            (share/"dispatcher-job.bak").write_bytes(b"verified")
            return "BackupName|Compressed|BackupSize|CompressedBackupSize|Extra\n---|---|---|---|---\nNULL|1|32|8|NULL"
        with (patch("native_backups.utility",return_value="sqlcmd.exe"),
              patch("native_backups.sql_share_directory",return_value=share),
              patch("native_backups.run",side_effect=sqlcmd),
              patch("job_control.copy_stream",side_effect=AssertionError("unexpected copy"))):
            saved=database_backup(server_base("mssql",sql_compression=True),self.job,destination=share,relative=rel)
        self.assertEqual(saved,share/rel)
        self.assertEqual(saved.read_bytes(),b"verified")
        log=job_reports.read_log(self.job)
        for field in ("включено","4,00×","75,00 %","24 байт","32 байт","8 байт","VERIFYONLY"):
            self.assertIn(field,log)
        job=dict(status="success",label="Копия",message="",base_name="test",id="job",created=None,finished=None)
        report=job_reports.progress(self.job,job)
        self.assertEqual(report["facts"]["sql_saved_bytes"],24)
        html=job_reports.content(dict(report,job=job,children=[],artifacts=[],deliveries=[]),journal=True)
        self.assertIn("24 байт (75,00 %)",html)
        self.assertFalse((share/"dispatcher-job.bak").exists())
        self.assertFalse((self.job/"database.bak").exists())

    def test_full_sql_share_stops_before_sqlcmd(self):
        usage=shutil.disk_usage(self.root)._replace(total=1000,free=99)
        with (patch("native_backups.sql_share_directory",return_value=self.root),
              patch("engine.shutil.disk_usage",return_value=usage),
              patch("native_backups.run") as run,
              self.assertRaisesRegex(ValueError,"Недостаточно места")):
            database_backup(server_base("mssql"),self.job)
        run.assert_not_called()

    def test_backup_inherits_only_the_method_and_uses_local_connections(self):
        desk = Desk(self.root / "desk")
        profile = desk.post("/api/sql-profiles",dict(name="Primary",kind="postgres",host="primary",
            username="fixture",password="test-profile-password"))["id"]
        other_profile = desk.post("/api/sql-profiles",dict(name="Other",kind="mssql",host="secondary",
            share=r"\\files\backups"))["id"]
        with self.assertRaisesRegex(ValueError,"в карточке"):
            desk.post("/api/backup-policy",dict(backup_method="sql",sql_profile_id=profile))
        desk.post("/api/backup-policy",dict(backup_method="sql"))
        inherited = desk.post("/api/bases",dict(name="Inherited",kind="server",connection=r"cluster\main",
            sql_profile_id=profile,force_terminate_sessions=True))["id"]
        overridden = desk.post("/api/bases",dict(name="Override",kind="server",connection=r"cluster\other",
            sql_profile_id=other_profile,sql_database="custom"))["id"]
        unconfigured = desk.post("/api/bases",dict(name="Missing",kind="server",connection=r"cluster\missing"))["id"]
        file_base = desk.post("/api/bases",dict(name="File",kind="file",connection=str(self.root/"file")))["id"]
        with desk.db() as db:
            db.execute("INSERT INTO settings VALUES ('sql_profile_id',?)",(profile,))
        desk=Desk(desk.root)
        self.assertNotIn("test-profile-password",str(desk.state()))
        self.assertEqual(desk.state()["backup_defaults"],{"backup_method":"sql"})
        with self.assertRaisesRegex(ValueError,"Missing"):
            desk.post("/api/jobs",dict(base_id=unconfigured,action="backup"))
        with self.assertRaisesRegex(ValueError,"другое подключение"):
            desk.post("/api/sql-profiles/remove",dict(id=profile))

        used = []
        desk.default=""
        backup_root=self.root/"primary"
        backup_root.mkdir()
        desk.post("/api/settings",dict(backup_root=str(backup_root),delivery=str(backup_root)))
        added = desk.post("/api/jobs/batch",dict(action="backup",base_ids=[inherited,overridden]))["ids"]
        added.append(desk.post("/api/jobs",dict(base_id=overridden,action="sql_backup"))["id"])
        def dump(base,folder,*,destination=None,relative=None):
            if base["sql_kind"]=="mssql":
                self.assertIs(base["sql_compression"],True)
            used.append((base["sql_host"],base["sql_database"]))
            path=folder/"database.pgdump" if base["sql_kind"]=="postgres" else destination/relative
            path.parent.mkdir(parents=True,exist_ok=True)
            path.write_bytes(b"fixture")
            return path
        with (patch.object(desk,"read_job_configuration") as metadata,
              patch("maintenance.session_guard") as sessions,
              patch("maintenance.registered_database",return_value="found_from_cluster") as discovery,
              patch("native_backups.database_backup",side_effect=dump)):
            for job in added:
                self.assertTrue(desk.tick())
                report=desk.detail(job)
                self.assertEqual(report["job"]["status"],"success",report["log"])
                self.assertEqual(report["deliveries"],[])
            sessions.assert_not_called()
            metadata.assert_not_called()
        discovery.assert_called_once()
        self.assertEqual(used,[("primary","found_from_cluster"),("secondary","custom"),("secondary","custom")])
        self.assertEqual({row["kind"] for row in desk.state()["backups"]},{"pgdump","bak"})
        with desk.db() as db:
            paths=[Path(row[0]) for row in db.execute("SELECT path FROM artifacts")]
        self.assertEqual(len(paths),3)
        self.assertTrue(all(path.is_relative_to(backup_root) and path.read_bytes()==b"fixture" for path in paths))

        with desk.db() as db:
            row=db.execute("SELECT * FROM bases WHERE id=?",(file_base,)).fetchone()
            self.assertEqual(sql_profiles.effective(db,row),("dt",None))
        desk.post("/api/bases/edit",dict(id=inherited,name="Inherited",kind="server",connection=r"cluster\main",backup_method="dt"))
        with desk.db() as db:
            row=db.execute("SELECT * FROM bases WHERE id=?",(inherited,)).fetchone()
            self.assertEqual(sql_profiles.effective(db,row)[0],"dt")
        desk.default=str(Path(__file__).resolve())
        job=desk.post("/api/jobs",dict(base_id=inherited,action="backup"))["id"]
        def dump_dt(base,platform,folder,tag,kind):
            path=folder/f"{tag}.{kind}"
            path.write_bytes(b"fixture")
            return path
        with (patch("maintenance.session_guard",return_value=nullcontext({})) as sessions,
              patch("engine.make_dump",side_effect=dump_dt),
              patch.object(desk,"read_job_configuration") as metadata,
              patch("native_backups.database_backup") as native):
            self.assertTrue(desk.tick())
            sessions.assert_called_once()
            metadata.assert_called_once()
            native.assert_not_called()
        self.assertEqual(desk.detail(job)["job"]["status"],"success")

    def test_connection_checks_use_read_only_queries_with_saved_credentials(self):
        desk=Desk(self.root/"desk")
        for kind, host, share, program, variable, query in (
            ("postgres","primary:5499","","psql","PGPASSWORD","--command=SELECT 1"),
            ("mssql","secondary",r"\\files\backups","sqlcmd","SQLCMDPASSWORD","SELECT 1"),
        ):
            profile=desk.post("/api/sql-profiles",dict(name=kind,kind=kind,host=host,share=share,
                username="fixture",password="test-profile-password"))["id"]
            with (patch("native_backups.utility",return_value=program) as utility,
                  patch("native_backups.run") as run):
                result=desk.post("/api/sql-profiles/check",dict(id=profile))
            self.assertTrue(result["checks"][0]["ok"])
            utility.assert_called_once_with(program)
            args,env=run.call_args.args
            self.assertIn(query,args)
            self.assertIn("fixture",args)
            self.assertNotIn("-C",args)
            self.assertNotIn("test-profile-password",args)
            self.assertEqual(env[variable],"test-profile-password")
            self.assertEqual(run.call_args.kwargs["timeout"],18)
        with patch("native_backups.check_connection",return_value={"ok":True}) as verify:
            result=desk.post("/api/sql-profiles/check",dict(settings={"kind":"mssql","host":"draft"}))
        self.assertTrue(result["checks"][0]["ok"])
        self.assertEqual(verify.call_args.args[0]["sql_host"],"draft")
        self.assertEqual(len(desk.state()["sql_profiles"]),2)

    def test_sqlcmd_decodes_oem_errors_and_uses_opt_in_certificate_trust(self):
        desk=Desk(self.root/"desk")
        data=dict(name="SQL",kind="mssql",host="secondary",share=r"\\files\backups")
        profile=desk.post("/api/sql-profiles",data)["id"]
        with desk.db() as db:
            db.execute("ALTER TABLE sql_profiles DROP COLUMN trust_server_certificate")
        desk=Desk(desk.root)
        self.assertFalse(desk.state()["sql_profiles"][0]["trust_server_certificate"])

        statement="Поставщик SSL: Цепочка сертификатов выпущена центром сертификации, которому нет доверия."
        process=subprocess.CompletedProcess([],1,stderr=statement.encode("cp866"))
        with (patch("native_backups.utility",return_value="sqlcmd.exe"),
              patch("native_backups.ctypes.windll.kernel32.GetOEMCP",return_value=866),
              patch("native_backups.subprocess.run",return_value=process) as run):
            check=desk.post("/api/sql-profiles/check",dict(id=profile))["checks"][0]
            self.assertFalse(check["ok"])
            self.assertIn(statement,check["message"])
            self.assertNotIn("-C",run.call_args.args[0])

            desk.post("/api/sql-profiles/edit",dict(data,id=profile,trust_server_certificate=True))
            desk.post("/api/sql-profiles/check",dict(id=profile))
            self.assertIn("-C",run.call_args.args[0])
            self.assertTrue(desk.state()["sql_profiles"][0]["trust_server_certificate"])

    def test_vss_archive_and_failed_copy_cleanup(self):
        base = dict(kind="file", connection=str(self.root))
        content = b"test snapshot bytes"
        def partial_then_fail(args):
            Path(args[-1]).write_bytes(b"partial")
            raise ValueError("test VSS failure")
        with patch("native_backups.run", side_effect=partial_then_fail), self.assertRaisesRegex(ValueError,"VSS"):
            shadow_backup(base, self.job)
        self.assertEqual(list(self.job.iterdir()), [])
        with patch("native_backups.run", side_effect=lambda args: Path(args[-1]).write_bytes(content)):
            archive = shadow_backup(base, self.job)
        with zipfile.ZipFile(archive) as z:
            self.assertEqual(z.read("1Cv8.1CD"), content)
        self.assertEqual(list(self.job.iterdir()), [archive])


@unittest.skipUnless(os.environ.get("DISPATCHER_PG_BIN"), "set DISPATCHER_PG_BIN to run isolated PostgreSQL integration")
class PostgreSQLIntegration(unittest.TestCase):
    def test_dump_restore_and_error(self):
        bindir = Path(os.environ["DISPATCHER_PG_BIN"]).resolve()
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            cluster = root / "cluster"
            password = secrets.token_urlsafe(24)
            pwfile = root / "init.pw"
            pwfile.write_text(password, encoding="ascii")
            with socket.socket() as sock:
                sock.bind(("127.0.0.1", 0))
                port = str(sock.getsockname()[1])
            env = dict(os.environ, PGHOST="127.0.0.1", PGPORT=port, PGUSER="dispatcher_test",
                       PGPASSWORD=password, PATH=str(bindir) + os.pathsep + os.environ["PATH"])
            def pg(name, *args, server_start=False):
                cmd = [str(bindir / (name + ".exe")), *map(str, args)]
                # The Windows server can inherit pipe handles from pg_ctl and keep
                # communicate() waiting for EOF for the entire cluster lifetime.
                output = subprocess.DEVNULL if server_start else subprocess.PIPE
                result = subprocess.run(cmd, env=env, stdin=subprocess.DEVNULL, stdout=output,
                                        stderr=output, timeout=90, creationflags=subprocess.CREATE_NO_WINDOW)
                if result.returncode:
                    self.fail(f"{name} returned {result.returncode}: {result.stderr!r} {result.stdout!r}")
                return (result.stdout or b"").strip()
            pg("initdb", "-D", cluster, "--username=dispatcher_test", "--pwfile", pwfile,
               "--auth=scram-sha-256", "--encoding=UTF8", "--locale=C", "--no-sync")
            pwfile.unlink()
            try:
                pg("pg_ctl", "start", "-w", "-D", cluster, "-l", root/"server.log",
                   "-o", f"-h 127.0.0.1 -p {port}", server_start=True)
                pg("createdb", "roundtrip_source")
                pg("psql", "-X", "-v", "ON_ERROR_STOP=1", "-d", "roundtrip_source", "-c",
                   "CREATE TABLE sample(i integer, memo text); INSERT INTO sample VALUES (42,'dispatcher');")
                job = root / "job"
                job.mkdir()
                base = server_base("postgres", sql_host="127.0.0.1:"+port, sql_database="roundtrip_source",
                                   sql_user="dispatcher_test", sql_secret=protect(password.encode()))
                with patch.dict(os.environ, {"PATH":env["PATH"]}):
                    dump = database_backup(base, job)
                    pg("createdb", "roundtrip_restored")
                    pg("pg_restore", "--exit-on-error", "--dbname=roundtrip_restored", dump)
                    read = pg("psql", "-X", "-At", "-d", "roundtrip_restored", "-c", "SELECT i,memo FROM sample")
                    self.assertEqual(read, b"42|dispatcher")
                    import backup_center
                    import engine
                    profile = dict(kind="postgres",host=base["sql_host"],username=base["sql_user"],
                                   secret=base["sql_secret"],share="",trust_server_certificate=False)
                    backup_center.restore(profile,dump,"New_DB",engine.sha(dump))
                    with self.assertRaisesRegex(ValueError,"psql"):
                        backup_center.restore(profile,dump,"New_DB",engine.sha(dump))
                    self.assertEqual(pg("psql","-X","-At","-d","New_DB","-c","SELECT i,memo FROM sample"),read)
                    failed = root / "failed"
                    failed.mkdir()
                    with self.assertRaisesRegex(ValueError, "pg_dump"):
                        database_backup(dict(base, sql_database="does_not_exist"), failed)
                    self.assertEqual(list(failed.iterdir()), [])
            finally:
                if (cluster / "postmaster.pid").exists():
                    pg("pg_ctl", "stop", "-D", cluster, "-m", "fast", "-w")


if __name__ == "__main__":
    unittest.main()
