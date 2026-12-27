"""Checks around node version convergence without invoking an installer."""
import json
from pathlib import Path
from types import SimpleNamespace
import tempfile
import threading
import unittest
from unittest.mock import patch
import zipfile

import node_updates as updates
import node_rpc


class UpdateTests(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root=Path(tmp.name)
        self.app=self.root/"app"
        paths=["app.py","version.py","static/app.js","runtime/python.exe",
               "runtime/pythonw.exe","Dispatcher1C.exe","release_update.py"]
        self.version="8.0.0"
        for name in paths:
            p=self.app/name
            p.parent.mkdir(parents=True,exist_ok=True)
            p.write_text(f'VERSION = "{self.version}"\n',encoding="utf-8")
        manifest=dict(version=self.version,files={n:updates.digest(self.app/n) for n in paths})
        (self.app/"release-manifest.json").write_text(json.dumps(manifest),encoding="utf-8")
        (self.app/"desk.sqlite3").write_text("private",encoding="utf-8")

    def test_release_only(self):
        target=self.root/"files.zip"
        updates.package(self.app,target,self.version)
        with zipfile.ZipFile(target) as z:
            self.assertNotIn("desk.sqlite3",z.namelist())
            self.assertIn("release-manifest.json",z.namelist())
        with self.assertRaises(ValueError):
            updates.manifest(self.app,"7.0.0")
        (self.app/"app.py").write_bytes(b"edited")
        with self.assertRaises(ValueError):
            updates.manifest(self.app,self.version)

    def test_acceptance(self):
        self.assertFalse(updates.needs_update("1.6.57","1.6.57"))
        self.assertFalse(updates.needs_update("1.6.57","1.7.1"))
        self.assertTrue(updates.needs_update("1.10.0","1.9.9"))
        peer=dict(version=self.version)
        desk=SimpleNamespace(nodes=SimpleNamespace(peers={"a":peer}),root=self.root,service_mode=False)
        control=SimpleNamespace(desk=desk,request_lock=threading.Lock())
        result=[]
        sock=SimpleNamespace(send=lambda packet:result.append(node_rpc.unpack(packet)[0]))
        active=True
        receiver=updates.Receiver(sock,control,"a",lambda:active)
        self.addCleanup(receiver.close)
        with patch.object(updates,"APP",self.app),patch.object(updates,"VERSION","1.6.57"):
            receiver.ensure(self.version)
            with self.assertRaises(ValueError):
                receiver.ensure("8.0.1")
            peer["auto_update"]=False
            with self.assertRaises(ValueError):
                receiver.ensure(self.version)
            peer["auto_update"]=True
            active=False
            with self.assertRaises(ValueError):
                receiver.ensure(self.version)
            active=True
            with patch.object(updates.application_schedule,"busy",return_value=True):
                with self.assertRaisesRegex(ValueError,"занят"):
                    receiver.check_idle(None)
            from contextlib import nullcontext
            desk.db=nullcontext
            with patch.object(updates.application_schedule,"busy",return_value=False):
                def send(op,body=b"",**args):
                    receiver.receive(dict(id="0"*32,version=self.version,operation=op,**args),body)
                    return result[-1]["error"]
                self.assertFalse(send("begin",size=3,sha="0"*64))
                self.assertTrue(send("block",b"abc",offset=1))
                self.assertIsNone(receiver.archive)
                self.assertFalse(send("begin",size=3,sha="0"*64))
                self.assertFalse(send("block",b"abc",offset=0))
                self.assertIn("SHA-256",send("finish"))
                self.assertIsNone(receiver.archive)
                self.assertFalse(receiver.installing)
