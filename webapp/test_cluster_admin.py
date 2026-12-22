"""Integration tests with an isolated Dispatcher and a stateful RAC double."""
from copy import deepcopy
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
from uuid import uuid4

import app
import cluster_admin
import maintenance


class ConsoleTest(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        with patch("engine.discover",return_value=[]):
            self.desk=app.Desk(Path(tmp.name))
        self.desk.default=r"C:\test\8.5.1.1343\bin\1cv8.exe"
        self.desk.platforms=[self.desk.default]
        self.server=self.desk.post("/api/servers",dict(name="Тест",host="cluster.test",ras_port=1545))["id"]
        self.card=self.desk.post("/api/bases",dict(name="Склад",kind="server",connection="cluster.test\\Trade",server_id=self.server))["id"]
        self.ids={k:str(uuid4()) for k in ("cluster","server","process","infobase","session","connection","rule")}
        i=self.ids
        self.rows={
            "cluster":[dict(cluster=i["cluster"],name="Основной кластер",host="cluster.test",port="1541",
                            **{"kill-problem-processes":"1","ping-timeout":"5000"})],
            "server":[dict(server=i["server"],name="Сервер 01",using="main",**{"agent-host":"srv","connections-limit":"250"})],
            "infobase":[dict(infobase=i["infobase"],name="Trade",descr="Торговля",
                             **{"scheduled-jobs-deny":"off","sessions-deny":"off","permission-code":"sensitive","db-pwd":"sensitive"})],
            "session":[dict(session=i["session"],infobase=i["infobase"],process=i["process"],host="WS-12",
                            **{"session-id":"42","user-name":"Иван Петров","app-id":"1CV8C","cpu-time-last-5min":"144"})],
            "connection":[dict(connection=i["connection"],infobase=i["infobase"],process=i["process"],**{"conn-id":"83"})],
            "process":[dict(process=i["process"],pid="2244",host="srv",port="1560",connections="11",running="yes",
                            **{"turned-on":"yes","memory-size":"675402"})],
            "rule":[dict(rule=i["rule"],priority="0",**{"object-type":"ClientConnection","rule-type":"auto"})],
            "lock":[dict(session=i["session"],object="Документ")]}
        self.writes=[]
        fake=patch("maintenance.rac",side_effect=self.rac)
        fake.start()
        self.addCleanup(fake.stop)

    def rac(self,platform,access,kind,action,*args,base=None,**kwargs):
        self.assertEqual(access["ras"],"cluster.test:1545")
        if kind not in ("cluster","agent"):
            self.assertIn("--cluster="+self.ids["cluster"],args)
        if kind in ("rule","service-setting") and action!="apply":
            self.assertIn("--server="+self.ids["server"],args)
        if kind=="infobase" and action!="summary":
            if base.get("id"):
                self.assertEqual(base["id"],self.card)
            else:
                self.assertEqual(base["user"],"one-time")
        rows=self.rows.get(kind,[])
        if action in ("list","admin","info","summary"):
            return deepcopy(rows) if action!="admin" else []
        self.writes.append((kind,action,args))
        if action in ("disconnect","terminate","remove"):
            rows.clear()
        if action=="turn-off":
            rows[0]["turned-on"]="no"
        if action in ("update","insert"):
            options=dict(arg[2:].split("=",1) for arg in args
                         if arg[2:].partition("=")[0] in cluster_admin.FIELDS[kind])
            if action=="insert":
                options["rule"]=str(uuid4())
                rows.append(options)
                return [dict(rule=options["rule"])]
            rows[0].update(options)
        return []

    def request(self,**params):
        return self.desk.post("/api/cluster",dict(server_id=self.server,**params))

    def command(self,kind,action,**params):
        args=dict(kind=kind,target=self.ids[kind],scope=self.ids["server"] if kind=="rule" else "")
        result=self.request(view="detail",**args)
        return dict(args,context=result["context"],revision=result["revision"],action=action,confirm=True,**params)

    def test_inventory(self):
        data=self.request()
        self.assertFalse(data["errors"])
        self.assertNotIn("sensitive",json.dumps(data))
        self.assertEqual(data["lock"],1)
        for view in cluster_admin.LISTS | cluster_admin.SCOPED.keys() | {"infobase","license","admin","agent-admin","events"}:
            self.assertIn("rows",self.request(view=view))
        self.assertEqual(self.request(view="session")["bases"][self.ids["infobase"]],"Trade")
        self.assertEqual(self.request(view="lock")["sessions"][0]["session-id"],"42")
        self.assertNotIn("sensitive",json.dumps(self.request(view="detail",kind="infobase",target=self.ids["infobase"])))

    def test_refusals(self):
        cmd=self.command("session","terminate")
        for patch_args in [{"confirm":1},{"context":"stale"},{"revision":""},{"action":"drop"},
                           {"target":str(uuid4())},{"target":"--foo"},{"version":"../rac.exe"},{"message":"\n"}]:
            with self.assertRaises(ValueError):
                self.request(**(cmd|patch_args))
        for changes in ({"db-pwd":"pw"},{"scheduled-jobs-deny":"wrong"},{"denied-from":"2025-01-05T00:00:00","denied-to":"2025-01-01T00:00:00"}):
            with self.assertRaises(ValueError):
                self.request(**self.command("infobase","edit",changes=changes))
        self.rows["cluster"]*=2
        with self.assertRaises(ValueError):
            self.request()
        self.assertFalse(self.writes)

    def test_sessions(self):
        cmd=self.command("session","interrupt",message="test")
        self.rows["session"][0]["cpu-time-last-5min"]="333"
        self.request(**cmd)
        self.assertEqual(self.writes[-1][1],"interrupt-current-server-call")
        self.request(**self.command("connection","disconnect"))
        self.assertIn("--process="+self.ids["process"],self.writes[-1][2])
        self.request(**self.command("session","terminate"))
        self.request(**self.command("process","turn-off"))
        self.assertEqual(self.rows["process"][0]["turned-on"],"no")
        self.assertEqual(len(self.request(view="events")["rows"]),4)

    def test_login(self):
        login=dict(ib_user="one-time",ib_password="sensitive",context=self.request()["context"])
        args=dict(kind="infobase",target=self.ids["infobase"],**login)
        d=self.request(view="detail",**args)
        self.assertNotIn("sensitive",json.dumps(d))
        self.request(action="edit",confirm=True,revision=d["revision"],changes={"descr":"new"},**args)
        self.assertNotIn("sensitive",json.dumps(self.request(view="events")))
        self.assertEqual(self.rows["infobase"][0]["descr"],"new")

    def test_settings(self):
        self.request(**self.command("cluster","edit",changes={"kill-problem-processes":"no"},
                                    agent_user="admin",agent_password="sensitive"))
        self.assertIn("--agent-pwd=sensitive",self.writes[-1][2])
        self.request(**self.command("server","edit",changes={"connections-limit":"300"}))
        self.request(**self.command("infobase","edit",changes={"scheduled-jobs-deny":"on"}))
        self.assertEqual(self.rows["infobase"][0]["scheduled-jobs-deny"],"on")
        self.assertNotIn("sensitive",json.dumps(self.request(view="events")))
        with self.desk.db() as db:
            db.execute("INSERT INTO designer_reservations VALUES (?)",(self.card,))
        with self.assertRaisesRegex(ValueError,"задание"):
            self.request(**self.command("process","turn-off"))

    def test_rules(self):
        self.request(**self.command("rule","edit",changes={"priority":"1"}))
        self.assertIn("--position=0",self.writes[-1][2])
        self.request(**self.command("rule","remove-rule"))
        data=self.request(view="rule")
        self.request(action="add-rule",kind="rule",target=data["scope"],scope=data["scope"],
                     context=data["context"],revision=data["revision"],confirm=True,
                     changes={"object-type":"ClientConnection","rule-type":"auto","position":"0"})
        self.request(**self.command("cluster","apply-rules",mode="partial"))
        self.assertIn("--partial",self.writes[-1][2])

    def test_raw_arguments(self):
        with patch("pathlib.Path.is_file",return_value=True),patch("job_control.run") as run:
            run.return_value.returncode=1
            run.return_value.stderr=b"agentSecret clusterSecret"
            original=self._original
            access=dict(user="admin",password="clusterSecret",ras="example:1545")
            for kind,action in (("agent","admin"),("cluster","admin"),("cluster","update")):
                with self.assertRaises(ValueError) as err:
                    original(self.desk.default,access,kind,action,"--agent-pwd=agentSecret")
                self.assertNotIn("Secret",str(err.exception))
                self.assertEqual("--cluster-user=admin" in run.call_args.args[0],(kind,action)==("cluster","admin"))

    _original=staticmethod(maintenance.rac)
