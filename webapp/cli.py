"""Командная строка локального Диспетчера 1С."""
import argparse
import getpass
import accounts
from http.cookiejar import CookieJar
import json
import os
from pathlib import Path
import sqlite3
import sys
import time
import urllib.error
import urllib.request

import mcp_os
import mcp_server


def main(argv=None):
    if not sys.stdout.isatty():
        sys.stdout.reconfigure(encoding="utf-8")
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--port",type=int,default=8791)
    parser.add_argument("--data",dest="profile",type=Path,help="Каталог данных диспетчера")
    parser.add_argument("--service",action="store_true",help="Использовать профиль службы Windows")
    parser.add_argument("--user",default="admin",help="Локальный пользователь Диспетчера")
    parser.add_argument("--password-stdin",action="store_true",help="Прочитать пароль одной строкой со стандартного ввода")
    commands=parser.add_subparsers(dest="command",required=True)
    for name in ("bases","actions","packages","backups","jobs","schedules"):
        commands.add_parser(name)
    report=commands.add_parser("report")
    report.add_argument("id")
    mcp=commands.add_parser("mcp-token",help="Выпустить или отозвать токен MCP для выбранных баз")
    mcp.add_argument("base_ids",nargs="*",metavar="BASE_ID")
    mcp.add_argument("--revoke",action="store_true")
    mcp.add_argument("--data",type=Path,help="Каталог данных диспетчера")
    designer=mcp.add_mutually_exclusive_group()
    designer.add_argument("--designer",dest="designer",action="store_const",const="read",default="",
                          help="Разрешить просмотр исходников и чтение через агент Конфигуратора")
    designer.add_argument("--designer-admin",dest="designer",action="store_const",const="admin",
                          help="Разрешить изменения и произвольные команды агента Конфигуратора")
    os_token=commands.add_parser("mcp-os-token",help="Выпустить или отозвать токен для профиля ОС")
    os_token.add_argument("profile_or_id",metavar="ПРОФИЛЬ_ИЛИ_ID")
    os_token.add_argument("--owner",help="Имя получателя токена")
    os_token.add_argument("--revoke",action="store_true")
    stop=commands.add_parser("stop",help="Остановить свободный диспетчер перед заменой файлов")
    stop.add_argument("--confirm",action="store_true",required=True)
    run=commands.add_parser("run")
    run.add_argument("base_id")
    run.add_argument("action")
    for arg in ("package-id","artifact-id","extension","storage-id","archive-mode"):
        run.add_argument("--"+arg)
    run.add_argument("--confirm",action="store_true",help="Подтвердить изменение выбранной базы")
    run.add_argument("--wait",action="store_true",help="Дождаться завершения и вернуть отчёт")
    args=parser.parse_args(argv)
    if not 1<=args.port<=65535:
        parser.error("Неверный порт")
    return_path=Path(os.environ["ProgramData"])/"Dispatcher1C-Service" if args.service else Path(os.environ["LOCALAPPDATA"])/"Dispatcher1C"
    directory=args.profile or return_path
    port=8792 if args.service and args.port==8791 else args.port
    url=f"http://127.0.0.1:{port}"
    opener=urllib.request.build_opener(urllib.request.ProxyHandler({}),urllib.request.HTTPCookieProcessor(CookieJar()))
    def request(path,payload=None,token=""):
        body=json.dumps(payload,ensure_ascii=False).encode() if payload is not None else None
        req=urllib.request.Request(url+path,data=body,headers={"Content-Type":"application/json","X-CSRF":token})
        with opener.open(req,timeout=120) as response:
            return json.load(response)
    logged_in=False
    try:
        status=0
        password=(sys.stdin.buffer.readline(65538).decode("utf-8").rstrip("\r\n") if args.password_stdin
                  else getpass.getpass("Пароль Диспетчера: "))
        if args.command in ("mcp-token","mcp-os-token"):
            target=getattr(args,"data",None) or directory
            with sqlite3.connect((target/"desk.sqlite3").resolve().as_uri()+"?mode=ro",uri=True) as db:
                db.row_factory=sqlite3.Row
                row=db.execute("SELECT id,verifier FROM panel_users WHERE normalized=? AND enabled",
                               (accounts.clean(args.user).casefold(),)).fetchone()
                if not row or not accounts.matches(password,row["verifier"]) or "mcp" not in accounts.local_user(db,row["id"])["rights"]:
                    raise ValueError("Нет доступа к управлению токенами MCP.")
            db.close()
        else:
            request("/api/auth/login",dict(login=args.user,password=password))
            logged_in=True
        if args.command=="mcp-os-token":
            output=mcp_os.configure_token(directory,args.profile_or_id,owner=args.owner,revoke=args.revoke)
        elif args.command=="mcp-token":
            if bool(args.base_ids)==args.revoke or (args.revoke and args.designer):
                mcp.error("Укажите идентификаторы баз или флаг --revoke.")
            output=mcp_server.configure_token(args.data or directory,args.base_ids,revoke=args.revoke,designer=args.designer)
        elif args.command=="report":
            output=request("/api/jobs/"+args.id)
        else:
            state=request("/api/state")
            if args.command=="stop":
                output=request("/api/stop",{"confirm":True},state["token"])
            elif args.command=="run":
                payload={k:v for k,v in vars(args).items() if k in
                         ("base_id","action","package_id","artifact_id","extension","storage_id","archive_mode","confirm") and v is not None}
                output=request("/api/jobs",payload,state["token"])
                if args.wait:
                    job_id=output["id"]
                    while True:
                        output=request("/api/jobs/"+job_id)
                        if output["job"]["status"] not in ("queued","running"):
                            break
                        time.sleep(1)
                    status=0 if output["job"]["status"]=="success" else 2
            elif args.command=="backups":
                output=[]
                cursor=None
                while True:
                    page=request("/api/backups"+(f"?before={cursor}" if cursor else ""))
                    output.extend(page["items"])
                    cursor=page["next_before"]
                    if cursor is None:
                        break
            else:
                output=state[args.command]
        print(json.dumps(output,ensure_ascii=False,indent=2))
        return status
    except urllib.error.HTTPError as exc:
        try:
            msg=json.load(exc)["error"]
        except (ValueError,TypeError,KeyError):
            msg=str(exc)
    except (OSError,ValueError,sqlite3.Error,EOFError) as exc:
        msg=str(exc)
    finally:
        if logged_in and args.command!="stop":
            try:
                request("/api/auth/logout",{})
            except (OSError,ValueError):
                pass
    print(msg,file=sys.stderr)
    return 1


if __name__=="__main__":
    sys.exit(main())
