"""Isolated queue, session and backup regression tests."""
from pathlib import Path
import sys
import tempfile
import unittest
import subprocess
from unittest.mock import patch
from datetime import datetime

from app import Desk
import archive_storage
import engine


class Review(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(prefix="dispatcher-review-")
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        with patch("engine.discover", return_value=[]), patch("engine.platforms", return_value=[]):
            self.desk = Desk(self.root / "profile")
        self.desk.default = sys.executable  # заглушка, запуск заменён в тестах
        self.base = self.desk.post("/api/bases", dict(
            name="A", kind="file", connection=str(self.root / "A")))["id"]

    def server(self, connection):
        return self.desk.post("/api/bases", dict(
            name=connection, kind="server", connection=connection))["id"]

    def test_01_one_target_one_worker(self):
        self.desk.post("/api/settings", dict(job_workers=2))
        one = self.server(r"srv\Demo")
        try:
            two = self.server(r"srv:1541\Demo")
        except ValueError as exc:
            self.assertRegex(str(exc), "уже|дубл|совпад|зарегистрир")
            return
        self.desk.post("/api/jobs", dict(base_id=one, action="backup"))
        try:
            self.desk.post("/api/jobs", dict(base_id=two, action="backup"))
        except ValueError as exc:
            self.assertRegex(str(exc), "уже|занят|очеред")
            return
        self.assertIsNotNone(self.desk.claim_job())
        self.assertIsNone(self.desk.claim_job(), "Одна ИБ выдана двум исполнителям")

    def test_02_missing_restore_result_is_reported_without_holding_queue(self):
        path = self.root / "A"
        path.mkdir()
        (path / "1Cv8.1CD").write_bytes(b"fixture")
        dt = self.root / "source.dt"
        dt.write_bytes(b"1CIBDmp" + bytes(32))
        aid = self.desk.import_backup(dict(base_id=self.base, path=str(dt)))["id"]
        self.desk.post("/api/jobs", dict(base_id=self.base, action="restore", artifact_id=aid, confirm=True))
        self.desk.post("/api/jobs", dict(base_id=self.base, action="backup"))
        job, _ = self.desk.claim_job()

        def mock_dump(base, platform, folder, *args):
            target = folder / "before-change.dt"
            target.write_bytes(dt.read_bytes())
            return target

        completed = subprocess.CompletedProcess(args=["mock"], returncode=0)
        with (patch("engine.make_dump", side_effect=mock_dump),
              patch("job_control.run", return_value=completed) as process,
              patch.object(self.desk, "read_job_configuration", return_value=None)):
            status, _, _ = self.desk.run_job(job, session={})
        self.assertTrue(any("/RestoreIB" in call.args[0] for call in process.call_args_list))
        following = self.desk.claim_job()
        self.assertEqual((status, following and following[0]["action"]), ("interrupted", "backup"))
        self.assertEqual(self.desk.detail(job["id"])["job"]["status"],"interrupted")

    def test_05_two_destinations(self):
        expected = set()
        for i in ("1", "2"):
            storage = self.desk.post("/api/archive-storages", dict(
                name="Профиль " + i, kind="webdav", url="https://example.test/dav",
                folder="dest" + i, username="fixture", password="fixture"))["id"]
            expected.add(storage)
            self.desk.post("/api/group-schedules", dict(
                name="Копия " + i, time="00:00", days=list(range(7)), actions=["send_archives"],
                storage_id=storage, base_ids=[self.base], archive_mode="latest"))
        with self.desk.db() as db:
            db.execute("UPDATE group_schedules SET last_day=''")
            self.desk.queue_group_schedules(db, datetime.now())
            self.desk.queue_group_schedules(db, datetime.now())
            targets = [row[0] for row in db.execute(
                "SELECT json_extract(args,'$.storage_id') FROM jobs WHERE action='send_archives'")]
        self.assertCountEqual(targets, expected)

    def test_13_read_should_not_disconnect_users(self):
        identifier = self.server(r"fixture\demo")
        self.desk.post("/api/jobs", dict(base_id=identifier, action="check"))
        job, _ = self.desk.claim_job()
        state = dict(ConnectDenied=False, SessionsDenied=False, ScheduledJobsDenied=False)
        answers = [dict(state=state, identity="demo"), True,
                   [dict(session=7, started="first")], True, [], True]
        with (patch("maintenance.cluster_target", side_effect=ValueError("mock")),
              patch("maintenance.com_bridge.call", side_effect=answers) as com,
              patch("job_control.run", side_effect=AssertionError("Неожиданный внешний процесс"))):
            with self.desk.job_sessions(job, self.desk.root / "jobs" / job["id"]):
                pass
        calls = [call.args[1] for call in com.call_args_list]
        self.assertFalse({"cluster_lock", "cluster_terminate"}.intersection(calls), calls)

    def test_14_keep_missing_source_filter(self):
        relative = engine.backup_location("Другая", "b"*32, "c"*32, "backup", "dt")
        objects = [dict(Path="a"*32 + "-1/" + relative.as_posix(),
                        Size=100, ModTime="2026-12-13T08:00:00Z", IsDir=False)]
        profile = dict(id="a"*32, revision=1)
        with self.desk.db() as db:
            filtered = archive_storage.remote_catalog(db, profile, objects, self.desk.archive_choices, source="dddddddd")
            all_rows = archive_storage.remote_catalog(db, profile, objects, self.desk.archive_choices)
        self.assertEqual(all_rows["total"], 1)
        self.assertEqual(filtered["total"], 0, "При пустом отборе подставлена чужая копия")



    def test_existing_aliases_share_the_queue(self):
        a=self.server(r"host\demo")
        b=self.server(r"host:1542\Demo")
        with self.desk.db() as db:
            db.execute("UPDATE bases SET connection=? WHERE id=?", (r"HOST:1541\Demo",b))
        self.assertIn(b,self.desk.state()["duplicate_targets"][a])
        for key in [a,b]:
            self.desk.post("/api/jobs", dict(base_id=key,action="check"))
        first,_=self.desk.claim_job()
        self.assertEqual(first["base_id"],a)
        self.assertIsNone(self.desk.claim_job())
        self.desk.finish_job(first,"interrupted","Тайм-аут проверки")
        second,_=self.desk.claim_job()
        self.assertEqual(second["base_id"],b)

    def test_profile_requires_explicit_schedule_confirmation(self):
        settings=dict(name="Архив", kind="webdav",url="https://example.test/dav",
                      folder="old",username="test",password="test")
        profile=self.desk.post("/api/archive-storages",settings)["id"]
        plan=dict(name="Выгрузка",time="01:00",days=list(range(7)),actions=["send_archives"],
                  storage_id=profile,base_ids=[self.base],archive_mode="latest",retries=2)
        ids=[self.desk.post("/api/group-schedules",dict(plan,name=n))["id"] for n in ("A","B")]
        self.desk.post("/api/archive-storages/edit",dict(settings,id=profile,name="Переименовано"))
        self.assertTrue(all(s["next_run"] for s in self.desk.state()["group_schedules"]))
        self.desk.post("/api/archive-storages/edit",dict(settings,id=profile,folder="new"))
        self.assertTrue(all(s["destination_changed"] and not s["next_run"] for s in self.desk.state()["group_schedules"]))
        with self.assertRaisesRegex(ValueError,"Подтвердите"):
            self.desk.post("/api/group-schedules/edit",dict(plan,id=ids[0]))
        self.desk.post("/api/group-schedules/edit",dict(plan,id=ids[0],confirm_destination=True,storage_revision=2))
        self.assertEqual([s["id"] for s in self.desk.state()["group_schedules"] if s["destination_changed"]],[ids[1]])

    def test_panel_read_and_scoping(self):
        args={"base_id":self.base,"name":"Пример"}
        request=dict(name="check_infobase_extension_applicability",connection=str(self.root/"A"),arguments=args)
        with patch("engine.designer",return_value="Готово") as check:
            self.assertTrue(self.desk.post("/api/base-admin",request)["applicable"])
            self.assertIn("/CheckCanApplyConfigurationExtensions",check.call_args.args[2])
            for bad in (dict(request,name="os_status"),dict(request,connection="x"),
                        dict(request,name="set_infobase_extensions_active")):
                with self.assertRaises(ValueError):
                    self.desk.post("/api/base-admin",bad)
            check.assert_called_once()
        with patch("engine.designer",side_effect=engine.DesignerFailure("test",dict(platform_result="1",exit_code=1),
                    "Расширение Пример не может быть применено")):
            self.assertFalse(self.desk.post("/api/base-admin",request)["applicable"])
        with patch("engine.designer",side_effect=ValueError("Ошибка подключения")),self.assertRaisesRegex(ValueError,"подключения"):
            self.desk.post("/api/base-admin",request)

    def test_panel_partial_extension_change(self):
        import mcp_designer
        from unittest.mock import Mock
        agent=Mock(connected=True)
        request=dict(name="set_infobase_extensions_active",connection=str(self.root/"A"),
                     arguments=dict(base_id=self.base,names=["A","B","C"],active=True,confirm=True))
        before={k.lower():dict(name=k,active=False) for k in "ABC"}
        after={**before,"a":dict(name="A",active=True)}
        with patch.object(self.desk.designer,"start_agent",return_value=agent), \
             patch("mcp_designer.extension_inventory",side_effect=[before,after]), \
             patch("mcp_designer.run_tool",side_effect=[{},mcp_designer.AgentClosed("Обрыв")]):
            result=self.desk.post("/api/base-admin",request)
        self.assertFalse(result["ok"])
        self.assertEqual([x["status"] for x in result["outcomes"]],["confirmed","mismatch","not_started"])
        with self.desk.db() as db:
            event=db.execute("SELECT status,target FROM mcp_journal ORDER BY id DESC LIMIT 1").fetchone()
        self.assertIn("A — проверено",event["target"])
        self.assertIn("B — расхождение",event["target"])
        self.assertEqual(event["status"],"error")

    def test_mcp_effective_targets(self):
        from mcp_jobs import RUN
        second=self.server(r"srv\Demo")
        req=dict(owner="Проверка",grants={self.base:["job_run"],second:["config_read"]},tools=[RUN])
        with self.assertRaises(ValueError):
            self.desk.post("/api/mcp/tokens",req)
        req["grants"][second].append("job_run")
        issued=self.desk.post("/api/mcp/tokens",req)
        detail=self.desk.post("/api/mcp/access",dict(id=issued["id"]))
        self.assertEqual(detail["bases"],{self.base:[],second:[RUN]})
        self.assertNotIn(issued["token"],str(detail))



    def test_remote_new_retry_checks_folder_after_restart(self):
        storage=self.desk.post("/api/archive-storages",dict(name="Архив",kind="webdav",url="https://example.test/dav",
                              username="test",password="test",folder="archive"))["id"]
        rel=engine.backup_location("Источник","b"*32,"c"*32,"backup","dt")
        file=dict(Path="a"*32+"-1/"+rel.as_posix(),Size=100,ModTime="2026-12-13T08:00:00Z",IsDir=False)
        with self.desk.db() as db:
            profile=archive_storage.find(db,storage)
            selected=archive_storage.remote_catalog(db,profile,[file],self.desk.archive_choices)["items"][0]
        dest=self.root/"new"
        request=dict(selection=selected["selection"],mode="new",confirm=True,connection=str(dest),name="Новая")
        job=self.desk.post("/api/remote-archives/jobs",request)["id"]
        with patch.object(self.desk,"fetch_remote_archive",side_effect=ValueError("Сбой скачивания")):
            self.assertTrue(self.desk.tick())
        self.assertEqual(self.desk.detail(job)["job"]["status"],"error")
        self.assertFalse(dest.exists())
        with patch("engine.discover",return_value=[]),patch("engine.platforms", return_value=[]):
            desk=Desk(self.desk.root)
        self.assertEqual(desk.detail(job)["job"]["empty_target"],str(dest))
        retried=desk.post("/api/remote-archives/retry",dict(id=job,confirm=True))["id"]
        self.assertEqual(desk.detail(job)["job"]["base_id"],desk.detail(retried)["job"]["base_id"])
        desk.post("/api/jobs/cancel",dict(id=retried))
        self.assertEqual(desk.detail(retried)["job"]["empty_target"],str(dest))
        dest.mkdir()
        (dest/"1Cv8.1CD").write_bytes(b"fixture")
        with self.assertRaises(ValueError):
            desk.post("/api/remote-archives/retry",dict(id=retried,confirm=True))
        self.assertEqual((dest/"1Cv8.1CD").read_bytes(),b"fixture")

if __name__ == "__main__":
    unittest.main()
