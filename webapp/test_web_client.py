import http.client,contextlib
from http.server import BaseHTTPRequestHandler,ThreadingHTTPServer
import tempfile
import threading
import unittest
from pathlib import Path
import app


class Endpoint(BaseHTTPRequestHandler):
    def do_GET(self):
        self.server.request_seen=(self.path,self.headers,self.rfile.read(int(self.headers.get("Content-Length",0))))
        self.send_response(200)
        self.send_header("Set-Cookie","sid=abc; HttpOnly; Path=/")
        self.end_headers()
        self.wfile.write(b"ok")
    do_POST=do_GET


class WebClient(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.desk=app.Desk(Path(tmp.name)/"data")
        self.addCleanup(self.desk.os_management.close)
        self.backend=self.serve(Endpoint)
        self.panel=self.serve(app.Handler)
        self.panel.desk=self.desk
        import test_panel_login
        self.cookie=test_panel_login.cookie(self.desk,self.panel.server_port)
        self.host="127.0.0.1:"+str(self.panel.server_port)
        self.panel.hosts={self.host}

    def serve(self,handler):
        server=ThreadingHTTPServer(("127.0.0.1",0),handler)
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        threading.Thread(target=server.serve_forever,args=(.01,),daemon=True).start()
        return server

    def request(self,path,headers=None,data=None):
        with contextlib.closing(http.client.HTTPConnection(self.host,timeout=5)) as conn:
            headers=dict(headers or {})
            headers["Cookie"]=self.cookie+"; "+headers.get("Cookie","")
            conn.request("GET" if data is None else "POST",path,data,headers)
            response=conn.getresponse()
            return response.status,response.headers,response.read()

    def test_gateway(self):
        address="http://127.0.0.1:%s/erp/"%self.backend.server_port
        with self.desk.db() as db:
            key=self.desk.save_base(db,dict(name="ERP",kind="web",connection=address))
        prefix="/client/"+key+"/"
        self.assertEqual(self.request(prefix)[0],403)
        (self.desk.root/"trusted-publications.txt").write_text(address)
        status,headers,data=self.request(prefix+"a.js?x=3",{"Authorization":"Basic panel","Cookie":"panel=private"})
        self.assertEqual((status,data),(200,b"ok"))
        self.assertIn("Path="+prefix,headers["Set-Cookie"])
        path,h,_=self.backend.request_seen
        self.assertEqual(path,"/erp/a.js?x=3")
        self.assertNotIn("Authorization",h)
        self.assertNotIn("Cookie",h)
        self.assertEqual(self.request(prefix+"%252e%252e/admin")[0],404)
        self.assertEqual(self.request(prefix+"login",{},b"x")[0],403)
        self.assertEqual(self.request(prefix+"login",{"Origin":"http://"+self.host,
            "Cookie":headers["Set-Cookie"].split(";")[0]},b"x")[0],200)
        _,h,body=self.backend.request_seen
        self.assertEqual((h["Cookie"],body),("sid=abc",b"x"))
