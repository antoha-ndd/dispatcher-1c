"""Local Windows file operations for the web panel."""
import codecs
import ctypes
from datetime import datetime
import hashlib
import os
from pathlib import Path
import shutil
import stat
import tempfile
import zipfile

from file_operations import Operation
from mcp_files import relative_parts, signature

TEXT_LIMIT = 2 * 1024**2
ENCODINGS = ("utf-8", "utf-8-sig", "utf-16", "cp1251", "cp866")


def drives():
    api = ctypes.windll.kernel32
    return [root for root in os.listdrives() if api.GetDriveTypeW(root) in (2, 3, 5, 6)]


def local(value, *, root=False):
    if not isinstance(value, str):
        raise ValueError("Укажите полный путь.")
    value = value.replace("/", "\\")
    drive = value[:3].upper()
    if drive not in drives():
        raise ValueError("Выберите локальный диск сервера.")
    parts = relative_parts(value[3:].rstrip("\\"))
    if not parts and not root:
        raise ValueError("Операция с корнем диска запрещена.")
    path = Path(drive)
    for part in parts:
        path /= part
        if path.is_symlink() or path.is_junction():
            raise ValueError("Переход по ссылке или точке соединения запрещён.")
    return path


def revision(st):
    return hashlib.sha256(repr(signature(st)).encode()).hexdigest()


def listing(path):
    roots = drives()
    folder = local(path or os.environ["SystemDrive"] + "\\", root=True)
    rows = []
    skipped = 0
    with os.scandir(folder) as entries:
        for entry in entries:
            try:
                st = os.stat(entry.path, follow_symlinks=False)  # DirEntry.stat omits file IDs on Windows.
                if entry.is_symlink() or entry.is_junction():
                    skipped += 1
                    continue
                folder_entry = stat.S_ISDIR(st.st_mode)
                rows.append(dict(name=entry.name, directory=folder_entry,
                                 size=None if folder_entry else st.st_size, revision=revision(st),
                                 modified=datetime.fromtimestamp(st.st_mtime).isoformat(timespec="seconds")))
            except (OSError, OverflowError, ValueError):
                skipped += 1
    try:
        free = shutil.disk_usage(folder).free
    except OSError:
        free = None
    return dict(rows=rows, drives=roots, path=str(folder), parent=str(folder.parent), skipped=skipped, free=free)


def check(path, expected):
    if not expected or revision(path.stat()) != expected:
        raise ValueError("Объект изменился. Обновите список перед повторной операцией.")


def archive_entries(items, job=None):
    """Validate the complete selection before sending any HTTP response bytes."""
    if not isinstance(items, list) or not items:
        raise ValueError("Выберите файлы или папки.")
    entries = []
    seen = set()
    parent = None

    def collect(path, expected=None):
        if job:
            job.checkpoint(path)
        st = path.lstat()
        if path.is_symlink() or path.is_junction() or not (stat.S_ISDIR(st.st_mode) or stat.S_ISREG(st.st_mode)):
            raise ValueError("Папка содержит ссылку или неподдерживаемый объект.")
        if expected is not None and revision(st) != expected:
            raise ValueError("Объект изменился. Обновите список.")
        name = path.relative_to(parent).as_posix()
        relative_parts(str(path)[3:])
        if name.casefold() in seen:
            raise ValueError("В архиве повторяется имя объекта.")
        seen.add(name.casefold())
        entries.append((path, name, st))
        if stat.S_ISDIR(st.st_mode):
            for child in path.iterdir():
                collect(child)

    for item in items:
        path = local(item["path"])
        if parent is None:
            parent = path.parent
        if path.parent != parent:
            raise ValueError("Выберите объекты в одной папке.")
        collect(path, item["revision"] or "")
    return entries


def transfer(source, target, st, job):
    if signature(os.fstat(source.fileno())) != signature(st):
        raise ValueError("Перед передачей файл изменился.")
    remaining = st.st_size
    while remaining:
        job.checkpoint()
        block = source.read(min(512 * 1024, remaining))
        if not block:
            raise ValueError("Во время передачи файл изменился.")
        target.write(block)
        remaining -= len(block)
        job.advance(len(block))
    if signature(os.fstat(source.fileno())) != signature(st):
        raise ValueError("Во время передачи файл изменился.")


