"""Run explicitly with a ZIP. A and B have separate app trees, profiles and dynamic ports."""
import http.client
import json
from pathlib import Path
import secrets
import socket
import subprocess
import sys
import tempfile
import time
import zipfile
from version import VERSION


def port():
    with socket.socket() as sock:
        sock.bind(("127.0.0.1",0))
        return sock.getsockname()[1]


def wait(probe,timeout=60):
    deadline=time.monotonic()+timeout
    while time.monotonic()<deadline:
        try:
            if probe():
                return
        except (ConnectionError,TimeoutError,http.client.RemoteDisconnected):
            pass
        time.sleep(.25)
    raise RuntimeError(f"timeout at {probe.__code__.co_firstlineno}")


class Instance:
    def __init__(self,root,name,archive,older=False):
        self.home=root/name
        self.data=root/("data-"+name)
        archive.extractall(self.home)
        if older:
            # Exercise version comparison and a real installation on a compatible
            # test peer without claiming compatibility with the old protocol.
            (self.home/"version.py").write_text('VERSION = "1.5.99"\n',encoding="utf-8")
        self.name=name
        self.port=port()
        self.creds=dict(login="admin",password=secrets.token_urlsafe(24))
        self.cookie=self.csrf=""
        self.proc=None

    def http(self,path,data=None,status=200,*,csrf=None):
        c=http.client.HTTPConnection("127.0.0.1",self.port,timeout=25)
        try:
            c.request("GET" if data is None else "POST",path,None if data is None else json.dumps(data).encode(),
                      {"Content-Type":"application/json","X-CSRF":csrf or self.csrf,"Cookie":self.cookie})
            r=c.getresponse()
            body=r.read()
            if r.getheader("Set-Cookie"):
                self.cookie=r.getheader("Set-Cookie").split(";")[0]
            assert r.status==status,(path,r.status,status,body[:180])
            return json.loads(body) if body else {}
        finally:
            c.close()

    def start(self,legacy=False):
        self.legacy=legacy
        self.proc=subprocess.Popen([self.home/"runtime/python.exe","-B","-X","utf8","app.py","--data",self.data,
                                    "--port",str(self.port)],cwd=self.home,creationflags=subprocess.CREATE_NO_WINDOW,
                                   stdout=subprocess.DEVNULL)
        wait(lambda:self.http("/api/health")["application"]=="dispatcher-1c")
        if not legacy:
            self.http("/api/state",status=401)
            self.http("/api/auth/setup",self.creds)
        self.csrf=self.http("/api/state")["token"]
        self.id=self.http("/api/nodes")["id"]
        print("Up",self.name,self.proc.pid,self.port,self.http("/api/health")["version"],flush=True)

    def close(self):
        if not self.proc:
            return
        try:
            if not self.legacy and not self.http("/api/auth")["user"]:
                self.http("/api/auth/login",self.creds)
                self.csrf=self.http("/api/state")["token"]
            self.http("/api/stop",{"confirm":True})
            wait(lambda: not self.listening(),30)
            time.sleep(.8)
        except ConnectionError:
            pass
        finally:
            if self.proc.poll() is None:
                self.proc.wait(15)

    def listening(self):
        with socket.socket() as s:
            return s.connect_ex(("127.0.0.1",self.port))==0

    def row(self):
        return next(iter(self.http("/api/nodes")["peers"]),{})

    def action(self,cmd,data=None):
        return self.http("/api/nodes/"+cmd,self.row() if data is None else data)


