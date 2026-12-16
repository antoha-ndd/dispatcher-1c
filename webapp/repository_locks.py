"""Read the current locks of a 1C repository. Only the 8.3.8 1CD layout is supported."""
from datetime import datetime
import json
from pathlib import Path
import struct
import time
from uuid import UUID


def check(condition):
    if not condition:
        raise ValueError("Не удалось прочитать структуру 1cv8ddb.1CD. Проверьте формат и целостность хранилища.")


class Repository:
    def __init__(self, stream):
        self.stream = stream
        self.deadline = time.monotonic() + 120
        self.headers = {}
        header = stream.read(24)
        if header[:12] != b"1CDBMSV8\x08\x03\x08\x00":
            raise ValueError("Для просмотра захватов нужен файл 1cv8ddb.1CD в формате 8.3.8.")
        self.size = struct.unpack_from("<I", header, 20)[0]
        check(self.size in (4096, 8192, 16384, 32768, 65536))
        self.pages = stream.seek(0, 2) // self.size
        self.tables = self.directory()

    def page(self, number, count=1):
        if time.monotonic() > self.deadline:
            raise ValueError("Чтение захватов заняло больше двух минут. Проверьте доступ к папке хранилища.")
        check(0 < number <= self.pages - count)
        self.stream.seek(number * self.size)
        data = self.stream.read(self.size * count)
        check(len(data) == self.size * count)
        return data

    def chunks(self, number, limit=None):
        # Object header, then either direct page references or a second level of page tables.
        header = self.page(number)
        self.headers[number] = header[:24]
        level = struct.unpack_from("<H", header, 2)[0]
        length = struct.unpack_from("<Q", header, 16)[0]
        check(header[:2] == b"\x1c\xfd" and level in (0, 1) and length <= self.pages * self.size)
        check(limit is None or length <= limit)
        blocks = (length + self.size - 1) // self.size
        per_group = self.size // 4 if level else 1
        groups = (blocks + per_group - 1) // per_group
        check(groups <= self.size // 4 - 6)
        start = count = 0
        for (reference,) in struct.iter_unpack("<I", header[24:24+4*groups]):
            n = min(blocks, per_group)
            pages = struct.unpack_from(f"<{n}I", self.page(reference)) if level else (reference,)
            blocks -= n
            for index in pages:
                if count and (index != start + count or count * self.size >= 1024**2):
                    yield self.page(start, count)
                    length -= self.size * count
                    count = 0
                if not count:
                    start = index
                count += 1
        if count:
            yield self.page(start, count)[:length]

    def directory(self):
        # The root object stores linked 256-byte blocks, including the table descriptions.
        root = b"".join(self.chunks(2, 8 * 1024**2))

        def blob(index):
            data = bytearray()
            while index:
                offset = index * 256
                check(offset + 256 <= len(root) and len(data) < 65536)
                index, size = struct.unpack_from("<IH", root, offset)
                check(0 < size <= 250)
                data.extend(root[offset+6:offset+6+size])
            return data

        directory = blob(1)
        count = struct.unpack_from("<I", directory, 32)[0]
        check(0 < count <= 256)
        tables = {}
        for index in struct.unpack_from(f"<{count}I", directory, 36):
            description = blob(index).decode("utf-8-sig")
            if not description.startswith(('{"USERS",', '{"OBJECTS",', '{"HISTORY",')):
                continue
            name, _, fields, _, _, files = json.loads(description.replace("{", "[").replace("}", "]"))
            check(fields[0] == "Fields" and files[0] == "Files" and type(files[1]) is int)
            offset = 1  # deleted flag
            layout = {}
            for key, kind, nullable, width, _, _ in fields[1:]:
                check(type(width) is int and 0 <= width <= 65535 and nullable in (0, 1))
                size = {"B": width, "NVC": 2 + width*2, "NC": width*2, "N": (width+2)//2,
                        "L": 1, "DT": 7, "I": 8, "NT": 8}[kind]
                offset += nullable
                layout[key] = (offset, size, nullable)
                offset += size
            check(1 < offset <= 65536)
            tables[name] = (files[1], layout, offset)
        check(len(tables) == 3)
        return tables

    def records(self, table, *fields):
        number, layout, width = self.tables[table]
        columns = [layout[key] for key in fields]
        tail = b""
        for chunk in self.chunks(number):
            data = tail + chunk
            end = len(data) // width * width
            for pos in range(0, end, width):
                if data[pos] == 0:
                    yield tuple(data[pos+i:pos+i+n] if not optional or data[pos+i-1] else b""
                                for i, n, optional in columns)
            tail = data[end:]
        check(not tail)

    def verify(self):
        for number, original in self.headers.items():
            if self.page(number)[:24] != original:
                raise ValueError("Хранилище изменилось во время чтения. Обновите список захватов.")


def name_of(raw):
    length = struct.unpack_from("<H", raw)[0]
    check(length*2 + 2 <= len(raw))
    return raw[2:2+length*2].decode("utf-16-le")


def locks(repo, user):
    users = {key for key, name, removed in repo.records("USERS", "USERID", "NAME", "REMOVED")
             if removed == b"\0" and name_of(name).casefold() == user.casefold()}
    if not users:
        raise ValueError("Логин не найден среди действующих пользователей этой папки хранилища.")
    check(len(users) == 1)
    captured = {}
    for key, revised, owner, stamp in repo.records("OBJECTS", "OBJID", "REVISED", "REVISORID", "REVISEDATE"):
        if revised == b"\x01" and owner in users:
            try:
                captured[key] = datetime.strptime(stamp.hex(), "%Y%m%d%H%M%S").isoformat() if stamp else ""
            except ValueError:
                raise ValueError("Некорректная дата захвата. Обновите список или проверьте файл хранилища.") from None
    if not captured:
        return []
    # VERNUM is a fixed-width positive packed decimal. Compare it before decoding names.
    latest = {}
    for key, version, parent, name in repo.records("HISTORY", "OBJID", "VERNUM", "PARENTID", "OBJNAME"):
        if key not in latest or version > latest[key][0]:
            latest[key] = (version, parent, name_of(name))

    result = []
    for key, stamp in captured.items():
        current, parts, seen = key, [], set()
        while current != bytes(16):
            check(current not in seen and len(seen) < 64)
            seen.add(current)
            if current not in latest:
                parts.append(str(UUID(bytes_le=current)))
                break
            _, current, name = latest[current]
            if name:
                parts.append(name)
        result.append(dict(name=".".join(reversed(parts)) or str(UUID(bytes_le=key)), captured_at=stamp,
                           id=str(UUID(bytes_le=key))))
    return sorted(result, key=lambda row: row["captured_at"], reverse=True)


def read(folder, user):
    try:
        with (Path(folder) / "1cv8ddb.1CD").open("rb") as stream:
            repo = Repository(stream)
            rows = locks(repo, user)
            repo.verify()
            return rows
    except OSError:
        raise ValueError("Не удалось открыть 1cv8ddb.1CD. Проверьте путь и права чтения учётной записи Диспетчера.") from None
    except (struct.error, KeyError, TypeError, IndexError, UnicodeError, json.JSONDecodeError, RecursionError, OverflowError):
        raise ValueError("Неизвестная структура таблиц хранилища 1С. Список захватов не получен.") from None
