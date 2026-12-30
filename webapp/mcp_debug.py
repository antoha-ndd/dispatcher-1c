"""Per-base debug leases shared by authenticated panel and MCP tools."""
from contextlib import ExitStack
import hashlib
import json
from pathlib import Path
import re
import sqlite3
import subprocess
import tempfile
import threading
import time
import uuid

import accounts
import debug_dap
import debug_platform as platform
import designer_code
import mcp_access
import mcp_designer
import mcp_groups

from debug_specs import SPECS, TEXT, NUM, FLAG


def validate(name, args):
    _, _, fields, required, _ = SPECS[name]
    if (not isinstance(args, dict) or args.keys() - fields.keys() or set(required) - args.keys()
            or not all(mcp_designer.valid(v, fields[k]) for k, v in args.items())):
        raise ValueError("Проверьте аргументы и подтверждение команды отладки.")


def allowed(access, name, bid):
    if access.get("super_access") or isinstance(access, mcp_designer.PanelOperation):
        return True
    if not access.get("permissions") or name not in access["tools"]:
        return False
    if SPECS[name][0] == "admin":
        return mcp_groups.common_allowed(access, name)
    scoped = mcp_groups.scoped(access, name, by_base=True)
    return bool(scoped and bid in scoped["grants"])


def signature(base):
    return hashlib.sha256(json.dumps([base[k] for k in ("kind", "connection", "user", "platform")]).encode()).hexdigest()


def host_of(base):
    if base["kind"] == "file":
        return "127.0.0.1"
    host, sep, ref = base["connection"].partition("\\")
    host = host.split(":")[0]
    if not sep or not ref or not re.fullmatch(r"[\w.-]+", host):
        raise ValueError("Для отладки укажите один сервер и имя базы.")
    return host


def prepare(db):
    db.execute("CREATE TABLE IF NOT EXISTS debug_profiles (base_id TEXT PRIMARY KEY, signature TEXT, settings TEXT)")


def settings(db, base):
    row = db.execute("SELECT settings FROM debug_profiles WHERE base_id=? AND signature=?",
                     (base["id"], signature(base))).fetchone()
    return json.loads(row[0]) if row else dict(enabled=False, user="", port=1550, pause=45, parameter="", external=False)


def save_settings(db, base, data):
    rules = dict(enabled=FLAG, user=dict(TEXT, minLength=0), port=dict(NUM, maximum=65535),
                 pause=dict(NUM, minimum=5, maximum=180), parameter=dict(TEXT, minLength=0), external=FLAG)
    if (not isinstance(data, dict) or data.keys() != rules.keys()
            or not all(mcp_designer.valid(v, rules[k]) for k,v in data.items())
            or data["parameter"].startswith(("/", "-")) or '"' in data["parameter"]):
        raise ValueError("Проверьте параметры тестовой базы.")
    db.execute("INSERT OR REPLACE INTO debug_profiles VALUES (?,?,?)", (base["id"], signature(base), json.dumps(data)))
    return data



