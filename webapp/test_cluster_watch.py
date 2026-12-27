"""Dashboard samples, isolation and collection. No real cluster or user profiles."""
from concurrent.futures import ThreadPoolExecutor
import json
import threading
import time
import unittest
from unittest.mock import patch
from uuid import uuid4

import accounts
import cluster_watch
import test_cluster_admin


class WatchTests(unittest.TestCase):
    def setUp(self):
        self.t=test_cluster_admin.ConsoleTest("test_inventory")
        self.t.setUp()
        self.addCleanup(self.t.doCleanups)
        self.desk=self.t.desk
        self.server=self.t.server
        self.rows=self.t.rows
        self.rows["session"][0].update({"blocked-by-ls":"0","blocked-by-dbms":"0","duration-current":"0"})

    def read(self, **args):
        return self.desk.post("/api/cluster/watch",{"server_id":self.server,**args})

    def fresh(self, **args):
        self.desk.watch.sources[self.server].tick=-100
        return self.read(**args)

    def test_waits_and_privacy(self):
        owner=self.rows["session"][0]
        self.rows["session"].append(dict(owner,session=str(uuid4()),**{
            "session-id":"43","blocked-by-ls":"42","blocked-by-dbms":"42","duration-current":"65001",
            "app-id":"BackgroundJob","client-ip":"private","user-name":"secret"}))
        result=self.read()
        s=result["sample"]
        self.assertEqual((s["total"],s["waiting"],s["long"],s["background"]),(2,1,1,1))
        self.assertEqual(s["processes"][0]["total"],2)
        self.assertEqual(s["affected"][0]["holder"],owner["session"])
        for sensitive in ("secret","private","sensitive","Иван Петров","WS-12"):
            self.assertNotIn(sensitive,json.dumps(result,ensure_ascii=False))
        self.assertEqual(result["points"][0][1:],[2,1,1,1])
        self.assertEqual(sum(e["kind"]=="lock" for e in result["events"]),1)
        self.assertFalse(self.t.writes)

    def test_no_guessing_from_dbms_or_ambiguous_numbers(self):
        session=self.rows["session"][0]
        other=dict(session,session=str(uuid4()),**{"session-id":"45","blocked-by-dbms":"42"})
        self.rows["session"].append(other)
        self.assertIsNone(self.read()["sample"]["affected"][0]["holder"])
        other["blocked-by-ls"]="42"
        self.rows["session"].append(dict(session,session=str(uuid4())))
        self.assertIsNone(self.fresh()["sample"]["affected"][0]["holder"])
        self.rows["session"].pop()
        other["infobase"]=str(uuid4())
        self.assertIsNone(self.fresh()["sample"]["affected"][0]["holder"])

    def test_resume_and_discontinuity(self):
        self.rows["session"][0]["blocked-by-dbms"]="109"
        stamp=int(time.time())
        with patch("cluster_watch.time.time",return_value=stamp):
            self.read()
        with patch("cluster_watch.time.time",return_value=stamp+30):
            second=self.fresh()
        self.assertEqual(second["sample"]["affected"][0]["since"],stamp)
        cluster=self.rows["cluster"]
        self.rows["cluster"]=[]
        with patch("cluster_watch.time.time",return_value=stamp+60):
            failed=self.fresh()
        self.assertTrue(failed["error"])
        self.assertEqual(failed["sample"],second["sample"])
        self.assertEqual(len(failed["points"]),2)
        self.assertEqual(failed["gaps"],[stamp+60])
        self.rows["cluster"]=cluster
        with patch("cluster_watch.time.time",return_value=stamp+90):
            restored=self.fresh()
        self.assertEqual(restored["sample"]["affected"][0]["since"],stamp+90)
        self.assertTrue(any("восстановлен" in e["label"] for e in restored["events"]))

    def test_unknown_fields_and_rac_failure(self):
        self.rows["session"][0].pop("blocked-by-ls")
        self.assertIn("ожидания",self.read()["sample"]["missing"])
        with patch("cluster_admin.Cluster.rows",side_effect=ValueError("Временно недоступно")):
            failed=self.fresh()
        self.assertTrue(failed["error"])
        self.assertEqual(failed["sample"]["total"],1)
        self.assertEqual(failed["points"][0][1],1)

    def test_one_sample_for_many_displays(self):
        with patch("maintenance.rac",side_effect=self.t.rac) as rac:
            with ThreadPoolExecutor(max_workers=5) as pool:
                results=list(pool.map(lambda _:self.read(),range(5)))
        self.assertTrue(all(r["sample"]==results[0]["sample"] for r in results))
        self.assertEqual(sum(c.args[2:4]==("cluster","list") for c in rac.call_args_list),1)
        self.assertFalse(self.t.writes)

    def test_empty_and_license_failure(self):
        self.rows["session"].clear()
        with patch("cluster_watch.licenses",return_value=None):
            data=self.read()
        self.assertTrue(data["license_error"])
        self.assertIsNone(data["licenses"])
        self.assertEqual(data["sample"]["total"],0)
        self.assertEqual(data["sample"]["bases"][0]["total"],0)

    def test_buckets_and_cluster_isolation(self):
        sample=self.read()
        group=(self.server,sample["cluster"])
        now=sample["now"]
        with self.desk.db() as db:
            stamp=now//300*300-600
            for key,offset,count in ((group,0,9),(group,30,11),(("other",group[1]),30,25),((group[0],"other"),30,34)):
                db.execute("INSERT INTO watch_points VALUES(?,?,?,?,?,?,?)",(*key,stamp+offset,count,1,0,0))
            h=cluster_watch.history(db,group,now,1440)
            self.assertEqual([x[1] for x in h["points"]],[11,1])
        self.t.ids["cluster"]=str(uuid4())
        self.rows["cluster"][0]["cluster"]=self.t.ids["cluster"]
        self.assertEqual(len(self.fresh(minutes=1440)["points"]),1)

    def test_background_opt_in_and_exit(self):
        data=self.read()
        self.assertFalse(data["continuous"])
        active=self.read(continuous=True,target=data["target"],period=15)
        self.assertEqual(active["period"],15)
        self.assertTrue(active["continuous"])
        collector=cluster_watch.Collector(self.desk)
        thread=threading.Thread(target=collector.worker,daemon=True)
        thread.start()
        try:
            until=time.monotonic()+5
            while time.monotonic()<until:
                if self.server in collector.sources and collector.sources[self.server].last:
                    break
                time.sleep(.025)
            self.assertTrue(collector.sources[self.server].last)
        finally:
            self.desk.stopping.set()
            thread.join(5)
            self.desk.stopping.clear()
        self.assertFalse(thread.is_alive())
        self.assertFalse(self.read(continuous=False,target=data["target"])["continuous"])

    def test_permissions_and_target(self):
        profile=self.read()
        for bad in (dict(period=True),dict(minutes=999),dict(continuous="on"),dict(target="old"),dict(server_id="")):
            with self.assertRaises(ValueError):
                self.read(**bad)
        with self.desk.db() as db:
            db.execute("UPDATE servers_1c SET host='new.test' WHERE id=?",(self.server,))
        with self.assertRaises(ValueError):
            self.read(continuous=True,target=profile["target"])
        actor=dict(admin=False,peer="",rights=["cluster"])
        self.assertTrue(accounts.allowed(actor,"POST","/api/cluster/watch"))
        self.assertFalse(accounts.allowed(actor,"POST","/api/cluster/watch/windows"))
        actor["rights"]=["windows"]
        self.assertFalse(accounts.allowed(actor,"POST","/api/cluster/watch"))
        self.assertFalse(accounts.allowed(actor,"POST","/api/cluster/watch/windows"))
        actor["rights"].append("cluster")
        self.assertTrue(accounts.allowed(actor,"POST","/api/cluster/watch/windows"))

    def test_machine_belongs_to_profile(self):
        token=self.read()["target"]
        payload=dict(server_id=self.server,target=token)
        with patch("cluster_watch.windows_usage") as usage:
            self.assertEqual(self.desk.post("/api/cluster/watch/windows",payload),{"local":False})
            usage.assert_not_called()
        with self.assertRaises(ValueError):
            self.desk.watch.machine(dict(payload,target="other"))
        with patch("cluster_watch.socket.gethostname",return_value="cluster.test"), \
             patch("cluster_watch.socket.getfqdn",return_value="cluster.test"), \
             patch("cluster_watch.socket.getaddrinfo",return_value=[]), \
             patch("cluster_watch.windows_usage",return_value=({"cpu":24},(1,2))):
            self.assertEqual(self.desk.watch.machine(payload)["cpu"],24)
