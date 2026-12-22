"""Cancellation of a queued operation and the subprocesses it starts."""
from contextlib import contextmanager
from contextvars import ContextVar
import ctypes
from ctypes import wintypes
import hashlib
import os
import subprocess
import threading
import time
import zipfile


current = ContextVar("operation_control", default=None)
CREATE_SUSPENDED = 0x00000004


class Interrupted(RuntimeError):
    pass


class StopRequest:
    def __init__(self):
        self.requested = threading.Event()


def check():
    request=current.get()
    if request is not None and request.requested.is_set():
        raise Interrupted("Запрошена принудительная остановка операции.")


def copy_stream(source,target):
    while True:
        check()
        chunk=source.read(1024*1024)
        if not chunk:
            return
        target.write(chunk)


def digest(stream,algorithm,*,on_bytes=None):
    if current.get() is None and on_bytes is None:
        return hashlib.file_digest(stream,algorithm)
    value=hashlib.new(algorithm)
    processed=0
    while True:
        check()
        chunk=stream.read(1024*1024)
        if not chunk:
            return value
        value.update(chunk)
        if on_bytes is not None:
            processed+=len(chunk)
            on_bytes(processed)


def zip_write(archive,path,name):
    info=zipfile.ZipInfo.from_file(path,name)
    info.compress_type=archive.compression
    with path.open("rb") as source,archive.open(info,"w") as target:
        copy_stream(source,target)


def zip_test(archive):
    for info in archive.infolist():
        try:
            with archive.open(info) as source:
                while source.read(1024*1024):
                    check()
        except zipfile.BadZipFile:
            return info.filename
    return None


@contextmanager
def cleanup():
    token=current.set(None)
    try:
        yield
    finally:
        current.reset(token)


@contextmanager
def windows_job(kernel, *, kill_on_close):
    create=kernel.CreateJobObjectW
    create.argtypes=[ctypes.c_void_p,wintypes.LPCWSTR]
    create.restype=wintypes.HANDLE
    close=kernel.CloseHandle
    close.argtypes=[wintypes.HANDLE]
    close.restype=wintypes.BOOL

    group=create(None,None)
    if not group:
        raise ctypes.WinError(ctypes.get_last_error())
    try:
        if kill_on_close:
            class Limits(ctypes.Structure):
                _fields_=[("process_time",ctypes.c_int64),("job_time",ctypes.c_int64),
                          ("flags",wintypes.DWORD),("minimum",ctypes.c_size_t),("maximum",ctypes.c_size_t),
                          ("count",wintypes.DWORD),("affinity",ctypes.c_size_t),
                          ("priority",wintypes.DWORD),("scheduling",wintypes.DWORD)]
            class ExtendedLimits(ctypes.Structure):
                _fields_=[("basic",Limits),("io",ctypes.c_uint64*6),("memory",ctypes.c_size_t*4)]
            info=ExtendedLimits()
            info.basic.flags=0x2000  # JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
            configure=kernel.SetInformationJobObject
            configure.argtypes=[wintypes.HANDLE,ctypes.c_int,ctypes.c_void_p,wintypes.DWORD]
            if not configure(group,9,ctypes.byref(info),ctypes.sizeof(info)):
                raise ctypes.WinError(ctypes.get_last_error())
        yield group
    finally:
        close(group)


@contextmanager
def process_tree(args, options, *, kill_on_close=False):
    if os.name!="nt":
        with subprocess.Popen(args,**options) as process:
            yield process,process.kill
        return

    kernel=ctypes.WinDLL("kernel32",use_last_error=True)
    assign=kernel.AssignProcessToJobObject
    assign.argtypes=[wintypes.HANDLE,wintypes.HANDLE]
    assign.restype=wintypes.BOOL
    terminate=kernel.TerminateJobObject
    terminate.argtypes=[wintypes.HANDLE,wintypes.UINT]
    terminate.restype=wintypes.BOOL
    resume=ctypes.WinDLL("ntdll").NtResumeProcess
    resume.argtypes=[wintypes.HANDLE]
    resume.restype=ctypes.c_long

    with windows_job(kernel,kill_on_close=kill_on_close) as group:
        # Assign the child while suspended, so it cannot start an untracked descendant.
        options["creationflags"]=options.get("creationflags",0)|CREATE_SUSPENDED
        with subprocess.Popen(args,**options) as process:
            if not assign(group,int(process._handle)):
                error=ctypes.WinError(ctypes.get_last_error())
                process.kill()
                raise error
            if resume(int(process._handle)):
                terminate(group,1)
                raise OSError("Не удалось запустить процесс операции Windows.")

            def kill():
                if not terminate(group,1) and process.poll() is None:
                    process.kill()

            yield process,kill


def run(args, *, input=None, capture_output=False, timeout=None, check=False, kill_on_close=False,
        on_poll=None, on_start=None, **options):
    request=current.get()
    if request is None and on_poll is None and on_start is None:
        return subprocess.run(args,input=input,capture_output=capture_output,timeout=timeout,check=check,**options)
    if request is not None and request.requested.is_set():
        raise Interrupted("Запрошена принудительная остановка операции.")
    if input is not None:
        if options.get("stdin") is not None:
            raise ValueError("input and stdin cannot both be supplied")
        options["stdin"]=subprocess.PIPE
    if capture_output:
        if options.get("stdout") is not None or options.get("stderr") is not None:
            raise ValueError("capture_output cannot be combined with stdout or stderr")
        options.update(stdout=subprocess.PIPE,stderr=subprocess.PIPE)

    deadline=None if timeout is None else time.monotonic()+timeout
    with process_tree(args,options,kill_on_close=kill_on_close) as (process,kill):
        if on_start is not None:
            try:
                on_start(process)
            except BaseException:
                kill()
                process.communicate()
                raise
        while True:
            if request is not None and request.requested.is_set():
                kill()
                process.communicate()
                raise Interrupted("Процесс операции остановлен по запросу пользователя.")
            wait=0.25 if deadline is None else min(0.25, deadline-time.monotonic())
            if wait<=0:
                kill()
                stdout,stderr=process.communicate()
                raise subprocess.TimeoutExpired(args,timeout,output=stdout,stderr=stderr)
            try:
                stdout,stderr=process.communicate(input,timeout=wait)
                break
            except subprocess.TimeoutExpired:
                input=None
                if on_poll is not None:
                    try:
                        on_poll()
                    except BaseException:
                        kill()
                        process.communicate()
                        raise
        result=subprocess.CompletedProcess(args,process.returncode,stdout,stderr)
    if check:
        result.check_returncode()
    return result
