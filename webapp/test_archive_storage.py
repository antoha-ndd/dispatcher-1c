import json
import os
import socket
import subprocess
import sys
import tempfile
import time
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
import textwrap
from unittest.mock import patch

from app import Desk
import archive_storage
import engine
import job_control


class ArchiveStorageTests(unittest.TestCase):
    def setUp(self):
        scratch=tempfile.TemporaryDirectory()
        self.addCleanup(scratch.cleanup)
        self.root=Path(scratch.name)
        with patch("engine.discover",return_value=[]):
            self.desk=Desk(self.root)
        self.base=self.desk.post("/api/bases",dict(name="База",kind="file",connection=str(self.root/"base")))["id"]
        self.current=datetime(2026,12,9,10,0)
        self.settings=dict(name="Архив",kind="webdav",url="https://files.example/dav",folder="archives",
                           username="fixture",password="fixture-secret",
                           retention=dict(recent=1))

    def backup(self,clock,*,purpose=None):
        job_id=self.desk.post("/api/jobs",dict(base_id=self.base,action="backup"))["id"]
        folder=self.root/"jobs"/job_id
        folder.mkdir(parents=True)
        path=folder/"backup.dt"
        path.write_bytes(b"fixture")
        with self.desk.db() as db:
            row=dict(db.execute("SELECT * FROM jobs WHERE id=?",(job_id,)).fetchone())
        if purpose is None:
            self.desk.record(row,path,"dt")
        else:
            with patch("engine.datetime") as calendar:
                calendar.now.return_value=clock
                path=self.desk.record_backup(row,path,purpose)
            if purpose=="before-change":
                with self.desk.db() as db:
                    db.execute("UPDATE jobs SET action='restore' WHERE id=?",(job_id,))
        with patch("app.now",return_value=clock.astimezone().isoformat(timespec="seconds")):
            self.desk.finish_job(row,"success","Готово")
        return job_id,path

    def test_backup_does_not_send_and_retention_only_prunes_delivered_archives(self):
        storage_id=self.desk.post("/api/archive-storages",self.settings)["id"]
        first,_=self.backup(self.current)
        second,second_path=self.backup(self.current.replace(hour=11),purpose="before-change")
        with self.desk.db() as db:
            self.assertEqual(db.execute("SELECT COUNT(*) FROM archive_transfers").fetchone()[0],0)
            profile=archive_storage.find(db,storage_id)
        self.assertNotEqual(profile["secret"],b"fixture-secret")
        self.assertNotIn("secret",self.desk.state()["archive_storages"][0])
        self.assertNotIn("schedule",self.desk.state()["archive_storages"][0])
        self.desk.post("/api/jobs",dict(base_id=self.base,action="send_archives",storage_id=storage_id))
        with patch("archive_storage.Transport") as transport:
            self.assertTrue(self.desk.tick())
            self.assertTrue(self.desk.deliver_archive_one())
        sent=[call.args[1] for call in transport.return_value.upload.call_args_list]
        self.assertEqual(len(sent),2)
        prefix=f"dispatcher1c/{storage_id}-{profile['revision']}/"
        self.assertEqual(sent[0],prefix+second_path.relative_to(self.root/"backups").as_posix())
        self.assertRegex(sent[1],rf"^.*База \[{self.base[:8]}\]/2026-12-09/База_2026-12-09_10-00-00_")
        transport.return_value.delete.assert_called_once_with(sent[1])
        self.assertTrue(second_path.exists())
        self.assertEqual(self.desk.detail(first)["deliveries"][0]["status"],"expired")
        self.assertEqual(self.desk.detail(second)["deliveries"][0]["status"],"delivered")

    def test_local_retention_resumes_after_scheduled_send_and_keeps_failed_upload(self):
        self.desk.post("/api/settings",dict(retain_count=1))
        storage=self.desk.post("/api/archive-storages",self.settings)["id"]
        _,old=self.backup(self.current,purpose="backup")
        _,failed=self.backup(self.current.replace(hour=11),purpose="backup")
        with patch("archive_storage.Transport") as transport:
            transport.return_value.upload.side_effect=ValueError("offline")
            self.desk.post("/api/jobs",dict(base_id=self.base,action="send_archives",storage_id=storage,archive_mode="latest"))
            self.assertTrue(self.desk.tick())
        latest,current=self.backup(self.current.replace(hour=12),purpose="backup")
        self.desk.post("/api/jobs",dict(base_id=self.base,action="send_archives",storage_id=storage,archive_mode="latest"))
        self.desk.prune_backups(latest)
        self.assertTrue(old.exists())
        with patch("archive_storage.Transport"):
            self.assertTrue(self.desk.tick())
        self.assertFalse(old.exists())
        self.assertTrue(failed.exists() and current.exists())

    def test_previous_automatic_queue_stops_after_upgrade(self):
        storage_id=self.desk.post("/api/archive-storages",self.settings)["id"]
        first,_=self.backup(self.current)
        with self.desk.db() as db:
            args=archive_storage.send_options(db,dict(storage_id=storage_id))
            row=next(archive_storage.archives(db,[self.base]))
            archive_storage.claim_file(db,args,row)
            db.execute("UPDATE archive_transfers SET automatic=1,status='pending'")
        self.desk=Desk(self.root)
        self.assertFalse(self.desk.deliver_archive_one())
        self.assertEqual(self.desk.detail(first)["deliveries"][0]["status"],"cancelled")

    def test_external_backup_uses_server_date_across_midnight(self):
        storage_id=self.desk.post("/api/archive-storages",self.settings)["id"]
        local=self.current.replace(hour=0,minute=15).astimezone()
        other_zone=timezone(local.utcoffset()-timedelta(hours=1))
        job_id,_=self.backup(local)
        with self.desk.db() as db:
            db.execute("UPDATE jobs SET finished=? WHERE id=?",
                       (local.astimezone(other_zone).isoformat(),job_id))
            args=archive_storage.send_options(db,dict(storage_id=storage_id))
            row=next(archive_storage.archives(db,[self.base]))
            item,_=archive_storage.claim_file(db,args,row)
        self.assertIn(f"/{local.date()}/",item["object_key"])
        self.assertEqual(item["archive_date"],local.isoformat())

    def test_external_upload_reports_bytes_in_history_and_open_report(self):
        storage_id=self.desk.post("/api/archive-storages",self.settings)["id"]
        _,path=self.backup(self.current)
        job_id=self.desk.post("/api/jobs",dict(base_id=self.base,action="send_archives",storage_id=storage_id))["id"]
        observed=[]

        def verify_update(source,key,*,expected,on_progress):
            on_progress(source.stat().st_size//2,"upload")
            for entry in (self.desk.history(base_id=self.base)["jobs"][0],self.desk.detail(job_id)["job"],
                          self.desk.state(live=True)["jobs"][0]):
                observed.append(entry["transfer_progress"])
            on_progress(0,"verify")
            observed.append(self.desk.detail(job_id)["job"]["transfer_progress"])

        with patch("archive_storage.Transport") as transport:
            transport.return_value.upload.side_effect=verify_update
            self.assertTrue(self.desk.tick())
        self.assertEqual([(p["phase"],p["bytes"],p["percent"]) for p in observed],
                         [("upload",3,42)]*3+[("verify",0,0)])
        self.assertTrue(all(p["total_bytes"]==7 and p["filename"]==path.name for p in observed))
        self.assertEqual(self.desk.detail(job_id)["job"]["status"],"success")
        self.assertNotIn("transfer_progress",self.desk.detail(job_id)["job"])

    def test_independent_transfer_counters_and_idle_read(self):
        clock=[0]
        with patch("archive_storage.time.monotonic",side_effect=lambda:clock[0]):
            progress=archive_storage.TransferProgress("second.dt",1000,2,3)
            progress(0,"upload")
            clock[0]=2
            progress(200,"upload")
            snap=progress.snapshot()
            self.assertEqual((snap["file_index"],snap["file_count"],snap["bytes_per_second"],snap["eta_seconds"]),
                             (2,3,100,8))
            clock[0]=8
            snap=progress.snapshot()
            self.assertEqual((snap["idle_seconds"],snap["bytes_per_second"],snap["eta_seconds"]),(6,0,None))
            progress(1000,"upload")
            progress(0,"verify")
            self.assertEqual(progress.snapshot()["percent"],0)
            clock[0]=9
            progress(100,"verify")
            snap=progress.snapshot()
            self.assertEqual((snap["percent"],snap["bytes_per_second"],snap["eta_seconds"]),(10,100,9))

    def test_upload_and_remote_hash_read_have_distinct_counters(self):
        path=self.root/"file.dt"
        path.write_bytes(b"0123456789")
        digest=engine.sha(path)
        seen=[]
        def execute(command,*args,on_bytes=None,**kwargs):
            if command=="copyto":
                on_bytes(5)
                on_bytes(10)
                return b""
            self.assertEqual((command,*args[:2]),("hashsum","SHA-256","--download"))
            on_bytes(3)
            on_bytes(7)
            return digest.encode()+b"  file.dt"
        transport=object.__new__(archive_storage.Transport)
        transport.root="archive:"
        with patch.object(transport,"run",side_effect=execute) as run:
            self.assertEqual(transport.upload(path,"file.dt",expected=digest,
                on_progress=lambda count,phase:seen.append((phase,count))),digest)
            self.assertEqual(seen,[("hash_source",0),("hash_source",10),("upload",0),("upload",5),
                                    ("upload",10),("verify",0),("verify",3),("verify",7)])
            run.reset_mock()
            path.write_bytes(b"9876543210")
            with self.assertRaisesRegex(ValueError,"изменился"):
                transport.upload(path,"file.dt",expected=digest,on_progress=lambda *_:None)
            run.assert_not_called()

    def test_transfer_reader_emits_bytes_while_process_is_running_and_keeps_errors(self):
        observed=[]
        script=("import sys,time\n"
                "sys.stderr.write('{\"stats\":{\"bytes\":5}}\\n');sys.stderr.flush()\n"
                "time.sleep(1)\n"
                "sys.stderr.write('{\"msg\":\"transfer failed\"}\\n');sys.exit(1)\n")
        result=archive_storage.run_transfer([sys.executable,"-c",script],self.root/"transfer.log",
                                            lambda value: observed.append((value,time.monotonic())),timeout=5)
        self.assertEqual([value for value,_ in observed],[5])
        self.assertGreater(time.monotonic()-observed[0][1],.3)
        self.assertEqual(result.returncode,1)
        self.assertEqual(result.stderr,b"transfer failed")

    def test_sftp_accepts_public_key_formats_and_selects_only_that_agent_identity(self):
        from cryptography.hazmat.primitives import serialization
        from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

        key=Ed25519PrivateKey.generate().public_key()
        public=key.public_bytes(serialization.Encoding.OpenSSH,serialization.PublicFormat.OpenSSH).decode()
        pem=key.public_bytes(serialization.Encoding.PEM,serialization.PublicFormat.SubjectPublicKeyInfo).decode()
        encoded=public.split()[1]
        ssh2="\n".join(["---- BEGIN SSH2 PUBLIC KEY ----",'Comment: "Fixture"',*textwrap.wrap(encoded,40),
                       "---- END SSH2 PUBLIC KEY ----"])
        for value in (public+" comment",pem,ssh2,encoded,"\n".join(textwrap.wrap(encoded,40))):
            self.assertEqual(archive_storage.ssh_public_key(value),public)
        with self.assertRaisesRegex(ValueError,"открытый SSH-ключ"):
            archive_storage.ssh_public_key("-----BEGIN PRIVATE KEY-----\nNot a public key")
        known=self.root/"known_hosts"
        known.touch()
        settings=dict(kind="sftp",host="ssh.example.test",username="archive",auth="key",client_public_key=ssh2)
        profile=archive_storage.connection_options(settings)
        self.assertEqual(profile["client_public_key"],public)
        self.assertFalse(profile["private_key"])
        self.assertNotIn("client_public_key",archive_storage.connection_options(dict(settings,auth="password")))

        def verify_rclone(*args,env,**kwargs):
            self.assertEqual(env["RCLONE_CONFIG_ARCHIVE_KEY_USE_AGENT"],"true")
            self.assertNotIn("RCLONE_CONFIG_ARCHIVE_KEY_PEM",env)
            self.assertEqual(Path(env["RCLONE_CONFIG_ARCHIVE_KEY_FILE"]).read_text().strip(),public)
            return subprocess.CompletedProcess(args,0,b"",b"")

        with patch("archive_storage.cloud.executable",return_value=Path("rclone.exe")), patch("job_control.run",side_effect=verify_rclone):
            archive_storage.Transport(dict(profile,known_hosts=str(known))).run("ls","archive:")

    def test_sftp_keeps_saved_private_key_without_returning_it(self):
        from cryptography.hazmat.primitives import serialization
        from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

        private=Ed25519PrivateKey.generate().private_bytes(serialization.Encoding.PEM,serialization.PrivateFormat.OpenSSH,
                                                          serialization.BestAvailableEncryption(b"fixture-passphrase"))
        settings=dict(kind="sftp",name="SSH",host="ssh.example.test",username="archive",auth="private",
                      private_key=private.decode(),key_passphrase="fixture-passphrase")
        storage=self.desk.post("/api/archive-storages",settings)["id"]
        with self.desk.db() as db:
            profile=archive_storage.find(db,storage)
        self.assertNotIn(b"PRIVATE KEY",profile["private_key"])
        listed=self.desk.state()["archive_storages"][0]
        self.assertTrue(listed["has_private_key"])
        self.assertNotIn("private_key",listed)
        self.assertNotIn("key_passphrase",listed)
        self.desk.post("/api/archive-storages/edit",dict(settings,id=storage,private_key="",key_passphrase=""))
        with self.desk.db() as db:
            self.assertEqual(archive_storage.find(db,storage)["private_key"],profile["private_key"])

    def test_sftp_saves_verified_fingerprint_for_its_endpoint(self):
        expected="SHA256:"+"A"*43
        settings=dict(kind="sftp",name="SSH",host="Archive.example.test",port=2200,username="archive",
                      password="fixture-secret",fingerprint=expected)
        storage=self.desk.post("/api/archive-storages",settings)["id"]
        self.assertEqual(self.desk.state()["archive_storages"][0]["fingerprint"],expected)

        edit={key:value for key,value in settings.items() if key not in ("fingerprint","password")}
        self.desk.post("/api/archive-storages/edit",dict(edit,id=storage,folder="copies"))
        self.assertEqual(self.desk.state()["archive_storages"][0]["fingerprint"],expected)
        with self.assertRaisesRegex(ValueError,"формате SHA256"):
            self.desk.post("/api/archive-storages/edit",dict(edit,id=storage,fingerprint="untrusted text"))
        self.desk.post("/api/archive-storages/edit",dict(edit,id=storage,port=2222))
        self.assertNotIn("fingerprint",self.desk.state()["archive_storages"][0])

    def test_explicit_delivery_retries_only_missing_files_and_never_opens_1c(self):
        source_id,first=self.backup(self.current)
        _,second=self.backup(self.current)
        storage=self.desk.post("/api/archive-storages",{**self.settings,"schedule":{},"retention":{}})["id"]
        request=dict(action="send_archives",storage_id=storage,base_id=self.base)
        with patch("archive_storage.Transport") as transport, patch.object(self.desk,"read_job_configuration",
                side_effect=AssertionError("upload opened 1C")):
            latest=self.desk.post("/api/jobs",{**request,"archive_mode":"latest"})["id"]
            self.assertTrue(self.desk.tick())
            self.assertEqual(self.desk.detail(latest)["job"]["status"],"success")
            self.assertEqual(transport.return_value.upload.call_args.args[0],second)
            transport.return_value.upload.side_effect=ValueError("test checksum mismatch")
            batch=self.desk.post("/api/jobs/batch",{**request,"base_ids":[self.base]})["ids"][0]
            self.desk.tick()
            self.assertEqual(self.desk.detail(batch)["job"]["status"],"error")
            self.assertEqual(self.desk.detail(source_id)["deliveries"][0]["status"],"error")
            transport.return_value.upload.side_effect=None
            retry=self.desk.post("/api/jobs/requeue",dict(id=batch))["id"]
            self.desk.tick()
            self.assertEqual(self.desk.detail(retry)["job"]["status"],"success")
            self.assertEqual([call.args[0] for call in transport.return_value.upload.call_args_list],[second,first,first])
            self.assertFalse(self.desk.deliver_archive_one())

    def test_group_schedule_persists_destination(self):
        with self.desk.db() as db:
            storage=archive_storage.save(db,self.settings)
        first,_=self.backup(self.current)
        legacy=self.desk.post("/api/bases",dict(name="7.7",kind="legacy",connection=str(self.root/"old")))["id"]
        sched=self.desk.post("/api/group-schedules",dict(name="Архивы",base_ids=[self.base,legacy],
            actions=["send_archives"],time="09:00",days=[self.current.weekday()],storage_id=storage,archive_mode="latest"))["id"]
        with self.desk.db() as db:
            db.execute("UPDATE group_schedules SET last_day='' WHERE id=?",(sched,))
            self.desk.queue_group_schedules(db,self.current)
            self.desk.queue_group_schedules(db,self.current)
            jobs=list(db.execute("SELECT id,args FROM jobs WHERE action='send_archives' ORDER BY rowid"))
            self.assertEqual(len(jobs),2)
            self.assertTrue(all(json.loads(row["args"])["storage_id"]==storage for row in jobs))
            db.execute("UPDATE group_schedules SET enabled=0 WHERE id=?",(sched,))
        with patch("archive_storage.Transport") as transport:
            self.desk.tick()
            self.desk.tick()
            self.assertEqual(self.desk.detail(jobs[0]["id"])["job"]["status"],"success")
            self.assertEqual(self.desk.detail(jobs[1]["id"])["job"]["status"],"warning")
            self.assertEqual(self.desk.detail(first)["deliveries"][0]["status"],"delivered")
            self.assertFalse(self.desk.deliver_archive_one())
            transport.return_value.upload.assert_called_once()
        queued=self.desk.post("/api/jobs",dict(base_id=self.base,action="send_archives",storage_id=storage))["id"]
        self.desk.post("/api/archive-storages/edit",{**self.settings,"id":storage,"folder":"other"})
        with patch("archive_storage.Transport") as transport:
            self.desk.tick()
            self.assertEqual(self.desk.detail(queued)["job"]["status"],"error")
            transport.assert_not_called()

    def test_restart_resumes_delivery_and_cancel_releases_the_base(self):
        source,_=self.backup(self.current)
        storage=self.desk.post("/api/archive-storages",{**self.settings,"schedule":{}})["id"]
        upload=self.desk.post("/api/jobs",dict(base_id=self.base,action="send_archives",storage_id=storage))["id"]
        self.desk.claim_job()
        with self.desk.db() as db:
            row=next(archive_storage.archives(db,[self.base]))
            args=archive_storage.send_options(db,dict(storage_id=storage))
            archive_storage.claim_file(db,args,row)
        self.desk=Desk(self.root)
        self.assertEqual(self.desk.detail(upload)["job"]["status"],"queued")
        def stop(source,key,*,expected=None,on_progress=None):
            self.desk.post("/api/jobs/stop",dict(id=upload,confirm=True))
            job_control.check()
        with patch("archive_storage.Transport") as transport:
            transport.return_value.upload.side_effect=stop
            self.assertTrue(self.desk.tick())
            self.assertEqual(self.desk.detail(upload)["job"]["status"],"cancelled")
            self.assertEqual(self.desk.detail(source)["deliveries"][0]["status"],"error")
            again=self.desk.post("/api/jobs",dict(base_id=self.base,action="send_archives",storage_id=storage))["id"]
            transport.return_value.upload.side_effect=None
            self.desk.tick()
            self.assertEqual(self.desk.detail(again)["job"]["status"],"success")

    def test_remote_restore_rejects_stale_selection_and_corruption_before_sessions(self):
        storage=self.desk.post("/api/archive-storages",self.settings)["id"]
        namespace=f"{'a'*32}-3"
        relative=engine.backup_location("Другая", "b"*32, "c"*32, "backup", "dt", created=self.current)
        name=f"{namespace}/{relative.as_posix()}"
        obj=dict(Path=name,Size=32,ModTime="2026-12-09T08:00:00Z",IsDir=False)
        with (patch("archive_storage.Transport.objects",return_value=[obj,dict(obj,Path=name+".partial"),
                    dict(obj,Path=namespace+"/../other.dt")]), patch("archive_storage.cloud.executable",return_value="rclone"),
                patch("archive_storage.Transport.run",return_value=b"secret\n")):
            result=self.desk.post("/api/remote-archives/catalog",dict(storage_id=storage,source=self.base[:8]))
        self.assertEqual(result["source"],self.base[:8])
        self.assertFalse(result["items"])
        with patch("archive_storage.Transport.objects",return_value=[obj]), patch("archive_storage.cloud.executable",return_value="rclone"), patch("archive_storage.Transport.run",return_value=b"secret"):
            result=self.desk.post("/api/remote-archives/catalog",dict(storage_id=storage))
        copy,=result["items"]
        self.assertEqual(copy["source"],"Другая")
        self.assertFalse(copy["verified"])
        target=self.root/"base"
        target.mkdir()
        (target/"1Cv8.1CD").write_bytes(b"fixture target")
        request=dict(selection=copy["selection"],mode="existing",base_id=self.base)
        with self.assertRaisesRegex(ValueError,"Подтвердите"):
            self.desk.post("/api/remote-archives/jobs",request)
        with self.assertRaisesRegex(ValueError,"устарел"):
            self.desk.post("/api/remote-archives/jobs",dict(request,confirm=True,selection=copy["selection"][:-1]))
        job=self.desk.post("/api/remote-archives/jobs",dict(request,confirm=True))["id"]
        with self.assertRaisesRegex(ValueError,"Дождитесь"):
            self.desk.post("/api/archive-storages/remove",{"id":storage})

        def damaged(item,target,progress):
            target.write_bytes(b"damaged file")
            return engine.sha(target)

        with patch("archive_storage.Transport.download",side_effect=damaged), patch.object(self.desk,"job_sessions") as sessions, \
                patch("archive_storage.cloud.executable",return_value="rclone"), patch("archive_storage.Transport.run",return_value=b"secret"):
            self.assertTrue(self.desk.tick())
            sessions.assert_not_called()
        self.assertEqual(self.desk.detail(job)["job"]["status"],"error")
        self.assertEqual((target/"1Cv8.1CD").read_bytes(),b"fixture target")
        self.assertFalse(list((self.root/"jobs"/job).glob("remote-input-*")))
        self.desk.post("/api/archive-storages/edit",{**self.settings,"id":storage,"folder":"changed"})
        with self.assertRaisesRegex(ValueError,"изменилось"):
            self.desk.post("/api/remote-archives/jobs",dict(request,confirm=True))


@unittest.skipUnless(os.environ.get("DISPATCHER_TEST_ARCHIVE_TRANSPORTS")=="1","Запустите локальные стенды rclone")
class ArchiveTransportTests(unittest.TestCase):
    def test_sftp_ftp_and_webdav_write_verify_and_delete(self):
        executable=archive_storage.cloud.executable()
        self.assertIsNotNone(executable)
        with tempfile.TemporaryDirectory(prefix="dispatcher-archive-transports-") as directory:
            root=Path(directory)
            host_key=root/"host-key"
            subprocess.run(["ssh-keygen","-q","-t","ed25519","-N","","-f",str(host_key)],check=True,
                           stdin=subprocess.DEVNULL,capture_output=True,timeout=12)
            algorithm,key=host_key.with_suffix(".pub").read_text(encoding="ascii").split()[:2]
            for kind in ("webdav","ftp","sftp"):
                with self.subTest(protocol=kind):
                    target=root/kind
                    target.mkdir()
                    with socket.socket() as sock:
                        sock.bind(("127.0.0.1",0))
                        port=sock.getsockname()[1]
                    command=[str(executable),"serve",kind,str(target),"--config","","--addr",f"127.0.0.1:{port}",
                             "--user","fixture","--pass","fixture-secret"]
                    options=dict(kind=kind,host="127.0.0.1",port=port,url=f"http://127.0.0.1:{port}",
                                 folder="copies",username="fixture",password="fixture-secret")
                    if kind=="sftp":
                        client_key=root/"client-key"
                        subprocess.run(["ssh-keygen","-q","-t","ed25519","-N","key-password","-f",str(client_key)],
                                       check=True,stdin=subprocess.DEVNULL,capture_output=True,timeout=12)
                        command.extend(["--key",str(host_key),"--authorized-keys",str(client_key.with_suffix(".pub"))])
                        options.update(auth="private",password="",private_key=client_key.read_text(encoding="ascii"),
                                       key_passphrase="key-password")
                    with (root/f"{kind}.log").open("w+b") as output:
                        server=subprocess.Popen(command,stdin=subprocess.DEVNULL,stdout=output,stderr=output,
                                                creationflags=subprocess.CREATE_NO_WINDOW)
                        try:
                            for _ in range(50):
                                if server.poll() is not None:
                                    output.seek(0)
                                    self.fail(output.read().decode(errors="replace"))
                                try:
                                    with socket.create_connection(("127.0.0.1",port),timeout=.2):
                                        break
                                except OSError:
                                    time.sleep(.1)
                            else:
                                self.fail("Локальный сервер rclone не открыл порт.")
                            profile=archive_storage.connection_options(options)
                            if kind=="sftp":
                                with patch("engine.discover",return_value=[]):
                                    desk=Desk(root/"sftp-desk")
                                observed=desk.post("/api/archive-storages/fingerprint",dict(host=options["host"],port=port))["fingerprint"]
                                expected=subprocess.check_output(["ssh-keygen","-lf",str(host_key.with_suffix(".pub"))],
                                                                 timeout=12).decode().split()[1]
                                self.assertEqual(observed,expected)
                                storage=desk.post("/api/archive-storages",dict(options,name="SFTP",fingerprint=expected))["id"]
                                self.assertTrue(desk.post("/api/archive-storages/check",dict(id=storage))["checks"][0]["ok"])
                                with desk.db() as db:
                                    profile=archive_storage.find(db,storage)
                                with self.assertRaisesRegex(ValueError,"не совпадает"):
                                    archive_storage.Transport(dict(profile,fingerprint="SHA256:"+"A"*43,
                                                                   host_key=f"{algorithm} {key}"))
                            transport=archive_storage.Transport(profile)
                            if kind!="sftp":
                                transport.check()
                            source=root/f"{kind}.dt"
                            source.write_bytes(b"fixture archive"*64)
                            key_path=f"dispatcher1c/{'a'*32}-1/{'b'*32}/{'c'*32}.dt"
                            observed=[]
                            transport.upload(source,key_path,on_progress=lambda n,phase:observed.append((phase,n)))
                            self.assertIn(("verify",0),observed)
                            self.assertIn(("verify",source.stat().st_size),observed)
                            self.assertIn(("upload",source.stat().st_size),observed)
                            self.assertEqual((target/"copies"/key_path).read_bytes(),source.read_bytes())
                            remote,=transport.objects()
                            self.assertEqual(remote["Path"],key_path.removeprefix("dispatcher1c/"))
                            downloaded=root/f"{kind}-downloaded.dt"
                            item=dict(archive_storage.object_version(remote),key=key_path,sha256=engine.sha(source))
                            self.assertEqual(transport.download(item,downloaded,lambda *_:None),engine.sha(source))
                            self.assertEqual(downloaded.read_bytes(),source.read_bytes())
                            observed.clear()
                            transport.download(dict(item,sha256=""),root/f"{kind}-verify.dt",
                                               lambda n,phase:observed.append((phase,n)))
                            for phase in ("download","hash_download","verify"):
                                self.assertIn((phase,0),observed)
                                self.assertIn((phase,source.stat().st_size),observed)
                            with self.assertRaisesRegex(ValueError,"SHA-256"):
                                transport.download(dict(item,sha256="0"*64),root/f"{kind}-mismatch.dt",lambda *_:None)
                            with self.assertRaisesRegex(ValueError,"изменился"):
                                transport.download(dict(item,size=item["size"]+1),downloaded,lambda *_:None)
                            transport.upload(source,key_path)
                            transport.delete(key_path)
                            transport.delete(key_path)
                            self.assertFalse((target/"copies"/key_path).exists())
                            with self.assertRaisesRegex(ValueError,"исчез"):
                                transport.download(item,root/f"{kind}-missing.dt",lambda *_:None)
                            if kind=="webdav":
                                desk=Desk(root/"desk")
                                base=desk.post("/api/bases",dict(name="Тест",kind="file",connection=str(root/"base")))["id"]
                                archive=root/"external.dt"
                                archive.write_bytes(b"1CIBDmp"+os.urandom(65536))
                                desk.import_backup(dict(base_id=base,path=str(archive)))
                                storage=desk.post("/api/archive-storages",dict(name="WebDAV",**options))["id"]
                                job=desk.post("/api/jobs",dict(base_id=base,action="send_archives",storage_id=storage))["id"]
                                self.assertTrue(desk.tick())
                                self.assertEqual(desk.detail(job)["job"]["status"],"success")
                                catalog=desk.post("/api/remote-archives/catalog",dict(storage_id=storage))
                                item,=catalog["items"]
                                self.assertTrue(item["verified"])
                                self.assertEqual(catalog["sources"][0]["id"],base[:8])
                                # A new installation sees the same object without the delivery journal.
                                with patch("engine.discover",return_value=[]):
                                    recovery=Desk(root/"recovery-desk")
                                imported=recovery.post("/api/archive-storages",dict(name="Recovery",**options))["id"]
                                orphan,=recovery.post("/api/remote-archives/catalog",dict(storage_id=imported))["items"]
                                self.assertFalse(orphan["verified"])
                                queued=recovery.post("/api/remote-archives/jobs",
                                                     dict(mode="download",selection=orphan["selection"]))["id"]
                                self.assertTrue(recovery.tick())
                                report=recovery.detail(queued)
                                self.assertEqual(report["job"]["status"],"success",report["log"])
                                downloaded,=report["artifacts"]
                                with recovery.db() as db:
                                    path=db.execute("SELECT path FROM artifacts WHERE id=?",(downloaded["id"],)).fetchone()[0]
                                self.assertEqual(Path(path).read_bytes(),archive.read_bytes())
                                copies=list((target/"copies").rglob("*.dt"))
                                self.assertEqual(len(copies),1)
                                self.assertEqual(copies[0].read_bytes(),archive.read_bytes())
                                if os.environ.get("DISPATCHER_TEST_REMOTE_1C")=="1":
                                    self.verify_platform_restore(root,desk,storage)
                        finally:
                            server.terminate()
                            server.wait(timeout=12)

    def verify_platform_restore(self,root,desk,storage):
        from test_platform_e2e import create_database, fixture_version
        import zipfile

        platform=desk.default
        self.assertTrue(platform)
        source=create_database(root,"source-1c",platform)
        target=create_database(root,"target-1c",platform)
        config=root/"files-1c"
        config.mkdir()
        engine.designer(source,platform,["/DumpConfigToFiles",config],root,"remote-fixture-config")
        for base,version in ((source,"1.0.0.2"),(target,"1.0.0.1")):
            fixture_version(config,version)
            engine.designer(base,platform,["/LoadConfigFromFiles",config,"/UpdateDBCfg"],root,"load-"+version)
        source_id=desk.post("/api/bases",source)["id"]
        target_id=desk.post("/api/bases",target)["id"]

        def finish(job_id):
            self.assertTrue(desk.tick())
            result=desk.detail(job_id)
            self.assertEqual(result["job"]["status"],"success",result["log"])
            return result

        def run(action,base_id,**args):
            return finish(desk.post("/api/jobs",dict(base_id=base_id,action=action,**args))["id"])

        desk.post("/api/settings",dict(dt_zip=False))
        run("backup",source_id)
        desk.post("/api/settings",dict(dt_zip=True))
        run("backup_zip",source_id)
        run("send_archives",source_id,storage_id=storage)
        with desk.db() as db:
            profile=archive_storage.find(db,storage)
        transport=archive_storage.Transport(profile)
        snapshot=root/"standalone-snapshot.zip"
        with zipfile.ZipFile(snapshot,"w") as archive:
            archive.write(Path(source["connection"])/"1Cv8.1CD","1Cv8.1CD")
        relative=engine.backup_location(source["name"],source_id,"a"*32,"vss","zip")
        transport.upload(snapshot,f"dispatcher1c/{storage}-1/{relative.as_posix()}")
        items=desk.post("/api/remote-archives/catalog",dict(storage_id=storage,source=source_id[:8]))["items"]
        dt=next(item for item in items if item["kind"]=="dt")
        zipped=next(item for item in items if item["kind"]=="zip" and item["purpose"]=="backup")
        vss=next(item for item in items if item["purpose"]=="vss")

        def restore(item,mode,**args):
            return finish(desk.post("/api/remote-archives/jobs",
                                    dict(selection=item["selection"],mode=mode,confirm=True,**args))["id"])

        restored=restore(zipped,"existing",base_id=target_id)
        self.assertEqual(engine.applied_configuration(target,platform,root,"remote-existing")["Version"],"1.0.0.2")
        before,=restored["artifacts"]
        self.assertIn("before-change",before["name"])
        for item,location in ((dt,root/"from-dt"),(vss,root/"from-vss")):
            restore(item,"new",name=location.name,connection=str(location),platform=platform)
            base=dict(source,connection=str(location))
            self.assertEqual(engine.applied_configuration(base,platform,root,location.name)["Version"],"1.0.0.2")
