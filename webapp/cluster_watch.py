"""One read-only RAC sample per profile, shared by the wall displays of a Desk."""
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor
import ctypes
from dataclasses import dataclass, field
import logging
import os
import socket
import sqlite3
import threading
import time

import cluster_admin
import cluster_monitor
import server_profiles

DAY = 86400
RANGES = {15: 1, 30: 1, 60: 1, 1440: 300, 10080: 1800, 43200: 7200}
INTERVALS = (15, 30, 60)


def prepare(db):
    # No session identities, usernames, addresses or command lines in the archive.
    db.execute("""CREATE TABLE IF NOT EXISTS watch_points(
        server TEXT, cluster TEXT, stamp INTEGER, total INTEGER, background INTEGER,
        waiting INTEGER, long_calls INTEGER, PRIMARY KEY(server,cluster,stamp))""")
    db.execute("""CREATE TABLE IF NOT EXISTS watch_events(
        server TEXT, cluster TEXT, stamp INTEGER, kind TEXT, label TEXT, base TEXT)""")
    db.execute("CREATE INDEX IF NOT EXISTS watch_by_time ON watch_events(server,cluster,stamp)")
    db.execute("""CREATE TABLE IF NOT EXISTS watch_enabled(
        server TEXT PRIMARY KEY, target TEXT, period INTEGER)""")


def target(profile):
    return cluster_admin.revision([profile[k] for k in (
        "host", "cluster_port", "agent_host", "agent_port", "ras_host", "ras_port", "temporary")])


def profile_for(desk, data):
    key = data.get("server_id")
    if not isinstance(key, str) or not key:
        raise ValueError("Выберите профиль сервера 1С.")
    with desk.db() as db:
        profile = dict(server_profiles.find(db, key))
    if not (profile["ras_port"] or profile["temporary"]):
        raise ValueError("В профиле не настроен RAS.")
    return profile


def number(value):
    try:
        n = int(value)
        return n if 0 <= n < 2**53 else None
    except (ValueError, TypeError, OverflowError):
        return None


def db_summary(base_id, name):
    return dict(id=base_id, name=name, total=0, background=0, waiting=0, long=0,
                sleeping=0, designer=0, max_call=0)


def summarize(bases, sessions, processes, now, previous, period):
    """Correlate one batch only. Never infer a blocker from process or time proximity."""
    by_base = {b["infobase"].lower(): db_summary(b["infobase"].lower(), b.get("name") or "Без имени")
               for b in bases if b.get("infobase")}
    proc = {p["process"].lower(): dict(id=p["process"], pid=p.get("pid"), host=p.get("host"),
            memory=number(p.get("memory-size")), connections=number(p.get("connections")),
            running=p.get("running"), total=0) for p in processes if p.get("process")}
    ids = defaultdict(list)
    for row in sessions:
        ids[(row.get("infobase","").lower(), number(row.get("session-id")))].append(row)
    continuous = previous and 0 <= now-previous["stamp"] <= 2*period+5
    old = {s["id"]: s for s in previous["affected"]} if continuous else {}
    affected = []
    missing = set()
    for s in sessions:
        base_id = s.get("infobase","").lower()
        if base_id not in by_base:
            by_base[base_id] = db_summary(base_id, "База не определена")
        base = by_base[base_id]
        p = proc.get(s.get("process","").lower())
        if p:
            p["total"] += 1
        app = s.get("app-id","")
        base["total"] += 1
        base["background"] += int("backgroundjob" in app.lower())
        base["sleeping"] += int(s.get("hibernate") in ("yes","on","1"))
        base["designer"] += int(app == "Designer")
        call = number(s.get("duration-current"))
        ls = number(s.get("blocked-by-ls"))
        dbms = number(s.get("blocked-by-dbms"))
        if ls is None or dbms is None:
            missing.add("ожидания")
        if call is None:
            missing.add("длительность вызова")
        base["max_call"] = max(base["max_call"],call or 0)
        long_call = (call or 0) > 60000
        base["long"] += int(long_call)
        if not (ls or dbms or long_call):
            continue
        base["waiting"] += int(bool(ls or dbms))
        # A DBMS identifier cannot be used to address a 1C session.
        matches = ids.get((base_id,ls),[]) if ls else []
        holder = matches[0] if len(matches)==1 and matches[0]["session"]!=s["session"] else None
        item = dict(id=s["session"], no=s.get("session-id"), base=base_id,
                    pid=p and p["pid"], background="backgroundjob" in app.lower(), call=call,
                    sql=number(s.get("duration-current-dbms")), ls=ls, dbms=dbms,
                    holder=holder and holder["session"], since=now)
        if holder:
            owner_proc = proc.get(holder.get("process","").lower())
            item.update(owner_pid=owner_proc and owner_proc["pid"],
                        owner_bg="backgroundjob" in holder.get("app-id","").lower())
        prior = old.get(item["id"])
        if prior and all(prior[k]==item[k] for k in ("base","ls","dbms","holder")):
            item["since"] = prior["since"]
        affected.append(item)
    return dict(stamp=now, bases=sorted(by_base.values(), key=lambda b:b["name"].casefold()),
                total=len(sessions), processes=list(proc.values()), affected=affected,
                missing=sorted(missing), **{k:sum(b[k] for b in by_base.values())
                for k in ("background","waiting","long")})


