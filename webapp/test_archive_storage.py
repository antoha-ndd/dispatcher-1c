import json
import os
import socket
import subprocess
import tempfile
import time
import unittest
from datetime import datetime
from pathlib import Path
import textwrap
from unittest.mock import patch

from app import Desk
import archive_storage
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
        def stop(source,key,*,expected=None):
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
                            transport.upload(source,key_path)
                            self.assertEqual((target/"copies"/key_path).read_bytes(),source.read_bytes())
                            transport.upload(source,key_path)
                            transport.delete(key_path)
                            transport.delete(key_path)
                            self.assertFalse((target/"copies"/key_path).exists())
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
                                copies=list((target/"copies").rglob("*.dt"))
                                self.assertEqual(len(copies),1)
                                self.assertEqual(copies[0].read_bytes(),archive.read_bytes())
                        finally:
                            server.terminate()
                            server.wait(timeout=12)
