"""HTTP gateway for trusted, registered 1C web clients."""
from http.client import HTTPConnection, HTTPSConnection, HTTPException
from http.cookies import SimpleCookie
import json
import re
from urllib.parse import urlsplit, urljoin, unquote, quote
import socket


def publication(db, identifier):
    row=db.execute("""SELECT b.kind,b.connection,p.alias,p.status,p.settings,s.settings
        FROM bases b JOIN registry_bases r ON r.base_id=b.id
        LEFT JOIN publications p ON p.base_id=b.id
        LEFT JOIN publication_servers s ON s.id=p.server_id
        WHERE b.id=? AND NOT EXISTS(SELECT 1 FROM archived_bases a WHERE a.id=b.id)""",(identifier,)).fetchone()
    if row:
        if row[0]=="web":
            return row[1]
        if row[2] and row[3]!="disabled" and row[5] and json.loads(row[4]).get("clients",True):
            return json.loads(row[5]).get("url","").rstrip("/")+"/"+row[2]+"/"
    return ""


def safe_path(path):
    for _ in range(5):
        if any(ord(ch)<32 or ch in "\\?#" for ch in path) or any(p.rstrip(" ") in (".","..") for p in path.split("/")):
            return False
        decoded=unquote(path)
        if decoded==path:
            return True
        path=decoded
    return False


def trusted(root, address):
    # A web client executes scripts in the panel origin. Never trust arbitrary imported URLs.
    host=address.hostname
    if not host or address.username is not None or address.password is not None:
        return False
    if address.scheme not in ("http","https") or not safe_path(address.path) or not address.path.strip("/"):
        return False
    if host in {"localhost","127.0.0.1","::1",socket.gethostname().lower()} and address.port in (None,80,443):
        return True
    config=root/"trusted-publications.txt"
    return config.is_file() and address.geturl().rstrip("/") in {
        line.strip().rstrip("/") for line in config.read_text(encoding="utf-8-sig").splitlines()}


def forward(handler):
    try:
        return proxy(handler)
    except (OSError,ValueError,HTTPException,UnicodeError):
        return handler.answer({"error":"Веб-сервер 1С недоступен или вернул некорректный ответ."},502)


def proxy(h):
    url=urlsplit(h.path)
    match=re.fullmatch(r"/client/([a-f0-9]{32})/(.*)",url.path)
    if not match or not safe_path(match[2]):
        return h.answer({},404)
    if h.headers.get("Sec-Fetch-Site") not in (None,"same-origin","none"):
        return h.answer({},403)
    if h.command=="POST":
        origin=urlsplit(h.headers.get("Origin",""))
        if origin.netloc!=h.headers["Host"] or origin.scheme not in ("http","https"):
            return h.answer({},403)
    if h.headers.get("Transfer-Encoding") or len(h.headers.get_all("Content-Length",[]))>1:
        return h.answer({},400)
    size=int(h.headers.get("Content-Length","0"))
    if not 0<=size<=64*1024*1024:
        return h.answer({},413)
    desk=h.server.desk
    with desk.db() as db:
        target=publication(db,match[1])
    if not target:
        return h.answer({},404)
    address=urlsplit(target)
    if not trusted(desk.root,address):
        return h.answer({"error":"Для доступа через панель добавьте полный адрес доверенной публикации в trusted-publications.txt в каталоге данных Диспетчера."},403)
    prefix="/client/"+match[1]+"/"
    base=quote(address.path.rstrip("/")+"/",safe="/%:@-._~")
    path=base+match[2]
    query=url.query or (address.query if not match[2] else "")
    if query:
        path+="?"+query
    headers={k:v for k,v in h.headers.items() if k.lower() in {
        "accept","accept-language","content-type","user-agent","range","if-modified-since","if-none-match",
        "x-requested-with","vrs-session","vrs-sessionid","vrs-request","vrs-version"} or k.lower().startswith(("vrs-","x-1c-"))}
    cookies=SimpleCookie()
    cookies.load(h.headers.get("Cookie",""))
    tag="d1c_"+match[1]+"_"
    selected=[key[len(tag):]+"="+v.coded_value for key,v in cookies.items() if key.startswith(tag)]
    if selected:
        headers["Cookie"]="; ".join(selected)
    connection=(HTTPSConnection if address.scheme=="https" else HTTPConnection)(address.hostname,address.port,timeout=90)
    try:
        body=h.rfile.read(size) if size else None
        connection.request(h.command,path,body,headers)
        response=connection.getresponse()
        location=response.getheader("Location")
        if location:
            dest=urlsplit(urljoin(address.scheme+"://"+address.netloc+path,location))
            if (dest.scheme,dest.netloc)!=(address.scheme,address.netloc) or not safe_path(dest.path) or not dest.path.startswith(base):
                return h.answer({"error":"Перенаправление за пределы публикации запрещено."},502)
            location=prefix+dest.path[len(base):]+("?"+dest.query if dest.query else "")+("#"+dest.fragment if dest.fragment else "")
        h.send_response(response.status)
        h.send_header("Cache-Control","private, no-store")
        h.send_header("Referrer-Policy","same-origin")
        h.send_header("Content-Security-Policy","worker-src blob:; frame-ancestors 'self'")
        h.send_header("Connection","close")
        h.close_connection=True
        if location:
            h.send_header("Location",location)
        for k,v in response.getheaders():
            if "\r" in v or "\n" in v:
                continue
            if k.lower() in {"content-type","content-encoding","content-disposition","content-range","accept-ranges","etag","last-modified"} or k.lower().startswith(("vrs-","x-1c-")):
                h.send_header(k,v)
            if k.lower()=="set-cookie":
                jar=SimpleCookie()
                jar.load(v)
                for key,m in jar.items():
                    m["domain"]=""
                    m["path"]=prefix
                    m["samesite"]="Lax"
                    h.send_header("Set-Cookie",tag+m.OutputString())
        h.end_headers()
        try:
            while chunk:=response.read(65536):
                h.wfile.write(chunk)
        except (OSError,HTTPException):
            h.close_connection=True
    finally:
        connection.close()
