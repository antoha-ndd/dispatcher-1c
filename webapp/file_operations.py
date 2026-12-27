"""Cooperative progress and cancellation for the web file manager."""
from contextlib import contextmanager
import secrets
import threading
import time

CHUNK = 2 * 1024**2
FINISHED = {"done", "cancelled", "failed"}


class Cancelled(ValueError):
    pass


class Operation:
    def __init__(self, action, source, destination=""):
        self.id = secrets.token_hex(16)
        self.action = action
        self.source = str(source)
        self.destination = str(destination)
        self.condition = threading.Condition()
        self.status = "running"
        self.phase = "preparing"
        self.current = ""
        self.unit = "bytes"
        self.total = None
        self.completed = 0
        self.processed = 0
        self.count = 0
        self.error = ""
        self.finished = None
        self.pending = b""
        self.received = 0
        self.interrupt = None

    def snapshot(self):
        with self.condition:
            return dict(id=self.id, action=self.action, source=self.source, destination=self.destination,
                        status=self.status, phase=self.phase, current=self.current, unit=self.unit,
                        total=self.total, completed=self.completed, processed=self.processed,
                        count=self.count, error=self.error)

    def control(self, command):
        with self.condition:
            if command not in ("pause", "resume", "cancel"):
                raise ValueError("Неизвестная команда файловой операции.")
            if self.status in FINISHED or self.status in ("finishing", "cancelling"):
                return self.snapshot()
            if command == "cancel":
                self.status = "cancelling"
                if self.interrupt:
                    try:
                        self.interrupt()
                    except OSError:
                        pass
            elif command == "pause" and self.status == "running":
                self.status = "pausing"
            elif command == "resume":
                self.status = "running"
            self.condition.notify_all()
            return self.snapshot()

    def checkpoint(self, path=None, *, final=False):
        with self.condition:
            if path is not None:
                self.current = str(path)
            while self.status in ("pausing", "paused"):
                self.status = "paused"
                self.condition.wait()
            if self.status == "cancelling":
                raise Cancelled("Операция отменена.")
            if final:
                self.status = "finishing"

    def measure(self, total, count, unit="bytes"):
        with self.condition:
            self.phase = "working"
            self.total, self.count, self.unit = total, count, unit

    def advance(self, amount=0, items=0):
        with self.condition:
            self.completed += amount
            self.processed += items

    def finish(self, error=None):
        with self.condition:
            if error is None:
                self.status = "done"
            elif self.status == "cancelling" or isinstance(error, Cancelled):
                self.status = "cancelled"
            else:
                self.status = "failed"
                self.error = str(error)[:1000] or type(error).__name__
            self.pending = b""
            self.interrupt = None
            self.finished = time.monotonic()
            self.condition.notify_all()

    # One buffered chunk at most. Each HTTP request is bound to an exact byte
    # offset. While paused, the sender waits without filling the network buffer.
    def feed(self, offset, block):
        with self.condition:
            if self.action != "upload" or self.interrupt or not 0 < len(block) <= CHUNK:
                raise ValueError("Недопустимый блок загрузки.")
            while self.pending or self.status in ("paused", "pausing"):
                if self.status == "cancelling":
                    break
                self.condition.wait()
            if self.status != "running" or self.received != offset or offset + len(block) > self.total:
                raise ValueError(self.error or "Проверьте состояние и смещение загрузки.")
            self.pending = memoryview(block)
            self.received += len(block)
            self.condition.notify_all()
            return dict(offset=self.received)

    def read(self, size):
        with self.condition:
            deadline = time.monotonic() + 120
            while not self.pending:
                if self.status in ("paused", "pausing"):
                    self.checkpoint()
                    deadline = time.monotonic() + 120
                    # The producer may have filled the slot during resume.
                    continue
                self.checkpoint()
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    raise ValueError("Браузер перестал передавать файл.")
                self.condition.wait(remaining)
            self.checkpoint()
            block = self.pending[:size]
            self.pending = self.pending[len(block):]
            self.condition.notify_all()
            return block


class Operations:
    def __init__(self):
        self.lock = threading.Lock()
        self.jobs = {}

    def add(self, action, source, destination="", *, peer=None):
        with self.lock:
            self._prune()
            if sum(job.finished is None for job in self.jobs.values()) >= 8:
                raise ValueError("Уже выполняются 8 файловых операций. Дождитесь завершения одной из них.")
            job = Operation(action, source, destination)
            job.peer = peer
            self.jobs[job.id] = job
            return job

    def _prune(self):
        completed = [j for j in self.jobs.values() if j.finished is not None]
        completed.sort(key=lambda j: j.finished, reverse=True)
        for i, job in enumerate(completed):
            if i >= 20 or time.monotonic() - job.finished > 900:
                del self.jobs[job.id]

    def get(self, identifier, peer=None):
        with self.lock:
            if identifier not in self.jobs or self.jobs[identifier].peer != peer:
                raise ValueError("Операция не найдена. Обновите список.")
            return self.jobs[identifier]

    def snapshots(self, peer=None):
        with self.lock:
            self._prune()
            return [j.snapshot() for j in reversed(self.jobs.values()) if j.peer == peer]

    def cancel_peer(self, peer):
        with self.lock:
            for job in self.jobs.values():
                if (job.peer == peer or job.peer and job.peer.startswith(peer+":")) and job.finished is None:
                    job.control("cancel")

    def shutdown(self):
        with self.lock:
            for job in self.jobs.values():
                job.control("cancel")

    @contextmanager
    def track(self, job):
        try:
            yield job
        except BaseException as exc:
            job.finish(exc)
            raise
        else:
            job.finish()

    def start(self, job, task, control):
        # The normal idle-only stop must also see operations between HTTP requests.
        def worker():
            try:
                with self.track(job):
                    task()
            except Exception:
                # The operation record carries the error back to the client.
                pass
            finally:
                with control.request_lock:
                    control.active_posts -= 1

        with control.request_lock:
            control.active_posts += 1
            try:
                threading.Thread(target=worker, name="file-" + job.action, daemon=True).start()
            except Exception as exc:
                control.active_posts -= 1
                job.finish(exc)
                raise
        return job.snapshot()
