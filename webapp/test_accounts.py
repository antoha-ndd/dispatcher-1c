"""Authentication, authorization and identity propagation over real loopback TLS."""
import json
from pathlib import Path
import tempfile
import unittest

import accounts
import test_nodes as lab
from test_panel_login import PASSWORD


class AuthTests(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.t=lab.NodeTests()
        self.addCleanup(self.t.doCleanups)
        self.a=self.t.start(Path(tmp.name)/"a",setup=False)
        self.csrf={"X-CSRF":self.a.desk.token}

    def test_setup_cookie_and_expiry(self):
        a=self.a
        self.assertEqual(lab.request(a,"/api/state")[0],401)
        self.assertEqual(lab.request(a,"/api/stop",{"confirm":True},self.csrf)[0],401)
        self.assertEqual(lab.request(a,"/api/nodes")[0],401)
        self.assertEqual(lab.request(a,"/api/health")[0],200)
        self.assertEqual(lab.request(a,"/api/auth/setup",dict(login="X",password=""))[0],400)
        creds=dict(login="Локальный",password=PASSWORD)
        self.assertEqual(lab.request(a,"/api/auth/setup",creds,{"Origin":"https://other.invalid"})[0],403)
        self.assertEqual(lab.request(a,"/api/auth/setup",creds)[0],200)
        self.assertEqual(lab.request(a,"/api/auth/setup",creds)[0],403)
        self.assertEqual(lab.request(a,"/api/auth/login",dict(creds,password="wrong"))[0],403)
        actor=a.desk.accounts.authenticate("локальный",PASSWORD)
        a.cookie="dispatcher_"+str(a.server_port)+"="+a.desk.accounts.create_session(actor)
        self.assertEqual(lab.request(a,"/api/state")[0],200)
        self.assertEqual(lab.request(a,"/api/users/delete",dict(id=actor["id"]),self.csrf)[0],400)
        rows=lab.request(a,"/api/users")[1]
        self.assertNotIn("verifier",json.dumps(rows))
        self.assertNotIn(PASSWORD,json.dumps(rows))
        self.assertEqual(lab.request(a,"/api/auth/logout",{})[0],200)
        self.assertEqual(lab.request(a,"/api/state")[0],401)

    def test_any_nonempty_password(self):
        a=self.a
        login="simple"
        self.assertEqual(lab.request(a,"/api/auth/setup",dict(login=login,password="1"))[0],200)
        auth=a.desk.accounts
        previous="1"
        for value in ("я","!"," "," первая ", "д"*300, "z"*9000):
            user=auth.authenticate(login,previous)
            auth.admin(user,"password",dict(current=previous,password=value))
            self.assertEqual(lab.request(a,"/api/auth/login",dict(login=login,password=value))[0],200)
            previous=value
        with self.assertRaises(ValueError):
            auth.admin(auth.authenticate(login,previous),"password",dict(current=previous,password=""))

    def test_role_enforcement_and_password(self):
        a=self.a
        auth=a.desk.accounts
        admin=auth.setup("root",PASSWORD)
        auth.admin(admin,"user",dict(login="Viewer",password=PASSWORD,role="viewer"))
        user=auth.authenticate("viewer",PASSWORD)
        a.cookie="dispatcher_"+str(a.server_port)+"="+auth.create_session(user)
        self.assertEqual(lab.request(a,"/api/state")[0],200)
        for path in ("nodes/save","nodes/recovery","nodes/reconnect","server/login","application/check-updates","users/user",
                     "jobs","mcp/tokens","settings","stop","base-admin"):
            self.assertEqual(lab.request(a,"/api/"+path,{},self.csrf)[0],403,path)
        for path in ("/api/users","/api/mcp","/api/mcp/activity","/api/backups","/nodes/"+"a"*64+"/api/state"):
            self.assertEqual(lab.request(a,path)[0],403,path)
        auth.admin(admin,"user",dict(id=user["id"],login="Viewer",password="new"+PASSWORD,role="operator"))
        self.assertEqual(lab.request(a,"/api/state")[0],401)
        with self.assertRaises(accounts.Denied):
            auth.authenticate("Viewer",PASSWORD)
        operator=auth.authenticate("Viewer","new"+PASSWORD)
        self.assertTrue(accounts.allowed(operator,"POST","/api/jobs"))
        auth.admin(admin,"user",dict(id=user["id"],login="Viewer",enabled=False,role="operator"))
        with self.assertRaises(accounts.Denied):
            auth.authenticate("Viewer","new"+PASSWORD)

    def test_backup_picker_scope(self):
        a = self.a
        auth = a.desk.accounts
        admin = auth.setup("Admin", PASSWORD)
        path = "/api/backups/paths"
        for role in ("viewer", "operator"):
            auth.admin(admin, "user", dict(login=role, password=PASSWORD, role=role))
            user = auth.authenticate(role, PASSWORD)
            a.cookie = f"dispatcher_{a.server_port}=" + auth.create_session(user)
            self.assertEqual(lab.request(a, "/api/paths", {}, self.csrf)[0], 403)
            self.assertEqual(lab.request(a, path, {}, self.csrf)[0], 403 if role == "viewer" else 200)
        root = a.desk.backup_directory()
        sub = root / "База"
        sub.mkdir(parents=True)
        (root / "other.txt").touch()
        (root / "copy.DT").touch()
        status, data = lab.request(a, path, {}, self.csrf)
        self.assertEqual(status, 200)
        self.assertEqual(data["parent"], "")
        self.assertEqual([item["name"] for item in data["entries"]], ["База", "copy.DT"])
        self.assertEqual(lab.request(a, path, dict(path=str(sub)), self.csrf)[1]["parent"], str(root))
        for outside in (root.parent, root / "..", sub / ".." / ".."):
            self.assertEqual(lab.request(a, path, dict(path=str(outside)), self.csrf)[0], 400)
        # A configured directory could have been replaced by a file.
        with a.desk.db() as db:
            db.execute("UPDATE settings SET value=? WHERE key='backup_root'", (str(root / "copy.DT"),))
        self.assertEqual(lab.request(a, path, {}, self.csrf)[0], 400)

    def test_origin_isolated_sync_and_revocation(self):
        self.t.setUp()
        a,b=self.t.a,self.t.b
        managed=b.desk.accounts
        source=a.desk.accounts
        admin=source.authenticate("Admin",PASSWORD)
        self.t.link(b)
        self.assertFalse(managed.sources())
        _,link=self.t.manage(a,b)
        peer=a.desk.nodes.id
        def rows():
            return lab.request(b,"/api/users")[1]["imported"]
        lab.until(lambda:len(rows())==1)
        self.assertEqual(rows()[0]["login"],"Admin")
        actor=managed.remote_login(peer,"Admin",PASSWORD)
        self.assertFalse(actor["admin"])
        self.assertNotIn("links",actor["rights"])
        self.assertNotIn("remote",actor["rights"])
        session=managed.create_session(actor)
        self.assertEqual(managed.resolve(session)["peer"],peer)
        source.admin(admin,"role",dict(name="Поддержка",rights=["remote","jobs"]))
        role=next(r for r in lab.request(a,"/api/users")[1]["roles"] if r["name"]=="Поддержка")
        source.admin(admin,"user",dict(login="Support",password=PASSWORD,role=role["id"]))
        lab.until(lambda:len(rows())==2)
        member=managed.remote_login(peer,"Support",PASSWORD)
        self.assertEqual(set(member["rights"]),{"jobs","read"})
        limited={"Cookie":"dispatcher_"+str(a.server_port)+"="+source.create_session(source.authenticate("Support",PASSWORD))}
        self.assertEqual(lab.request(a,self.t.prefix+"/api/state",headers=limited)[0],200)
        self.assertEqual(lab.request(a,self.t.prefix+"/api/server/login",{},limited)[0],403)
        for path,data in (("jobs",dict(action="backup")),("jobs/batch",dict(action="restore")),
                          ("jobs",dict(action="  export_cf "))):
            self.assertEqual(lab.request(a,"/api/"+path,data,{**limited,"X-CSRF":a.desk.token})[0],403)
        source.admin(admin,"user",dict(id=member["id"],login="Support",password="new"+PASSWORD,role=role["id"]))
        with self.assertRaises(accounts.Denied):
            managed.remote_login(peer,"Support",PASSWORD)
        changed=managed.remote_login(peer,"Support","new"+PASSWORD)
        other=managed.create_session(changed)
        source.admin(admin,"role",dict(id=role["id"],name="Поддержка",rights=["remote"]))
        lab.until(lambda:managed.resolve(other) is None)
        large="Ж"*5200
        source.admin(admin,"user",dict(id=member["id"],login="Support",password=large,role=role["id"]))
        self.assertEqual(managed.remote_login(peer,"Support",large)["id"],member["id"])
        source.admin(admin,"delete",dict(id=member["id"]))
        lab.until(lambda:len(rows())==1)
        # A transport failure must drop imported identities even before a
        # subsequent handshake can deliver a revocation notice.
        self.t.action(a,"save",dict(self.t.settings,enabled=False))
        lab.until(lambda:not rows())
        self.assertIsNone(managed.resolve(session))
        self.t.action(a,"save",self.t.settings)
        lab.until(lambda:len(rows())==1)
        self.t.action(b,"end",link)
        self.assertEqual(rows(),[])
        self.assertIsNone(managed.resolve(session))
        self.assertTrue(managed.authenticate("Admin",PASSWORD)["admin"])
        with self.assertRaises(accounts.Denied):
            managed.remote_login(peer,"Admin",PASSWORD)
