"""Exercise MCP over an actual reverse SSH forward on the loopback interface."""
import asyncio
import base64
from concurrent.futures import Future
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
import http.client
import json
from pathlib import Path
import select
import socket
import tempfile
import threading
import time
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from app import Desk, tunnel_listener
import mcp_tunnel
from ssh_http_relay import relay_tls_context, serve_relay


def until(predicate, seconds=8):
    deadline=time.monotonic()+seconds
    while time.monotonic()<deadline:
        if result:=predicate():
            return result
        time.sleep(.04)
    raise AssertionError("Timed out waiting for the tunnel")


@contextmanager
def ssh_relay(ssh, password, public_key=None):
    """Test SSH peer that binds the requested loopback port and relays one HTTP request per channel."""
    host_key=ssh.RSAKey.generate(2048)
    calls=[]
    stop=threading.Event()
    connections=[]

    class Peer(ssh.ServerInterface):
        def __init__(self):
            self.listeners=[]

        def check_auth_password(self,username,supplied):
            calls.append("password")
            return ssh.AUTH_SUCCESSFUL if (username,supplied)==("tester",password) else ssh.AUTH_FAILED

        def check_auth_publickey(self,username,key):
            calls.append("key")
            if username=="tester" and public_key and key.get_base64()==public_key:
                return ssh.AUTH_SUCCESSFUL
            return ssh.AUTH_FAILED

        def check_port_forward_request(self,address,port):
            calls.append((address,port))
            if address!=mcp_tunnel.LOOPBACK:
                return False
            listener=socket.socket()
            try:
                listener.bind((address,port))
                listener.listen()
                listener.settimeout(.1)
            except OSError:
                listener.close()
                return False
            self.listeners.append(listener)
            return port

    def serve(transport):
        peer=Peer()
        try:
            transport.add_server_key(host_key)
            transport.start_server(server=peer)
            while transport.is_active() and not stop.is_set():
                listeners=list(peer.listeners)
                if not listeners:
                    stop.wait(.02)
                    continue
                ready,_,_=select.select(listeners,[],[],.1)
                if not ready:
                    continue
                listener=ready[0]
                try:
                    client,origin=listener.accept()
                except TimeoutError:
                    continue
                with client,transport.open_forwarded_tcpip_channel(origin,listener.getsockname()) as channel:
                    client.settimeout(4)
                    channel.settimeout(4)
                    request=b""
                    while b"\r\n\r\n" not in request:
                        block=client.recv(65536)
                        if not block:
                            break
                        request+=block
                    if not request:
                        continue
                    headers,body=request.split(b"\r\n\r\n",1)
                    size=next((int(line.split(b":",1)[1]) for line in headers.splitlines()
                               if line.lower().startswith(b"content-length:")),0)
                    while len(body)<size:
                        body+=client.recv(65536)
                    channel.sendall(headers+b"\r\n\r\n"+body)
                    while block:=channel.recv(65536):
                        client.sendall(block)
        except (OSError, EOFError, ssh.SSHException):
            pass
        finally:
            transport.close()
            for listener in peer.listeners:
                listener.close()

    with socket.socket() as incoming:
        incoming.bind((mcp_tunnel.LOOPBACK,0))
        incoming.listen()
        incoming.settimeout(.1)

        def accept():
            while not stop.is_set():
                try:
                    client,_=incoming.accept()
                except TimeoutError:
                    continue
                transport=ssh.Transport(client)
                worker=threading.Thread(target=serve,args=(transport,),daemon=True)
                connections.append((transport,worker))
                worker.start()

        thread=threading.Thread(target=accept,daemon=True)
        thread.start()
        try:
            yield SimpleNamespace(port=incoming.getsockname()[1], fingerprint=mcp_tunnel.fingerprint(host_key),
                                  calls=calls,connections=connections)
        finally:
            stop.set()
            thread.join(3)
            for transport,worker in connections:
                transport.close()
                worker.join(3)