def verify(a,b):
    a.start()
    b.start()
    tls=port()
    a.action("save",dict(name=a.name,address="127.0.0.1",port=tls,enabled=True))
    b.action("join",dict(host="127.0.0.1",port=tls))
    assert a.row()["code"]==b.row()["code"]
    a.action("accept")
    wait(lambda:b.row().get("state")=="linked" and a.row()["online"])
    a.action("auto-update",dict(a.row(),enabled=False))
    a.action("request")
    wait(lambda:b.row().get("incoming"))
    b.action("allow")
    wait(lambda:a.row().get("managing") and a.row()["online"])
    wait(lambda:len(b.http("/api/users")["imported"])==1)
    assert b.http("/api/health")["version"]=="1.5.99"
    print("PASS pair, control, directory, automatic update disabled",flush=True)
    a.action("auto-update",dict(a.row(),enabled=True))
    def restarting():
        row=a.row()
        msg=row["update_note"]
        if msg!=getattr(restarting,"last",None):
            print(msg,flush=True)
            restarting.last=msg
        return b.proc.poll() is not None
    wait(restarting,140)
    wait(lambda:b.http("/api/health")["version"]==VERSION,180)
    wait(lambda:a.row().get("version")==VERSION and a.row().get("online"),90)
    b.http("/api/auth/login",b.creds)
    b.csrf=b.http("/api/state")["token"]
    assert b.http("/api/nodes")["id"]==b.id
    assert a.http("/nodes/"+b.id+"/api/state")["token"]==b.csrf
    b.http("/api/auth/login",dict(a.creds,peer=a.id))
    assert b.http("/api/state")["user"]["peer"]==a.id
    b.http("/api/users",status=403)
    a.action("end")
    wait(lambda:not b.http("/api/auth")["user"])
    b.http("/api/state",status=401)
    b.http("/api/auth/login",b.creds)
    assert not b.http("/api/users")["imported"]
    print("PASS install, restart, original identity, remote login, revocation and cleanup",flush=True)


def migrate(root,old,new):
    a=Instance(root,"old-a",old)
    b=Instance(root,"old-b",old)
    try:
        a.start(legacy=True)
        b.start(legacy=True)
        tls=port()
        a.action("save",dict(name=a.name,address="127.0.0.1",port=tls,enabled=True))
        b.action("join",dict(host="127.0.0.1",port=tls))
        assert a.row()["code"]==b.row()["code"]
        a.action("accept")
        wait(lambda:b.row().get("state")=="linked" and a.row()["online"])
        a.action("request")
        wait(lambda:b.row().get("incoming"))
        b.action("allow")
        wait(lambda:a.row().get("managing") and a.row()["online"])
        prefix="/nodes/"+b.id
        remote=a.http(prefix+"/api/mcp/tokens",dict(owner="pair",super_access=True),csrf=b.csrf)
        local=b.http("/api/mcp/tokens",dict(owner="local",super_access=True))
        original=a.id,b.id
        for instance in (a,b):
            instance.close()
            instance.proc=None
            instance.home=root/("new-"+instance.name)
            new.extractall(instance.home)
            instance.start()
            wait(lambda:instance.row().get("online"))
            assert instance.row()["state"]=="linked"
            assert not instance.row()["managing"] and not instance.row()["managed"]
            assert not instance.http("/api/users")["imported"]
            if instance is a:
                a.http("/api/nodes/request",a.row(),400)
                print("PASS mixed versions refuse control",flush=True)
        assert original==(a.id,b.id)
        import sqlite3
        with sqlite3.connect(b.data/"desk.sqlite3") as db:
            def revoked(token):
                return db.execute("SELECT revoked FROM mcp_tokens WHERE id=?",(token["id"],)).fetchone()[0]
            assert revoked(remote) and not revoked(local)
        db.close()
        a.action("request")
        wait(lambda:b.row().get("incoming"))
        b.action("allow")
        wait(lambda:a.row().get("managing") and a.row()["online"])
        wait(lambda:len(b.http("/api/users")["imported"])==1)
        assert a.http(prefix+"/api/state")["token"]==b.csrf
        print("PASS 1.6.56 profiles, local token, new consent, remote token revoked",flush=True)
    finally:
        try:
            a.close()
        finally:
            b.close()


if __name__=="__main__":
    if len(sys.argv)>2:
        with tempfile.TemporaryDirectory(prefix="dispatcher-migrate-") as temp:
            with zipfile.ZipFile(sys.argv[2]) as old,zipfile.ZipFile(sys.argv[1]) as new:
                migrate(Path(temp),old,new)
        sys.exit(0)
    with tempfile.TemporaryDirectory(prefix="dispatcher-fleet-") as temp,zipfile.ZipFile(sys.argv[1]) as archive:
        a=Instance(Path(temp),"A",archive)
        b=Instance(Path(temp),"B",archive,older=True)
        try:
            verify(a,b)
        finally:
            try:
                a.close()
            finally:
                b.close()
    print("PASS isolated profiles removed")