def write_archive(output, entries, job=None):
    job = job or Operation("download", "")
    # ZIP_STORED avoids recompressing large DT, BAK and ZIP files.
    with zipfile.ZipFile(output, "w", strict_timestamps=False) as archive:
        for path, name, st in entries:
            job.checkpoint(path)
            local(str(path))
            check(path, revision(st))
            info = zipfile.ZipInfo.from_file(path, name, strict_timestamps=False)
            if info.is_dir():
                archive.writestr(info, b"")
            else:
                with path.open("rb") as source, archive.open(info, "w") as target:
                    transfer(source, target, st, job)
            job.advance(items=1)
        job.checkpoint(final=True)


def read_text(path, encoding):
    with path.open("rb") as stream:
        raw = stream.read(TEXT_LIMIT + 1)
    if len(raw) > TEXT_LIMIT:
        raise ValueError("Редактор открывает файлы до 2 МиБ.")
    if not encoding:
        if raw.startswith((codecs.BOM_UTF16_LE, codecs.BOM_UTF16_BE)):
            encoding = "utf-16"
        else:
            encoding = "utf-8-sig" if raw.startswith(codecs.BOM_UTF8) else "utf-8"
    if encoding not in ENCODINGS:
        raise ValueError("Неизвестная кодировка.")
    try:
        text = raw.decode(encoding)
    except UnicodeError:
        raise ValueError("Не удалось прочитать текст. Выберите другую кодировку.") from None
    if "\0" in text or text.encode(encoding) != raw:
        raise ValueError("Двоичный файл или неподдерживаемая кодировка.")
    newline = "\r\n" if "\r\n" in text else "\r" if "\r" in text else "\n"
    if any(c in text.replace(newline, "") for c in "\r\n"):
        raise ValueError("В файле смешаны разные типы переноса строк. Скачайте его для правки.")
    return dict(text=text, encoding=encoding, newline=newline, digest=hashlib.sha256(raw).hexdigest())


def publish(path, write, expected=None):
    stream = tempfile.NamedTemporaryFile(dir=path.parent, delete=False, prefix=".dispatcher-")
    temp = Path(stream.name)
    try:
        with stream:
            write(stream)
        if expected:
            check(path, expected)
            if path.stat().st_nlink != 1:
                raise ValueError("Нельзя заменять файл с жёсткими ссылками.")
            # Keep destination ACLs on Windows.
            if not ctypes.windll.kernel32.ReplaceFileW(str(path), str(temp), None, 0, None, None):
                raise ctypes.WinError()
        else:
            temp.rename(path)  # Windows refuses to overwrite an existing destination.
    finally:
        temp.unlink(missing_ok=True)
    return dict(revision=revision(path.stat()))


def upload(path, source, size, expected, authorize, job=None, last=True):
    target = local(path)
    if expected:
        check(target, expected)
    elif target.exists():
        raise ValueError("Файл уже существует. Обновите список и подтвердите замену.")
    if size < 0 or size > shutil.disk_usage(target.parent).free:
        raise ValueError("Проверьте размер файла и свободное место на диске.")

    def copy(stream):
        remaining = size
        while remaining:
            if job:
                job.checkpoint()
            block = source.read(min(1024**2, remaining))
            if not block:
                raise ValueError("Загрузка прервалась.")
            stream.write(block)
            remaining -= len(block)
            if job:
                job.advance(len(block))
        if job:
            job.checkpoint(final=last)
        authorize()
        local(str(target))

    return publish(target, copy, expected)


def file_action(action, data, job=None):
    if action == "list":
        return listing(data.get("path"))
    path = local(data["path"])
    if action == "mkdir":
        path.mkdir()
        return {}
    if action == "create":
        with path.open("xb"):
            pass
        return {}
    expected = data["revision"]
    check(path, expected)
    if action == "read":
        return read_text(path, data.get("encoding"))
    if action == "write":
        original = read_text(path, data["encoding"])
        if original["digest"] != data["digest"]:
            raise ValueError("Файл изменился после открытия. Сохраните правки отдельно.")
        text = data["text"]
        if not isinstance(text, str) or "\0" in text:
            raise ValueError("Ожидается текст.")
        try:
            raw = text.replace("\r\n", "\n").replace("\n", original["newline"]).encode(original["encoding"])
        except UnicodeError:
            raise ValueError("В тексте есть символы, которых нет в кодировке файла.") from None
        if len(raw) > TEXT_LIMIT:
            raise ValueError("Размер текста превышает 2 МиБ.")
        return publish(path, lambda f: f.write(raw), expected)
    if action in ("copy", "move", "rename") or (action == "delete" and data.get("confirm") is True):
        # Older panels send one item and an explicit destination including its name.
        target = None if action == "delete" else local(data["destination"])
        run_batch(job or Operation(action, path), [(path, expected, target)], lambda *_: None)
        return {}
    raise ValueError("Выберите действие и подтвердите удаление.")


