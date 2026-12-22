import base64
from concurrent.futures import ThreadPoolExecutor
import hashlib
from datetime import date, datetime, timedelta
from http.server import HTTPServer
import io
import shutil
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest.mock import patch
from urllib.parse import unquote
from urllib.request import urlopen

from app import Desk, Handler, now, uid
import engine
import releases


class Storage(unittest.TestCase):
    def setUp(self):
        temp=tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root=Path(temp.name)
        with patch("engine.discover",return_value=[]):
            self.desk=Desk(self.root/"desk")
        self.base=self.desk.post("/api/bases",dict(name="Тест",kind="file",connection=str(self.root/"base")))["id"]

    def backup(self,delivery=None,action="backup"):
        job,artifact=uid(),uid()
        folder=self.desk.root/"jobs"/job
        folder.mkdir(parents=True)
        path=folder/("before-change.dt" if action=="restore" else "backup.dt")
        path.write_bytes(b"1CIBDmpF3"+bytes(20))
        with self.desk.db() as db:
            db.execute("INSERT INTO jobs VALUES(?,?,?,?,?,?,?,?,?)",(job,self.base,"test",action,"success",now(),now(),"","{}"))
            db.execute("INSERT INTO artifacts VALUES(?,?,?,?,?,?)",(artifact,job,self.base,path.name,str(path),"dt"))
            if delivery:
                db.execute("INSERT INTO deliveries VALUES(?,?,?,?,0,0,0,'')",(job,str(path),"unused",delivery))
        return job,artifact,path

    def test_registry_groups_preserve_membership_order_and_update_policy(self):
        terminal=self.desk.post("/api/registry/groups",{"name":"Ярославль"})["id"]
        first=self.desk.post("/api/registry/groups",{"name":"Екатеринбург"})["id"]
        other=self.desk.post("/api/bases",dict(name="Архив",kind="file",connection=str(self.root/"archive"),
            registry_group=first,update_group="Отдельная политика"))["id"]
        self.desk.post("/api/registry/assign",dict(base_ids=[self.base],group_id=first))
        with self.assertRaises(ValueError):
            self.desk.post("/api/registry/assign",dict(base_ids=[self.base,uid()],group_id=terminal))
        self.assertEqual(self.desk.state()["bases"][1]["registry_group"],first)

        self.desk.post("/api/registry/sort",{"direction":"asc"})
        self.assertEqual([group["id"] for group in self.desk.state()["registry_groups"]],[first,terminal])
        self.assertEqual([base["id"] for base in self.desk.state()["bases"]],[other,self.base])
        self.desk.post("/api/registry/move",dict(kind="group",id=terminal,direction="up"))
        self.desk.post("/api/registry/move",dict(kind="base",id=self.base,direction="up"))
        self.desk.post("/api/registry/groups/collapse",dict(id=first,collapsed=True))
        self.desk.post("/api/registry/groups/edit",dict(id=first,name="Урал"))

        reopened=Desk(self.desk.root)
        state=reopened.state()
        self.assertEqual([group["id"] for group in state["registry_groups"]],[terminal,first])
        self.assertEqual(state["registry_groups"][1]["collapsed"],1)
        self.assertEqual(state["registry_groups"][1]["name"],"Урал")
        self.assertEqual([base["id"] for base in state["bases"]],[self.base,other])
        reopened.post("/api/registry/groups/remove",dict(id=first))
        self.assertEqual([(base["id"],base["registry_group"]) for base in reopened.state()["bases"]],
                         [(self.base,""),(other,"")])
        self.assertEqual(reopened.state()["bases"][1]["update_group"],"Отдельная политика")

    def test_registry_backfills_existing_bases_once(self):
        other=self.desk.post("/api/bases",dict(name="Архив",kind="file",connection=str(self.root/"archive")))["id"]
        with self.desk.db() as db:
            db.execute("DELETE FROM registry_bases")
        reopened=Desk(self.desk.root)
        self.assertEqual([base["id"] for base in reopened.state()["bases"]],[other,self.base])
        reopened.post("/api/registry/move",dict(kind="base",id=self.base,direction="up"))
        self.assertEqual([base["id"] for base in Desk(reopened.root).state()["bases"]],[self.base,other])

    def test_retention_waits_for_confirmed_delivery_and_protects_pending_restores(self):
        self.desk.post("/api/settings",{"retain_count":1,"release_source":str(self.root)})
        first,aid,original=self.backup()
        before=self.backup(action="restore")[2]
        second,_,new=self.backup("error")
        self.desk.prune_backups(second)
        self.assertTrue(original.is_file())
        queued=self.desk.post("/api/jobs",dict(base_id=self.base,action="restore",artifact_id=aid,confirm=True))["id"]
        with self.desk.db() as db:
            db.execute("UPDATE deliveries SET status='delivered' WHERE job_id=?",(second,))
        self.desk.prune_backups(second)
        self.assertTrue(original.is_file())
        with self.desk.db() as db:
            db.execute("UPDATE jobs SET status='success' WHERE id=?",(queued,))
        self.desk.prune_backups(second)
        self.assertFalse(original.exists())
        self.assertTrue(before.exists() and new.exists())
        self.assertEqual(self.desk.detail(first)["artifacts"],[])
        self.assertIn("глубине хранения",self.desk.detail(first)["log"])

    def test_update_snapshot_retention_requires_verified_replacement_and_no_recovery(self):
        self.desk.post("/api/settings",{"retain_count":1,"release_source":str(self.root)})
        def snapshot(status="success"):
            job=uid()
            old=(datetime.now()-timedelta(days=2)).isoformat()
            folder=self.desk.root/"jobs"/job
            folder.mkdir(parents=True)
            with self.desk.db() as db:
                db.execute("INSERT INTO jobs VALUES (?,?,?,?,?,?,?,?,?)",
                           (job,self.base,"Test","update_latest","running",old,None,"","{}"))
            path=self.desk.backup_directory()/engine.backup_location("Test",self.base,job,"before-change","bak")
            path.parent.mkdir(parents=True,exist_ok=True)
            path.write_bytes(b"snapshot")
            self.desk.record(dict(id=job,base_id=self.base),path,"bak")
            with self.desk.db() as db:
                db.execute("UPDATE jobs SET status=?,finished=? WHERE id=?",(status,old,job))
            return path,folder
        first,folder=snapshot()
        failed,_=snapshot("error")
        changed,_=snapshot()
        changed.write_bytes(b"MODIFIED")
        latest,_=snapshot()
        trigger,artifact,regular=self.backup()
        self.desk.prune_backups(trigger)
        self.assertTrue(first.exists())
        with self.desk.db() as db:
            db.execute("INSERT INTO artifact_integrity VALUES (?,?,?,?)",
                       (artifact,self.desk.target_generation(db,self.base),engine.sha(regular),regular.stat().st_size))
        recovery=folder/"session-recovery.json"
        recovery.write_text("{}")
        self.desk.prune_backups(trigger)
        self.assertTrue(first.exists())
        recovery.unlink()
        saved=regular.read_bytes()
        regular.write_bytes(bytes(len(saved)))
        self.desk.prune_backups(trigger)
        self.assertTrue(first.exists())
        regular.write_bytes(saved)
        self.desk.prune_backups(trigger)
        self.assertFalse(first.exists())
        self.assertTrue(failed.exists() and changed.exists() and regular.exists() and latest.exists())

    def test_import_copies_file_and_cannot_be_submitted_as_a_job(self):
        src=self.root/"старая копия.dt"
        src.write_bytes(b"1CIBDmpF3"+bytes(20))
        result=self.desk.post("/api/backups/import",dict(base_id=self.base,path=str(src)))
        src.unlink()
        state=self.desk.state()
        self.assertEqual(state["backups"][0]["id"],result["id"])
        self.assertEqual(len(state["jobs"]),1)
        with self.desk.db() as db:
            record=db.execute("SELECT path FROM artifacts WHERE id=?",(result["id"],)).fetchone()
        saved=Path(record["path"])
        self.assertTrue(saved.is_file())
        self.assertEqual(saved.parent.parent,self.desk.root/"backups"/f"Тест [{self.base[:8]}]")
        self.assertTrue(saved.name.startswith(f"Тест_{saved.parent.name}_"))
        self.assertIn("_imported_",saved.name)
        with self.assertRaises(ValueError):
            self.desk.post("/api/jobs",dict(base_id=self.base,action="import_backup"))

    def test_delivery_report_retains_the_failed_attempt_after_retry(self):
        job,_,source=self.backup("pending")
        destination=self.root/"delivery"
        with self.desk.db() as db:
            db.execute("UPDATE deliveries SET destination=? WHERE job_id=?",(str(destination),job))
        self.assertTrue(self.desk.deliver_one())
        failed=self.desk.detail(job)
        self.assertEqual(failed["deliveries"][0]["status"],"error")
        self.assertTrue(failed["deliveries"][0]["retry_at"])
        destination.mkdir()
        self.desk.post("/api/delivery/retry",dict(id=job))
        self.assertTrue(self.desk.deliver_one())
        delivered=self.desk.detail(job)
        self.assertEqual((destination/f"{job}-backup.dt").read_bytes(),source.read_bytes())
        self.assertEqual([(step["attempt"],step["status"]) for step in delivered["steps"]],
                         [(1,"error"),(2,"delivered")])
        self.assertIsNone(delivered["deliveries"][0]["retry_at"])

    def test_delivery_preserves_disk_reserve_and_does_not_remove_source(self):
        job,_,source=self.backup()
        destination=self.root/"delivery"
        destination.mkdir()
        usage=shutil.disk_usage(destination)._replace(total=1000,free=100+source.stat().st_size-1)
        with patch("engine.shutil.disk_usage",return_value=usage), self.assertRaisesRegex(ValueError,"резерв"):
            engine.deliver(source,str(destination),job)
        self.assertTrue(source.is_file())
        self.assertEqual(list(destination.iterdir()),[])

    def test_backup_zip_keeps_named_files_through_download_delivery_and_retention(self):
        destination=self.root/"delivery"
        destination.mkdir()
        self.desk.post("/api/settings",dict(delivery=str(destination),retain_count=1))
        data=b"1CIBDmp"+bytes(20)

        def dump(base,platform,folder,tag,kind):
            path=folder/f"{tag}.{kind}"
            path.write_bytes(data)
            return path

        def backup(action):
            job=self.desk.post("/api/jobs",dict(base_id=self.base,action=action))["id"]
            with patch("engine.make_dump",side_effect=dump), patch.object(self.desk,"read_job_configuration"):
                self.assertTrue(self.desk.tick())
            result=self.desk.detail(job)
            self.assertEqual(result["job"]["status"],"success",result["log"])
            return result

        first=backup("backup_zip")
        artifacts={artifact["kind"]:artifact for artifact in first["artifacts"]}
        with self.desk.db() as db:
            paths={row["kind"]:Path(row["path"]) for row in db.execute("SELECT kind,path FROM artifacts")}
        dt,archive=paths["dt"],paths["zip"]
        relative=dt.relative_to(self.desk.root/"backups")
        self.assertEqual(relative.parts[0],f"Тест [{self.base[:8]}]")
        self.assertRegex(dt.name,rf"^Тест_{relative.parts[1]}_\d{{2}}-\d{{2}}-\d{{2}}_\d{{6}}_backup_")
        self.assertEqual(archive,dt.with_suffix(".zip"))
        with zipfile.ZipFile(archive) as packed:
            self.assertEqual(packed.read(dt.name),data)
        with HTTPServer(("127.0.0.1",0),Handler) as server, ThreadPoolExecutor(1) as pool:
            host,port=server.server_address
            server.desk=self.desk
            server.hosts={f"{host}:{port}"}
            server.timeout=5
            request=pool.submit(server.handle_request)
            with urlopen(f"http://{host}:{port}"+artifacts["dt"]["url"],timeout=5) as response:
                self.assertEqual(unquote(response.headers["Content-Disposition"]),f"attachment; filename*=UTF-8''{dt.name}")
                self.assertEqual(response.read(),data)
            request.result(timeout=5)

        self.assertTrue(self.desk.deliver_one())
        self.assertEqual((destination/relative.with_suffix(".zip")).read_bytes(),archive.read_bytes())
        backup("backup")
        self.assertTrue(self.desk.deliver_one())
        self.assertFalse(dt.exists())
        self.assertFalse(archive.exists())
        self.assertEqual(self.desk.detail(first["job"]["id"])["artifacts"],[])

    def test_calendar_retains_last_backup_of_each_week(self):
        self.desk.post("/api/settings",{"retain_count":1,"retain_weeks":2,"release_source":str(self.root)})
        monday=date.today()-timedelta(days=date.today().weekday())
        paths=[]
        for day in (monday-timedelta(days=6),monday-timedelta(days=5),monday-timedelta(days=4),monday):
            job,_,path=self.backup()
            with self.desk.db() as db:
                db.execute("UPDATE jobs SET created=? WHERE id=?",(datetime.combine(day,datetime.min.time()).isoformat(),job))
            paths.append(path)
        self.desk.prune_backups(job)
        self.assertEqual([p.exists() for p in paths],[False,False,True,True])

    def test_chain_prefers_highest_reachable_release_with_valid_transitions(self):
        meta=dict(Name="Demo",Version="1.0",Vendor="Test")
        base=dict(product="Demo",kind="CFU",app_version="",vendor="Test")
        rows=[dict(base,version=v,from_versions=[previous]) for v,previous in
              [("3.0","1.0"),("2.0","1.0"),("4.0","2.0"),("12.0","99.0")]]
        platform=Path("C:/Platform/8.3.27.1/bin/1cv8.exe")
        self.assertEqual([p["version"] for p in engine.release_chain(rows,meta,platform)],["2.0","4.0"])
        with self.assertRaisesRegex(ValueError,"несколько файлов"):
            engine.release_chain(rows+[rows[1]],meta,platform)

    def test_batch_is_atomic_and_requires_combined_confirmation(self):
        body=dict(base_ids=[self.base,uid()],action="backup")
        with self.assertRaises(ValueError):
            self.desk.post("/api/jobs/batch",body)
        self.assertEqual(self.desk.state()["jobs"],[])
        another=self.desk.post("/api/bases",dict(kind="file",name="Другая",connection=str(self.root/"another")))["id"]
        body.update(base_ids=[self.base,another],action="update_chain")
        with self.assertRaisesRegex(ValueError,"Подтвердите"):
            self.desk.post("/api/jobs/batch",body)
        jobs=self.desk.post("/api/jobs/batch",{**body,"confirm":True})["ids"]
        self.assertEqual(len(set(jobs)),2)

    def test_batch_uses_different_restore_inputs_and_creates_distinct_targets(self):
        other=self.desk.post("/api/bases",dict(kind="file",name="Другая",connection=str(self.root/"another")))["id"]
        bases=[self.base,other]
        source=self.root/"source.dt"
        source.write_bytes(b"1CIBDmp"+b"\x00"*16)
        imports=self.desk.post("/api/jobs/batch",dict(action="import_backup",base_ids=bases,path=str(source)))["ids"]
        for job in imports:
            self.assertTrue(self.desk.tick())
            self.assertEqual(self.desk.detail(job)["job"]["status"],"success")
            self.assertRegex(self.desk.detail(job)["artifacts"][0]["name"],rf"_imported_{job[:12]}\.dt$")
            self.assertEqual(self.desk.detail(job)["facts"]["input_file"],source.name)
        artifacts=[self.desk.detail(job)["artifacts"][0]["id"] for job in imports]
        targets={base:dict(artifact_id=artifact,name=f"Восстановленная {index}",connection=str(self.root/f"restored-{index}"))
                 for index,(base,artifact) in enumerate(zip(bases,artifacts))}
        command=dict(action="restore_new",base_ids=bases,confirm=True,base_options=targets)
        invalid={**targets,other:{**targets[other],"artifact_id":artifacts[0]}}
        with self.assertRaisesRegex(ValueError,"этой базы"):
            self.desk.post("/api/jobs/batch",{**command,"base_options":invalid})
        self.assertEqual(len(self.desk.state()["bases"]),2)
        jobs=self.desk.post("/api/jobs/batch",command)["ids"]
        rows=[self.desk.detail(job)["job"] for job in jobs]
        self.assertEqual([row["source_base_id"] for row in rows],bases)
        self.assertEqual([row["artifact_id"] for row in rows],artifacts)
        self.assertEqual(len({row["base_id"] for row in rows}),2)
        self.assertTrue(all(row["status"]=="queued" for row in rows))

    def test_batch_hashes_a_shared_package_once_and_keeps_duplicate_submission_atomic(self):
        other=self.desk.post("/api/bases",dict(kind="file",name="Другая",connection=str(self.root/"another")))["id"]
        file=self.root/"package.cfu"
        file.write_bytes(b"test package")
        package=self.desk.post("/api/packages",{"path":str(file)})["id"]
        request=dict(action="update",base_ids=[self.base,other],package_id=package,confirm=True)
        with patch("engine.sha",wraps=engine.sha) as digest:
            self.assertEqual(len(self.desk.post("/api/jobs/batch",request)["ids"]),2)
            digest.assert_called_once_with(file)
        free=self.desk.post("/api/bases",dict(kind="file",name="Свободная",connection=str(self.root/"free")))["id"]
        with self.assertRaisesRegex(ValueError,"уже в очереди"):
            self.desk.post("/api/jobs/batch",{**request,"base_ids":[free,other]})
        self.assertEqual(len(self.desk.state()["jobs"]),2)

    def test_legacy_archives_closed_files_and_rejects_a_writer(self):
        folder=self.root/"База77"
        folder.mkdir()
        meta=folder/"1Cv7.MD"
        meta.write_bytes(b"fixture metadata")
        data=folder/"SC1.DBF"
        data.write_bytes(b"fixture data")
        base=self.desk.post("/api/bases",dict(kind="legacy",name="7.7",connection=str(folder)))["id"]
        with data.open("ab") as writer:
            job=self.desk.post("/api/jobs",dict(base_id=base,action="legacy_zip"))["id"]
            self.desk.tick()
            self.assertEqual(self.desk.detail(job)["job"]["status"],"error")
            self.assertFalse(self.desk.detail(job)["artifacts"])
        job=self.desk.post("/api/jobs",dict(base_id=base,action="legacy_zip"))["id"]
        self.desk.tick()
        self.assertEqual(self.desk.detail(job)["job"]["status"],"success")
        with self.desk.db() as db:
            path=Path(db.execute("SELECT path FROM artifacts WHERE job_id=?",(job,)).fetchone()[0])
        self.assertRegex(path.name,rf"_legacy_{job[:12]}\.zip$")
        with zipfile.ZipFile(path) as archive:
            self.assertEqual(archive.read("SC1.DBF"),data.read_bytes())
            self.assertEqual(archive.read("1Cv7.MD"),meta.read_bytes())

    def test_removed_launch_is_rejected_and_old_queued_jobs_do_not_run(self):
        address="https://test.example/accounting"
        base=self.desk.post("/api/bases",dict(kind="web",name="Веб",connection=address))["id"]
        state=self.desk.state()
        self.assertIn(base,{row["id"] for row in state["bases"]})
        self.assertNotIn("launch",{action["id"] for action in state["actions"]})
        with self.assertRaises(ValueError):
            self.desk.post("/api/jobs",dict(base_id=base,action="backup"))
        with self.assertRaisesRegex(ValueError,"Неизвестная операция"):
            self.desk.post("/api/jobs",dict(base_id=self.base,action="launch"))
        with self.assertRaises(ValueError):
            self.desk.post("/api/schedules",dict(base_id=base,action="launch",time="12:00"))
        with self.desk.db() as db:
            row=db.execute("SELECT * FROM bases WHERE id=?",(base,)).fetchone()
            job=self.desk.enqueue(db,row,"launch",{})
        with patch("os.startfile") as launch:
            self.desk.tick()
            self.assertEqual(self.desk.detail(job)["job"]["status"],"error")
            launch.assert_not_called()

    def test_invalid_import_and_out_of_range_settings_leave_state_intact(self):
        src=self.root/"bad.dt"
        src.write_text("invalid")
        with self.assertRaises(ValueError):
            self.desk.post("/api/backups/import",dict(base_id=self.base,path=str(src)))
        self.assertEqual(self.desk.state()["jobs"],[])
        for value in (True,-1,1000,1.5):
            with self.subTest(value=value),self.assertRaises(ValueError):
                self.desk.post("/api/settings",dict(retain_count=value))
        self.assertEqual(self.desk.state()["retain_count"],0)

    def test_paused_update_is_recorded_without_touching_base(self):
        self.desk.post("/api/bases/edit",dict(id=self.base,name="Тест",kind="file",connection=str(self.root/"base"),
                                            max_version="3.0.10",pause_until="2099-12-31",after_update_backup=True))
        job=self.desk.post("/api/jobs",dict(action="auto_update",base_id=self.base,confirm=True))["id"]
        self.desk.tick()
        self.assertEqual(self.desk.detail(job)["job"]["status"],"warning")
        self.assertFalse((self.root/"base").exists())

    def test_explicit_cfu_outside_template_folder_is_selected(self):
        folder=self.root/"release"
        folder.mkdir()
        file=folder/"update.cfu"
        file.write_bytes(b"fixture")
        (folder/"1cv8.mft").write_text("Name=Demo\nVendor=Test\n")
        (folder/"UpdInfo.txt").write_text("Version=2.0\nFromVersions=1.0;\n")
        self.desk.post("/api/packages",dict(path=str(file)))
        self.desk.post("/api/settings",dict(release_source=str(self.root/"unavailable")))
        job=self.desk.post("/api/jobs",dict(action="find",base_id=self.base))["id"]
        with patch("engine.applied_configuration",return_value=dict(Name="Demo",Version="1.0",Vendor="Test")):
            self.desk.tick()
        self.assertIn("2.0",self.desk.detail(job)["job"]["message"])


