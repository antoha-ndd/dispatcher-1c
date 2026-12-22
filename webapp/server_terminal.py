"""Interactive Windows console for one authenticated browser tab."""
import base64
from contextlib import contextmanager
import ctypes as ct
from ctypes import wintypes as wt
import os
import queue
import subprocess
import threading
import time

import job_control

PSEUDOCONSOLE = 0x00020016
JOB_LIST = 0x0002000D
EXTENDED_STARTUPINFO_PRESENT = 0x00080000
BUFFER_LIMIT = 1024 * 1024


class StartupInfoEx(ct.Structure):
    _fields_ = [
        ("cb", wt.DWORD), ("reserved", wt.LPWSTR), ("desktop", wt.LPWSTR), ("title", wt.LPWSTR),
        ("x", wt.DWORD), ("y", wt.DWORD), ("width", wt.DWORD), ("height", wt.DWORD),
        ("cols", wt.DWORD), ("rows", wt.DWORD), ("fill", wt.DWORD), ("flags", wt.DWORD),
        ("show", wt.WORD), ("reservedSize", wt.WORD), ("reservedData", ct.c_void_p),
        ("stdin", wt.HANDLE), ("stdout", wt.HANDLE), ("stderr", wt.HANDLE),
        ("attributes", ct.c_void_p),
    ]


class ProcessInfo(ct.Structure):
    _fields_ = [("process", wt.HANDLE), ("thread", wt.HANDLE), ("pid", wt.DWORD), ("tid", wt.DWORD)]


def dimensions(cols, rows):
    if type(cols) is not int or type(rows) is not int or not (20 <= cols <= 500 and 5 <= rows <= 200):
        raise ValueError("Размер терминала должен быть от 20 × 5 до 500 × 200.")
    return cols | (rows << 16)  # Win32 COORD passed by value


def check(ok):
    if not ok:
        raise ct.WinError(ct.get_last_error())


def check_console(hr):
    if hr < 0:
        raise OSError(f"Ошибка консоли Windows (0x{hr & 0xffffffff:08X}).")


@contextmanager
def pipe():
    read, write = os.pipe()
    with os.fdopen(read, "rb", buffering=0) as source, os.fdopen(write, "wb", buffering=0) as sink:
        yield source, sink


def spawn(kernel, command, cwd, console, job):
    # Assign the shell to its job atomically, before it can create children.
    size = ct.c_size_t()
    init = kernel.InitializeProcThreadAttributeList
    init(None, 2, 0, ct.byref(size))
    attributes = ct.create_string_buffer(size.value)
    check(init(attributes, 2, 0, ct.byref(size)))
    try:
        update = kernel.UpdateProcThreadAttribute
        check(update(attributes, 0, PSEUDOCONSOLE, console, ct.sizeof(console), None, None))
        group = wt.HANDLE(job)
        check(update(attributes, 0, JOB_LIST, ct.byref(group), ct.sizeof(group), None, None))
        # Null standard handles let ConPTY supply all three, even when the
        # Dispatcher service itself has redirected stdin or log files.
        startup = StartupInfoEx(cb=ct.sizeof(StartupInfoEx), flags=subprocess.STARTF_USESTDHANDLES,
                                attributes=ct.addressof(attributes))
        info = ProcessInfo()
        line = ct.create_unicode_buffer(subprocess.list2cmdline(command))
        check(kernel.CreateProcessW(command[0], line, None, None, False, EXTENDED_STARTUPINFO_PRESENT,
                                    None, str(cwd), ct.byref(startup), ct.byref(info)))
        kernel.CloseHandle(info.thread)
        return wt.HANDLE(info.process)
    finally:
        kernel.DeleteProcThreadAttributeList(attributes)