def licenses(c, sessions, processes, now):
    errors = {}
    rows = cluster_monitor.license_rows(c, sessions, processes, errors)
    if errors:
        return None
    result = cluster_monitor.history(c, rows, True)
    pools = [p for p in result["pools"] if p["owner"]=="session"]
    used = sum(r["owner"]=="session" for r in rows)
    # Capacity belongs to a configured pool, never to the session count.
    capacity = pools[0]["places"] if len(pools)==1 and pools[0]["count"]==used else None
    return dict(stamp=now, used=used, capacity=capacity, peaks=result["peaks"],
                pools=[dict(used=p["count"], capacity=p["places"], expires=p["expires"])
                       for p in pools])


def changes(previous, sample, recovered):
    if recovered:
        yield "ok", "Опрос кластера восстановлен", ""
    if not previous:
        yield "info", "Наблюдение начато", ""
    elif not recovered:
        old = {p["id"]:p for p in previous["processes"]}
        new = {p["id"]:p for p in sample["processes"]}
        for key in new.keys()-old.keys():
            yield "info", "Новый rphost · PID "+str(new[key]["pid"]), ""
        for key in old.keys()-new.keys():
            yield "warn", "Выбыл rphost · PID "+str(old[key]["pid"]), ""
    old = {b["id"]:b for b in previous["bases"]} if previous else {}
    for b in sample["bases"]:
        before = old.get(b["id"],{})
        for metric, label, kind in (("long","Вызовы дольше 60 с","warn"),("waiting","Ждут блокировку","lock")):
            value = b[metric]
            if value == before.get(metric,0):
                continue
            if value:
                yield kind, f'{b["name"]} · {label} · {value}', b["id"]
            elif not sample["missing"]:
                yield "ok", b["name"]+(" · Ожидания завершены" if metric=="waiting" else " · Долгих вызовов нет"), b["id"]


def archive(db, key, sample, events):
    if sample:
        db.execute("INSERT OR REPLACE INTO watch_points VALUES(?,?,?,?,?,?,?)",
                   (*key, *(sample[k] for k in ("stamp","total","background","waiting","long"))))
    db.executemany("INSERT INTO watch_events VALUES(?,?,?,?,?,?)",
                   ((*key, *row) for row in events))


def history(db, key, now, minutes):
    # Raw samples for the last hour, aligned peak buckets for longer periods.
    step = RANGES[minutes]
    start = now-minutes*60
    points = db.execute("""SELECT max(stamp),max(total),max(background),max(waiting),max(long_calls)
        FROM watch_points WHERE server=? AND cluster=? AND stamp BETWEEN ? AND ?
        GROUP BY stamp / ? ORDER BY 1""", (*key,start,now,step))
    events = db.execute("""SELECT stamp,kind,label,base FROM watch_events
        WHERE server=? AND cluster=? AND stamp BETWEEN ? AND ?
        ORDER BY stamp DESC,rowid DESC LIMIT 100""", (*key,start,now))
    gaps = db.execute("""SELECT stamp FROM watch_events WHERE server=? AND cluster=?
        AND stamp BETWEEN ? AND ? AND kind='off' ORDER BY stamp""", (*key,start,now))
    return dict(points=[list(r) for r in points], step=step, events=[dict(r) for r in events],
                gaps=[r[0] for r in gaps])


