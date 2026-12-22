"""Cooperative progress on real local files and streaming HTTP requests."""
from http.client import HTTPConnection, IncompleteRead
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from types import SimpleNamespace
import json
import os
import tempfile
import threading
import time
import unittest
from urllib.parse import urlencode

from app import tunnel_listener
from file_operations import Operations
from mcp_tunnel import PanelAccess
import server_files as files
import server_panel


@unittest.skipUnless(os.name == "nt", "Windows")
class FileOperationsTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.ops = Operations()
        self.addCleanup(self.ops.shutdown)
        self.control = SimpleNamespace(request_lock=threading.Lock(), active_posts=0, startup_gate=None)

    def wait(self, condition, timeout=6):
        end = time.monotonic() + timeout
        while not condition():
            if time.monotonic() >= end:
                self.fail("Ожидание состояния операции")
            time.sleep(.01)

    def start_pausing(self, action, path, target=None):
        job = self.ops.add(action, path, target or "")
        advance = job.advance
        def step(amount=0, items=0):
            first = not job.completed and amount
            advance(amount,items)
            if first:
                job.control("pause")
        job.advance = step
        selected = [(path, files.revision(path.stat()), target)]
        self.ops.start(job, lambda: files.run_batch(job, selected, lambda *_:None), self.control)
        self.wait(lambda: job.status=="paused")
        self.assertEqual(self.control.active_posts,1)
        return job

    def test_folder_copy_pause_resume_and_cancel(self):
        source = self.root / "source"
        source.mkdir()
        (source / "empty").mkdir()
        binary = source / "data.bin"
        binary.write_bytes(os.urandom(2*1024**2))
        dest = self.root / "result"
        for command in ("cancel","resume"):
            job = self.start_pausing("copy", source, dest)
            status = job.snapshot()
            self.assertEqual(status["total"],binary.stat().st_size)
            self.assertEqual(status["completed"],512*1024)
            self.assertFalse(dest.exists())
            job.control(command)
            self.wait(lambda: self.control.active_posts == 0)
            self.assertTrue(binary.exists())
            self.assertFalse(list(self.root.glob(".dispatcher-*")))
            if command=="cancel":
                self.assertEqual(job.status,"cancelled")
                self.assertFalse(dest.exists())
            else:
                self.assertEqual(job.status,"done",job.error)
                self.assertTrue((dest/"empty").is_dir())
                self.assertEqual((dest/binary.name).read_bytes(),binary.read_bytes())
                self.assertEqual(job.completed,job.total)

    def test_cancel_recursive_delete_and_skip_new_entries(self):
        folder = self.root/"folder"
        folder.mkdir()
        for i in range(4):
            (folder/str(i)).touch()
        job = self.start_pausing("delete",folder)
        self.assertEqual((job.completed,job.total,job.unit),(1,5,"items"))
        job.control("cancel")
        self.wait(lambda: job.finished)
        self.assertEqual(job.status,"cancelled")
        self.assertEqual(len(list(folder.iterdir())),3)
        job = self.start_pausing("delete",folder)
        (folder/"added").touch()
        job.control("resume")
        self.wait(lambda: job.finished)
        self.assertEqual(job.status,"failed")
        self.assertTrue((folder/"added").exists())

    def test_upload_offset_cancel_and_shutdown(self):
        panel = server_panel.Panel(self.root)
        self.addCleanup(panel.reap, True)
        target = self.root / "old"
        target.write_bytes(b"old")
        data = dict(action="upload", items=[dict(path=str(target),size=10,revision=files.revision(target.stat()))])
        result = server_panel.start_operation(panel,self.control,data,lambda:None)
        job = panel.operations.get(result["id"])
        job.feed(0,b"start")
        self.wait(lambda: job.completed==5)
        with self.assertRaises(ValueError):
            job.feed(0,b"dup")
        job.control("pause")
        self.wait(lambda: job.status=="paused")
        panel.reap(shutdown=True)
        self.wait(lambda: self.control.active_posts==0)
        self.assertEqual(job.status,"cancelled")
        self.assertEqual(target.read_bytes(),b"old")
        self.assertFalse(list(self.root.glob(".dispatcher-*")))

    def test_download_pause_resume_and_cancel(self):
        panel=server_panel.Panel(self.root)
        self.addCleanup(panel.reap,True)
        path=self.root/"data.bin"
        path.write_bytes(os.urandom(12*1024**2))
        form=urlencode(dict(path=str(path),revision=files.revision(path.stat()),csrf="test"))
        self.control.desk=SimpleNamespace(server_panel=panel,token="test",stopping=threading.Event())
        with tunnel_listener(self.control,None,PanelAccess("localhost",None)) as address:
            for command in ("resume","cancel"):
                conn=HTTPConnection(*address,timeout=10)
                self.addCleanup(conn.close)
                conn.request("POST","/api/server/download",form,{"Content-Type":"application/x-www-form-urlencoded"})
                response=conn.getresponse()
                self.assertEqual(response.status,200)
                job=panel.operations.get(panel.operations.snapshots()[0]["id"])
                job.control("pause")
                with ThreadPoolExecutor(1) as pool:
                    read = pool.submit(response.read)
                    self.wait(lambda: job.status=="paused")
                    job.control(command)
                    if command=="resume":
                        self.assertEqual(read.result(8),path.read_bytes())
                        self.wait(lambda: job.status=="done")
                    else:
                        with self.assertRaises((IncompleteRead,ConnectionError)):
                            read.result(8)
                        self.wait(lambda: job.status=="cancelled")
                conn.close()