@contextmanager
def http_relay(ssh_port, token, tls=None):
    ready=Future()

    async def serve():
        async with serve_relay(mcp_tunnel.LOOPBACK,0,ssh_port,token,tls=tls) as server:
            stop=asyncio.Event()
            ready.set_result((server.sockets[0].getsockname()[1],asyncio.get_running_loop(),stop))
            await stop.wait()

    def run():
        try:
            asyncio.run(serve())
        except Exception as exc:
            if not ready.done():
                ready.set_exception(exc)
            else:
                raise

    worker=threading.Thread(target=run,daemon=True)
    worker.start()
    port,loop,stop=ready.result(timeout=5)
    try:
        scheme="wss" if tls else "ws"
        yield f"{scheme}://127.0.0.1:{port}/ssh"
    finally:
        loop.call_soon_threadsafe(stop.set)
        worker.join(5)
        if worker.is_alive():
            raise AssertionError("HTTP relay failed to stop")


class MCPTunnelTests(unittest.TestCase):
    def setUp(self):
        try:
            self.ssh=mcp_tunnel.ssh_library()
        except mcp_tunnel.AgentError as exc:
            self.skipTest(str(exc))
        directory=tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.desk=Desk(Path(directory.name)/"profile")
        self.control=SimpleNamespace(desk=self.desk,request_lock=threading.Lock(),active_posts=0,startup_gate=None)
        self.base=self.desk.post("/api/bases",dict(name="Test",kind="file",connection=str(self.desk.root/"base")))["id"]
        self.token=self.desk.post("/api/mcp/tokens",dict(owner="Probe",grants={self.base:["data_read"]}))

    def settings(self,relay,**overrides):
        with socket.socket() as port:
            port.bind((mcp_tunnel.LOOPBACK,0))
            remote_port=port.getsockname()[1]
        return dict(dict(host=mcp_tunnel.LOOPBACK,ssh_port=relay.port,username="tester",method="password",
                         password="temporary password",fingerprint=relay.fingerprint,remote_port=remote_port,
                         enabled=True),**overrides)

    def test_password_forward_limits_access_and_reconnects(self):
        with ssh_relay(self.ssh,"temporary password") as relay:
            self.exercise_password_forward(relay,self.settings(relay))

    def test_http_forward_limits_access_and_reconnects(self):
        from websockets.exceptions import InvalidStatus
        from websockets.sync.client import connect

        tunnel=self.desk.mcp_tunnel
        token="r"*43
        with ssh_relay(self.ssh,"temporary password") as relay, http_relay(relay.port,token) as url:
            settings=self.settings(relay,transport="http",relay_url=url,relay_token=token)
            with self.assertRaisesRegex(ValueError,"токен"):
                tunnel.inspect_host(dict(settings,relay_token="w"*43))
            for endpoint,status in ((url,401),(url.replace("/ssh","/"),404)):
                with self.assertRaises(InvalidStatus) as error:
                    connect(endpoint,open_timeout=3)
                self.assertEqual(error.exception.response.status_code,status)
            self.assertEqual(relay.connections,[])
            with self.assertRaisesRegex(ValueError,"wss://"):
                tunnel.inspect_host(dict(settings,relay_url="ws://example.test/ssh"))

            self.exercise_password_forward(relay,settings)
            saved=Desk(self.desk.root).mcp_tunnel
            self.assertTrue(saved.snapshot()["has_relay_token"])
            self.assertNotIn(token,json.dumps(saved.snapshot()))
            with self.desk.db() as db:
                self.assertNotEqual(saved.stored_relay_secret(db),token.encode())
            self.assertEqual(saved.inspect_host(dict(settings,relay_token=""))["fingerprint"],relay.fingerprint)
            with self.assertRaisesRegex(ValueError,"токен"):
                saved.inspect_host(dict(settings,relay_url="wss://other.example.test/ssh",relay_token=""))

    def test_self_signed_wss_uses_ssh_host_fingerprint(self):
        from cryptography import x509
        from cryptography.hazmat.primitives import hashes, serialization
        from cryptography.hazmat.primitives.asymmetric import rsa

        key=rsa.generate_private_key(public_exponent=65537,key_size=2048)
        name=x509.Name([x509.NameAttribute(x509.NameOID.COMMON_NAME,"relay.test")])
        now=datetime.now(timezone.utc)
        cert=(x509.CertificateBuilder().subject_name(name).issuer_name(name).public_key(key.public_key())
              .serial_number(x509.random_serial_number()).not_valid_before(now-timedelta(days=1))
              .not_valid_after(now+timedelta(days=1)).sign(key,hashes.SHA256()))
        cert_file=self.desk.root/"relay.pem"
        key_file=self.desk.root/"relay.key"
        cert_file.write_bytes(cert.public_bytes(serialization.Encoding.PEM))
        key_file.write_bytes(key.private_bytes(serialization.Encoding.PEM,
                                              serialization.PrivateFormat.PKCS8,serialization.NoEncryption()))
        tls=relay_tls_context(cert_file,key_file)
        token="r"*43
        tunnel=self.desk.mcp_tunnel
        with ssh_relay(self.ssh,"temporary password") as relay, http_relay(relay.port,token,tls=tls) as url:
            settings=self.settings(relay,transport="http",relay_url=url,relay_token=token)
            self.assertEqual(tunnel.inspect_host(settings)["fingerprint"],relay.fingerprint)
            with self.assertRaisesRegex(ValueError,"не совпадает"):
                tunnel.check(dict(settings,fingerprint="SHA256:"+"A"*43))
            self.assertEqual(relay.calls,[])
            self.assertIn("открыл",tunnel.check(settings)["message"])

    def exercise_password_forward(self,relay,settings):
        tunnel=self.desk.mcp_tunnel
        self.assertEqual(tunnel.snapshot()["status"]["state"],"disabled")
        self.assertEqual(tunnel.inspect_host(settings)["fingerprint"],relay.fingerprint)
        with self.assertRaisesRegex(ValueError,"не совпадает"):
            tunnel.check({**settings,"fingerprint":"SHA256:"+"A"*43})
        self.assertEqual(relay.calls,[])
        saved=tunnel.save(settings)
        self.assertTrue(saved["has_password"])
        self.assertNotIn(settings["password"],json.dumps(saved))
        with self.desk.db() as db:
            _,encrypted,_,_=tunnel.read(db)
            self.assertNotEqual(encrypted,settings["password"].encode())
        self.assertTrue(Desk(self.desk.root).mcp_tunnel.snapshot()["settings"]["enabled"])

        worker=threading.Thread(target=tunnel.run,args=(lambda origins:tunnel_listener(self.control,origins),),
                                daemon=True)
        worker.start()
        try:
            until(lambda:tunnel.snapshot()["status"]["state"]=="active")
            self.assertEqual(tunnel.check({**settings,"password":"","relay_token":""})["message"],
                             mcp_tunnel.STATUS["active"])
            self.assertIn((mcp_tunnel.LOOPBACK,settings["remote_port"]),relay.calls)

            def rpc(path="/mcp",host=f"127.0.0.1:{settings['remote_port']}",origin=None,token=None):
                conn=http.client.HTTPConnection(mcp_tunnel.LOOPBACK,settings["remote_port"],timeout=4)
                headers={"Host":host,"Content-Type":"application/json","Accept":"application/json, text/event-stream"}
                if origin:
                    headers["Origin"]=origin
                if token:
                    headers["Authorization"]="Bearer "+token
                try:
                    conn.request("POST",path,json.dumps({"jsonrpc":"2.0","id":1,"method":"tools/list",
                                                         "params":{}}),headers)
                    response=conn.getresponse()
                    content=response.read()
                    return response.status,json.loads(content) if content else None
                finally:
                    conn.close()

            self.assertEqual(rpc("/")[0],404)
            self.assertEqual(rpc("/api/state")[0],404)
            self.assertEqual(rpc("/api/mcp/tunnel")[0],404)
            self.assertEqual(rpc(host="wrong.example.test")[0],403)
            self.assertEqual(rpc(origin="http://mcp.example.test")[0],403)
            self.assertEqual(rpc()[0],401)
            self.assertEqual(rpc(host=f"127.0.0.1:{settings['remote_port']}")[0],401)
            status,body=rpc(origin=f"http://127.0.0.1:{settings['remote_port']}",token=self.token["token"])
            self.assertEqual(status,200)
            tools={tool["name"] for tool in body["result"]["tools"]}
            self.assertIn("query_infobase",tools)
            self.assertNotIn("write_catalog_item",tools)

            relay.connections[-1][0].close()
            until(lambda:relay.calls.count((mcp_tunnel.LOOPBACK,settings["remote_port"]))>=2 and
                  tunnel.snapshot()["status"]["state"]=="active")
            self.assertEqual(rpc(token=self.token["token"])[0],200)
            self.desk.post("/api/mcp/tokens/revoke",{"id":self.token["id"]})
            self.assertEqual(rpc(token=self.token["token"])[0],401)
            self.assertEqual(tunnel.disable()["status"]["state"],"disabled")
            self.assertFalse(Desk(self.desk.root).mcp_tunnel.snapshot()["settings"]["enabled"])
        finally:
            self.desk.stopping.set()
            tunnel.close()
            worker.join(8)
            self.assertFalse(worker.is_alive())

    def test_generated_key_and_port_probe(self):
        tunnel=self.desk.mcp_tunnel
        public=tunnel.make_key()["public_key"]
        self.assertEqual(tunnel.make_key()["public_key"],public)
        with ssh_relay(self.ssh,None,public_key=public.split()[1]) as relay:
            settings=self.settings(relay,method="key",password="",enabled=False)
            self.assertIn("открыл",tunnel.check(settings)["message"])
            self.assertEqual(relay.calls,["key",(mcp_tunnel.LOOPBACK,settings["remote_port"])])
            tunnel.save(settings)
            self.assertEqual(tunnel.snapshot()["public_key"],public)
            self.assertFalse(tunnel.snapshot()["has_password"])
            with socket.socket() as occupied:
                occupied.bind((mcp_tunnel.LOOPBACK,0))
                occupied.listen()
                with self.assertRaisesRegex(ValueError,"не открыл"):
                    tunnel.check({**settings,"remote_port":occupied.getsockname()[1]})

    def test_web_panel_and_mcp_use_distinct_ports(self):
        tunnel=self.desk.mcp_tunnel
        with ssh_relay(self.ssh,"temporary password") as relay:
            with socket.socket() as reservation:
                reservation.bind((mcp_tunnel.LOOPBACK,0))
                settings=self.settings(relay,web_enabled=True,web_port=reservation.getsockname()[1])
            with self.assertRaisesRegex(ValueError,"разные удалённые порты"):
                tunnel.save(dict(settings,web_port=settings["remote_port"]))
            protected=tunnel.save(settings)
            self.assertTrue(protected["settings"]["web_auth_required"])
            panel_password=protected["web_password"]
            self.assertTrue(panel_password)
            self.assertEqual(tunnel.save(settings)["web_password"],panel_password)
            worker=threading.Thread(target=tunnel.run,args=(
                lambda origins:tunnel_listener(self.control,origins),
                lambda access:tunnel_listener(self.control,None,access)),daemon=True)
            worker.start()
            try:
                until(lambda:tunnel.snapshot()["status"]["state"]=="active")
                self.assertIn((mcp_tunnel.LOOPBACK,settings["remote_port"]),relay.calls)
                self.assertIn((mcp_tunnel.LOOPBACK,settings["web_port"]),relay.calls)
                auth="Basic "+base64.b64encode(("panel:"+panel_password).encode()).decode()

                def request(port,path,headers=None,data=None):
                    conn=http.client.HTTPConnection(mcp_tunnel.LOOPBACK,port,timeout=4)
                    try:
                        conn.request("GET" if data is None else "POST",path,headers=headers or {},body=data)
                        response=conn.getresponse()
                        return response.status,response.read()
                    finally:
                        conn.close()

                web=settings["web_port"]
                self.assertEqual(request(web,"/")[0],401)
                self.assertEqual(request(web,"/api/state")[0],401)
                headers={"Authorization":auth}
                self.assertEqual(request(web,"/",headers)[0],200)
                self.assertEqual(request(web,"/mcp",headers)[0],404)
                for host in (f"192.168.0.51:{web}","panel.example.test","[fd00::51]:8791"):
                    with self.subTest(host=host):
                        self.assertEqual(request(web,"/",{"Host":host})[0],401)
                        self.assertEqual(request(web,"/",dict(headers,Host=host))[0],200)
                self.assertEqual(request(web,"/",dict(headers,Host=""))[0],403)
                status,body=request(web,"/api/state",headers)
                self.assertEqual(status,200)
                csrf=json.loads(body)["token"]
                self.assertEqual(request(web,"/api/settings",dict(headers,**{
                    "Content-Type":"application/json","X-CSRF":csrf}),b'{"job_workers":2}')[0],200)
                self.assertEqual(self.desk.state()["job_workers"],2)
                self.assertEqual(request(settings["remote_port"],"/")[0],404)

                web_forward=(mcp_tunnel.LOOPBACK,web)

                def set_panel_auth(required,headers=None):
                    count=relay.calls.count(web_forward)
                    status,body=request(web,"/api/mcp/tunnel",dict(headers or {},**{
                        "Content-Type":"application/json","X-CSRF":csrf}),
                        json.dumps(dict(settings,password="",web_auth_required=required)).encode())
                    self.assertEqual(status,200)
                    self.assertEqual(relay.calls.count(web_forward),count)
                    return json.loads(body)

                opened=set_panel_auth(False,headers)
                self.assertFalse(opened["settings"]["web_auth_required"])
                self.assertEqual(opened["web_password"],"")
                for host in (f"localhost:{web}",f"192.168.0.51:{web}",f"[fd00::51]:{web}"):
                    self.assertEqual(request(web,"/",{"Host":host})[0],200,host)
                self.assertEqual(request(web,"/api/state",{"Host":f"unknown.example.test:{web}"})[0],403)
                self.assertTrue(mcp_tunnel.panel_host_allowed(f"relay.example.test:{web}","relay.example.test"))
                self.assertEqual(request(web,"/mcp")[0],404)
                self.assertEqual(request(settings["remote_port"],"/mcp")[0],401)
                status,body=request(web,"/api/state")
                self.assertEqual(status,200)
                self.assertEqual(json.loads(body)["token"],csrf)
                self.assertEqual(request(web,"/api/settings",{"Content-Type":"application/json"},
                                         b'{"job_workers":3}')[0],403)
                self.assertEqual(request(web,"/api/settings",{"Content-Type":"application/json","X-CSRF":csrf},
                                         b'{"job_workers":3}')[0],200)
                self.assertEqual(self.desk.state()["job_workers"],3)

                self.assertEqual(set_panel_auth(True)["web_password"],panel_password)
                self.assertEqual(request(web,"/")[0],401)
                self.assertEqual(request(web,"/",headers)[0],200)
            finally:
                self.desk.stopping.set()
                tunnel.close()
                worker.join(8)
                self.assertFalse(worker.is_alive())

    def test_password_is_only_generated_when_panel_requires_it(self):
        tunnel=self.desk.mcp_tunnel
        relay=SimpleNamespace(port=22,fingerprint="SHA256:"+"A"*43)
        settings=self.settings(relay,enabled=False,web_enabled=True,web_auth_required=False)
        self.assertEqual(tunnel.save(settings)["web_password"],"")
        with self.desk.db() as db:
            self.assertEqual(tunnel.panel_password(db),"")
        reopened=Desk(self.desk.root).mcp_tunnel
        self.assertFalse(reopened.snapshot()["settings"]["web_auth_required"])
        protected=reopened.save(dict(settings,password="",web_auth_required=True))
        self.assertTrue(protected["web_password"])
        with self.desk.db() as db:
            db.execute("UPDATE mcp_tunnel SET settings=json_remove(settings,'$.web_auth_required') WHERE id=1")
        legacy=Desk(self.desk.root).mcp_tunnel.snapshot()
        self.assertTrue(legacy["settings"]["web_auth_required"])
        self.assertEqual(legacy["web_password"],protected["web_password"])
        with self.assertRaises(ValueError):
            tunnel.save(dict(settings,web_auth_required="false"))

    def test_agent_mode_authenticates_with_the_selected_key(self):
        chosen=self.ssh.RSAKey.generate(2048)
        other=self.ssh.RSAKey.generate(2048)
        public=f"{chosen.get_name()} {chosen.get_base64()}"
        tunnel=self.desk.mcp_tunnel
        with ssh_relay(self.ssh,None,public_key=chosen.get_base64()) as relay:
            settings=self.settings(relay,method="agent",password="",agent_public_key=public,enabled=False)
            saved=tunnel.save(settings)
            self.assertEqual(saved["settings"]["agent_public_key"],public)
            with patch.object(self.ssh,"Agent",return_value=SimpleNamespace(get_keys=lambda:[other],close=lambda:None)):
                with self.assertRaisesRegex(ValueError,"не предоставил ключ"):
                    tunnel.check(settings)
            with patch.object(self.ssh,"Agent",return_value=SimpleNamespace(get_keys=lambda:[other,chosen],close=lambda:None)):
                self.assertIn("открыл",tunnel.check(settings)["message"])

    def test_import_encrypted_key_and_reopen_profile(self):
        from cryptography.hazmat.primitives import serialization
        from cryptography.hazmat.primitives.asymmetric import ed25519

        identity=ed25519.Ed25519PrivateKey.generate()
        public=identity.public_key().public_bytes(serialization.Encoding.OpenSSH,serialization.PublicFormat.OpenSSH)
        private=identity.private_bytes(serialization.Encoding.PEM,serialization.PrivateFormat.OpenSSH,
                                       serialization.BestAvailableEncryption(b"key password"))
        tunnel=self.desk.mcp_tunnel
        previous=tunnel.make_key()["public_key"]
        with ssh_relay(self.ssh,None,public_key=public.decode().split()[1]) as relay:
            pasted="\n".join("\\"+line+"\\" for line in private.decode().splitlines())
            settings=self.settings(relay,method="key",password="",enabled=False,
                private_key=pasted,key_passphrase="key password")
            with self.assertRaisesRegex(ValueError,"Это закрытый ключ"):
                tunnel.save(dict(settings,method="agent",agent_public_key=pasted))
            with self.assertRaisesRegex(ValueError,"закрытый ключ"):
                tunnel.save(dict(settings,key_passphrase="incorrect"))
            self.assertEqual(tunnel.snapshot()["public_key"],previous)
            self.assertIn("открыл",tunnel.check(settings)["message"])
            self.assertEqual(tunnel.snapshot()["public_key"],previous)
            saved=tunnel.save(settings)
            self.assertTrue(saved["public_key"].startswith(public.decode()+" "))
            self.assertNotIn("key password",json.dumps(saved))
            self.assertNotIn("private_key",json.dumps(saved))
            with self.desk.db() as db:
                options,_,encrypted,_=tunnel.read(db)
                self.assertNotIn(b"PRIVATE KEY",encrypted)
                options["public_url"]="https://old.example.test/mcp"
                db.execute("UPDATE mcp_tunnel SET settings=?",(json.dumps(options),))
            reopened=Desk(self.desk.root).mcp_tunnel
            self.assertNotIn("public_url",reopened.snapshot()["settings"])
            self.assertNotIn("relay_url",reopened.snapshot())
            self.assertIn("открыл",reopened.check(dict(settings,private_key="",key_passphrase=""))["message"])