@dataclass
class Source:
    target: str
    lock: threading.Lock = field(default_factory=threading.Lock)
    tick: float = -float("inf")
    cluster: str = ""
    last: dict | None = None
    error: str = ""
    license_tick: float = -float("inf")
    licensing: dict | None = None
    license_error: bool = False


class Collector:
    def __init__(self, desk):
        self.desk = desk
        self.lock = threading.Lock()
        self.sources = {}
        self.cpu = None
        self.since_cleanup = 0

    def _source(self, profile):
        identity = target(profile)
        with self.lock:
            src = self.sources.get(profile["id"])
            if not src or src.target != identity:
                src = self.sources[profile["id"]] = Source(identity)
            return src

    def _tick(self, profile, period, manual=False):
        src = self._source(profile)
        # Reuse completed snapshots for other displays. A slow RAC never creates
        # an additional query for the same profile.
        with src.lock:
            if time.monotonic()-src.tick < (3 if manual else period-.5) or self.desk.stopping.is_set():
                return src
            server = profile["id"]
            try:
                c = cluster_admin.Cluster(self.desk,dict(server_id=server))
                if target(c.profile) != src.target:
                    raise ValueError("Профиль изменён. Выберите сервер заново.")
                if src.cluster != c.uuid:
                    src.cluster,src.last,src.licensing = c.uuid,None,None
                    src.license_tick = -float("inf")
                if self.desk.stopping.is_set():
                    return src
                bases = c.rows("infobase")
                processes = c.rows("process")
                if self.desk.stopping.is_set():
                    return src
                sessions = cluster_monitor.join_sessions(c,bases,processes,c.rows("session"))
                now = int(time.time())
                sample = summarize(bases,sessions,processes,now,None if src.error else src.last,period)
                sample["warning"] = c.warning
                sample["version"] = c.remote_version
                if time.monotonic()-src.license_tick >= 300 and not self.desk.stopping.is_set():
                    try:
                        summary = licenses(c,sessions,processes,now)
                    except (ValueError,OSError,KeyError):
                        summary = None
                    src.license_error = summary is None
                    if summary is not None:
                        src.licensing = summary
                        src.license_tick = time.monotonic()
                gap = src.last and now-src.last["stamp"]>2*period+5
                events = [(now,*e) for e in changes(None if gap else src.last,sample,bool(src.error))]
                with self.desk.db() as db:
                    archive(db,(server,c.uuid),sample,events)
                src.last,src.error = sample,""
            except (OSError,ValueError,KeyError,RuntimeError) as exc:
                if not src.error and src.cluster:
                    with self.desk.db() as db:
                        archive(db,(server,src.cluster),None,[(int(time.time()),"off","Сбой опроса кластера","")])
                src.error = str(exc)[:400] if isinstance(exc,ValueError) else "Не удалось получить выборку RAC."
            src.tick = time.monotonic()
            return src

    def read(self, data):
        profile = profile_for(self.desk,data)
        server = profile["id"]
        period,minutes = data.get("period",30),data.get("minutes",60)
        if type(period)!=int or period not in INTERVALS or type(minutes)!=int or minutes not in RANGES:
            raise ValueError("Проверьте интервал и период истории.")
        signature = target(profile)
        if "target" in data and data["target"]!=signature:
            raise ValueError("Адрес профиля изменился. Откройте дежурный экран заново.")
        with self.desk.db() as db:
            if "continuous" in data:
                if type(data["continuous"])!=bool or data.get("target")!=signature:
                    raise ValueError("Профиль изменился. Обновите экран.")
                if data["continuous"]:
                    db.execute("INSERT OR REPLACE INTO watch_enabled VALUES(?,?,?)",(server,signature,period))
                else:
                    db.execute("DELETE FROM watch_enabled WHERE server=? AND target=?",(server,signature))
            enabled = db.execute("SELECT period FROM watch_enabled WHERE server=? AND target=?",
                                 (server,signature)).fetchone()
        src = self._tick(profile,enabled[0] if enabled else period,data.get("manual") is True)
        with src.lock, self.desk.db() as db:
            if target(server_profiles.find(db,server))!=signature:
                raise ValueError("Профиль изменился. Обновите экран.")
            now = int(time.time())
            series = history(db,(server,src.cluster),now,minutes)
            return dict(server=server, cluster=src.cluster, target=signature, now=now,
                        period=enabled[0] if enabled else period, continuous=bool(enabled),
                        sample=src.last, error=src.error, licenses=src.licensing,
                        license_error=src.license_error, **series)

    def machine(self, data):
        profile = profile_for(self.desk,data)
        if data.get("target")!=target(profile):
            raise ValueError("Сервер изменился. Обновите экран.")
        hostname = socket.gethostname()
        hosts = {"localhost","127.0.0.1","::1",hostname.casefold(),socket.getfqdn().casefold()}
        try:
            hosts.update(item[4][0].casefold() for item in socket.getaddrinfo(hostname,None))
        except OSError:
            pass
        if profile["host"].casefold() not in hosts or os.name!="nt":
            return dict(local=False)
        with self.lock:
            stats,self.cpu = windows_usage(self.cpu)
        return dict(local=True, stamp=int(time.time()), **stats)

    def worker(self):
        # Only explicitly pinned profiles are queried while the UI is closed.
        active = {}
        with ThreadPoolExecutor(max_workers=2,thread_name_prefix="cluster-watch") as pool:
            while not self.desk.stopping.is_set():
                rows = []
                try:
                    with self.desk.db() as db:
                        rows = db.execute("""SELECT s.*, w.target, w.period FROM watch_enabled w
                            JOIN servers_1c s ON s.id=w.server""").fetchall()
                        now = int(time.time())
                        if now-self.since_cleanup>=3600:
                            for table in ("watch_points","watch_events"):
                                db.execute(f"DELETE FROM {table} WHERE stamp<? OR server NOT IN (SELECT id FROM servers_1c)",
                                           (now-30*DAY,))
                            db.execute("DELETE FROM watch_enabled WHERE server NOT IN (SELECT id FROM servers_1c)")
                            self.since_cleanup = now
                    for server,task in list(active.items()):
                        if task.done():
                            del active[server]
                            if task.exception():
                                logging.warning("Не удалось обновить мониторинг 1С для профиля %s",server)
                    for row in rows:
                        if row["id"] in active or row["target"]!=target(row):
                            continue
                        if time.monotonic()-self._source(row).tick>=row["period"]:
                            active[row["id"]] = pool.submit(self._tick,dict(row),row["period"])
                except sqlite3.Error:
                    logging.warning("Реестр мониторинга 1С временно недоступен.")
                self.desk.stopping.wait(2 if rows else 10)


def windows_usage(previous):
    """System-wide utilization between two samples, without spawning PowerShell."""
    kernel = ctypes.WinDLL("kernel32",use_last_error=True)
    idle,system,user = (ctypes.c_ulonglong() for _ in range(3))
    if not kernel.GetSystemTimes(ctypes.byref(idle),ctypes.byref(system),ctypes.byref(user)):
        raise ctypes.WinError()
    current = (idle.value,system.value+user.value)
    cpu = None
    if previous and current[1]>previous[1]:
        cpu = max(0,min(100,round(100*(1-(current[0]-previous[0])/(current[1]-previous[1])))))
    class Memory(ctypes.Structure):
        _fields_ = [("length",ctypes.c_uint32),("load",ctypes.c_uint32),
                    ("total",ctypes.c_ulonglong),("free",ctypes.c_ulonglong),
                    ("rest",ctypes.c_ulonglong*5)]
    memory = Memory()
    memory.length = ctypes.sizeof(memory)
    if not kernel.GlobalMemoryStatusEx(ctypes.byref(memory)):
        raise ctypes.WinError()
    return dict(cpu=cpu, cores=os.cpu_count(), total=memory.total, free=memory.free),current
