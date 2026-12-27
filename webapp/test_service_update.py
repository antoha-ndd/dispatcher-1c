"""Use isolated profiles and processes. Never control the installed service or tasks."""
from contextlib import ExitStack
import hashlib
import io
import json
import os
from pathlib import Path
import subprocess
import tempfile
import threading
import unittest
from unittest.mock import patch
from urllib.request import Request, urlopen
from urllib.error import HTTPError

import app
import build_release
import release_update as updater


class ServiceUpdateTests(unittest.TestCase):
    def setUp(self):
        stack=ExitStack()
        self.addCleanup(stack.close)
        self.home=Path(stack.enter_context(tempfile.TemporaryDirectory()))
        stack.enter_context(patch.dict(os.environ,ProgramData=str(self.home),ProgramFiles=str(self.home)))
        self.root=self.home/"Dispatcher1C-Service"
        self.root.mkdir()
        self.identifier="a"*32
        self.folder=updater.msi_folder(self.identifier)
        self.version="9.0.0"
        name=updater.package_name(self.version,True)
        self.data=b"fixture"
        self.release=dict(version=self.version,available=True,current=app.VERSION,link=updater.RELEASES,
                          archive=updater.RELEASES+"/download/v9.0.0/"+name,checksum=None,size=len(self.data),
                          digest="sha256:"+hashlib.sha256(self.data).hexdigest())

    def test_prepare_only_verified_msi(self):
        (self.home/"Dispatcher1C.exe").write_bytes(b"fixture launcher")
        updater.write_update_json(self.root/"service-update-request.json",dict(id=self.identifier,version=self.version))
        with patch.object(updater,"__file__",str(self.home/"release_update.py")), \
             patch.object(updater,"latest",return_value=self.release), \
             patch.object(updater,"open_url",return_value=io.BytesIO(self.data)), \
             patch.object(updater.subprocess,"Popen") as start:
            updater.prepare_service_update()
            self.assertEqual((self.folder/"release.msi").read_bytes(),self.data)
            self.assertEqual(start.call_args.args[0],[self.folder/"DispatcherUpdate.exe","--apply-msi","--quiet"])
            self.assertEqual(json.loads((self.folder/"prepared.json").read_bytes()),dict(version=self.version))

    def test_reject_wrong_checksum_repository_or_version(self):
        for i,changes in enumerate([dict(digest="sha256:"+"0"*64),dict(archive=updater.RELEASES+"/other"),
                                    dict(version="9.0.1"),dict(available=False)]):
            identifier=str(i)*32
            updater.write_update_json(self.root/"service-update-request.json",dict(id=identifier,version=self.version))
            with patch.object(updater,"latest",return_value=self.release|changes), \
                 patch.object(updater,"open_url",return_value=io.BytesIO(self.data)), \
                 patch.object(updater.subprocess,"Popen") as start:
                with self.assertRaises(ValueError):
                    updater.prepare_service_update()
                start.assert_not_called()
                self.assertFalse((updater.msi_folder(identifier)/"release.msi").exists())
        with self.assertRaises(ValueError):
            updater.msi_folder("../other")

    def test_service_api_checks_busy_and_waits_for_acceptance(self):
        with patch("engine.discover",return_value=[]):
            desk=app.Desk(self.root)
        desk.service_mode=True
        with app.LocalServer(("127.0.0.1",0),app.Handler) as server:
            server.desk=desk
            server.request_lock=threading.Lock()
            server.active_posts=0
            server.hosts={f"127.0.0.1:{server.server_port}"}
            origin="http://127.0.0.1:"+str(server.server_port)
            import test_panel_login
            cookie=test_panel_login.cookie(desk,server.server_port)
            def post(action,**values):
                request=Request(origin+"/api/application/"+action,json.dumps(values).encode(),
                                {"Content-Type":"application/json","Cookie":cookie,"X-CSRF":desk.token,"Origin":origin})
                with urlopen(request,timeout=10) as response:
                    return json.load(response)
            def prepare(root,identifier,version):
                folder=updater.msi_folder(identifier)
                folder.mkdir()
                (folder/"prepared.json").touch()
                (folder/"release.msi").touch()
            worker=threading.Thread(target=server.serve_forever,daemon=True)
            worker.start()
            try:
                with patch.object(updater,"portable",return_value=True), \
                     patch.object(updater,"latest",return_value=self.release) as latest, \
                     patch.object(updater,"prepare_msi",side_effect=prepare):
                    status=post("check-updates")
                    self.assertTrue(status["installable"] and status["service"])
                    latest.assert_called_once_with(app.VERSION,msi=True)
                    staged=post("stage-update",confirm=True,version=status["version"])
                    identifier=staged["id"]
                    folder=updater.msi_folder(identifier)
                    stage=self.root/"application-updates"/identifier
                    with patch("application_schedule.busy",return_value=True), self.assertRaises(HTTPError):
                        post("install-update",confirm=True,id=identifier)
                    self.assertFalse((stage/"install").exists())
                    self.assertFalse(desk.stopping.is_set())
                    (folder/"accepted").touch()
                    result=post("install-update",confirm=True,id=identifier)
                    self.assertTrue(result["msi"] and desk.stopping.is_set())
                    self.assertTrue((stage/"install").exists())
                    (folder/"result.txt").write_text("OK")
                    self.assertEqual(updater.update_report(self.root,identifier)["version"],self.version)
                    (folder/"result.txt").write_text("failed")
                    self.assertEqual(updater.update_report(self.root,identifier)["error"],"failed")
            finally:
                server.shutdown()
                worker.join(5)

    @unittest.skipUnless(os.name=="nt","Windows processes")
    def test_hung_worker_and_host_only(self):
        # A fake host launches two sleeping children. Only one has service arguments.
        source=self.home/"Fixture.cs"
        source.write_text(r'''
using System;
using System.Diagnostics;
using System.IO;
using System.Threading;
class Fixture {
    static int Main(string[] args) {
        string folder=Launcher.Folder;
        string python=Path.Combine(folder,"runtime","pythonw.exe");
        if (args.Length != 0) {
            if (args[0]=="host") {
                string script="-B "+Launcher.Quote(Path.Combine(folder,"app.py"));
                var worker=Launcher.Start(python,script+" --service-stop-file test",folder);
                var other=Launcher.Start(python,script,folder);
                File.WriteAllText("ids",worker.Id+" "+other.Id);
            }
            Thread.Sleep(15000);
            return 0;
        }
        try {
            Directory.CreateDirectory(Path.GetDirectoryName(python));
            File.Copy(Path.Combine(folder,"Dispatcher1C.exe"),python);
            using (var host=Launcher.Start(Path.Combine(folder,"Dispatcher1C.exe"),"host",folder))
            try {
                for(int i=0;i<100 && !File.Exists("ids");i++) Thread.Sleep(30);
                Thread.Sleep(100);
                var ids=File.ReadAllText("ids").Split(' ');
                using (var worker=Process.GetProcessById(int.Parse(ids[0])))
                using (var other=Process.GetProcessById(int.Parse(ids[1])))
                try {
                    try {
                        DispatcherUpdate.KillHungService(delegate {return 0;},host.Id,folder);
                        return 2;
                    } catch (InvalidOperationException) {}
                    DispatcherUpdate.KillHungService(delegate {return host.Id;},host.Id,folder);
                    return host.HasExited && worker.HasExited && !other.HasExited ? 0 : 1;
                } finally {
                    if (!worker.HasExited) worker.Kill();
                    if (!other.HasExited) other.Kill();
                    other.WaitForExit(3000);
                }
            } finally { if (!host.HasExited) host.Kill(); }
        } catch (Exception e) { File.WriteAllText("failure",e.ToString()); return 3; }
    }
}
''',encoding="utf-8")
        host=self.home/"Dispatcher1C.exe"
        build_release.compile_windows(host,"/main:Fixture",source)
        run=subprocess.run([host],cwd=self.home,timeout=15,creationflags=subprocess.CREATE_NO_WINDOW)
        error=self.home/"failure"
        self.assertEqual(run.returncode,0,error.read_text() if error.exists() else "")
