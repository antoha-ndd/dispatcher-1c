import tempfile
import json
import time
import unittest
from pathlib import Path
from subprocess import TimeoutExpired
from types import SimpleNamespace
from unittest.mock import patch

from app import Desk
from engine import compatible, designer, package_info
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
        self.desk.post("/api/schedules", {"base_id": self.base, "action": "check", "time": "00:00"})
        with self.desk.db() as db:
            db.execute("UPDATE schedules SET last_day=''")
        self.desk.tick()
        Desk(self.root).tick()
        self.assertEqual(len(self.desk.state()["jobs"]), 1)

    def test_interrupted_operation_needs_review_before_retry(self):
        job = self.desk.post("/api/jobs", {"base_id": self.base, "action": "check"})["id"]
        with self.desk.db() as db:
            db.execute("UPDATE jobs SET status='running' WHERE id=?", (job,))
        restarted = Desk(self.root)
        report_path=self.root/"jobs"/job/"report.json"
        self.assertEqual(json.loads(report_path.read_text(encoding="utf-8"))["job"]["status"],"interrupted")
        with self.assertRaises(ValueError):
            restarted.post("/api/jobs", {"base_id": self.base, "action": "check"})
        restarted.post("/api/jobs/review", {"id": job})
        restarted.post("/api/jobs", {"base_id": self.base, "action": "check"})
        self.assertEqual(restarted.detail(job)["job"]["status"], "reviewed")
        self.assertEqual(json.loads(report_path.read_text(encoding="utf-8"))["job"]["status"],"reviewed")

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

        def delayed_com(platform, operation, *, timeout, **credentials):
            if timeout < 78:
                raise TimeoutExpired("COM 1С", timeout)
            return True if operation=="ping" else current

        with patch("com_bridge.call",side_effect=delayed_com) as connector:
            self.desk.tick()
        self.assertEqual([call.args[1] for call in connector.call_args_list],["ping","metadata"])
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

    def test_latest_uses_local_chain_to_its_target_without_downloading(self):
        earlier=self.release("1.0.1.0","1.0.0.0")
        target=self.release("1.0.2.0","1.0.1.0")
        self.release("1.0.3.0","1.0.2.0")
        with patch("releases.latest",return_value=dict(configurationVersion="1.0.2.0")) as lookup, \
             patch("releases.download_release") as download:
            job,route=self.execute_latest()
        lookup.assert_called_once()
        self.assertEqual(lookup.call_args.args[0]["version"],"1.0.0.0")
        download.assert_not_called()
        self.assertEqual(job["status"],"success")
        self.assertEqual(route,[earlier,target])

    def test_latest_downloads_only_missing_package_and_registers_it(self):
        earlier=self.release("1.0.1.0","1.0.0.0")
        target=self.release("1.0.2.0","1.0.1.0",register=False)
        update=dict(configurationVersion="1.0.2.0",programVersionUin="target",upgradeSequence=["step"])
        cached=dict(templatePath=r"1c\demo\1_0_1_0",updateFileName="1cv8.cfu")
        missing=dict(templatePath=r"1c\demo\1_0_2_0",updateFileName="1cv8.cfu")
        self.desk.post("/api/update/policy",dict(scope="global",values=dict(its_login="test",its_password="test")))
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
        self.release("1.0.3.0","1.0.2.0")
        with patch("releases.latest",side_effect=TimeoutError("timeout")), patch("releases.download_release") as download:
            job,route=self.execute_latest()
        download.assert_not_called()
        self.assertEqual(job["status"],"success")
        self.assertIn("Используются локальные пакеты",job["message"])
        self.assertEqual(route,[package])

    def test_latest_keeps_verified_downloads_when_a_file_is_unavailable(self):
        first=self.release("1.0.1.0","1.0.0.0")
        second=self.release("1.0.2.0","1.0.1.0",register=False)
        last=self.release("1.0.4.0","1.0.3.0",register=False)
        update=dict(configurationVersion="1.0.4.0",programVersionUin="target",upgradeSequence=["step"])
        items=[dict(templatePath=f"1c/demo/1_0_{n}_0",updateFileName="1cv8.cfu") for n in (2,3,4)]
        self.desk.post("/api/update/policy",dict(scope="global",values=dict(its_login="test",its_password="test")))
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
             patch("releases.download_release",side_effect=ValueError("HTTP 403")):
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
