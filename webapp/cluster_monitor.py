"""Read-only, profile-scoped snapshots. Each row keeps its originating UUIDs."""
from collections import Counter
import datetime as dt
from pathlib import Path
import time

import cluster_admin
import cluster_commands
import mcp_designer
import server_profiles


def prepare(db):
    db.execute("""CREATE TABLE IF NOT EXISTS license_samples(
        server TEXT, cluster TEXT, minute INTEGER, clients INTEGER, workers INTEGER,
        PRIMARY KEY(server,cluster,minute))""")
    db.execute("CREATE INDEX IF NOT EXISTS license_minute ON license_samples(minute)")
    db.execute("""CREATE TABLE IF NOT EXISTS license_inventory(
        server TEXT, cluster TEXT, pool TEXT, places INTEGER, expires TEXT,
        PRIMARY KEY(server,cluster,pool))""")


def select(row, keys):
    return {k:row[k] for k in keys.split() if k in row}


def join_sessions(c, bases, processes, sessions):
    names = {b["infobase"].lower():b.get("name","") for b in bases if b.get("infobase")}
    pids = {p["process"].lower():p for p in processes if p.get("process")}
    result = []
    for s in sessions:
        if not s.get("session"):
            raise ValueError("Получен сеанс без UUID. Обновите список.")
        proc = pids.get(s.get("process","").lower(),{})
        row = select(s, """session session-id infobase process user-name app-id host client-ip started-at
            last-active-at hibernate blocked-by-dbms blocked-by-ls duration-current duration-current-dbms
            calls-last-5min cpu-time-last-5min memory-current""")
        row.update(base=names.get(s.get("infobase","").lower(),""),pid=proc.get("pid",""),
                   worker=proc.get("host",""), context=c.context,
                   revision=cluster_admin.revision({k:s.get(k) for k in cluster_admin.SESSION_IDENTITY}))
        result.append(row)
    return result


def license_rows(c, sessions, processes, errors, *, console=False):
    rows = []
    for entity, owners in (("session",sessions),("process",processes)):
        by_id = {r[entity].lower():r for r in owners if r.get(entity)}
        try:
            records = c.call(entity,"list",c.arg,"--licenses")
        except (ValueError,OSError) as exc:
            errors[entity+"-licenses"] = str(exc)
            continue
        for item in records:
            if not any(item.get(k) for k in ("short-presentation","license-type","full-name","license","series","license-file")):
                continue
            parent = by_id.get(item.get(entity,"").lower(),{})
            row = select({**parent,**item}, "session session-id process pid host base user-name app-id license-type series issued-by-server net max-users-all")
            label = item.get("short-presentation") or item.get("license-type") or "Без описания"
            # Do not expose paths, full license text or file contents in the panel or MCP.
            key = item.get("full-name") or item.get("license-file") or item.get("series")
            pool = cluster_admin.revision([entity,item.get("license-type"),key.casefold()]) if key else ""
            row.update(owner=entity, label=label, pool=pool)
            if console and entity=="session":
                row["properties"] = {k:v for k,v in cluster_admin.safe(item).items()
                                     if k not in ("license-file","full-name","license")}
            rows.append(row)
    return rows


