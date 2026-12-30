"""Private stdio channel to the pinned 1C DAP adapter. No TCP listener."""
import json
import os
from pathlib import Path
import subprocess
import threading
import time

ADAPTER = Path(__file__).with_name("OnecDebugAdapter.exe")


class Dap:
    def __init__(self, user):
        self.cv = threading.Condition()
        self.write_lock = threading.Lock()
        self.serial = 0
        self.pending = {}
        self.stops = {}
        self.dead = False
        self.exception = ""
        self.proc = subprocess.Popen([str(ADAPTER)], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL, cwd=ADAPTER.parent, creationflags=subprocess.CREATE_NO_WINDOW,
            env=dict(os.environ, DISPATCHER_DEBUG_USER=user, NO_PROXY="*", no_proxy="*"))
        threading.Thread(target=self.read, daemon=True, name="debug-dap").start()

    def read(self):
        stream = self.proc.stdout
        try:
            while True:
                header = {}
                for _ in range(12):
                    line = stream.readline(4096)
                    if line == b"\r\n":
                        break
                    if not line:
                        return
                    k, v = line.split(b":", 1)
                    header[k.lower()] = v.strip()
                size = int(header[b"content-length"])
                if not 0 < size <= 16*1024*1024:
                    return
                data = json.loads(stream.read(size))
                with self.cv:
                    if data["type"] == "response":
                        key = data["request_seq"]
                        if key in self.pending:
                            self.pending[key] = data
                    elif data["type"] == "event":
                        self.event(data["event"], data.get("body") or {})
                    self.cv.notify_all()
        except (ValueError, KeyError, TypeError, OSError):
            pass
        finally:
            with self.cv:
                self.dead = True
                self.cv.notify_all()

    def event(self, name, body):
        thread = body.get("threadId")
        if name == "output" and body.get("category") == "stderr" and any(
                s["reason"] == "exception" for s in self.stops.values()):
            self.exception = body.get("output","")[:3000]
        if name == "stopped":
            self.exception = body.get("text","")[:3000]
            self.stops[thread] = dict(thread_id=thread, reason=body.get("reason"), since=time.monotonic())
        if name == "continued" or (name == "thread" and body.get("reason") == "exited"):
            self.stops.pop(thread, None)
        if name in ("terminated", "exited"):
            self.dead = True

    def paused(self):
        with self.cv:
            return dict(self.stops)

    def request(self, command, timeout=12, **args):
        with self.write_lock:
            with self.cv:
                if self.dead:
                    raise ValueError("Связь с адаптером отладки потеряна.")
                self.serial += 1
                key = self.serial
                self.pending[key] = None
            payload = json.dumps(dict(seq=key, type="request", command=command, arguments=args),
                                 ensure_ascii=False).encode()
            self.proc.stdin.write(b"Content-Length: %d\r\n\r\n" % len(payload) + payload)
            self.proc.stdin.flush()
        with self.cv:
            self.cv.wait_for(lambda: self.pending[key] or self.dead, timeout)
            result = self.pending.pop(key)
            if not result:
                raise TimeoutError("Нет ответа от адаптера.")
            if not result.get("success"):
                # Adapter errors can contain evaluated code, paths and values.
                raise ValueError(f"Сервер отладки отклонил команду {command}. Проверьте подключение и состояние сеанса.")
            return result.get("body") or {}

    def resume(self, thread, action="continue"):
        with self.cv:
            stop = self.stops.get(thread)
        if not stop:
            raise ValueError("Предмет уже выполняется.")
        self.request(action, timeout=4, threadId=thread, singleThread=True)
        with self.cv:
            if self.stops.get(thread) is stop:
                self.stops.pop(thread)

    def close(self):
        try:
            self.request("disconnect", timeout=4, terminateDebuggee=False)
        except (ValueError, OSError):
            pass
        try:
            self.proc.stdin.close()
        except OSError:
            pass
        try:
            self.proc.wait(3)
        except subprocess.TimeoutExpired:
            self.proc.kill()
            self.proc.wait()
        self.proc.stdout.close()