class Session:
    def __init__(self, desk, base, access, config, resources):
        self.desk, self.base, self.resources = desk, base, resources
        self.bid, self.owner = base["id"], access["digest"]
        self.web = isinstance(access, mcp_designer.PanelOperation)
        self.revision = access.get("revision")
        self.id, self.cfg = uuid.uuid4().hex, config
        self.lock = threading.Lock()
        self.points, self.shots, self.auto = {}, {}, []
        self.errors, self.client = False, None
        self.host = host_of(base)
        self.exe = desk.designer.platform(base)
        self.port = config["port"]
        self.closed = False
        self.finished = threading.Event()

    def start(self):
        root = Path(self.resources.enter_context(tempfile.TemporaryDirectory(prefix="dispatcher-debug-")))
        self.src, self.extensions = platform.export(self.base, self.exe, root)
        external = None
        if self.cfg["external"]:
            external = designer_code.workspace_path(self.desk.root, "debug-external/" + self.bid)
            if not external.is_dir() or any(p.is_symlink() or p.is_junction() for p in external.rglob("*")):
                raise ValueError("Проверьте папку debug-external базы и отсутствие ссылок.")
        self.files = {p.relative_to(self.src).as_posix(): p for p, _ in designer_code.walk_files(self.src, modules=True)}
        if external:
            self.files.update({"external/" + p.relative_to(external).as_posix(): p
                               for p, _ in designer_code.walk_files(external, modules=True)})
        self.paths = {p: k for k,p in self.files.items()}
        if self.base["kind"] == "file":
            server, self.port = platform.start_server(self.exe, root)
            self.resources.callback(server.wait)
            self.resources.callback(server.kill)
        self.dap = debug_dap.Dap(self.cfg["user"])
        self.resources.callback(self.dap.close)
        platform.attach(self.dap, self.base, self.src, self.extensions, self.host, self.port, external)
        self.last = time.monotonic()

    def status(self):
        return dict(session_id=self.id, port=self.port, host=self.host, modules=len(self.files),
                    subjects_user=self.cfg["user"], pause_limit=self.cfg["pause"],
                    extensions=self.extensions, auto=self.auto, break_on_error=self.errors,
                    stops=[dict(thread_id=t, reason=s["reason"], remaining=max(0,round(
                        self.cfg["pause"] - time.monotonic() + s["since"]))) for t,s in self.dap.paused().items()])

    def current(self, args):
        threads = self.dap.paused()
        key = args.get("thread_id")
        if key is None and len(threads) == 1:
            return next(iter(threads))
        if key not in threads:
            raise ValueError("Выберите остановленный поток.")
        return key

    def stack(self, a):
        frames = self.dap.request("stackTrace", threadId=self.current(a))["stackFrames"]
        return [dict(frame_id=f["id"], name=f["name"], line=f["line"],
                     path=self.paths.get(Path((f.get("source") or {}).get("path") or ""), ""))
                for f in frames[:100]]

    def source(self, path, line=1):
        if path not in self.files:
            raise ValueError("Модуль не найден в текущей выгрузке.")
        lines = designer_code.source_lines(self.files[path])
        start = max(1, line - 15)
        return dict(path=path, line=line, start=start, total=len(lines),
                    lines=[s[:2000] for s in lines[start-1:line+35]])

    def variables(self, ref, offset=0):
        items = self.dap.request("variables", variablesReference=ref)["variables"]
        return dict(reference=ref, total=len(items), offset=offset,
                    variables=[dict(name=i.get("evaluateName") or i["name"], value=i["value"][:4096], type=i.get("type"),
                                    reference=i.get("variablesReference", 0)) for i in items[offset:offset+100]])

    def inspect(self, op, a):
        if "snapshot_id" in a:
            if a["snapshot_id"] not in self.shots:
                raise ValueError("Снимок не найден.")
            return self.shots[a["snapshot_id"]]
        stack = self.stack(a)
        if op == "stack":
            return dict(frames=stack)
        frame = next((f for f in stack if f["frame_id"] == a.get("frame_id", stack[0]["frame_id"])), None)
        if not frame:
            raise ValueError("Кадр больше не доступен.")
        if op == "source":
            return self.source(frame["path"], frame["line"])
        if op == "evaluate":
            return self.dap.request("evaluate", frameId=frame["frame_id"], expression=a["expression"], context="watch")
        scope = self.dap.request("scopes", frameId=frame["frame_id"])["scopes"][0]
        values = self.variables(scope["variablesReference"])
        if op == "variables":
            return values
        sid = uuid.uuid4().hex
        result = dict(snapshot_id=sid, frames=stack, frame=frame, **values,
                      source=self.source(frame["path"], frame["line"]) if frame["path"] else None,
                      stop=self.dap.paused().get(self.current(a)), exception=self.dap.exception)
        if len(self.shots) >= 8:
            del self.shots[next(iter(self.shots))]
        self.shots[sid] = result
        return result

    def set_points(self, path, values):
        if path not in self.files:
            raise ValueError("Укажите путь из debug_modules.")
        sent = [dict(line=n, **(dict(condition=v) if v else {})) for n,v in values.items()]
        result = self.dap.request("setBreakpoints", source=dict(path=str(self.files[path])), breakpoints=sent)
        self.points[path] = values
        reports = result.get("breakpoints", [])
        if len(reports) != len(values) or not all(x.get("verified") for x in reports):
            raise ValueError("Модуль или строка не подтверждены адаптером. Удалите точку или выберите другую строку.")
        return dict(lines=[r.get("line", p["line"]) for p,r in zip(sent,reports)])

    def auto_attach(self, types):
        self.dap.request("SetAutoAttachTargetTypesRequest", types=types)
        self.auto = types

    def wait(self, a):
        with self.dap.cv:
            self.dap.cv.wait_for(lambda: self.dap.stops or self.dap.dead or self.closed, a.get("timeout", 10))
            if self.dap.dead or self.closed:
                raise ValueError("Сеанс завершён.")
            return self.status()

    def launch(self):
        if self.desk.service_mode:
            raise ValueError("В режиме службы откройте клиент на рабочем столе с адресом из debug_status.")
        if self.client and self.client.poll() is None:
            raise ValueError("Тестовый клиент ещё работает.")
        self.client = platform.launch(self.exe, self.base, self.host, self.port, self.cfg["parameter"])
        return dict(pid=self.client.pid)

    def scenario(self, a):
        if self.dap.paused() or any(self.points.values()) or self.errors or self.targets(attached=True):
            raise ValueError("Сценарию нужен свободный сеанс без точек и подключённых предметов.")
        previous = self.auto
        path, line = a["path"], a["line"]
        try:
            self.set_points(path, {line:""})
            self.auto_attach(previous or ["Client","ManagedClient","ServerEmulation","Server"])
            if not a.get("wait_only"):
                self.launch()
            result = self.wait(a)
            if not result["stops"]:
                return dict(matched=False, reason="timeout")
            shot = self.inspect("snapshot", {})
            item = next((i for i in shot["variables"] if i["name"].casefold() == a["variable"].casefold()), None)
            hit = shot["frame"]["path"] == path and shot["frame"]["line"] == line
            return dict(matched=hit and item is not None and item["value"] == a["expected"], snapshot=shot)
        finally:
            try:
                self.set_points(path, {})
                self.auto_attach(previous)
            finally:
                for thread in self.dap.paused():
                    self.dap.resume(thread)

    def targets(self, attached=False):
        response = self.dap.request("DebugTargetsRequest")
        items = [{k[0].lower()+k[1:]: v for k,v in entry.items()}
                 for entry in response.get("Items", response.get("items", []))]
        return [i for i in items if not attached or i.get("threadId")]

    def execute(self, op, a):
        request = self.dap.request
        if op == "targets":
            return dict(items=self.targets())
        if op in ("attach", "detach"):
            item = next((i for i in self.targets() if i["id"] == a["target_id"]), None)
            if not item or bool(item.get("threadId")) != (op == "detach"):
                raise ValueError("Состояние предмета изменилось. Обновите список.")
            if item.get("threadId") in self.dap.paused():
                self.dap.resume(item["threadId"])
            request("AttachDebugTargetRequest", id=item["id"], detach=op=="detach")
        elif op == "auto_attach":
            self.auto_attach(a["types"])
        elif op == "client":
            return self.launch()
        elif op == "scenario":
            return self.scenario(a)
        elif op == "breakpoint_list":
            return dict(items=[dict(path=p, line=n, conditional=bool(c)) for p,v in self.points.items() for n,c in v.items()])
        elif op in ("breakpoint_set","breakpoint_remove"):
            values = self.points.get(a["path"], {}).copy()
            if op == "breakpoint_set":
                values[a["line"]] = a.get("condition", "")
            else:
                values.pop(a["line"], None)
            return self.set_points(a["path"], values)
        elif op == "breakpoint_clear":
            for path in list(self.points):
                self.set_points(path, {})
        elif op == "break_on_error":
            filters = [dict(filterId="all", condition=a.get("text",""))] if a["enabled"] else []
            request("setExceptionBreakpoints", filters=["all"] if filters else [], filterOptions=filters)
            self.errors = a["enabled"]
        elif op == "pause":
            attached = self.targets(True)
            if not attached:
                raise ValueError("Нет подключённых предметов.")
            request("pause", threadId=attached[0]["threadId"])
        elif op in ("continue","step_into","step_over","step_out"):
            self.dap.resume(self.current(a), {"continue":"continue","step_into":"stepIn",
                                             "step_over":"next","step_out":"stepOut"}[op])
        elif op == "modules":
            paths = [p for p in self.files if a.get("search","").casefold() in p.casefold()]
            offset = a.get("offset", 0)
            return dict(items=paths[offset:offset+100], total=len(paths))
        elif op == "source" and "path" in a:
            return self.source(a["path"], a.get("line",1))
        elif op == "expand":
            return self.variables(a["reference"], a.get("offset",0))
        elif op == "set_variable":
            return request("setVariable", variablesReference=a["reference"], name=a["name"], value=a["value"])
        else:
            return self.inspect(op, a)
        return self.status()