def history(c, rows, complete):
    now = int(time.time()//60)
    totals = Counter(r["owner"] for r in rows)
    with c.desk.db() as db:
        if complete:
            db.execute("""INSERT INTO license_samples VALUES(?,?,?,?,?)
                ON CONFLICT(server,cluster,minute) DO UPDATE SET
                clients=max(clients,excluded.clients), workers=max(workers,excluded.workers)""",
                (c.id,c.uuid,now,totals["session"],totals["process"]))
            db.execute("DELETE FROM license_samples WHERE minute<?",(now-43200,))
        samples = db.execute("""SELECT count(*),max(CASE WHEN minute>=? THEN clients END),
                max(CASE WHEN minute>=? THEN clients END),max(clients)
            FROM license_samples WHERE server=? AND cluster=? AND minute BETWEEN ? AND ?""",
            (now-1440,now-10080,c.id,c.uuid,now-43200,now)).fetchone()
        maxima = [dict(days=d,peak=peak) for d,peak in zip((1,7,30),samples[1:])]
        known = {r["pool"]:dict(r) for r in db.execute(
            "SELECT pool,places,expires FROM license_inventory WHERE server=? AND cluster=?",(c.id,c.uuid))}
    pools = {}
    for item in rows:
        key = item["pool"]
        if not key:
            continue
        pool = pools.setdefault(key,dict(pool=key,label=item["label"],owner=item["owner"],count=0,
                                         places=None,expires="",reported=set()))
        pool["count"] += 1
        value = item.get("max-users-all","")
        if value.isdecimal() and len(value)<=7 and int(value)>0:
            pool["reported"].add(int(value))
    for key,pool in pools.items():
        seen = pool.pop("reported")
        pool["reported"] = next(iter(seen)) if len(seen)==1 else None
        pool.update(known.get(key,{}))
    return dict(pools=list(pools.values()),peaks=maxima,samples=samples[0],complete=complete)


def configure(c, data):
    if data.get("context")!=c.context:
        raise ValueError("Профиль изменился. Обновите обзор.")
    key = data.get("pool")
    places = data.get("places")
    expires = data.get("expires","")
    if type(places) is not int or not 1<=places<=1000000 or not isinstance(expires,str):
        raise ValueError("Проверьте число мест и срок действия.")
    if expires:
        expires = dt.date.fromisoformat(expires).isoformat()
    if not key or not any(r["pool"]==key for r in license_rows(c,[],[],{})):
        raise ValueError("Источник лицензии уже недоступен. Обновите обзор.")
    with c.desk.db() as db:
        db.execute("INSERT OR REPLACE INTO license_inventory VALUES(?,?,?,?,?)",(c.id,c.uuid,key,places,expires))
    return {"ok":True}


def snapshot(desk, data, *, console=False):
    c = cluster_admin.Cluster(desk,dict(server_id=data.get("server_id"),version=data.get("version")))
    section = data.get("section")
    if section == "capacity":
        return configure(c,data)
    result = dict(server=c.id,cluster=c.uuid,context=c.context,version=Path(c.platform).parent.parent.name,
                  warning=c.warning,errors={},name=c.profile["name"],remote_version=c.remote_version)
    if console:
        result["console"] = dict(cluster=cluster_admin.safe(c.cluster), context=c.context,
                                 endpoint=c.access["ras"], temporary=c.access.get("temporary",False))
    def read(kind):
        try:
            return c.rows(kind)
        except (ValueError,OSError) as exc:
            result["errors"][kind] = str(exc)
            return []
    if console and section=="bases":
        # Sign the original ordered RAC rows before adding registry and session data.
        page = cluster_commands.Page(c,dict(view="infobase"))
        result["console"].update(commands=page.actions,revision=page.stamp(),
                                 ids=[r["infobase"] for r in page.rows])
        bases = [dict(r) for r in page.rows]
    else:
        bases = read("infobase")
    if section=="bases":
        sessions = Counter(r.get("infobase","").lower() for r in read("session"))
        for row in bases:
            row["sessions"] = None if "session" in result["errors"] else sessions[row["infobase"].lower()]
        with desk.db() as db:
            profiles = db.execute("SELECT COUNT(*) FROM servers_1c WHERE host=? AND cluster_port=?",
                                  (c.profile["host"],c.profile["cluster_port"])).fetchone()[0]
            cards = {server_profiles.target_key(r["connection"]):r["id"] for r in db.execute(
                """SELECT id,connection FROM bases WHERE kind='server' AND (server_id=? OR (server_id='' AND ?=1))
                AND NOT EXISTS (SELECT 1 FROM archived_bases ar WHERE ar.id=bases.id)""",
                (c.id,profiles))}
        for item in bases:
            item["card"] = cards.get((c.profile["host"],c.profile["cluster_port"],item.get("name","").casefold()))
        return dict(result,rows=bases)
    processes = read("process")
    raw_sessions = read("session")
    sessions = join_sessions(c,bases,processes,raw_sessions)
    if section=="process":
        for p in processes:
            linked = [s for s in sessions if s.get("process","").lower()==p.get("process","").lower()]
            p["bases"] = sorted({s["base"] for s in linked if s["base"]})
            p["sessions"] = len(linked) if "session" not in result["errors"] else None
        return dict(result,rows=[cluster_admin.safe(p) if console else
                                 select(p,"process pid host port memory-size connections avg-call-time started-at running bases sessions") for p in processes])
    if section=="licenses":
        rows = license_rows(c,sessions,processes,result["errors"],console=console)
        return dict(result,rows=rows,**history(c,rows,not result["errors"]))
    if section=="session":
        if console:
            sessions = [cluster_admin.safe(raw) | joined for raw,joined in zip(raw_sessions,sessions)]
        return dict(result,rows=sessions)
    raise ValueError("Неизвестный раздел мониторинга.")


def registration(desk, data):
    """Prepare a second registration with scheduled jobs off. Never remove the source."""
    commit = data.get("step")=="register"
    if not commit and data.get("step")!="preview":
        raise ValueError("Сначала проверьте параметры переноса.")
    if not cluster_admin.WRITE_LOCK.acquire(blocking=False):
        raise ValueError("Выполняется другая команда управления кластером.")
    try:
        src = cluster_admin.Cluster(desk,dict(server_id=data.get("server_id"),context=data.get("context"),version=data.get("version")))
        dst = cluster_admin.Cluster(desk,dict(server_id=data.get("destination"),action="manage" if commit else None))
        if src.uuid==dst.uuid or src.id==dst.id or src.context!=data.get("context"):
            raise ValueError("Выберите другой кластер и обновите список.")
        target = data.get("infobase")
        card = src.card(target) if isinstance(target,str) else None
        if not card:
            raise ValueError("Нужна однозначная карточка исходной базы с доступом администратора 1С.")
        token = mcp_designer.PanelOperation(id="web",owner="Перенос регистрации",connection=card["connection"],
                                            grants={card["id"]:[]})
        with desk.designer.local_operation(card["id"],token) as base:
            page = cluster_commands.Page(dst,dict(view="infobase"))
            row,revision = src.detail("infobase",target,"")
            if row.get("sessions-deny")!="on" or row.get("scheduled-jobs-deny")!="on" or any(
                    cluster_admin.normalized(k,row.get(k,"")) for k in ("denied-from","denied-to")):
                raise ValueError("На исходном сервере запретите вход без ограничения по датам и регламентные задания.")
            if row.get("security-profile-name") or row.get("safe-mode-security-profile-name") or (
                    row.get("external-session-manager-required","no") not in ("no","0","off","")):
                raise ValueError("Настройте перенос профилей безопасности и внешнего управления вручную.")
            values = {k:row[k] for k in cluster_commands.IB if row.get(k) and k not in ("db-pwd","descr")}
            values["scheduled-jobs-deny"] = "on"
            params = cluster_commands.validated(cluster_commands.IB,values,False)
            if any(r.get("name","").casefold()==params["name"].casefold() for r in page.rows):
                raise ValueError("На целевом сервере уже есть регистрация с этим именем.")
            stamp = cluster_admin.revision([src.context,revision,page.stamp(),params])
            if commit and (data.get("stamp")!=stamp or data.get("confirm") is not True or
                           data.get("repeat")!=params["name"]):
                raise ValueError("Обновите план и подтвердите точное имя базы.")
            cluster_commands.Page(src,dict(view="infobase")).check_idle(base,card)
            for entity in ("session","connection"):
                if src.call(entity,"list",src.arg,"--infobase="+row["infobase"]):
                    raise ValueError("На исходном сервере остались сеансы или соединения с базой.")
            if not commit:
                return dict(stamp=stamp,params=params,server=dst.profile["host"],port=dst.access["port"],
                            destination=dst.profile["name"],cluster=dst.uuid)
            if src.detail("infobase",target,"")[1]!=revision:
                raise ValueError("Параметры исходной базы изменились.")
            params["db-pwd"] = data.get("password","")
            return page.execute(dict(operation="register",changes=params,revision=page.stamp()))
    finally:
        cluster_admin.WRITE_LOCK.release()


def windows_inventory(platforms=()):
    import server_windows
    import os
    result = server_windows.snapshot(r"""
        $services=@(Get-CimInstance Win32_Service | Where-Object { $_.PathName -match '(?i)\\(ras|ragent|crserver)\.exe' })
        $list=@(Get-CimInstance Win32_Process | Where-Object { $_.Name -match '^(ragent|ras|rmngr|rphost|dbgs|crserver|ibsrv)\.exe$' })
        $cpu=@(Get-CimInstance Win32_PerfFormattedData_PerfProc_Process -ErrorAction SilentlyContinue)
        $ports=@(Get-NetTCPConnection -State Listen -ErrorAction SilentlyContinue)
        foreach($p in $list) {
            $id=$p.ProcessId
            $owner=$null
            for($i=0;$i -lt 6 -and $id;$i++) {
                $owner=$services | Where-Object ProcessId -eq $id | Select-Object -First 1
                if($owner){break}
                $id=($list | Where-Object ProcessId -eq $id | Select-Object -First 1).ParentProcessId
            }
            $perf=$cpu | Where-Object IDProcess -eq $p.ProcessId | Select-Object -First 1
            $pct=if($null -ne $perf){[math]::Round($perf.PercentProcessorTime/[Environment]::ProcessorCount,1)}
            $up=if($p.CreationDate){[math]::Max(0,[math]::Floor(((Get-Date)-$p.CreationDate).TotalSeconds))}
            $ver=if($p.ExecutablePath){[Diagnostics.FileVersionInfo]::GetVersionInfo($p.ExecutablePath).FileVersion}
            [pscustomobject]@{kind="process";name=$p.Name;pid=$p.ProcessId;service=$owner.Name;cpu=$pct;
                memory=$p.WorkingSetSize;version=$ver;uptime=$up;ports=@($ports | Where-Object OwningProcess -eq $p.ProcessId |
                Select-Object -ExpandProperty LocalPort -Unique)}
        }
        foreach($s in $services){
            $binary=if($s.PathName -match '^\s*"?(.+?\\(?:ragent|ras|crserver)\.exe)(?:"|\s|$)'){
                [Environment]::ExpandEnvironmentVariables($matches[1])
            }
            [pscustomobject]@{kind="service";name=$s.Name;pid=$s.ProcessId;state=$s.State;binary=$binary}
        }
        Get-CimInstance Win32_PnPEntity -ErrorAction SilentlyContinue | Where-Object {
            $_.Name -match 'Sentinel.*(HL|HASP)|HASP.*Key'
        } | ForEach-Object {[pscustomobject]@{kind="hasp";name=$_.Name;state=$_.Status}}
    """)
    registered = set()
    for item in result:
        binary = item.pop("binary",None)
        if binary:
            registered.add(Path(binary))
            item["version"] = Path(binary).parent.parent.name
    for platform in dict.fromkeys(platforms):
        for name in ("ragent.exe","ras.exe"):
            binary = Path(platform).with_name(name)
            if binary.is_file() and binary not in registered:
                result.append(dict(kind="component",name=name,version=binary.parent.parent.name,
                                   state="Служба не найдена"))
    folder = Path(os.environ["ProgramData"])/"1C/licenses"
    result.extend(dict(kind="file",name=f.name) for f in folder.glob("*.lic") if f.is_file())
    return dict(rows=result)
