"""Run explicitly with the Windows release ZIP. Exercise only an isolated local profile."""
import argparse
import io
import json
import os
from pathlib import Path
import socket
import sqlite3
import subprocess
import tempfile
import time
import urllib.request
import uuid
import zipfile
from xml.dom import minidom

import engine


MODULE = "Catalogs/Probe/Ext/ObjectModule.bsl"


def install_module(platform, database, root):
    base = dict(kind="file", connection=str(database), user="", secret=b"")
    source = root / "probe-source"
    source.mkdir()
    engine.designer(base, platform, ["/DumpConfigToFiles", source], root, "probe-dump", timeout=60)
    configuration = source / "Configuration.xml"
    document = minidom.parse(str(configuration))
    child = document.createElement("Catalog")
    child.appendChild(document.createTextNode("Probe"))
    document.getElementsByTagName("ChildObjects")[0].appendChild(child)
    configuration.write_bytes(document.toxml(encoding="UTF-8"))
    attrs = " ".join(f'{key}="{document.documentElement.getAttribute(key)}"'
                     for key in document.documentElement.attributes.keys())
    generated = "".join(f'<xr:GeneratedType name="Catalog{kind}.Probe" category="{kind}">'
                        f'<xr:TypeId>{uuid.uuid4()}</xr:TypeId><xr:ValueId>{uuid.uuid4()}</xr:ValueId></xr:GeneratedType>'
                        for kind in ("Object", "Ref", "Selection", "List", "Manager"))
    module = source / MODULE
    module.parent.mkdir(parents=True)
    (source / "Catalogs/Probe.xml").write_text(
        f'<MetaDataObject {attrs}><Catalog uuid="{uuid.uuid4()}"><InternalInfo>{generated}</InternalInfo>'
        '<Properties><Name>Probe</Name><Synonym/><Comment/><DescriptionLength>100</DescriptionLength>'
        '<CodeLength>9</CodeLength><CodeType>String</CodeType></Properties><ChildObjects/></Catalog></MetaDataObject>',
        encoding="utf-8")
    module.write_text('Функция Контроль(\n    Код) Экспорт\n    Возврат Код + "-Проверка";\nКонецФункции\n',
                      encoding="utf-8-sig")
    engine.designer(base, platform, ["/LoadConfigFromFiles", source, "/UpdateDBCfg"], root, "probe-load", timeout=60)