class CatalogDownload(unittest.TestCase):
    def test_supplier_zip_hash_and_interrupted_sequence_cleanup(self):
        payload=b"test CFU"
        archive=io.BytesIO()
        with zipfile.ZipFile(archive,"w") as out:
            out.writestr("demo/update.cfu",payload)
        data=archive.getvalue()
        good=dict(updateFileUrl="https://test.1c.ru/config",updateFileName="update.cfu",
                  updateFileFormat="ZIP",size=len(data),hashSum=base64.b64encode(hashlib.md5(payload).digest()).decode())
        profile=dict(product="Test",version="1.0.0.0",platform="8.3.27.2074",login="test",password="test")
        def supplier_download(request, *, timeout):
            self.assertEqual(request.get_header("User-agent"), "1C+Enterprise/8.3")
            return io.BytesIO(data)

        with tempfile.TemporaryDirectory() as temp:
            root=Path(temp)
            for fail in (True,False):
                items=[good,{**good,"hashSum":"bad"}] if fail else [good]
                with patch("releases.info",return_value=dict(programVersionUin="test",upgradeSequence=["test"])), \
                     patch("releases.request",return_value={"configurationUpdateDataList":items}), \
                     patch("urllib.request.OpenerDirector.open",side_effect=supplier_download):
                    if fail:
                        with self.assertRaisesRegex(ValueError,"Контрольная сумма"):
                            releases.download(profile,root)
                        self.assertEqual(list(root.iterdir()),[])
                    else:
                        result=releases.download(profile,root)
                        self.assertEqual(Path(result[0]["path"]).read_bytes(),payload)
