from functools import partial
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
import io
from pathlib import Path
from subprocess import CompletedProcess
import tempfile
import threading
import unittest
from unittest.mock import patch
from xml.etree import ElementTree as ET
import urllib.request
import zipfile

from app import Desk
import publications


class PublicationTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.desk = Desk(self.root / "dispatcher")
        self.platform = str(self.root / "8.3.27.2074" / "bin" / "1cv8.exe")
        self.desk.platforms = [self.platform]
        self.conf = self.root / "httpd.conf"
        self.conf.write_text("# Apache test configuration\n", encoding="utf-8")
        self.dest = self.root / "web"
        self.profile_data = dict(name="Apache", kind="apache24", url="https://web.example.org:8443",
                                 platform=self.platform, root=str(self.dest), conf=str(self.conf))
        self.server = self.desk.post("/api/publication-servers", self.profile_data)["id"]
        self.alpha, self.beta = (
            self.desk.post("/api/bases", dict(name=name, kind="server", connection="host\\" + name,
                                              user="admin", password="do-not-publish",force_terminate_sessions=False))["id"]
            for name in ("alpha", "beta")
        )

    def bind(self, base_id, alias, **settings):
        return self.desk.post("/api/publications", dict(base_id=base_id, alias=alias, server_id=self.server, **settings))

    def test_archiving_published_card_preserves_live_publication_and_reserves_alias(self):
        self.bind(self.alpha,"alpha",odata=True)
        deployed=self.dest/"alpha"/"default.vrd"
        deployed.parent.mkdir(parents=True)
        deployed.write_bytes(b"live web descriptor")
        with self.desk.db() as db:
            db.execute("UPDATE publications SET status='published',saved_vrd=? WHERE base_id=?",
                       (b"saved descriptor",self.alpha))
            before=tuple(db.execute("SELECT * FROM publications WHERE base_id=?",(self.alpha,)).fetchone())
        data=dict(id=self.alpha,connection=r"host\alpha",confirm=True)
        preview=self.desk.post("/api/bases/remove-preview",{"id":self.alpha})
        self.assertTrue(preview["allowed"])
        self.assertTrue(preview["has_publication"])
        with self.assertRaisesRegex(ValueError,"отключите публикацию"):
            self.desk.post("/api/publications/remove",{"base_id":self.alpha})
        self.desk.post("/api/bases/remove",data)
        self.assertNotIn(self.alpha,self.desk.state()["publications"]["bases"])
        self.assertEqual(deployed.read_bytes(),b"live web descriptor")
        self.assertEqual(self.conf.read_text(encoding="utf-8"),"# Apache test configuration\n")
        with self.assertRaisesRegex(ValueError,"пересекается"):
            self.bind(self.beta,"alpha")
        self.desk.post("/api/bases/restore-card",data)
        self.assertEqual(self.desk.state()["publications"]["bases"][self.alpha]["status"],"published")
        with self.desk.db() as db:
            self.assertEqual(tuple(db.execute("SELECT * FROM publications WHERE base_id=?",(self.alpha,)).fetchone()),before)

    def test_publication_name_defaults_to_cluster_name(self):
        card=self.desk.post("/api/bases",dict(name="Бухгалтерия транспорта",kind="server",
                                            connection=r"host\ZrkTransport"))["id"]
        self.assertEqual(self.desk.state()["publications"]["aliases"][card],"ZrkTransport")
        self.desk.post("/api/publications",dict(base_id=card,server_id=self.server))
        self.assertEqual(self.desk.state()["publications"]["bases"][card]["alias"],"ZrkTransport")

    def test_address_is_optional_and_edit_preserves_existing_links(self):
        profile=dict(self.profile_data)
        old_url=profile.pop("url")
        self.bind(self.alpha,"alpha")
        job=self.job(self.alpha,"publication_check")
        self.desk.post("/api/publication-servers/edit",dict(profile,id=self.server))
        self.bind(self.alpha,"alpha",odata=True)
        self.desk.post("/api/publications/batch",dict(server_id=self.server,bases=[dict(base_id=self.alpha,soap=True)]))
        with self.desk.db() as db:
            entry=publications.snapshot(db)["bases"][self.alpha]
            self.assertEqual(entry["url"],old_url+"/alpha/")
            self.assertTrue(entry["soap"])
            self.assertEqual(db.execute("SELECT status FROM jobs WHERE id=?",(job,)).fetchone()[0],"queued")
        other=dict(profile,kind="iis",name="IIS")
        identifier=self.desk.post("/api/publication-servers",other)["id"]
        self.desk.post("/api/publications",dict(base_id=self.beta,alias="beta",server_id=identifier))
        with self.desk.db() as db:
            self.assertEqual(publications.snapshot(db)["bases"][self.beta]["url"],"")

    def job(self, base_id, action, confirm=True):
        return self.desk.post("/api/jobs", dict(base_id=base_id, action=action, confirm=confirm))["id"]

    def run_queued(self, identifier):
        job, _ = self.desk.claim_job()
        self.assertEqual(job["id"], identifier)
        self.desk.run_job(job)
        return self.desk.detail(identifier)["job"]

    def fake_webinst(self, profile, action, entry, template, folder):
        destination = publications.destination(profile, entry["alias"])
        vrd = destination / "default.vrd"
        if action=="-delete":
            self.assertEqual(template,vrd)
        raw = template.read_bytes()
        point = publications.descriptor(raw)
        self.assertEqual(point.get("base"), "/" + entry["alias"])
        config = self.conf.read_text(encoding="utf-8").splitlines()
        directive = f'Alias "/{entry["alias"]}" '
        config = [line for line in config if not line.startswith(directive)]
        if action == "-publish":
            config.append(f'{directive}"{destination.as_posix()}/"')
            vrd.write_bytes(raw)
        else:
            self.assertEqual(raw, vrd.read_bytes())
            vrd.unlink()
            (destination / "web.config").write_text("<configuration />")
        self.conf.write_text("\n".join(config) + "\n", encoding="utf-8")

    def test_round_trip_publish_disable_and_restore_with_saved_descriptor(self):
        self.bind(self.alpha, "accounting", odata=True)
        with patch("publications.webinst", side_effect=self.fake_webinst):
            job = self.run_queued(self.job(self.alpha, "publication_publish"))
            self.assertEqual(job["status"], "warning", job)
            self.assertIn("Apache", job["message"])
            path = self.dest / "accounting" / "default.vrd"
            original = path.read_bytes()
            self.assertNotIn(b"do-not-publish", original)
            root = ET.fromstring(original)
            self.assertEqual(root.get("enableStandardOData"), "true")
            self.assertEqual(root.get("ib"), 'Srvr="host";Ref="alpha";')
            self.assertTrue(publications.descriptor_settings(root)["soap_extensions"])
            self.assertTrue(publications.descriptor_settings(root)["http_extensions"])
            self.assertEqual(self.run_queued(self.job(self.alpha, "publication_check", False))["status"], "success")
            self.assertEqual(self.desk.state()["publications"]["bases"][self.alpha]["status"], "published")
            self.assertEqual(self.run_queued(self.job(self.alpha, "publication_disable"))["status"], "warning")
            self.assertFalse(path.exists())
            self.assertEqual(self.desk.state()["publications"]["bases"][self.alpha]["status"], "disabled")
            self.assertEqual(self.run_queued(self.job(self.alpha, "publication_publish"))["status"], "warning")
            self.assertEqual(path.read_bytes(), original)
        with self.desk.db() as db:
            saved = db.execute("SELECT saved_vrd FROM publications WHERE base_id=?", (self.alpha,)).fetchone()[0]
            self.assertNotEqual(saved, original)

    def test_foreign_registration_is_rejected_before_calling_webinst(self):
        self.bind(self.alpha, "accounting")
        self.conf.write_text(f'Alias "/accounting" "{(self.root / "other").as_posix()}"\n')
        with patch("publications.webinst") as webinst:
            for action in publications.CHANGES:
                job = self.run_queued(self.job(self.alpha, action))
                self.assertEqual(job["status"], "error")
                self.assertIn("другой папке", job["message"])
            webinst.assert_not_called()
        folder = self.dest / "accounting"
        folder.mkdir(parents=True)
        self.conf.write_text(f'Alias "/accounting" "{folder.as_posix()}"\n')
        (folder / "default.vrd").write_bytes(publications.new_descriptor(
            dict(alias="accounting", clients=True, odata=False, soap=False, http=False),
            dict(kind="server", connection="host\\beta"),
        ))
        job = self.run_queued(self.job(self.alpha, "publication_disable"))
        self.assertIn("другой базе", job["message"])

    def test_batch_is_atomic_and_uses_each_bases_saved_alias(self):
        settings = dict(server_id=self.server, bases=[dict(base_id=self.alpha, alias="test"),
                                                       dict(base_id=self.beta, alias="TEST")])
        with self.assertRaises(ValueError):
            self.desk.post("/api/publications/batch", settings)
        self.assertEqual(self.desk.state()["publications"]["bases"], {})
        settings["bases"][1]["alias"] = "other"
        self.desk.post("/api/publications/batch", settings)
        args = dict(base_ids=[self.alpha, self.beta], action="publication_publish")
        with self.assertRaisesRegex(ValueError, "Подтвердите"):
            self.desk.post("/api/jobs/batch", args)
        ids = self.desk.post("/api/jobs/batch", {**args, "confirm": True})["ids"]
        self.assertEqual(len(ids), 2)
        with self.assertRaisesRegex(ValueError, "завершите задания"):
            self.bind(self.alpha, "new-target")
        with patch("publications.webinst", side_effect=self.fake_webinst) as webinst:
            for identifier in ids:
                self.assertEqual(self.run_queued(identifier)["status"], "warning")
        self.assertEqual([call.args[2]["alias"] for call in webinst.call_args_list], ["test", "other"])

    def test_checks_only_local_apache_registration_and_rejects_descriptor_doctype(self):
        self.conf.write_text('# Alias "/demo" "ignored"\nAlias "/demo2" "ignored"\n', encoding="utf-8")
        self.assertIsNone(publications.registered_path(self.profile_data, "demo"))
        with self.assertRaisesRegex(ValueError, "Недопустимое"):
            publications.descriptor(b'<!DOCTYPE point [<!ENTITY x "x">]><point/>')

    def test_reads_existing_publication_by_vrd_connection_and_republishes_extensions(self):
        namespace=publications.NAMESPACE.replace("/8.2/","/8.3/")
        xml=(f'<point xmlns="{namespace}" base="/custom" enable="false" '
             'ib="Srvr=&quot;tcp://host:1541&quot;;Ref=alpha;Pwd=private-password;">'
             '<standardOdata enable="true"/><ws enable="false"><point name="Internal" enable="true"/></ws>'
             '<httpServices publishByDefault="false"><service name="Sample" enable="true"/></httpServices>'
             '<pool size="10"/></point>')
        self.conf.write_text(f'Define PUB "{self.dest.as_posix()}"\n'
                             'Alias "/custom" "${PUB}/custom"\nAlias "/foreign" "${PUB}/foreign"\n',encoding="utf-8")
        for alias, text in (("custom",xml),("foreign",xml.replace("/custom","/foreign").replace("tcp://host","tcp://other"))):
            folder=self.dest/alias
            folder.mkdir(parents=True)
            (folder/"default.vrd").write_text(text,encoding="utf-8")
        result=self.desk.post("/api/publications/discover",dict(base_ids=[self.alpha,self.beta],server_id=self.server))
        self.assertNotIn("private-password",str(result))
        self.assertEqual(result["bases"][self.beta],[])
        found,=result["bases"][self.alpha]
        self.assertEqual((found["alias"],found["status"]),("custom","published"))
        self.assertEqual({key:found[key] for key in ("clients","odata","soap","http","soap_extensions","http_extensions")},
                         dict(clients=False,odata=True,soap=False,http=False,soap_extensions=False,http_extensions=False))
        self.assertEqual(self.desk.state()["publications"]["bases"],{})

        self.bind(self.alpha,"custom")
        with patch("publications.webinst",side_effect=self.fake_webinst):
            job=self.run_queued(self.job(self.alpha,"publication_publish"))
        self.assertEqual(job["status"],"warning",job)
        point=publications.descriptor((self.dest/"custom"/"default.vrd").read_bytes())
        settings=publications.descriptor_settings(point)
        self.assertTrue(settings["soap_extensions"])
        self.assertTrue(settings["http_extensions"])
        self.assertFalse(settings["soap"])
        self.assertFalse(settings["http"])
        self.assertFalse(settings["clients"])
        self.assertTrue(settings["odata"])
        self.assertEqual(point.find(f"{{{namespace}}}ws/{{{namespace}}}point").get("enable"),"false")
        self.assertEqual(point.find(f"{{{namespace}}}httpServices/{{{namespace}}}service").get("enable"),"true")
        self.assertEqual(point.find(f"{{{namespace}}}pool").get("size"),"10")

    def test_reads_iis_registration_in_default_site(self):
        executable = self.root / "System32" / "inetsrv" / "appcmd.exe"
        executable.parent.mkdir(parents=True)
        executable.touch()
        outputs = [
            b'<appcmd><SITE SITE.NAME="Default Web Site" SITE.ID="1"/></appcmd>',
            b'<appcmd><VDIR VDIR.NAME="Other Site/demo/"/><VDIR VDIR.NAME="Default Web Site/demo/"/>'
            b'<VDIR VDIR.NAME="Default Web Site/"/></appcmd>',
            str(self.dest / "demo").encode("utf-16"),
        ]
        with patch.dict("publications.os.environ", {"SystemRoot": str(self.root)}), patch(
            "publications.job_control.run", side_effect=[CompletedProcess([], 0, stdout=raw) for raw in outputs]
        ) as process:
            self.assertEqual(publications.iis_paths("demo"), [str(self.dest / "demo")])
            self.assertEqual(process.call_args.args[0][-2:], ["Default Web Site/demo/", "/text:physicalPath"])
        with patch.dict("publications.os.environ", {"SystemRoot": str(self.root)}), patch(
            "publications.job_control.run", side_effect=[CompletedProcess([], 0, stdout=raw)
                                                         for raw in (*outputs[:2],str(self.dest).encode("utf-16"))]
        ):
            self.assertEqual(publications.iis_paths(""),[str(self.dest)])

    def test_inventory_reads_apache_includes_vhosts_and_unregistered_bases(self):
        apache=self.root/"Apache"
        sites=apache/"conf"/"sites"
        sites.mkdir(parents=True)
        main=apache/"www"
        main.mkdir()
        self.conf.write_text(f'ServerRoot "{apache.as_posix()}"\n'
                             'ServerName portal.example.org\nDocumentRoot "www"\n'
                             'IncludeOptional conf/missing/*.conf\nInclude conf/sites/*.conf\n',encoding="utf-8")
        for domain,dirname,reference in (("payroll.example.org","payroll","alpha"),("finance.example.org","ledger","outside")):
            target=apache/dirname
            target.mkdir()
            specification=apache/f"{dirname}.vrd"
            specification.write_bytes(publications.new_descriptor(
                dict(alias="1c/erp",clients=True,odata=False,soap=False,http=True),
                dict(kind="server",connection="host\\"+reference)))
            (sites/f"{dirname}.conf").write_text(f'<VirtualHost *:443>\nServerName {domain}\n'
                f'Alias /1c/erp "{target.as_posix()}"\n<Directory "{target.as_posix()}">\n'
                f'ManagedApplicationDescriptor "{specification.as_posix()}"\n</Directory>\n</VirtualHost>\n',
                encoding="utf-8")
        nested=main/"accounting"/"beta"
        nested.mkdir(parents=True)
        (nested/"default.vrd").write_bytes(publications.new_descriptor(
            dict(alias="accounting/beta",clients=True,odata=False,soap=False,http=False),
            dict(kind="server",connection=r"host\beta")))
        inventory=self.desk.post("/api/publications/inventory",{})
        self.assertEqual(inventory["errors"],[])
        by_url={item["url"]:item for item in inventory["publications"]}
        self.assertEqual(by_url["https://payroll.example.org/1c/erp/"]["bases"],[dict(id=self.alpha,name="alpha")])
        self.assertEqual(by_url["https://finance.example.org/1c/erp/"]["bases"],[])
        self.assertEqual(by_url["http://portal.example.org/accounting/beta/"]["bases"],[dict(id=self.beta,name="beta")])
        self.assertTrue(all(not item["manageable"] for item in by_url.values()))
        found,=self.desk.post("/api/publications/discover",dict(base_ids=[self.alpha]))["bases"][self.alpha]
        self.assertEqual(found["virtual"],"/1c/erp")

    def test_inventory_reads_all_iis_sites_apps_and_virtual_directories(self):
        executable=self.root/"System32"/"inetsrv"/"appcmd.exe"
        executable.parent.mkdir(parents=True)
        executable.touch()
        default=self.dest/"alpha"
        default.mkdir(parents=True)
        secondary=self.root/"iis-web"/"service"
        secondary.mkdir(parents=True)
        for directory,alias,reference in ((default,"alpha","alpha"),(secondary,"department/office","beta")):
            (directory/"default.vrd").write_bytes(publications.new_descriptor(
                dict(alias=alias,clients=True,odata=False,soap=False,http=False),
                dict(kind="server",connection="host\\"+reference)))
        target=self.desk.post("/api/publication-servers",dict(self.profile_data,kind="iis",name="IIS"))["id"]
        response=f"""<system.applicationHost><sites>
        <site id="1" name="Default Web Site">
          <bindings><binding protocol="http" bindingInformation="*:80:default.example.org"/></bindings>
          <application path="/alpha"><virtualDirectory path="/" physicalPath="{default.as_posix()}"/></application>
        </site>
        <site id="2" name="Другой сайт">
          <bindings><binding protocol="https" bindingInformation="*:8443:work.example.org"/></bindings>
          <application path="/department"><virtualDirectory path="/office" physicalPath="{secondary.as_posix()}"/></application>
        </site></sites></system.applicationHost>""".encode("utf-16")
        with patch.dict("publications.os.environ",{"SystemRoot":str(self.root)}), patch(
                "publications.job_control.run",return_value=CompletedProcess([],0,stdout=response)) as command:
            details=self.desk.post("/api/publications/inventory",dict(server_id=target))
        command.assert_called_once()
        self.assertEqual(details["errors"],[])
        by_url={item["url"]:item for item in details["publications"]}
        self.assertTrue(by_url["http://default.example.org/alpha/"]["manageable"])
        self.assertFalse(by_url["https://work.example.org:8443/department/office/"]["manageable"])
        self.assertEqual(by_url["https://work.example.org:8443/department/office/"]["bases"],[dict(id=self.beta,name="beta")])

    def test_template_preserves_service_settings_and_replaces_connection(self):
        template = self.root / "template.vrd"
        template.write_text(f'<point xmlns="{publications.NAMESPACE}" base="/old" ib="File=x;Pwd=hidden;">'
                            '<httpServices publishByDefault="false"><service name="Sample" enable="true"/>'
                            '</httpServices></point>', encoding="utf-8")
        raw = publications.publish_descriptor(dict(template=str(template), alias="new"),
                                               dict(kind="server", connection="host\\alpha"), None, None)
        point = publications.descriptor(raw)
        self.assertEqual(point.get("base"), "/new")
        self.assertEqual(point.get("ib"), 'Srvr="host";Ref="alpha";')
        self.assertEqual(next(point.iter(f"{{{publications.NAMESPACE}}}service")).get("name"), "Sample")
        self.assertNotIn(b"hidden", raw)

    def test_batch_publication_serves_exact_client_zips_and_updates_vrd(self):
        www = self.root / "www"
        www.mkdir()
        http = ThreadingHTTPServer(("127.0.0.1", 0), partial(SimpleHTTPRequestHandler, directory=www))
        thread = threading.Thread(target=http.serve_forever)
        thread.start()
        self.addCleanup(http.server_close)
        self.addCleanup(thread.join)
        self.addCleanup(http.shutdown)
        host = f"http://127.0.0.1:{http.server_port}"
        profile = {**self.profile_data, "id":self.server, "url":host,
                   "client_directory":str(www/"distributions"), "client_url":host+"/distributions"}
        self.desk.post("/api/publication-servers/edit", profile)

        def save_zip(version, arch):
            prefix = "setuptc64" if arch == "x64" else "setuptc"
            source = self.root / f"{prefix}_{version.replace('.', '_')}.zip"
            with zipfile.ZipFile(source, "w") as archive:
                archive.writestr("nested/setup.exe", b"MZ" + version.encode())
            self.desk.post("/api/platform/thin-client/import", dict(path=str(source)))

        for arch in ("x86", "x64"):
            save_zip("8.3.27.2074", arch)
        save_zip("8.3.27.2075", "x64")
        self.bind(self.alpha, "first")
        self.bind(self.beta, "second")
        ids = self.desk.post("/api/jobs/batch", dict(base_ids=[self.alpha,self.beta],
                             action="publication_publish",confirm=True))["ids"]
        with patch("publications.webinst", side_effect=self.fake_webinst):
            for identifier in ids:
                self.assertEqual(self.run_queued(identifier)["status"], "warning")

        def published(alias):
            return publications.descriptor((self.dest / alias / "default.vrd").read_bytes())

        for alias in ("first", "second"):
            point = published(alias)
            for bits, arch in (("32", "x86"), ("64", "x64")):
                link = point.get("pubdstwin" + bits)
                self.assertEqual(link, f"{host}/distributions/dispatcher-thin-client-8.3.27.2074-{arch}.zip")
                with urllib.request.urlopen(link, timeout=5) as response:
                    with zipfile.ZipFile(io.BytesIO(response.read())) as archive:
                        self.assertEqual(archive.namelist(), ["setup.exe"])
                        self.assertEqual(archive.read("setup.exe"), b"MZ8.3.27.2074")

        platform = str(self.root / "8.3.27.2075" / "bin" / "1cv8.exe")
        self.desk.platforms.append(platform)
        self.desk.post("/api/publication-servers/edit", {**profile, "platform":platform})
        with patch("publications.webinst", side_effect=self.fake_webinst):
            update = self.run_queued(self.job(self.alpha, "publication_publish"))
        self.assertIn("8.3.27.2075", update["message"])
        self.assertIsNone(published("first").get("pubdstwin32"))
        self.assertTrue(published("first").get("pubdstwin64").endswith("8.3.27.2075-x64.zip"))
        self.assertTrue(published("second").get("pubdstwin64").endswith("8.3.27.2074-x64.zip"))

    def test_apache_uses_static_document_root_by_default(self):
        self.conf.write_text(f'Define SRVROOT "{self.root.as_posix()}"\nDocumentRoot "' + '$' + '{SRVROOT}/www"\n',
                             encoding="utf-8")
        www = self.root / "www"
        www.mkdir()
        self.assertEqual(publications.static_client_location(self.profile_data),
                         (www / "dispatcher-thin-clients",
                          "https://web.example.org:8443/dispatcher-thin-clients"))
        self.assertEqual(publications.static_client_location(dict(self.profile_data,url="")),
                         (www / "dispatcher-thin-clients", "/dispatcher-thin-clients"))
        source = self.root / "client.zip"
        source.write_bytes(b"test")
        name = publications.stage_client_zip(source, www, "8.3.27.2074", "x64")
        self.assertEqual((www / name).read_bytes(), source.read_bytes())
        distribution_url="https://clients.example.org/downloads"
        self.assertEqual(publications.static_client_location(dict(self.profile_data,url="",client_url=distribution_url)),
                         (www/"dispatcher-thin-clients",distribution_url))