def verify_designer(rpc, cli, headers, root, base, register):
    def token(flag, *ids):
        return "Bearer " + cli("mcp-token", "--data", str(root / "profile"), flag, *ids)["token"]

    def call(tool, expect_error=False, **args):
        result = rpc("tools/call", dict(name=tool, arguments={"base_id":base, **args}))
        assert bool(result.get("isError")) == expect_error, (tool, result)
        return result if expect_error else result["structuredContent"]

    headers["Authorization"] = token("--designer", base)
    names = {tool["name"] for tool in rpc("tools/list")["tools"]}
    assert {"metadata_export", "metadata_analyze_module", "list_infobase_extensions",
            "check_infobase_extension_applicability"} <= names and "agent_command" not in names
    assert "set_infobase_extensions_active" not in names
    assert call("list_infobase_extensions")["items"] == []
    assert not call("agent_status")["alive"]
    call("check_infobase_extension_applicability", name="MissingExtension", expect_error=True)
    call("agent_start", expect_error=True, base_id="another-base")
    call("agent_command", expect_error=True, confirm=True, command="help")
    assert call("metadata_export", objects=["Справочник.Probe"])["objects"] == ["Catalog.Probe"]
    assert call("metadata_list_modules")["items"][0]["path"] == MODULE
    assert call("metadata_analyze_module", path=MODULE)["symbols"] == [
        dict(name="Контроль",kind="function",start_line=1,end_line=4,exported=True,directives=[])]
    assert call("metadata_search_code", text="проверка")["items"][0]["line"] == 3
    assert "Возврат" in call("metadata_read_module", path=MODULE, symbol="контроль")["source"]
    call("metadata_read_module", expect_error=True, path="../outside.bsl")

    empty = register("Новая база", root / "Новая папка")
    headers["Authorization"] = token("--designer-admin", base, empty)
    names = {tool["name"] for tool in rpc("tools/list")["tools"]}
    assert len(names) == 35, names
    result = rpc("tools/call", dict(name="infobase_create", arguments=dict(base_id=empty, confirm=True, locale="ru_RU")))
    assert not result.get("isError") and (root / "Новая папка/1Cv8.1CD").is_file(), result
    assert call("agent_start")["alive"]
    assert call("agent_status")["alive"]
    agents = rpc("tools/call", dict(name="agent_list"))["structuredContent"]["agents"]
    assert [agent["base_id"] for agent in agents] == [base]
    assert rpc("tools/call", dict(name="agent_env_info"))["structuredContent"]["platforms"]
    assert "disconnect" in call("agent_help", mode="common")["output"]
    assert call("infobase_connect")["connected"]
    assert call("agent_command", confirm=True, command="config generation-id")["records"][0]["body"]
    assert call("config_dump_to_file",file_name="Конфигурация тест.cf")["size"] > 0
    call("config_load_from_file",expect_error=True,file_name="Конфигурация тест.cf")
    assert call("config_dump_to_xml",dir_name="agent-src",objects=["Catalog.Probe"])["ok"]
    assert call("metadata_read_module",dir_name="agent-src",path=MODULE)["line_count"] == 4
    assert call("config_dump_to_xml",dir_name="full-src")["ok"]
    assert call("config_dump_to_xml",dir_name="full-src",update=True)["ok"]
    assert call("config_load_from_file",file_name="Конфигурация тест.cf",confirm=True)["ok"]
    assert call("config_load_from_xml",dir_name="full-src",confirm=True)["ok"]
    assert call("extension_create",name="ProbeExtension",name_prefix="PE_",synonym="Расширение теста",confirm=True)["ok"]
    assert "ProbeExtension" in json.dumps(call("extension_properties_get",name="ProbeExtension"))
    assert call("set_infobase_extensions_active", names=["ProbeExtension"], active=True, confirm=True)["items"][0]["active"]
    call("set_infobase_extensions_active", names=["ProbeExtension", "MissingExtension"],
         active=False, confirm=True, expect_error=True)
    assert call("list_infobase_extensions")["items"][0]["active"]
    call("check_infobase_extension_applicability", name="ProbeExtension", expect_error=True)
    assert not call("infobase_disconnect")["connected"]
    assert call("check_infobase_extension_applicability", name="ProbeExtension")["applicable"]
    assert call("check_infobase_extension_applicability", all_extensions=True)["applicable"]
    assert call("agent_stop")["stopped"]
    assert call("set_infobase_extensions_active", all_extensions=True, active=False,
                confirm=True)["changed"] == ["ProbeExtension"]
    assert not call("agent_status")["alive"]
    assert not call("list_infobase_extensions")["items"][0]["active"]
    assert call("check_infobase_extension_applicability", name="ProbeExtension")["applicable"]
    assert call("agent_start")["alive"]
    assert call("infobase_connect")["connected"]
    assert call("config_dump_to_file",extension="ProbeExtension")["file"] == "config.cfe"
    assert call("config_load_from_file",file_name="config.cfe",extension="ProbeExtension",confirm=True)["ok"]
    assert call("config_dump_to_xml",dir_name="extensions",all_extensions=True)["ok"]
    assert call("extension_properties_set",name="ProbeExtension",active=False,confirm=True)["ok"]
    assert call("extension_delete",name="ProbeExtension",confirm=True)["ok"]
    assert call("config_update_db",confirm=True,dynamic=False)["backup"].endswith(".dt")
    backup = call("config_dump_ib",confirm=True)["file"]
    assert backup.startswith("backups/") and backup.endswith(".dt")
    assert call("extension_create",name="AfterBackup",name_prefix="AB_",confirm=True)["ok"]
    assert call("config_restore_ib",confirm=True,file_name=backup)["backup"].endswith(".dt")
    assert not call("agent_status")["alive"]
    assert backup in {item["path"] for item in call("agent_files")["files"]}
    for _ in range(10):
        response = rpc("tools/call", dict(name="agent_start", arguments=dict(base_id=base)))
        if not response.get("isError"):
            break
        assert "уже используется" in response["content"][0]["text"], response
        time.sleep(.5)
    else:
        raise AssertionError("Configuration refresh kept the base locked after restore.")
    assert call("infobase_connect")["connected"]
    assert "AfterBackup" not in json.dumps(call("extension_properties_get",all_extensions=True))
    assert not call("infobase_disconnect")["connected"]
    assert call("agent_stop")["stopped"] and not call("agent_status")["alive"]

    server = register("Серверная карточка", "localhost\\Demo", kind="server")
    headers["Authorization"] = token("--designer", base, server)
    assert any(port["port"] == 1541 for port in call("cluster_diagnose", base_id=server)["ports"])