class Terminal:
    def __init__(self, command, cwd, cols, rows):
        size = dimensions(cols, rows)
        self.kernel = ct.WinDLL("kernel32", use_last_error=True)
        if not hasattr(self.kernel, "CreatePseudoConsole"):
            raise ValueError("Для терминала нужен ConPTY. Обновите Windows на сервере.")
        self.stop = threading.Event()
        self.closing = threading.Event()
        self.done = threading.Event()
        self.pending = queue.Queue(maxsize=64)
        self.output = bytearray()
        self.offset = 0
        self.changed = threading.Condition()
        self.exit_code = self.error = None
        self.deadline = time.monotonic() + 3600
        threading.Thread(target=self.run, args=(command, cwd, size), daemon=True).start()

    def send(self, item):
        if self.stop.is_set() or self.closing.is_set() or self.done.is_set():
            raise ValueError("Терминал закрыт.")
        try:
            self.pending.put_nowait(item)
        except queue.Full:
            raise ValueError("Буфер ввода терминала заполнен.") from None
        return {}

    def receive(self, offset):
        # The next read acknowledges the previous bytes. A retried HTTP read
        # can replay them, and a slow browser never loses half an escape sequence.
        with self.changed:
            if type(offset) is not int or not self.offset <= offset <= self.offset + len(self.output):
                raise ValueError("Неверная позиция вывода терминала.")
            del self.output[:offset-self.offset]
            self.offset = offset
            self.changed.notify_all()
            self.changed.wait_for(lambda: self.output or self.done.is_set() or self.stop.is_set(), timeout=1)
            part = self.output[:65536]
            return dict(data=base64.b64encode(part).decode("ascii"), offset=offset + len(part),
                        eof=self.done.is_set() and len(part) == len(self.output),
                        exit_code=self.exit_code, error=self.error)

    def read_output(self, source):
        try:
            while chunk := source.read(32768):
                with self.changed:
                    while len(self.output) >= BUFFER_LIMIT and not self.stop.is_set():
                        self.changed.wait(.2)
                    if not self.stop.is_set():
                        self.output.extend(chunk)
                        self.changed.notify_all()
        except OSError as exc:
            if not self.stop.is_set() and getattr(exc, "winerror", None) not in (109, 232):
                self.error = str(exc)
                self.stop.set()

    def write_input(self, sink, console):
        try:
            while not self.closing.is_set() and not self.stop.is_set():
                try:
                    item = self.pending.get(timeout=.1)
                except queue.Empty:
                    continue
                if isinstance(item, int):
                    check_console(self.kernel.ResizePseudoConsole(console, item))
                else:
                    while item:
                        count = sink.write(item)
                        if not count:
                            raise OSError("Ввод терминала закрыт.")
                        item = item[count:]
        except OSError as exc:
            if not self.stop.is_set():
                self.error = str(exc)
                self.stop.set()

    def run(self, command, cwd, size):
        import msvcrt
        kernel = self.kernel
        console = wt.HANDLE()
        try:
            with pipe() as (input_read, sink), pipe() as (source, output_write):
                check_console(kernel.CreatePseudoConsole(
                    size, wt.HANDLE(msvcrt.get_osfhandle(input_read.fileno())),
                    wt.HANDLE(msvcrt.get_osfhandle(output_write.fileno())), 0, ct.byref(console)))
                input_read.close()
                output_write.close()
                reader = threading.Thread(target=self.read_output, args=(source,), daemon=True)
                writer = threading.Thread(target=self.write_input, args=(sink, console), daemon=True)
                try:
                    reader.start()
                    if self.stop.is_set():
                        return
                    with job_control.windows_job(kernel, kill_on_close=True) as job:
                        process = spawn(kernel, command, cwd, console, job)
                        try:
                            writer.start()
                            code = wt.DWORD()
                            while not self.stop.is_set():
                                result = kernel.WaitForSingleObject(process, 100)
                                if result == 0:
                                    check(kernel.GetExitCodeProcess(process, ct.byref(code)))
                                    self.exit_code = code.value
                                    break
                                check(result == 258)  # WAIT_TIMEOUT
                                if time.monotonic() >= self.deadline:
                                    self.error = "Истёк час работы терминала."
                                    self.stop.set()
                        finally:
                            kernel.CloseHandle(process)
                finally:
                    # ClosePseudoConsole may block until the output pipe drains.
                    # Keep reading while closing, even after a logout.
                    self.closing.set()
                    if writer.ident is not None:
                        writer.join()
                    if reader.ident is None:
                        source.close()
                    kernel.ClosePseudoConsole(console)
                    if reader.ident is not None:
                        reader.join()
        except (OSError, ValueError, RuntimeError) as exc:
            self.error = str(exc)
        finally:
            with self.changed:
                self.done.set()
                self.changed.notify_all()
