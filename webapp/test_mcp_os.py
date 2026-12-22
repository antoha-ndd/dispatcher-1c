import base64
import hashlib
import json
import os
from pathlib import Path
import tempfile
import threading
import unittest
import urllib.error
import urllib.request

from app import Desk, LocalServer, Handler
import mcp_access
import mcp_os
import mcp_server


@unittest.skipUnless(os.name=="nt","Инструменты Windows")
class MCPOS(unittest.TestCase):
    def setUp(self):
        temp=tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.desk=Desk(Path(temp.name)/"data")
        self.addCleanup(self.desk.os_management.close)
        self.profile=self.desk.root/"mcp-os.json"
        self.profiles={"profiles":{
            "operator":dict(roots={"exchange":{"rights":["read","write","replace","delete"]}},
                            commands=["sort_text"],diagnostics=True,process_list=True,
                            services={"EventLog":["status"]}),
            "remote":dict(roots={"exchange":{"rights":["read"]}},tunnel=True),
        }}
        self.save_profiles()
        self.owner=mcp_os.configure_token(self.desk.root,"operator","Operator")
        self.other=mcp_os.configure_token(self.desk.root,"remote","Remote")

    def save_profiles(self):
        self.profile.write_text(json.dumps(self.profiles),encoding="utf-8")

    def access(self, issued, **overrides):
        with self.desk.db() as db:
            row=mcp_access.lookup(db,mcp_access.token_digest(issued["token"]))
        return dict(row,**overrides)

    def rpc(self, method, access=None, **params):
        status,response=mcp_server.dispatch(self.desk,{"MCP-Protocol-Version":"2025-11-25"},
                       dict(jsonrpc="2.0",id=1,method=method,params=params),access or self.access(self.owner))
        self.assertEqual(status,200)
        return response["result"]

    def call(self, tool, access=None, *, denied=False, **args):
        value=self.rpc("tools/call",access,name=tool,arguments=args)
        self.assertEqual(value.get("isError",False),denied,value)
        return value.get("structuredContent",value)

    def test_scopes_and_files(self):
        other=self.access(self.other,via_tunnel=True)
        names={tool["name"] for tool in self.rpc("tools/list",other)["tools"]}
        self.assertIn("os_file_list",names)
        self.assertNotIn("os_upload_begin",names)
        self.assertNotIn("os_process_start",names)
        local=self.access(self.owner,via_tunnel=True)
        self.call("os_capabilities",local,denied=True)
        for path in (r"..\other","a:secret","C:/other","NUL","folder."):
            self.call("os_file_mkdir",root="exchange",path=path,denied=True)
        self.call("os_file_mkdir",root="exchange",path="logs")
        self.call("os_file_mkdir",other,root="exchange",path="logs/sub",denied=True)
        payload=b"sample"
        item=self.call("os_upload_begin",root="exchange",relative="logs/probe.txt",size=len(payload),
                       sha256=hashlib.sha256(payload).hexdigest())
        self.call("os_transfer_status",other,id=item["id"],denied=True)
        self.call("os_upload_commit",id=item["id"],denied=True)
        for _ in range(2):
            self.call("os_upload_chunk",id=item["id"],offset=0,data=base64.b64encode(payload).decode())
        self.call("os_upload_commit",id=item["id"])
        self.call("os_file_copy",root="exchange",path="logs/probe.txt",destination="copied.txt")
        self.call("os_file_move",root="exchange",path="copied.txt",destination="renamed.txt")
        search=self.call("os_file_find",root="exchange",pattern="*.txt")
        self.assertIn("renamed.txt",str(search))
        link=self.desk.root/"mcp-os"/"workspaces"/"exchange"/"link.txt"
        os.link(link.with_name("renamed.txt"),link)
        self.call("os_file_read",root="exchange",path="link.txt",denied=True)
        link.unlink()
        self.call("os_file_delete",root="exchange",path="renamed.txt",confirm=True)
        self.profiles["profiles"]["operator"]["commands"]=[]
        self.save_profiles()
        self.call("os_capabilities",denied=True)

    def test_process_io_and_diagnostics(self):
        self.call("os_process_start",command="cmd",denied=True)
        job=self.call("os_process_start",command="sort_text",timeout=10)
        job_id=job["id"]
        self.call("os_process_stdin",id=job_id,data=base64.b64encode(b"two\r\none\r\n").decode(),close=True)
        state=self.call("os_process_wait",id=job_id,seconds=12)
        self.assertEqual(state["exit_code"],0,state)
        result=self.call("os_process_output",id=job_id,stream="stdout")
        self.assertEqual(base64.b64decode(result["data"]).splitlines(),[b"one",b"two"])
        self.assertEqual(self.call("os_process_output",id=job_id,stream="stderr")["data"],"")
        job=self.call("os_process_start",command="sort_text",timeout=15)
        self.call("os_process_stop",id=job["id"])
        self.assertEqual(self.call("os_process_wait",id=job["id"],seconds=8)["state"],"cancelled")
        self.assertGreater(self.call("os_status")["memory_total"],0)
        self.assertTrue(self.call("os_process_list",limit=3)["processes"])
        self.assertIsInstance(self.call("os_events",channel="System",limit=2)["events"],list)
        self.assertEqual(self.call("os_service",name="EventLog")["state"],4)
        self.call("os_service",name="EventLog",action="stop",confirm=True,denied=True)

    def program_token(self, **profile):
        self.profiles["profiles"]["runner"]=dict(allow_any_program=True,**profile)
        self.save_profiles()
        names=["os_capabilities","os_program_start","os_process_stdin","os_process_wait",
               "os_process_status","os_process_output","os_process_stop"]
        return self.access(self.desk.post("/api/mcp/tokens",dict(owner="Runner",os_profile="runner",tools=names)))

    def test_program_grant_requires_profile_and_tool(self):
        run="os_program_start"
        self.assertFalse(self.call("os_capabilities")["allow_any_program"])
        self.call(run,program="python",confirm=True,denied=True)
        with self.assertRaises(ValueError):
            self.desk.post("/api/mcp/tokens",dict(owner="Operator",os_profile="operator",tools=[run]))
        with self.assertRaises(ValueError):
            mcp_os.validate_policy(self.desk.root,{"allow_any_program":"true"})
        runner=self.program_token()
        limited=self.access(self.desk.post("/api/mcp/tokens",dict(
            owner="No program",os_profile="runner",tools=["os_capabilities"])))
        self.assertFalse(self.call("os_capabilities",limited)["allow_any_program"])
        self.call(run,limited,program="python",confirm=True,denied=True)
        self.call(run,dict(runner,via_tunnel=True),program="python",confirm=True,denied=True)
        tools={t["name"]:t for t in self.rpc("tools/list",runner)["tools"]}
        self.assertNotIn("os_process_start",tools)
        self.assertEqual(tools[run]["annotations"],dict(readOnlyHint=False,destructiveHint=True,openWorldHint=True))
        self.assertTrue(self.call("os_capabilities",runner)["allow_any_program"])
        for invalid in ({},{"confirm":False},{"confirm":1},{"confirm":True,"timeout":0},
                        {"confirm":True,"arguments":"-V"},{"confirm":True,"arguments":[None]},
                        {"confirm":True,"arguments":["\0"]},{"confirm":True,"arguments":["x"*33000]},
                        {"confirm":True,"cwd":"relative"},{"confirm":True,"sha256":"0"*64}):
            with self.subTest(keys=list(invalid)):
                self.call(run,runner,denied=True,program="python",**invalid)
        self.assertFalse(self.desk.os_management.processes)
        self.profiles["profiles"]["runner"]["allow_any_program"]=False
        self.save_profiles()
        self.call(run,runner,program="python",confirm=True,denied=True)

    def test_program_workspace_arguments_input_and_owner(self):
        runner=self.program_token(roots={"jobs":{"rights":["read"]}},tunnel=True)
        runner["via_tunnel"]=True
        folder=self.desk.root/"mcp-os"/"workspaces"/"jobs"/"папка с пробелами"
        folder.mkdir(parents=True)
        path=folder/"check file.py"
        path.write_text(
            "import json, os, sys\n"
            "print(json.dumps([os.getcwd(), sys.argv[1:], sys.stdin.read()]))\n"
            "print('message',file=sys.stderr)\n"
            "sys.exit(7)\n",encoding="utf-8")
        args=dict(root="jobs",cwd=folder.name,program=folder.name+"/"+path.name,
                  arguments=['Привет мир','a"b',r'a&b|c','', 'private-value'],stdin=True,confirm=True)
        self.call("os_program_start",runner,denied=True,**args,sha256="0"*64)
        proc=self.call("os_program_start",runner,**args,sha256=hashlib.sha256(path.read_bytes()).hexdigest())
        key=proc["id"]
        other=self.access(self.desk.post("/api/mcp/tokens",dict(owner="Admin",super_access=True)))
        self.call("os_process_status",other,id=key,denied=True)
        self.call("os_process_stdin",runner,id=key,data=base64.b64encode(b"hello").decode(),close=True)
        status=self.call("os_process_wait",runner,id=key,seconds=10)
        self.assertEqual(status["exit_code"],7,status)
        def output(stream):
            return base64.b64decode(self.call("os_process_output",runner,id=key,stream=stream)["data"])
        self.assertEqual(json.loads(output("stdout")),[str(folder),args["arguments"],"hello"])
        self.assertEqual(output("stderr").strip(),b"message")
        with self.desk.db() as db:
            targets=[x[0] for x in db.execute("SELECT target FROM mcp_journal WHERE action='os_program_start'")]
        self.assertIn(path.name,targets[-1])
        self.assertNotIn("private-value",str(targets))

    def test_program_super_token_and_cli(self):
        admin=self.access(self.desk.post("/api/mcp/tokens",dict(owner="Admin",super_access=True)))
        self.assertTrue(self.call("os_capabilities",admin)["allow_any_program"])
        self.program_token()
        cli=self.access(mcp_os.configure_token(self.desk.root,"runner","Runner"))
        for who,program in ((admin,"whoami.exe"),(cli,mcp_os.system_executable("whoami.exe"))):
            job=self.call("os_program_start",who,program=program,confirm=True)
            status=self.call("os_process_wait",who,id=job["id"],seconds=8)
            self.assertEqual(status["exit_code"],0,status)
        for suffix in (".cmd",".bat"):
            batch=self.desk.root/("test args"+suffix)
            batch.write_bytes(b"@echo off\r\necho %1\r\n")
            job=self.call("os_program_start",admin,program=str(batch),arguments=["a & b"],confirm=True)
            status=self.call("os_process_wait",admin,id=job["id"],seconds=8)
            self.assertEqual(status["exit_code"],0,status)
            output=self.call("os_process_output",admin,id=job["id"],stream="stdout")
            self.assertEqual(base64.b64decode(output["data"]).strip(),b'"a & b"')
        job=self.call("os_program_start",admin,program="python",arguments=["-c","import time; time.sleep(20)"],
                      timeout=1,confirm=True)
        self.assertEqual(self.call("os_process_wait",admin,id=job["id"],seconds=10)["state"],"timeout")

    def test_program_revocation_stops_running_process(self):
        runner=self.program_token()
        job=self.call("os_program_start",runner,program="python",arguments=["-c","import time; time.sleep(20)"],
                      confirm=True)
        process=self.desk.os_management.processes[job["id"]]
        self.desk.post("/api/mcp/tokens/revoke",dict(id=runner["id"]))
        self.desk.os_management.reap()
        self.assertTrue(process.done.wait(8))
        self.assertEqual(process.state,"cancelled")
        self.call("os_program_start",runner,program="python",confirm=True,denied=True)

    def test_powershell_scripts_source_permissions_and_execution(self):
        self.profiles["profiles"]["operator"]["roots"]["exchange"]["run_scripts"]=True
        self.profiles["profiles"]["operator"]["roots"]["drafts"]={"rights":["read","write","replace","delete"]}
        self.save_profiles()
        names=["os_capabilities","os_script_list","os_script_get","os_script_validate","os_script_save",
               "os_script_delete","os_script_run","os_script_status","os_script_stop"]
        def issue(profile, tools):
            return self.access(self.desk.post("/api/mcp/tokens",dict(owner="Script editor",tools=tools,os_profile=profile)))
        writer=issue("operator",names)
        other_writer=issue("operator",names)
        observer=issue("remote",["os_script_list","os_script_get"])
        legacy=mcp_os.configure_token(self.desk.root,"operator","Legacy OS")
        self.call("os_script_list",self.access(legacy),root="exchange",denied=True)
        self.assertIn("exchange",self.call("os_capabilities",writer)["script_roots"])
        source="param([string]$Name,[switch]$Quiet)\nWrite-Output \"Привет, $Name\"\nif ($Quiet) { [Console]::Error.WriteLine('notice') }\n"
        parsed=self.call("os_script_validate",writer,source=source)
        self.assertTrue(parsed["valid"])
        self.assertEqual([parameter["name"] for parameter in parsed["parameters"]],["Name","Quiet"])
        invalid=self.call("os_script_validate",writer,source="param(")
        self.assertFalse(invalid["valid"])
        self.assertEqual(invalid["diagnostics"][0]["line"],1)
        args=dict(root="exchange",path="test.ps1")
        written=self.call("os_script_save",writer,**args,source=source,confirm=True)
        initial=written["sha256"]
        read=self.call("os_script_get",observer,**args)
        self.assertEqual((read["source"],read["sha256"]),(source,initial))
        self.assertEqual(self.call("os_script_list",observer,root="exchange")["paths"],["test.ps1"])
        self.call("os_script_save",observer,**args,source="bad",confirm=True,denied=True)
        self.call("os_script_save",writer,**args,source="bad",confirm=True,denied=True)
        self.call("os_script_run",writer,**args,sha256=initial,confirm=False,denied=True)
        self.call("os_script_run",writer,root="drafts",path="test.ps1",sha256=initial,confirm=True,denied=True)
        job=self.call("os_script_run",writer,**args,sha256=initial,confirm=True,parameters={"Name":"мир","Quiet":True})
        self.call("os_script_status",other_writer,id=job["id"],denied=True)
        result=self.call("os_script_status",writer,id=job["id"],wait=15)
        self.assertEqual(result["exit_code"],0,result)
        self.assertIn("Привет, мир",result["stdout"]["text"])
        self.assertIn("notice",result["stderr"]["text"])
        replacement="Start-Sleep -Seconds 30"
        saved=self.call("os_script_save",writer,**args,source=replacement,expected_sha256=initial,confirm=True)
        self.call("os_script_delete",writer,**args,expected_sha256=initial,confirm=True,denied=True)
        self.call("os_script_run",writer,**args,sha256=initial,confirm=True,denied=True)
        job=self.call("os_script_run",writer,**args,sha256=saved["sha256"],confirm=True)
        self.call("os_script_stop",writer,id=job["id"],confirm=True)
        self.assertEqual(self.call("os_script_status",writer,id=job["id"],wait=15)["state"],"cancelled")
        self.call("os_script_delete",writer,**args,expected_sha256=saved["sha256"],confirm=True)
        self.assertEqual(self.call("os_script_list",writer,root="exchange")["paths"],[])

    def test_binary_transfer_and_resume(self):
        server=LocalServer(("127.0.0.1",0),Handler)
        address="127.0.0.1:"+str(server.server_port)
        server.desk=self.desk
        server.hosts={address}
        server.active_posts=0
        server.request_lock=threading.Lock()
        worker=threading.Thread(target=server.serve_forever)
        worker.start()
        def finish():
            server.shutdown()
            worker.join()
            server.server_close()
        self.addCleanup(finish)
        opener=urllib.request.build_opener(urllib.request.ProxyHandler({}))
        def request(path, data=None, token=None):
            headers={"Content-Type":"application/octet-stream"}
            if token is not None:
                headers["Authorization"]="Bearer "+token
            return opener.open(urllib.request.Request("http://"+address+path,data,headers),timeout=10)
        payload=b"first"+bytes(range(256))*125
        sha=hashlib.sha256(payload).hexdigest()
        restricted=self.desk.post("/api/mcp/tokens",dict(owner="Restricted",os_profile="operator",
                                  tools=["os_upload_begin","os_transfer_cancel"]))
        access=self.access(restricted)
        self.assertEqual({tool["name"] for tool in self.rpc("tools/list",access)["tools"]},
                         {"os_upload_begin","os_transfer_cancel"})
        pending=self.call("os_upload_begin",access,root="exchange",relative="restricted.dt",
                          size=len(payload),sha256=sha)
        self.call("os_upload_chunk",access,denied=True,id=pending["id"],offset=0,data="Zg==")
        with self.assertRaises(urllib.error.HTTPError) as failure:
            request(pending["http_path"]+"?offset=0",payload[:5],restricted["token"])
        self.assertEqual(failure.exception.code,403)
        failure.exception.close()
        self.call("os_transfer_cancel",access,id=pending["id"])
        item=self.call("os_upload_begin",root="exchange",relative="sample.dt",size=len(payload),sha256=sha)
        path=item["http_path"]
        with self.assertRaises(urllib.error.HTTPError) as failure:
            request(path+"?offset=0",payload[:5])
        self.assertEqual(failure.exception.code,401)
        failure.exception.close()
        token=self.owner["token"]
        with request(path+"?offset=0",payload[:5],token) as response:
            self.assertEqual(json.load(response)["offset"],5)
        self.assertEqual(self.call("os_transfer_status",id=item["id"])["offset"],5)
        with request(path+"?offset=5",payload[5:],token) as response:
            self.assertEqual(json.load(response)["offset"],len(payload))
        self.call("os_upload_commit",id=item["id"])
        bad=self.call("os_upload_begin",root="exchange",relative="wrong.dt",size=1,sha256=sha)
        with request(bad["http_path"]+"?offset=0",b"x",token) as response:
            self.assertEqual(json.load(response)["offset"],1)
        self.call("os_upload_commit",id=bad["id"],denied=True)
        download=self.call("os_download_begin",root="exchange",relative="sample.dt")
        self.assertEqual(download["sha256"],sha)
        with request(download["http_path"]+"?offset=5",token=token) as response:
            self.assertEqual(response.read(),payload[5:])
            self.assertEqual(response.headers["X-Next-Offset"],str(len(payload)))
        self.call("os_transfer_cancel",id=download["id"])
        with self.desk.db() as db:
            events=mcp_access.snapshot(db)["events"]
        self.assertTrue(any(event["action"]=="os_transfer_http_get" and event["status"]=="success" for event in events))


if __name__=="__main__":
    unittest.main()