def verify_rag(rpc, url, headers, state, base, opener):
    """Wait for the real worker, including a BSL change made through the packaged HTTP endpoint."""
    tools = ["rag_status","rag_search","set_infobase_settings","metadata_get_module","metadata_write_module"]
    issue = urllib.request.Request(url+"/api/mcp/tokens",data=json.dumps(
        dict(owner="Code probe",tools=tools,grants={base:["config_read","config_write","settings_write"]})).encode(),
        headers={"Content-Type":"application/json","X-CSRF":state["token"]})
    with opener.open(issue,timeout=15) as response:
        access = {**headers,"Authorization":"Bearer "+json.load(response)["token"]}

    def call(tool, **args):
        response = rpc("tools/call",dict(name=tool,arguments=dict(base_id=base,**args)),access)
        assert not response.get("isError"),response
        return response["structuredContent"]

    def ready():
        deadline = time.monotonic()+120
        while time.monotonic()<deadline:
            status = call("rag_status")
            assert status["state"]!="error",status
            if status["state"]=="ready":
                return
            time.sleep(.5)
        raise TimeoutError("RAG")

    assert {t["name"] for t in rpc("tools/list",request_headers=access)["tools"]}==set(tools)
    assert not call("rag_status")["enabled"]
    call("set_infobase_settings",rag=dict(enabled=True),confirm=True)
    ready()
    assert call("rag_search",query="Контроль")["items"][0]["path"]==MODULE
    before = call("metadata_get_module",path=MODULE)
    try:
        result = call("metadata_write_module",path=MODULE,expected_sha256=before["sha256"],
                      code=before["source"]+"\n// ИндексПроверки",confirm=True)
        assert result["verified"]
        ready()
        assert "ИндексПроверки" in call("rag_search",query="ИндексПроверки")["items"][0]["source"]
    finally:
        call("set_infobase_settings",rag=dict(enabled=False),confirm=True)
    call("metadata_write_module",path=MODULE,expected_sha256=result["sha256"],code=before["source"],confirm=True)
    print("PASS HTTP MCP: scheduled worker, metadata round trip, RAG refresh after module change.")