class Debugger:
    def __init__(self, desk):
        self.desk = desk
        self.lock = threading.RLock()
        self.active = {}
        self.starting = set()
        self.changing = False

    def profile(self, base, new=None):
        with self.lock, self.desk.db() as db:
            if new is not None:
                if base["id"] in self.active or base["id"] in self.starting:
                    raise ValueError("Сначала завершите отладку базы.")
                return save_settings(db, base, new)
            return settings(db, base)

    def open(self, base, access, cfg):
        bid = base["id"]
        with self.lock:
            if self.changing or bid in self.active or bid in self.starting:
                raise ValueError("Отладчик занят.")
            if not cfg["enabled"] or cfg != self.profile(base):
                raise mcp_access.Denied("Администратор должен разрешить отладку тестовой базы в карточке.")
            self.starting.add(bid)
        try:
            with ExitStack() as resources:
                actual = resources.enter_context(self.desk.designer.local_operation(bid, access))
                if signature(actual) != signature(base):
                    raise ValueError("Карточка изменилась.")
                session = Session(self.desk, actual, access, cfg, resources)
                if not debug_dap.ADAPTER.is_file() or session.exe not in self.desk.platforms:
                    raise ValueError("Проверьте установку адаптера и платформы.")
                session.start()
                with self.lock:
                    if self.desk.stopping.is_set() or not self.valid(session):
                        raise ValueError("Открытие отладчика отменено.")
                    session.resources = resources.pop_all()
                    self.active[bid] = session
                    threading.Thread(target=self.watch, args=(session,), name="debug-watch", daemon=True).start()
                return session.status()
        finally:
            with self.lock:
                self.starting.discard(bid)

    def valid(self, s):
        with self.desk.db() as db:
            base = db.execute("SELECT * FROM bases WHERE id=? AND id NOT IN (SELECT id FROM archived_bases)",(s.bid,)).fetchone()
            if not base or signature(base) != signature(s.base) or settings(db, base) != s.cfg:
                return False
            if s.web:
                actor = accounts.local_user(db, s.owner.removeprefix("web-"))
                return actor and actor["admin"] and actor["revision"] == s.revision
            access = mcp_access.lookup(db, s.owner)
            return access and allowed(access, "debug_start", s.bid)

    def watch(self, s):
        try:
            while not s.finished.wait(1) and not s.closed and not self.desk.stopping.is_set():
                now = time.monotonic()
                if s.dap.dead or now-s.last >= 900:
                    break
                for thread, stop in s.dap.paused().items():
                    if now-stop["since"] >= s.cfg["pause"]:
                        ok = False
                        try:
                            if s.dap.paused().get(thread) is stop:
                                s.dap.resume(thread)
                            ok = True
                        finally:
                            with self.desk.db() as db:
                                event = mcp_access.start_event(db, dict(id="watchdog", owner="Контроль отладки"),
                                                              "debug_continue", s.bid, target=s.id)
                                mcp_access.finish_event(db, event, "success" if ok else "error")
                if not self.valid(s):
                    break
        except (OSError, ValueError, sqlite3.Error):
            pass
        finally:
            self.close(s)

    def close(self, s):
        with self.lock:
            if s.closed:
                return
            s.closed = True
        try:
            with s.dap.cv:
                s.dap.cv.notify_all()
            with s.lock:
                try:
                    for thread in s.dap.paused():
                        s.dap.resume(thread)
                    s.auto_attach([])
                    for path, points in s.points.items():
                        if points:
                            s.set_points(path, {})
                except (ValueError, OSError):
                    pass
                finally:
                    s.resources.close()
        finally:
            with self.lock:
                self.active.pop(s.bid, None)
                s.finished.set()

    def shutdown(self):
        with self.lock:
            sessions = list(self.active.values())
        for s in sessions:
            self.close(s)
            s.finished.wait(15)

    def server(self, a):
        if "enabled" not in a:
            return platform.service(a["service"])
        with self.lock, self.desk.db() as db:
            db.execute("BEGIN IMMEDIATE")
            if (self.changing or self.active or self.starting or db.execute(
                    "SELECT 1 FROM jobs WHERE status IN ('running','queued') UNION ALL SELECT 1 FROM designer_reservations LIMIT 1").fetchone()):
                raise ValueError("Завершите отладку и дождитесь освобождения очереди и агентов.")
            self.changing = True
        try:
            return platform.service(a["service"], a["enabled"])
        finally:
            with self.lock:
                self.changing = False

    def call(self, access, name, a):
        validate(name, a)
        bid = a.get("base_id")
        need = [name]
        if a.get("condition") or name == "debug_set_variable":
            need.append("debug_evaluate")
        if name == "debug_scenario":
            need.append("debug_snapshot")
        if not all(allowed(access, key, bid) for key in need):
            raise mcp_access.Denied("Нет необходимых прав отладки для этой операции.")
        if not bid:
            return self.server(a)
        with self.desk.db() as db:
            base = self.desk.designer.allowed_base(db, bid, access)
            cfg = settings(db, base)
        with self.lock:
            session = self.active.get(bid)
            mine = session and session.owner == access["digest"] and not session.closed
            starting = bid in self.starting
        if name in ("debug_status", "debug_diagnose"):
            exe = Path(self.desk.designer.platform(base) or "1cv8.exe")
            result = dict(enabled=cfg["enabled"], service_mode=self.desk.service_mode, busy=bool(session or starting), starting=starting,
                          **(session.status() if mine else {}))
            if mine and session.web:
                session.last = time.monotonic()
            if name == "debug_diagnose":
                host = host_of(base)
                port = session.port if mine else cfg["port"]
                result.update(adapter=debug_dap.ADAPTER.is_file(), platform=exe.parent.parent.name,
                              dbgs=exe.with_name("dbgs.exe").is_file(), host=host, port=port,
                              reachable=platform.endpoint(host,port) if cfg["enabled"] and (mine or base["kind"]=="server") else None)
            return result
        if name == "debug_start":
            return self.open(base, access, cfg)
        if not mine or session.id != a["session_id"] or signature(session.base) != signature(base):
            raise mcp_access.Denied("Нет собственного сеанса отладки этой базы.")
        if name == "debug_stop":
            self.close(session)
            return dict(closed=True)
        if name == "debug_wait":
            session.last = time.monotonic()
            return session.wait(a)
        if not session.lock.acquire(blocking=False):
            raise ValueError("Предыдущая команда отладчика ещё выполняется.")
        try:
            if session.closed:
                raise ValueError("Сеанс уже закрыт.")
            session.last = time.monotonic()
            return session.execute(name[6:], a)
        except (OSError, KeyError, IndexError, TypeError, subprocess.TimeoutExpired) as exc:
            session.last = float("-inf")
            raise ValueError("Нет корректного ответа от адаптера. Отладка завершается.") from exc
        finally:
            session.lock.release()
