"""Passive monitoring of the 1C process started for application updates."""
import ctypes
from ctypes import wintypes
import os
import threading
import time

import job_reports


INTERVAL = 15
QUIET_SECONDS = 300


class IoCounters(ctypes.Structure):
    _fields_ = [(name, ctypes.c_uint64) for name in
                ("read_operations", "write_operations", "other_operations",
                 "read_bytes", "write_bytes", "other_bytes")]


def process_counters(process):
    if os.name != "nt":
        return {}
    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    handle = wintypes.HANDLE(int(process._handle))
    counters = {}
    get_times = kernel.GetProcessTimes
    get_times.argtypes = [wintypes.HANDLE] + [ctypes.POINTER(wintypes.FILETIME)] * 4
    times = [wintypes.FILETIME() for _ in range(4)]
    if get_times(handle, *times):
        cpu = sum((value.dwHighDateTime << 32) + value.dwLowDateTime for value in times[2:])
        counters["cpu_100ns"] = cpu
    get_io = kernel.GetProcessIoCounters
    get_io.argtypes = [wintypes.HANDLE, ctypes.POINTER(IoCounters)]
    io = IoCounters()
    if get_io(handle, ctypes.byref(io)):
        counters.update(read_operations=io.read_operations, write_operations=io.write_operations,
                        read_bytes=io.read_bytes, write_bytes=io.write_bytes)
    return counters


def increasing(before, after):
    return any(value > before.get(key, value) for key, value in after.items())


class Monitor:
    def __init__(self, folder, step_id, mode, sessions=None):
        self.folder = folder
        self.path = None if mode == "com" else folder / "bsp.log"
        self.source = "COM" if mode == "com" else "Клиент 1С"
        self.sessions = sessions
        self.snapshot = dict(step_id=step_id, mode=mode, state="starting", live=True,
                             application={"state": "unverified"})
        self.stop = threading.Event()
        self.thread = None
        self.process = None
        self.previous = None
        self.observed_since = None
        self.last_change = None
        self.log_mark = None

    def publish(self, **fields):
        self.snapshot.update(fields, checked_at=job_reports.timestamp())
        job_reports.write_bsp_monitor(self.folder, self.snapshot)

    def start(self, process):
        if self.thread is not None:
            # A rejected COM login can be retried with another platform process.
            self.stop.set()
            self.thread.join()
            self.stop.clear()
            self.previous = self.observed_since = self.last_change = None
        self.process = process
        self.publish(pid=process.pid, started_at=job_reports.timestamp())
        job_reports.log(self.folder, f"Мониторинг БСП · PID {process.pid}", source=self.source)
        self.sample_client()
        self.thread = threading.Thread(target=self.observe, name=f"bsp-{process.pid}", daemon=True)
        try:
            self.thread.start()
        except RuntimeError:
            self.thread = None
            self.publish(state="unavailable")

    def sample_client(self):
        now = time.monotonic()
        try:
            counters = process_counters(self.process)
        except OSError:
            counters = {}
        log_size, mark = None, None
        if self.path is not None:
            try:
                log = self.path.stat()
                log_size, mark = log.st_size, log.st_mtime_ns
            except FileNotFoundError:
                log_size = 0
            except OSError:
                pass
        measured = bool(counters) and (self.path is None or log_size is not None)
        if measured:
            if self.observed_since is None:
                self.observed_since = now
        else:
            self.observed_since = None
        activity = increasing(self.previous or {}, counters)
        log_changed = bool(log_size and mark != self.log_mark)
        if activity or log_changed:
            self.last_change = now
        self.previous, self.log_mark = counters, mark
        quiet = int(now - max(self.observed_since, self.last_change or 0)) if self.observed_since is not None else None
        state = ("quiet" if quiet is not None and quiet >= QUIET_SECONDS else
                 "activity" if activity or log_changed else "observing" if measured else "unavailable")
        if state == "quiet" and self.snapshot["state"] != "quiet":
            job_reports.log(self.folder, "Процесс БСП остаётся запущен. За последние 5 минут "
                            "наблюдаемых признаков активности процесса не было.",
                            source=self.source, level="ВНИМАНИЕ")
        fields = {}
        if activity:
            fields["last_client_activity_at"] = job_reports.timestamp()
        if log_changed:
            fields["last_client_output_at"] = job_reports.timestamp()
        self.publish(state=state, client_counters=counters, log_bytes=log_size, quiet_seconds=quiet,
                     client_checked_at=job_reports.timestamp(), **fields)

    def observe(self):
        while not self.stop.is_set():
            if self.sessions is not None:
                try:
                    summary = self.sessions()
                except (OSError, ValueError):
                    summary = {"state": "unavailable"}
                checked_at = job_reports.timestamp()
                if summary.pop("changed", False):
                    self.snapshot["last_cluster_activity_at"] = checked_at
                self.publish(cluster=dict(summary, checked_at=checked_at))
            if self.stop.wait(INTERVAL) or self.process.poll() is not None:
                return
            self.sample_client()

    def finish(self, code, *, interrupted=False, verify=None):
        self.stop.set()
        if self.thread is not None:
            self.thread.join()
        if self.process is None:
            return
        state = "interrupted" if interrupted else "exit_unknown" if code is None else "exit_error" if code else "exited"
        if state == "exited" and verify is not None:
            self.publish(state="verifying", live=True, exit_code=code)
            try:
                application = verify()
            except Exception:
                self.publish(state=state, live=False, exit_code=code, application={"state": "unavailable"})
                raise
            self.publish(state=state, live=False, exit_code=code, application=application)
        else:
            self.publish(state=state, live=False, exit_code=code)
