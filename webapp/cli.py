"""Командная строка локального Диспетчера 1С."""
import argparse
import json
import os
from pathlib import Path
import sqlite3
import sys
import time
import urllib.error
import urllib.request

import mcp_server


def main(argv=None):
    if not sys.stdout.isatty():
        sys.stdout.reconfigure(encoding="utf-8")
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--port",type=int,default=8791)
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
    stop=commands.add_parser("stop",help="Остановить свободный диспетчер перед заменой файлов")
    stop.add_argument("--confirm",action="store_true",required=True)
    run=commands.add_parser("run")
    run.add_argument("base_id")
    run.add_argument("action")
    for arg in ("package-id","artifact-id","extension"):
        run.add_argument("--"+arg)
    run.add_argument("--confirm",action="store_true",help="Подтвердить изменение выбранной базы")
    run.add_argument("--wait",action="store_true",help="Дождаться завершения и вернуть отчёт")
    args=parser.parse_args(argv)
    if not 1<=args.port<=65535:
        parser.error("Неверный порт")
    url=f"http://127.0.0.1:{args.port}"
    def request(path,payload=None,token=""):
        body=json.dumps(payload).encode() if payload is not None else None
        req=urllib.request.Request(url+path,data=body,headers={"Content-Type":"application/json","X-CSRF":token})
        with urllib.request.urlopen(req,timeout=120) as response:
            return json.load(response)
    try:
        status=0
        if args.command=="mcp-token":
            if bool(args.base_ids)==args.revoke or (args.revoke and args.designer):
                mcp.error("Укажите идентификаторы баз или флаг --revoke.")
            directory=args.data or Path(os.environ["LOCALAPPDATA"])/"Dispatcher1C"
            output=mcp_server.configure_token(directory,args.base_ids,revoke=args.revoke,designer=args.designer)
        elif args.command=="report":
            output=request("/api/jobs/"+args.id)
        else:
            state=request("/api/state")
            if args.command=="stop":
                output=request("/api/stop",{"confirm":True},state["token"])
            elif args.command=="run":
                payload={k:v for k,v in vars(args).items() if k in
                         ("base_id","action","package_id","artifact_id","extension","confirm") and v is not None}
                output=request("/api/jobs",payload,state["token"])
                if args.wait:
                    job_id=output["id"]
                    while True:
                        output=request("/api/jobs/"+job_id)
                        if output["job"]["status"] not in ("queued","running"):
                            break
                        time.sleep(1)
                    status=0 if output["job"]["status"]=="success" else 2
            else:
                output=state[args.command]
        print(json.dumps(output,ensure_ascii=False,indent=2))
        return status
    except urllib.error.HTTPError as exc:
        try:
            msg=json.load(exc)["error"]
        except (ValueError,TypeError,KeyError):
            msg=str(exc)
    except (OSError,ValueError,sqlite3.Error) as exc:
        msg=str(exc)
    print(msg,file=sys.stderr)
    return 1


if __name__=="__main__":
    sys.exit(main())