def _remove_entries(entries, job, copies=None):
    # Delete only the enumerated entries. Never recursively remove a late addition.
    for path, _, st in reversed(entries):
        job.checkpoint(path)
        local(str(path))
        if stat.S_ISDIR(st.st_mode):
            # Removing children changes the directory modification time.
            if not os.path.samestat(path.stat(), st):
                raise ValueError("Папка изменилась во время удаления.")
            path.rmdir()
        else:
            check(path, revision(st))
            if copies is not None:
                destination, expected = copies[path]
                local(str(destination))
                check(destination, expected)
            path.unlink()
        if copies is None:
            job.advance(1, 1)


def _copy_entries(entries, root, target, job, last):
    # Publish a whole selected tree by one rename, never a partial file/tree.
    copies = {}
    with tempfile.TemporaryDirectory(dir=target.parent, prefix=".dispatcher-") as temp:
        staging = Path(temp) / "copy"
        for path, _, st in entries:
            job.checkpoint(path)
            local(str(path))
            check(path, revision(st))
            dest = staging / path.relative_to(root)
            if stat.S_ISDIR(st.st_mode):
                dest.mkdir()
            else:
                with path.open("rb") as source, dest.open("xb") as output:
                    transfer(source, output, st, job)
                shutil.copystat(path, dest)
                if job.action == "move":
                    copies[path] = (target / path.relative_to(root), revision(dest.stat()))
            job.advance(items=1)
        for path, _, st in reversed(entries):
            job.checkpoint(path)
            if stat.S_ISDIR(st.st_mode):
                check(path, revision(st))
                shutil.copystat(path, staging / path.relative_to(root))
        job.checkpoint(final=last)
        local(str(target))
        staging.rename(target)
    return copies


def run_batch(job, items, audit):
    """Plan a batch once so progress measures actual bytes or directory entries."""
    action = job.action
    if not items or action not in ("copy", "move", "rename", "delete"):
        raise ValueError("Выберите действие и объекты.")
    deleting = action == "delete"
    rename = action in ("move", "rename") and all(p.drive == t.drive for p, _, t in items)
    plans = []
    count = total = 0
    for path, expected, target in items:
        job.checkpoint(path)
        local(str(path))
        check(path, expected)
        if not deleting and (target.is_relative_to(path) or target.exists()):
            raise ValueError(f"Выберите новое имя и расположение вне исходного объекта. {target}")
        entries = [] if rename else archive_entries([dict(path=str(path), revision=expected)], job)
        plans.append((path, expected, target, entries))
        count += 1 if rename else len(entries)
        total += sum(st.st_size for _, _, st in entries if stat.S_ISREG(st.st_mode))
    if deleting or rename:
        job.measure(count, count, "items")
    else:
        job.measure(total, count)

    for i, (path, expected, target, entries) in enumerate(plans):
        last = i == len(plans)-1
        job.checkpoint(path)
        local(str(path))
        check(path, expected)
        if target:
            local(str(target))
        audit(action, dict(path=path, destination=target) if target else dict(path=path))
        if deleting:
            _remove_entries(entries, job)
        elif rename:
            job.checkpoint(final=last)
            path.rename(target)
            job.advance(1, 1)
        else:
            copies = _copy_entries(entries, path, target, job, last and action == "copy")
            if action == "move":
                # Once published, a cancellation may leave copies on both drives.
                with job.condition:
                    job.phase = "removing"
                for child, _, st in entries:
                    job.checkpoint(child)
                    check(child, revision(st))
                _remove_entries(entries, job, copies)
                with job.condition:
                    job.phase = "working"
