"""Opt-in real WebDAV transport test with two local rclone processes and an isolated config."""
import os
from pathlib import Path
import shutil
import socket
import subprocess
import tempfile
import time
import unittest
from unittest.mock import patch
from urllib.request import urlopen

import engine


@unittest.skipUnless(os.environ.get("DISPATCHER_TEST_WEBDAV")=="1","set DISPATCHER_TEST_WEBDAV=1 to run local WebDAV")
class WebDAVIntegration(unittest.TestCase):
    def test_delivery_matches_original_on_webdav_server(self):
        binary=shutil.which("rclone") or str(Path(os.environ["LOCALAPPDATA"])/"Dispatcher1C/tools/rclone.exe")
        self.assertTrue(Path(binary).is_file(),"Установите rclone через cloud-config.cmd")
        with tempfile.TemporaryDirectory() as temp:
            root=Path(temp)
            remote=root/"remote"
            remote.mkdir()
            source=root/"backup.zip"
            source.write_bytes(os.urandom(200_000))
            with socket.socket() as sock:
                sock.bind(("127.0.0.1",0))
                port=sock.getsockname()[1]
            url=f"http://127.0.0.1:{port}/"
            config=root/"rclone.conf"
            config.write_text(f"[acceptance]\ntype = webdav\nurl = {url}\nvendor = other\n",encoding="utf-8")
            with patch.dict(os.environ,{"RCLONE_CONFIG":str(config)}):
                proc=subprocess.Popen([binary,"serve","webdav",str(remote),"--addr",f"127.0.0.1:{port}"],
                                      creationflags=subprocess.CREATE_NO_WINDOW,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
                try:
                    for _ in range(60):
                        if proc.poll() is not None:
                            self.fail("rclone serve webdav stopped")
                        try:
                            with urlopen(url,timeout=1):
                                break
                        except OSError:
                            time.sleep(.1)
                    job="testjob"
                    engine.deliver(source,"rclone:acceptance:archives",job)
                    stored=remote/"archives"/"testjob-backup.zip"
                    self.assertEqual(engine.sha(source),engine.sha(stored))
                    engine.deliver(source,"rclone:acceptance:archives",job)
                    self.assertEqual([stored],list(stored.parent.iterdir()))
                finally:
                    proc.terminate()
                    proc.wait(timeout=20)
