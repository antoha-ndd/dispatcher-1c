"""Prepare flat Windows installer ZIPs for 1C automatic client updates."""
from contextlib import contextmanager
import os
from pathlib import Path, PurePosixPath
import re
import stat
import subprocess
import tarfile
import threading
import zipfile

import job_control


MAX_CONTENT = 2 * 1024**3
MAX_FILES = 1024
MSI_SIGNATURE = b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1"
DEVICE_NAME = re.compile(r"(?:CON|PRN|AUX|NUL|COM[1-9¹²³]|LPT[1-9¹²³])(?:\..*)?", re.I)


def filename(raw):
    normalized = raw.replace("\\", "/").removeprefix("./")
    path = PurePosixPath(normalized)
    if path.is_absolute() or not path.parts or any(
        part == ".." or part.endswith((".", " ")) or DEVICE_NAME.fullmatch(part)
        or re.search(r'[<>:"|?*\x00-\x1f]', part) for part in path.parts
    ):
        raise ValueError("Недопустимый путь внутри дистрибутива тонкого клиента.")
    return path.name


def installer_magic(name):
    key = name.casefold()
    if key == "setup.exe":
        return b"MZ"
    if key.endswith(".msi"):
        return MSI_SIGNATURE
    return b""


def archive_members(members):
    seen = set()
    total = 0
    has_installer = False
    for raw, size, opened in members:
        name = filename(raw)
        key = name.casefold()
        total += size
        if size < 0 or total > MAX_CONTENT or len(seen) >= MAX_FILES:
            raise ValueError("Распакованный дистрибутив превышает допустимый размер или число файлов.")
        if key in seen:
            raise ValueError(f"В дистрибутиве повторяется имя файла «{name}».")
        seen.add(key)
        has_installer |= bool(installer_magic(name))
        yield name, opened
    if not has_installer:
        raise ValueError("В архиве тонкого клиента отсутствует setup.exe или установочный пакет MSI.")


def zip_members(archive):
    for info in archive.infolist():
        if stat.S_ISLNK(info.external_attr >> 16) or info.flag_bits & 1:
            raise ValueError("В дистрибутиве обнаружена ссылка или зашифрованный файл.")
        if not info.is_dir():
            yield info.filename, info.file_size, lambda entry=info: archive.open(entry)


def ready_zip(path):
    try:
        with zipfile.ZipFile(path) as archive:
            names = [name for name, _ in archive_members(zip_members(archive))]
            if names != archive.namelist():
                return False
            for name in names:
                magic = installer_magic(name)
                if magic:
                    with archive.open(name) as stream:
                        if stream.read(len(magic)) != magic:
                            return False
            return job_control.zip_test(archive) is None
    except (ValueError, OSError, zipfile.BadZipFile, NotImplementedError):
        return False


@contextmanager
def tar_stream(path):
    executable = Path(os.environ["SystemRoot"]) / "System32/tar.exe" if os.name == "nt" else None
    if not executable or not executable.is_file():
        raise ValueError("Для перепаковки RAR, 7z или самораспаковывающегося комплекта требуется системный tar.exe.")
    # libarchive converts the container to a tar stream. No entry is extracted onto the filesystem.
    command = [str(executable), "-cf", "-", "@" + str(path)]
    options = dict(stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                   creationflags=subprocess.CREATE_NO_WINDOW)
    with job_control.process_tree(command, options) as (process, kill):
        timer = threading.Timer(300, kill)
        timer.daemon = True
        timer.start()
        try:
            with tarfile.open(fileobj=process.stdout, mode="r|") as archive:
                yield archive
            # Consume tar's final padding before waiting for the producer.
            while process.stdout.read(1024 * 1024):
                job_control.check()
            if process.wait():
                raise ValueError("Системный архиватор не смог прочитать дистрибутив тонкого клиента.")
        finally:
            timer.cancel()
            timer.join()
            if process.poll() is None:
                kill()


def tar_members(archive):
    for info in archive:
        if info.isdir():
            continue
        if not info.isfile() or info.issparse():
            raise ValueError("В дистрибутиве обнаружена ссылка или специальный файл.")
        yield info.name, info.size, lambda entry=info: archive.extractfile(entry)


def write_zip(output, members):
    with zipfile.ZipFile(output, "x", compression=zipfile.ZIP_DEFLATED, compresslevel=3) as archive:
        for name, opened in archive_members(members):
            with opened() as source, archive.open(name, "w") as target:
                magic = installer_magic(name)
                if magic:
                    if source.read(len(magic)) != magic:
                        raise ValueError(f"Файл «{name}» не соответствует формату установщика Windows.")
                    target.write(magic)
                job_control.copy_stream(source, target)


def repack(source, output):
    try:
        if zipfile.is_zipfile(source):
            with zipfile.ZipFile(source) as archive:
                write_zip(output, zip_members(archive))
        elif source.suffix.lower() == ".msi":
            write_zip(output, [(source.name, source.stat().st_size, lambda: source.open("rb"))])
        elif source.name.lower().endswith(".tar.gz"):
            with tarfile.open(source, "r|gz") as archive:
                write_zip(output, tar_members(archive))
        else:
            with tar_stream(source) as archive:
                write_zip(output, tar_members(archive))
    except (tarfile.TarError, zipfile.BadZipFile, EOFError, NotImplementedError) as exc:
        raise ValueError("Не удалось распаковать комплект тонкого клиента.") from exc
