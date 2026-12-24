"""Exercise actual MCP permissions, worker, project copies and 1C container files."""
import hashlib
import json
import os
from pathlib import Path
import shutil
import tempfile
import unittest
from unittest.mock import patch
import zlib

from app import Desk
import mcp_access
import mcp_server
import mcp_v8unpack


class OfflineTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.desk = Desk(Path(temp.name) / "data")
        self.addCleanup(self.desk.os_management.close)
        (self.desk.root / "mcp-os.json").write_text(json.dumps({"profiles": {
            "test": {"roots": {"work": {"rights": ["read", "write"]}, "ref": {"rights": ["read"]}}}
        }}))
        self.access = self.issue("v8unpack.read", "v8unpack.write")
        self.root = self.desk.os_management.files.root(self.desk.os_management.policy(self.access), "work", "write")
        self.src = self.root / "дерево"
        (self.src / "module").mkdir(parents=True)
        (self.src / "module" / "text").write_bytes("Процедура Тест()".encode())
        (self.src / "version").write_bytes(b"{{216,0,{80315,0}}}")
        (self.src / "empty").touch()

    def issue(self, *permissions):
        issued = self.desk.post("/api/mcp/tokens", dict(owner="test", os_profile="test",
                                permissions={"windows": list(permissions)}))
        with self.desk.db() as db:
            return mcp_access.lookup(db, mcp_access.token_digest(issued["token"]))

    def rpc(self, action=None, access=None, error=False, **args):
        method = "tools/call" if action else "tools/list"
        params = dict(name="v8unpack_" + action, arguments=args) if action else {}
        _, response = mcp_server.dispatch(self.desk, {"MCP-Protocol-Version": "2025-11-25"},
                                          dict(jsonrpc="2.0", id=1, method=method, params=params),
                                          access or self.access)
        result = response["result"]
        self.assertEqual(bool(result.get("isError")), error, result)
        if not action:
            return {t["name"]: t for t in result["tools"]}
        return result["content"][0]["text"] if error else result["structuredContent"]

    def convert(self, action, path, destination, **kwargs):
        result = self.rpc(action, root="work", path=path, destination=destination, wait=20, confirm=True, **kwargs)
        if not kwargs.get("error"):
            self.assertEqual(result["state"], "completed", result)
        return result

    def test_scoped_tools_and_validation(self):
        self.assertEqual(set(self.rpc()), set(mcp_v8unpack.SPECS))
        self.assertIn("work", self.rpc("info")["roots"])
        reader = self.issue("v8unpack.read")
        self.assertEqual(set(self.rpc(access=reader)), {"v8unpack_list", "v8unpack_info"})
        self.assertFalse(set(self.rpc(access=self.issue("files.read", "files.write"))) & mcp_v8unpack.SPECS.keys())
        self.rpc("pack", access=reader, error=True)
        self.rpc("pack", root="ref", path="test", destination="out", confirm=True, error=True)
        self.rpc("build", root="work", path="дерево", destination="out", confirm=False, error=True)
        for name in ("../out", "D:/a", "CON", "a:stream", "дерево/out"):
            self.convert("build", "дерево", name, error=True)
        self.convert("parse", "дерево/version", "out", blocks=["../escape"], error=True)
        self.convert("batch", "дерево", "out", steps=[dict(action="unknown", path="x", destination="y")], error=True)
        self.assertFalse((self.root / "out").exists())

    def test_containers(self):
        for bits in (32, 64):
            tag = str(bits)
            if bits == 64:
                (self.src / "version").write_bytes(b"{{216,0,{80316,0}}}")
            result = self.convert("build", "дерево", tag)
            self.assertEqual(result["sha256"], hashlib.sha256((self.root / tag).read_bytes()).hexdigest())
            listed = self.rpc("list", root="work", path=tag, limit=1)
            self.assertEqual((listed["total"], listed["bits"], listed["next_offset"]), (3, bits, 1))
            self.convert("unpack", tag, tag+"raw")
            self.convert("pack", tag+"raw", tag+"packed")
            self.convert("parse", tag+"packed", tag+"tree")
            for file in ("module/text", "empty", "version"):
                self.assertEqual((self.src / file).read_bytes(), (self.root / (tag+"tree") / file).read_bytes())
            self.convert("unpack", tag, tag+"one", blocks=["version"])
            self.assertEqual(sorted(p.name for p in (self.root / (tag+"one")).iterdir()), ["version.data", "version.header"])
        self.convert("build", "дерево", "plain", no_pack=True)
        self.convert("parse", "plain", "selection", blocks=["version"])
        self.assertEqual((self.root / "selection/version").read_bytes(), (self.src / "version").read_bytes())
        self.assertFalse((self.root / "selection/module").exists())

    def test_batch_and_protected_inputs(self):
        steps = [dict(action="deflate", path="version", destination="data"),
                 dict(action="inflate", path="data", destination="again")]
        self.convert("batch", "дерево", "project", steps=steps)
        original = (self.src / "version").read_bytes()
        self.assertEqual(zlib.decompress((self.root / "project/data").read_bytes(), -15), original)
        self.assertEqual((self.root / "project/again").read_bytes(), original)
        self.convert("deflate", "дерево/version", "project/data", error=True)
        self.convert("inflate", "дерево/version", "bad", error=True)
        steps[1]["path"] = "missing"
        self.convert("batch", "дерево", "incomplete", steps=steps, error=True)
        self.assertFalse((self.src / "data").exists())
        self.assertFalse((self.root / "incomplete").exists())
        self.assertFalse(any(self.desk.os_management.files.staging().iterdir()))

    def test_listfile(self):
        manifest = self.src / "commands.txt"
        manifest.write_text("-D;version;file.data\n-I;file.data;version2", encoding="utf-8")
        self.convert("listfile", "дерево", "job", manifest=manifest.name)
        self.assertEqual((self.root / "job/version2").read_bytes(), (self.src / "version").read_bytes())
        manifest.write_text("version;../outside", encoding="utf-8")
        self.convert("listfile", "дерево", "bad", manifest=manifest.name, operation="deflate", error=True)

    def test_index_cannot_read_outside_project(self):
        private = self.root / "private.json"
        private.write_text('{"outside":"secret"}')
        (self.src / "index.json").write_text(json.dumps({"index.json": [str(private)]}))
        message = self.convert("batch", "дерево", "out", steps=[
            dict(action="extract", path="version", destination="src", index="index.json")], error=True)
        self.assertIn("индексный файл", message.lower())
        self.assertNotIn("secret", message)
        self.assertFalse((self.root / "out").exists())

    def test_unsafe_block_and_truncated_stream(self):
        self.convert("build", "дерево", "demo")
        data = (self.root / "demo").read_bytes()
        (self.root / "unsafe").write_bytes(data.replace("version".encode("utf-16-le"), "../file".encode("utf-16-le")))
        (self.root / "broken").write_bytes(data[:55])
        for file in ("unsafe", "broken"):
            self.rpc("list", root="work", path=file, error=True)
            self.convert("parse", file, "out", error=True)
        self.assertFalse((self.root / "out").exists())

    def test_index_and_products(self):
        self.convert("index", "дерево", "idx.json", core="core")
        index = json.loads((self.root / "idx.json").read_text(encoding="utf-8"))
        self.assertEqual(Path(index["module"]["text"]), Path("core/module/text"))
        manifest = {"one": {"src": "module", "index": "one.json"},
                    "two": {"src": "module", "index": "two.json", "disable": True}}
        (self.src / "product.json").write_text(json.dumps(manifest))
        self.convert("products", "дерево", "all", operation="index")
        self.assertTrue((self.root / "all/one.json").exists())
        self.assertFalse((self.root / "all/two.json").exists())
        self.convert("products", "дерево", "specific", operation="index", product="two")
        self.assertTrue((self.root / "specific/two.json").exists())
        manifest["one"]["index"] = "../../unsafe"
        (self.src / "product.json").write_text(json.dumps(manifest))
        self.convert("products", "дерево", "bad", operation="index", error=True)

    def test_owner_stop_and_revoke(self):
        other = self.issue("v8unpack.write")
        def pause(*args, **kwargs):
            mcp_v8unpack.job_control.current.get().requested.wait(5)
            mcp_v8unpack.job_control.check()
        with patch("mcp_v8unpack.snapshot", side_effect=pause):
            job = self.rpc("build", root="work", path="дерево", destination="demo", wait=0, confirm=True)
            self.rpc("status", access=other, id=job["id"], error=True)
            self.rpc("stop", access=other, id=job["id"], confirm=True, error=True)
            self.rpc("stop", id=job["id"], confirm=True)
            self.assertEqual(self.rpc("status", id=job["id"])["state"], "cancelled")
        with patch("mcp_v8unpack.summary") as summary:
            def revoke(path):
                with self.desk.db() as db:
                    mcp_access.revoke(db, self.access["id"])
                return {}
            summary.side_effect = revoke
            self.convert("build", "дерево", "demo", error=True)
            summary.assert_called_once()
        self.assertFalse((self.root / "demo").exists())

    @unittest.skipUnless(os.environ.get("V8UNPACK_FIXTURES"), "Укажите каталог тестовых CF, CFE, EPF, ERF")
    def test_real_files(self):
        folder = Path(os.environ["V8UNPACK_FIXTURES"])
        samples = [f for f in folder.iterdir() if f.suffix.lower() in (".cf", ".cfe", ".epf", ".erf")]
        self.assertTrue(samples)
        for sample in samples:
            with self.subTest(sample=sample.name):
                shutil.copyfile(sample, self.root / sample.name)
                self.assertGreater(self.rpc("list", root="work", path=sample.name)["total"], 0)
                for parse, build in (("parse", "build"), ("extract", "compile"), ("unpack", "pack")):
                    tree = parse + sample.name
                    result = build + sample.name
                    self.convert(parse, sample.name, tree)
                    self.convert(build, tree, result)
                    self.convert(parse, result, tree+"2")
                    for source in (self.root / tree).rglob("*.bsl"):
                        self.assertEqual(source.read_bytes(), (self.root / (tree+"2") / source.relative_to(self.root / tree)).read_bytes())
                if sample.suffix.lower() == ".epf":
                    project = self.root / ("project" + sample.name)
                    project.mkdir()
                    shutil.copyfile(sample, project / "a.epf")
                    (project / "product.json").write_text(json.dumps({"sample": {"src": "src", "bin": "a.epf"}}))
                    self.convert("products", project.name, "src"+sample.name, operation="extract")
                    self.convert("products", "src"+sample.name, "bin"+sample.name, operation="compile")
                    self.convert("batch", "src"+sample.name, "shared"+sample.name, steps=[
                        dict(action="index", path="src", destination="map.json", core="core"),
                        dict(action="extract", path="a.epf", destination="part", index="map.json"),
                        dict(action="compile", path="part", destination="out.epf", index="map.json")])


if __name__ == "__main__":
    unittest.main()
