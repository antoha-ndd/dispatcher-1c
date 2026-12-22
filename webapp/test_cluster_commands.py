"""Stateful tests of cluster management. No network or real RAC writes."""
from copy import deepcopy
import json
from unittest import TestCase
from unittest.mock import patch
from uuid import uuid4

import cluster_commands as ops
import test_cluster_admin


class ConsoleCommands(TestCase):
    def setUp(self):
        self.base=test_cluster_admin.ConsoleTest("test_inventory")
        self.base.setUp()
        self.addCleanup(self.base.doCleanups)
        self.rows=self.base.rows
        self.ids=self.base.ids
        self.writes=[]
        self.desk=self.base.desk
        self.rows["session"]=[]
        self.rows["binary-data-storage"]=[dict(name="Store",storage=str(uuid4()))]
        self.rows["counter"]=[{"name":"Time","group":"users","filter-type":"all","collection-time":"60"}]
        self.rows["profile"]=[{"name":"P","descr":"Testing"}]
        self.rows["service-setting"]=[]
        self.rows["admin"]=[]
        self.rows["agent-admin"]=[]
        self.rows["limit"]=[]
        fake=patch("maintenance.rac",side_effect=self.rac)
        fake.start()
        self.addCleanup(fake.stop)

    def rac(self,platform,access,entity,command,*args,base=None,**kwargs):
        self.assertEqual(access["ras"],"cluster.test:1545")
        if entity!="agent" and (entity!="cluster" or command!="list"):
            self.assertIn("--cluster="+self.ids["cluster"],args)
        if entity=="cluster":
            self.assertIn(command,("admin","list"))
        kind=entity
        if command=="admin":
            kind="agent-admin" if entity=="agent" else "admin"
            command=args[0]
        if command=="acl":
            self.assertEqual(args[0],"--name=P")
            kind=args[1]
            command=args[2]
        if entity==ops.SERVICE:
            self.assertIn("--server="+self.ids["server"],args)
        if entity==ops.STORAGE:
            self.assertIn("--infobase="+self.ids["infobase"],args)
        rows=self.rows.setdefault(kind,[])
        if command in ("list","summary","info","values","accumulated-values","get-service-data-dirs-for-transfer"):
            return deepcopy(rows)
        self.writes.append((entity,command,args))
        params={a[2:].partition("=")[0]:a.partition("=")[2] for a in args if a.startswith("--") and "=" in a}
        key={"server":"server","infobase":"infobase",ops.SERVICE:"setting","directory":"alias"}.get(kind,"name")
        if command in ("remove","drop"):
            rows[:]=[r for r in rows if r[key]!=params[key]]
        if command in ("insert","create","register","update"):
            if command in ("insert","create"):
                params[key]=str(uuid4())
            params.pop("pwd",None)
            params.pop("db-pwd",None)
            row=next((r for r in rows if r[key]==params[key]),None)
            if row is None:
                rows.append(params)
            else:
                row.update(params)
        return []

    def req(self,**params):
        return self.base.request(**params)

    def payload(self,v,op,changes=None,index=None,**kw):
        d=self.req(view=v,**kw)
        item=d["rows"][index] if index is not None else {}
        target=d["ids"][index] if index is not None else ""
        phrase=item.get("alias") or item.get("name") or item.get("service-name") or item.get("agent-host") or target or (changes or {}).get("name") or d["parent"]
        extra={}
        if op=="edit" and v in ("limit","counter",ops.SERVICE):
            extra["object_revision"]=self.req(view=v,inspect=target,**kw)["object_revision"]
        return dict(**extra,view=v,action="manage",operation=op,context=d["context"],revision=d["revision"],
                    target=target,phrase=phrase,changes=changes or {},confirm=True,scope=d.get("scope",""),
                    child=kw.get("child",""),credentials=kw.get("credentials",{}))

    def cmd(self,*args,**kwargs):
        return self.req(**self.payload(*args,**kwargs))

    def test_clusters_excluded_and_revision(self):
        data=self.payload("infobase","drop",index=0)
        for override in (dict(phrase="wrong"),dict(confirm=1),dict(revision="bad"),dict(context="wrong"),
                         dict(target=str(uuid4())),dict(view="cluster"),dict(operation="remove"),
                         dict(changes={"drop-database":"yes"}),dict(operation="create",changes={})):
            with self.assertRaises(ValueError):
                self.req(**(data|override))
        self.rows["infobase"][0]["name"]="Moved"
        with self.assertRaises(ValueError):
            self.req(**data)
        self.assertEqual(self.writes,[])

    def test_database_lifecycle(self):
        args={"name":"Test","dbms":"PostgreSQL","db-server":"db","db-name":"t","locale":"ru_RU",
              "db-user":"u","db-pwd":"sensitive"}
        for remove,flag in (("detach",None),("drop","--drop-database"),("erase","--clear-database")):
            create="register" if not flag else "create"
            self.cmd("infobase",create,args)
            self.assertEqual("--create-database" in self.writes[-1][2],bool(flag))
            self.cmd("infobase",remove,index=1)
            self.assertEqual({a for a in self.writes[-1][2] if a in ("--drop-database","--clear-database")},{flag} if flag else set())
        self.assertNotIn("sensitive",json.dumps(self.req(view="events")))

    def test_active_sessions(self):
        self.rows["session"]=[{"infobase":self.ids["infobase"]}]
        with self.assertRaisesRegex(ValueError,"сеансы"):
            self.cmd("infobase","detach",index=0)
        with self.assertRaisesRegex(ValueError,"сеансы"):
            self.cmd(ops.STORAGE,"load-full-backup",{"server-path":"D:\\copy"})
        self.assertFalse(self.writes)

    def test_admin_scopes(self):
        for v in ("admin","agent-admin"):
            self.cmd(v,"add",{"auth":"pwd","name":"Admin","pwd":"sensitive"})
            self.assertEqual(self.writes[-1][0],"cluster" if v=="admin" else "agent")
            self.assertIn("--pwd=sensitive",self.writes[-1][2])
            self.cmd(v,"remove",index=0)
        self.assertNotIn("sensitive",json.dumps(self.req(view="events")))
        with self.assertRaises(ValueError):
            self.cmd("admin","add",{"auth":"os","name":"user"})

    def test_acl(self):
        self.cmd("profile","add",{"name":"New","priv":"no"})
        self.cmd("profile","edit",{"crypto":"yes"},1)
        self.cmd("profile","remove",index=1)
        for child in ops.ACL:
            sub=dict(child=child,scope="P")
            self.cmd("profile","add",{"alias" if child=="directory" else "name":"Ref"},**sub)
            self.cmd("profile","edit",{"descr":"ok"},0,**sub)
            self.cmd("profile","remove",index=0,**sub)
            self.cmd("profile","access",{"access":"list"},**sub)
            self.assertIn("--access=list",self.writes[-1][2])

    def test_counters_and_limits(self):
        self.cmd("counter","add",{"name":"Count","collection-time":"current-call","group":"users",
                                  "filter-type":"all","cpu-time":"analyze"})
        self.cmd("counter","edit",{"memory":"analyze"},1)
        self.assertIn("--group=users",self.writes[-1][2])
        for child in ("values","accumulated-values"):
            self.req(view="counter",scope="Count",child=child,query="user=Ivan")
        self.cmd("limit","add",{"name":"CPU","counter":"Count","action":"none","cpu-time":"10"})
        self.cmd("limit","edit",{"cpu-time":"20"},0)
        self.cmd("limit","remove",index=0)
        self.cmd("counter","clear",{"object":"user=Ivan"},1)
        self.cmd("counter","remove",index=1)

    def test_service_worker(self):
        with self.assertRaises(ValueError):
            self.cmd("server","remove",index=0)
        self.cmd("server","add",{"agent-host":"srv2","agent-port":"1540","port-range":"1560:1580,1590:1599"})
        self.assertIn("--port-range=1590:1599",self.writes[-1][2])
        self.cmd("server","remove",index=1)
        self.cmd(ops.SERVICE,"add",{"service-name":"Service"})
        self.cmd(ops.SERVICE,"edit",{"service-data-dir":"D:\\service"},0)
        self.req(view=ops.SERVICE,child="transfer")
        self.cmd(ops.SERVICE,"apply")
        self.cmd(ops.SERVICE,"remove",index=0)

    def test_storage(self):
        for op in ("create-full-backup","create-diff-backup","load-full-backup","load-diff-backup"):
            params={"server-path":"D:\\file"}
            if "diff" in op:
                params["full-backup-server-path"]="D:\\base"
            self.cmd(ops.STORAGE,op,params)
            self.assertEqual(self.writes[-1][1],op)
        self.cmd(ops.STORAGE,"clear-unused-space",{"by-universal-date":"2020-01-01T12:15:00"},0)
        self.assertIn("--storage="+self.rows[ops.STORAGE][0]["storage"],self.writes[-1][2])
        with self.assertRaises(ValueError):
            self.cmd(ops.STORAGE,"load-diff-backup",{"server-path":"D:\\copy"})

    def test_failure_secrets(self):
        with patch("pathlib.Path.is_file",return_value=True),patch("job_control.run") as run:
            run.return_value.returncode=1
            run.return_value.stderr=b"dbSecret adminSecret"
            with self.assertRaises(ValueError) as err:
                self.base._original(self.desk.default,dict(user="",password="",ras="test:1545"),
                                    "cluster","admin","register","--pwd=adminSecret","--db-pwd=dbSecret")
            self.assertNotIn("Secret",str(err.exception))
