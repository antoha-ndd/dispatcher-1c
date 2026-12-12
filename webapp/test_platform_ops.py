import io
from pathlib import Path
import shutil
import subprocess
import tarfile
import tempfile
import unittest
from unittest.mock import patch
from urllib.error import HTTPError
import urllib.request
import zipfile

from app import Desk
import platform_ops


VERSION = "8.3.27.2074"
FRESH_EXE = b"MZ" + b"\x00" * 100


def installer_zip(root="", prefix=b""):
    buffer = io.BytesIO(prefix)
    if prefix:
        buffer.seek(0, io.SEEK_END)
    with zipfile.ZipFile(buffer, "w") as archive:
        archive.writestr(root + "setup.exe", FRESH_EXE)
        archive.writestr(root + "Thin client.msi", platform_ops.thin_archives.MSI_SIGNATURE)
    return buffer.getvalue()


class DownloadResponse(io.BytesIO):
    def __init__(self, content, status=200, **headers):
        super().__init__(content)
        self.status = status
        self.headers = headers


class ThinClientTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.data = Path(directory.name) / "dispatcher"
        self.desk = Desk(self.data)
        self.root = platform_ops.thin_client_root(self.desk.root)

    def test_catalog_lists_ten_newest_reachable_versions(self):
        source = "https://community.chocolatey.org/packages/1cfresh-client"
        html = "".join(f'<a href="/packages/1cfresh-client/8.5.1.{n}">v</a>' for n in range(1, 13))
        with patch("platform_ops.urllib.request.urlopen", return_value=DownloadResponse(html.encode())):
            candidates = platform_ops.index_candidates(source)
        def probe(item):
            key, url = item
            return key, None if key[0].endswith(".12") else url
        with patch("platform_ops.index_candidates", return_value=candidates), patch(
                "platform_ops.available_client", side_effect=probe), patch.object(
                platform_ops, "_catalog_time", 0), patch.object(platform_ops, "_catalog_result", {}):
            rows = platform_ops.thin_catalog()["versions"]
        self.assertEqual([r["version"] for r in rows], [f"8.5.1.{n}" for n in range(11, 1, -1)])
        self.assertEqual(set(rows[0]["downloads"]), {"x64", "x86"})

    def test_exact_fresh_version_is_stored_and_reused_after_restart(self):
        payload = dict(version=VERSION, architecture="x64")
        distribution = installer_zip("setuptc64/", prefix=FRESH_EXE)
        with patch("platform_ops.urllib.request.build_opener") as opener:
            opener.return_value.open.return_value = DownloadResponse(
                distribution, **{"Content-Length": str(len(distribution)), "Content-Type": "application/octet-stream"},
            )
            result = self.desk.post("/api/platform/thin-client/download", payload)
            self.assertFalse(result["cached"])
            request = opener.return_value.open.call_args.args[0]
            self.assertEqual(request.full_url, f"https://1cfresh.com/downloads/platform/setuptc_{VERSION}_x86-64.exe")
            self.assertIsNone(request.get_header("Authorization"))
            self.assertEqual(result["file"], "setuptc64_8_3_27_2074.zip")
            with zipfile.ZipFile(result["path"]) as archive:
                self.assertEqual(archive.namelist(), ["setup.exe", "Thin client.msi"])
                self.assertEqual(archive.read("setup.exe"), FRESH_EXE)
            self.assertEqual(Path(result["path"]).parent, self.root / VERSION / "x64")
            restarted = Desk(self.data)
            cached = restarted.post("/api/platform/thin-client/download", payload)
            self.assertTrue(cached["cached"])
            self.assertEqual(cached["path"], result["path"])
            opener.return_value.open.assert_called_once()
        self.assertEqual(platform_ops.thin_clients(self.root)[0]["version"], VERSION)

    def test_import_keeps_architectures_separate_and_recovers_if_file_removed(self):
        for prefix, architecture in (("setuptc", "x86"), ("setuptc64", "x64")):
            source = self.data / f"{prefix}_8_3_27_2074.zip"
            with zipfile.ZipFile(source, "w") as archive:
                archive.writestr("setup.exe", FRESH_EXE)
            result = self.desk.post("/api/platform/thin-client/import", dict(path=str(source)))
            self.assertEqual(result["architecture"], architecture)
            target = Path(result["path"])
            with zipfile.ZipFile(target) as archive:
                self.assertEqual(archive.read("setup.exe"), FRESH_EXE)
            target.unlink()
            self.assertFalse(self.desk.post("/api/platform/thin-client/import", dict(path=str(source)))["cached"])
        self.assertEqual({row["architecture"] for row in platform_ops.thin_clients(self.root)}, {"x86", "x64"})

    def test_refuses_partial_wrong_type_and_untrusted_downloads(self):
        payload = dict(version=VERSION, architecture="x86")
        route = "/api/platform/thin-client/download"
        direct = "https://dl04.1c.ru/example/setuptc_8_3_27_2074.rar"
        with patch("platform_ops.urllib.request.build_opener") as opener:
            for url in (direct.replace("dl04.1c.ru", "1c.ru.example.org"),
                        direct.replace("setuptc_", "setuptc64_"), direct.replace("2074", "1709")):
                with self.assertRaises(ValueError):
                    self.desk.post(route, {**payload, "url": url})
            opener.assert_not_called()
            open_download = opener.return_value.open
            for response in (
                DownloadResponse(b"<html>Login</html>", **{"Content-Type": "text/html"}),
                DownloadResponse(FRESH_EXE, **{"Content-Length": str(len(FRESH_EXE) + 10)}),
                DownloadResponse(FRESH_EXE, status=206),
                DownloadResponse(b"not an executable"),
            ):
                with self.subTest(response=response), self.assertRaises(ValueError):
                    open_download.return_value = response
                    self.desk.post(route, payload)
            self.assertFalse(list(self.root.rglob(".download-*")))
            self.assertEqual(platform_ops.thin_clients(self.root), [])
            direct = direct.replace(".rar", ".tar.gz")
            compressed = io.BytesIO()
            with tarfile.open(fileobj=compressed, mode="w:gz") as archive:
                member = tarfile.TarInfo("setuptc/setup.exe")
                member.size = len(FRESH_EXE)
                archive.addfile(member, io.BytesIO(FRESH_EXE))
            open_download.return_value = DownloadResponse(compressed.getvalue())
            self.assertEqual(self.desk.post(route, dict(**payload, url=direct))["file"], "setuptc_8_3_27_2074.zip")
            open_download.side_effect = HTTPError(direct, 404, "Not Found", {}, None)
            with self.assertRaisesRegex(ValueError, "HTTP 404"):
                self.desk.post(route, dict(version=VERSION, architecture="x64"))

    @unittest.skipUnless(shutil.which("tar.exe"), "Windows tar.exe required")
    def test_existing_7z_archive_is_repacked_with_real_system_archiver(self):
        folder = self.root / VERSION / "x64"
        folder.mkdir(parents=True)
        old = folder / "setuptc64_8_3_27_2074.7z"
        distribution = self.data / "nested"
        distribution.mkdir()
        (distribution / "setup.exe").write_bytes(FRESH_EXE)
        subprocess.run(["tar.exe", "-acf", str(old), "nested"], cwd=self.data, check=True, capture_output=True)
        path = platform_ops.thin_zip(self.root, VERSION, "x64")
        self.assertTrue(old.is_file())
        self.assertEqual(path.suffix, ".zip")
        with zipfile.ZipFile(path) as archive:
            self.assertEqual(archive.namelist(), ["setup.exe"])
            self.assertEqual(archive.read("setup.exe"), FRESH_EXE)

    def test_repack_rejects_traversal_and_duplicate_flattened_names(self):
        for entries in (("../setup.exe",), ("one/setup.exe", "two/Setup.exe")):
            source = self.data / "setuptc64_8_3_27_2074.zip"
            with zipfile.ZipFile(source, "w") as archive:
                for entry in entries:
                    archive.writestr(entry, FRESH_EXE)
            with self.assertRaises(ValueError):
                self.desk.post("/api/platform/thin-client/import", dict(path=str(source)))
        self.assertEqual(platform_ops.thin_clients(self.root), [])

    def test_redirect_is_checked_before_following(self):
        handler = platform_ops.ThinClientRedirect()
        request = urllib.request.Request("https://1cfresh.com/file")
        with self.assertRaisesRegex(ValueError, "HTTPS"):
            handler.redirect_request(request, None, 302, "", {}, "http://1cfresh.com/file")
        with self.assertRaisesRegex(ValueError, "с сайта 1С"):
            handler.redirect_request(request, None, 302, "", {}, "https://unrelated.example/file")