def verify(archive):
    with tempfile.TemporaryDirectory(prefix="dispatcher-release-") as temp:
        root=Path(temp)
        app=root/"Распакованный выпуск"
        with zipfile.ZipFile(archive) as z:
            assert z.testzip() is None
            z.extractall(app)
        python=app/"runtime/python.exe"
        with socket.socket() as sock:
            sock.bind(("127.0.0.1",0))
            port=sock.getsockname()[1]
        url=f"http://127.0.0.1:{port}"
        proc=subprocess.Popen([python,"-B",app/"app.py","--data",root/"profile","--port",str(port)],
                              creationflags=subprocess.CREATE_NO_WINDOW,stdout=subprocess.DEVNULL)
        import test_panel_login
        from http.cookiejar import CookieJar
        opener=urllib.request.build_opener(urllib.request.ProxyHandler({}),urllib.request.HTTPCookieProcessor(CookieJar()))
        def get(path):
            with opener.open(url+path,timeout=10) as response:
                return response.read()
        def cli(*args):
            cmd=[os.environ["COMSPEC"],"/d","/c","dispatcher.cmd","--port",str(port),"--data",str(root/"profile"),"--password-stdin",*args]
            result=subprocess.run(cmd,cwd=app,capture_output=True,timeout=240,input=(test_panel_login.PASSWORD+"\n").encode())
            assert result.returncode==0,(result.stdout,result.stderr)
            return json.loads(result.stdout)
        try:
            for _ in range(100):
                if proc.poll() is not None:
                    raise RuntimeError(f"Exited: {proc.returncode}")
                try:
                    health=json.loads(get("/api/health"))
                    break
                except OSError:
                    time.sleep(.1)
            else:
                raise TimeoutError("health")
            assert health["application"]=="dispatcher-1c" and health["version"]
            import build_identity, mcp_server
            assert health["build"] == build_identity.describe(mcp_server.tool_catalog())
            subprocess.run([app/"tools/rclone.exe","version"],capture_output=True,check=True,timeout=15)
            assert "Диспетчер 1С" in get("/").decode() and get("/app.js")
            req=urllib.request.Request(url+"/api/auth/setup",data=json.dumps(dict(login="admin",
                password=test_panel_login.PASSWORD)).encode(),headers={"Content-Type":"application/json"})
            with opener.open(req,timeout=15) as response:
                assert response.status==200
            state=json.loads(get("/api/state"))
            assert cli("bases")==[]
            assert "update_chain" in {r["id"] for r in cli("actions")}
            database=root/"Учебная база"
            database.mkdir()
            platform=state["platform"]
            subprocess.run([platform,"CREATEINFOBASE","File=.;","/DisableStartupDialogs","/DisableStartupMessages",
                            "/Out",str(root/"create.log")],cwd=database,check=True,timeout=120)
            install_module(platform, database, root)
            def register(name, path, *, kind="file"):
                req=urllib.request.Request(url+"/api/bases",data=json.dumps(dict(name=name,kind=kind,connection=str(path))).encode(),
                    headers={"Content-Type":"application/json","X-CSRF":state["token"]})
                with opener.open(req,timeout=15) as response:
                    return json.load(response)["id"]
            base=register("Демо", database)
            token=cli("mcp-token","--data",str(root/"profile"),base)["token"]
            headers={"Authorization":"Bearer "+token,"Content-Type":"application/json",
                     "Accept":"application/json, text/event-stream","MCP-Protocol-Version":"2025-11-25"}

            def rpc(method,params=None,request_headers=None):
                request=urllib.request.Request(url+"/mcp",data=json.dumps(
                    dict(jsonrpc="2.0",id=1,method=method,params=params or {})).encode(),
                    headers=headers if request_headers is None else request_headers)
                try:
                    with urllib.request.urlopen(request,timeout=180) as response:
                        return json.load(response)["result"]
                except urllib.error.HTTPError as error:
                    return error.code

            assert rpc("tools/list",request_headers={**headers,"Authorization":"Bearer invalid"})==401
            assert rpc("tools/list",request_headers={**headers,"Origin":"http://example.test"})==403
            assert rpc("initialize",{"protocolVersion":"2025-11-25"})["protocolVersion"]=="2025-11-25"
            assert {tool["name"] for tool in rpc("tools/list")["tools"]}=={
                "list_infobases","describe_infobase","query_infobase"}
            assert rpc("tools/call",{"name":"list_infobases"})["structuredContent"]=={
                "infobases":[{"id":base,"name":"Демо","kind":"file"}]}
            args=dict(base_id=base,query="ВЫБРАТЬ &Имя КАК Имя, NULL КАК Пусто ОБЪЕДИНИТЬ ВСЕ ВЫБРАТЬ \"вторая\", NULL",
                      parameters={"Имя":"строка; ПОМЕСТИТЬ"},limit=1)
            assert rpc("tools/call",dict(name="query_infobase",arguments=args))["structuredContent"]=={
                "columns":["Имя","Пусто"],"rows":[["строка; ПОМЕСТИТЬ",None]],"truncated":True}
            assert rpc("tools/call",dict(name="query_infobase",arguments={**args,"query":"ВЫБРАТЬ 1; ВЫБРАТЬ 2"}))["isError"]
            assert rpc("tools/call",dict(name="query_infobase",arguments={**args,"base_id":"other"}))["isError"]
            modern_headers={**headers,"MCP-Protocol-Version":"2026-07-28"}
            metadata={"_meta":{"io.modelcontextprotocol/protocolVersion":"2026-07-28",
                               "io.modelcontextprotocol/clientCapabilities":{}}}
            discovery=rpc("server/discover",metadata,{**modern_headers,"Mcp-Method":"server/discover"})
            assert discovery["resultType"]=="complete" and "2026-07-28" in discovery["supportedVersions"]
            listed=rpc("tools/list",metadata,{**modern_headers,"Mcp-Method":"tools/list"})
            assert listed["resultType"]=="complete" and len(listed["tools"])==3
            assert rpc("tools/list",metadata,{**modern_headers,"Mcp-Method":"server/discover"})==400
            params={**metadata,"name":"list_infobases"}
            modern_call={**modern_headers,"Mcp-Method":"tools/call","Mcp-Name":"list_infobases"}
            result=rpc("tools/call",params,modern_call)
            assert result["structuredContent"]["infobases"][0]["id"]==base
            issue=urllib.request.Request(url+"/api/mcp/tokens",data=json.dumps(
                dict(owner="Write probe",grants={base:["data_write"]})).encode(),
                headers={"Content-Type":"application/json","X-CSRF":state["token"]})
            with opener.open(issue,timeout=15) as response:
                writer_headers={**headers,"Authorization":"Bearer "+json.load(response)["token"]}
            item=str(uuid.uuid4())
            write_args=dict(base_id=base,catalog="Probe",item_id=item,fields={"Description":"Created"},confirm=True)
            def write(**options):
                return rpc("tools/call",dict(name="write_catalog_item",arguments={**write_args,**options}),writer_headers)
            assert write(create=True)["structuredContent"]["created"]
            assert write(create=True)["isError"]
            assert write(fields={"Description":"Updated"})["structuredContent"]["ok"]
            stored=rpc("tools/call",dict(name="query_infobase",arguments={
                "base_id":base,"query":"SELECT Description FROM Catalog.Probe"}))
            assert stored["structuredContent"]["rows"]==[["Updated"]]
            verify_rag(rpc,url,headers,state,base,opener)
            verify_designer(rpc, cli, headers, root, base, register)
            assert cli("mcp-token","--revoke","--data",str(root/"profile"))=={"revoked":True}
            assert rpc("tools/list")==401
            assert cli("run",base,"check","--wait")["job"]["status"]=="success"
            report=cli("run",base,"backup_zip","--wait")
            assert report["job"]["status"]=="success"
            # A fresh profile keeps the DT inside a single restorable ZIP.
            artifact,=report["artifacts"]
            backup,=cli("backups")
            assert artifact["kind"]==backup["kind"]=="dt_zip" and backup["verified"]
            assert artifact["id"]==backup["id"] and artifact["name"].endswith(".zip")
            with zipfile.ZipFile(io.BytesIO(get(artifact["url"]))) as packed:
                member,=packed.infolist()
                assert member.filename==Path(artifact["name"]).with_suffix(".dt").name
                assert packed.read(member).startswith(b"1CIBDmp")
            # The diagnostic localhost card can still be waiting for server COM when
            # the last file-base backup finishes. Shutdown drains that read normally.
            with sqlite3.connect((root/"profile"/"desk.sqlite3").as_uri()+"?mode=ro",uri=True) as db:
                draining = db.execute("""SELECT 1 FROM designer_reservations d JOIN bases b
                    ON b.id=d.base_id WHERE b.kind='server' AND b.connection=?""",(r"localhost\Demo",)).fetchone()
            db.close()
            stop_started=time.monotonic()
            assert cli("stop","--confirm")=={"ok":True}
            timeout=engine.infobase_com_timeout({"kind":"server"},15)+30 if draining else 15
            assert proc.wait(timeout=timeout)==0
            print(f"Shutdown in {time.monotonic()-stop_started:.1f}s, pending test server read {bool(draining)}.")
            print(f"PASS {health['version']}: portable HTTP MCP, real 1C COM, Designer and BSL, DT/ZIP.")
        finally:
            if proc.poll() is None:
                try:
                    cli("stop","--confirm")
                    proc.wait(timeout=15)
                except (AssertionError, subprocess.TimeoutExpired):
                    proc.terminate()
                    proc.wait(timeout=15)


if __name__=="__main__":
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("archive",type=Path)
    verify(parser.parse_args().archive)
