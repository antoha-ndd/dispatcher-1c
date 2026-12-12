"""Archive a closed 1C 7.7 DBF infobase on Windows."""
import ctypes
from ctypes import wintypes
from contextlib import ExitStack, contextmanager
import os
from pathlib import Path
import zipfile
import job_control


def files(root):
    if not (root/"1Cv7.MD").is_file() or not any(root.glob("*.dbf")):
        raise ValueError("Требуется файловая база 1С 7.7 с файлами 1Cv7.MD и DBF.")
    result=[]
    def failed(exc):
        raise exc
    for parent,dirs,names in os.walk(root,onerror=failed):
        for name in [*dirs,*names]:
            path=Path(parent,name)
            if path.stat(follow_symlinks=False).st_file_attributes & 0x400:
                raise ValueError("Архивация 7.7 требует обычных файлов без перенаправлений: "+str(path))
        result.extend(Path(parent,name) for name in names)
    return sorted(result)


@contextmanager
def hold_readonly(path, *, exclusive=False):
    kernel=ctypes.WinDLL("kernel32",use_last_error=True)
    create=kernel.CreateFileW
    create.argtypes=[wintypes.LPCWSTR,wintypes.DWORD,wintypes.DWORD,ctypes.c_void_p,wintypes.DWORD,wintypes.DWORD,wintypes.HANDLE]
    create.restype=wintypes.HANDLE
    handle=create(str(path),0x80000000,0 if exclusive else 1,None,3,0,None)
    if handle==ctypes.c_void_p(-1).value:
        if exclusive:
            raise ctypes.WinError(ctypes.get_last_error())
        raise OSError(f"Файл занят или недоступен: {path.name}. Закройте пользователей базы 7.7.")
    try:
        yield
    finally:
        kernel.CloseHandle(wintypes.HANDLE(handle))


def archive(root,folder):
    root=root.resolve()
    if folder.resolve().is_relative_to(root):
        raise ValueError("Каталог результатов диспетчера должен быть вне базы 7.7.")
    paths=files(root)
    partial=folder/"legacy.partial"
    target=folder/"legacy.zip"
    try:
        with ExitStack() as stack:
            for path in paths:
                stack.enter_context(hold_readonly(path))
            with zipfile.ZipFile(partial,"x",compression=zipfile.ZIP_DEFLATED) as out:
                for path in paths:
                    job_control.zip_write(out,path,path.relative_to(root).as_posix())
            if files(root)!=paths:
                raise ValueError("Состав файлов базы изменился во время архивации.")
        with zipfile.ZipFile(partial) as check:
            if job_control.zip_test(check) is not None:
                raise ValueError("Архив не прошёл проверку ZIP.")
        partial.rename(target)
    finally:
        partial.unlink(missing_ok=True)
    return target
