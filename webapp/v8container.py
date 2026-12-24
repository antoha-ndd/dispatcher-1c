"""Streaming 1C container operations compatible with e8tools/v8unpack."""
import io
import re
import shutil
import struct
import tempfile
import zlib

from mcp_files import relative_parts
from v8prefix import PREFIX

CHUNK = 256 * 1024
PREFIX_SIZE = 0x1359
MAX_ENTRIES = 500_000


def block_name(name):
    if len(relative_parts(name)) != 1 or len(name) > 255:
        raise ValueError("Недопустимое имя блока 1С.")
    return name


def transform(chunks, out, compress):
    codec = zlib.compressobj(wbits=-15) if compress else zlib.decompressobj(-15)
    for data in chunks:
        if compress:
            out.write(codec.compress(data))
        else:
            while data:
                out.write(codec.decompress(data, CHUNK))
                if codec.unused_data:
                    raise ValueError("Лишние данные после потока DEFLATE.")
                data = codec.unconsumed_tail
    if not compress and not codec.eof:
        raise ValueError("Неполный поток DEFLATE.")
    out.write(codec.flush())


class Format:
    def __init__(self, wide):
        self.base = PREFIX_SIZE if wide else 0
        self.end = 0xffffffffffffffff if wide else 0x7fffffff
        self.row = struct.Struct("<3Q" if wide else "<3I")
        self.header = struct.Struct("<QIII" if wide else "<4I")
        self.width = 16 if wide else 8
        self.page = 3 * self.width + 7

    def page_header(self, length, capacity):
        return ("\r\n" + "".join(f"{n:0{self.width}x} " for n in (length, capacity, self.end)) + "\r\n").encode()


class Reader(Format):
    def __init__(self, stream):
        self.stream = stream
        self.size = stream.seek(0, 2)
        stream.seek(PREFIX_SIZE + 20)
        super().__init__(bool(re.fullmatch(rb"\r\n(?:[0-9a-fA-F]{16} ){3}\r\n", stream.read(55))))
        stream.seek(self.base)
        self.file_header = stream.read(self.header.size)
        if len(self.file_header) != self.header.size or not self.header.unpack(self.file_header)[1]:
            raise ValueError("Некорректный заголовок контейнера 1С.")

    def chunks(self, offset, maximum=None):
        left = None
        visited = set()
        while offset != self.end:
            if (offset in visited or offset < self.header.size or offset + self.base + self.page > self.size
                    or len(visited) >= MAX_ENTRIES):
                raise ValueError("Повреждена цепочка страниц 1С.")
            visited.add(offset)
            self.stream.seek(self.base + offset)
            header = self.stream.read(self.page)
            if not re.fullmatch(rb"\r\n(?:[0-9a-fA-F]{%d} ){3}\r\n" % self.width, header):
                raise ValueError("Некорректная страница контейнера 1С.")
            length, capacity, offset = (int(n, 16) for n in header.split())
            if left is None:
                left = length
                if left > self.size or maximum is not None and left > maximum:
                    raise ValueError("Превышен размер блока 1С.")
            take = min(capacity, left)
            left -= take
            while take:
                data = self.stream.read(min(CHUNK, take))
                if not data:
                    raise ValueError("Обрыв блока 1С.")
                take -= len(data)
                yield data
            if not left:
                return
        if left:
            raise ValueError("Обрыв цепочки страниц 1С.")

    def entries(self):
        if self.size == self.base + self.header.size and self.header.unpack(self.file_header)[0] == self.end:
            return
        table = b"".join(self.chunks(self.header.size, self.row.size * MAX_ENTRIES))
        if len(table) % self.row.size:
            raise ValueError("Повреждено оглавление 1С.")
        seen = set()
        for attr, data, marker in self.row.iter_unpack(table):
            if marker != self.end:
                raise ValueError("Неверная запись оглавления 1С.")
            header = b"".join(self.chunks(attr, 65536))
            name = block_name(header[20:].decode("utf-16-le").partition("\0")[0])
            if name.casefold() in seen:
                raise ValueError("Повторяющееся имя блока 1С.")
            seen.add(name.casefold())
            yield name, header, data

    def extract(self, folder, raw, selected=(), depth=0):
        if depth > 64:
            raise ValueError("Слишком глубокая вложенность контейнеров.")
        folder.mkdir()
        if raw and not selected:
            (folder / "FileHeader").write_bytes(self.file_header)
            if self.base:
                self.stream.seek(0)
                (folder / "FilePrefix").write_bytes(self.stream.read(self.base))
        missing = set(selected)
        for name, header, address in self.entries():
            if selected and name not in selected:
                continue
            missing.discard(name)
            if raw:
                (folder / (name + ".header")).write_bytes(header)
                with (folder / (name + ".data")).open("xb") as out:
                    for part in self.chunks(address):
                        out.write(part)
            elif address != self.end:
                target = folder / name
                with tempfile.SpooledTemporaryFile(max_size=CHUNK) as temp:
                    plain = bool(depth)
                    if not plain:
                        try:
                            transform(self.chunks(address), temp, False)
                        except (zlib.error, ValueError):
                            temp.seek(0)
                            temp.truncate()
                            plain = True
                    if plain:
                        for part in self.chunks(address):
                            temp.write(part)
                    temp.seek(0)
                    if temp.read(4) == b"\xff\xff\xff\x7f":
                        Reader(temp).extract(target, False, depth=depth+1)
                    else:
                        temp.seek(0)
                        with target.open("xb") as out:
                            shutil.copyfileobj(temp, out, CHUNK)
        if missing:
            raise ValueError("Блок не найден: " + sorted(missing)[0])


def write_container(folder, out, *, raw=False, compress=True, nested=False, prepared=None):
    if raw:
        if (folder / "FileHeader").stat().st_size not in (16, 20):
            raise ValueError("Неверный размер FileHeader.")
        header = (folder / "FileHeader").read_bytes()
        wide = len(header) == 20
        entries = sorted(folder.glob("*.header"))
    else:
        version = folder / "version"
        wide = prepared == 64
        if prepared is None and not nested and version.is_file():
            with version.open("rb") as stream:
                match = re.match(rb"(?:[^{]*\{){3}\s*(\d+)", stream.read(4096))
                wide = bool(match and int(match[1]) >= 80316)
        entries = sorted(p for p in folder.iterdir() if not p.name.startswith("."))
    fmt = Format(wide)
    if not entries or len(entries) > MAX_ENTRIES:
        raise ValueError("Пустой или слишком большой каталог для сборки 1С.")
    if wide:
        prefix = folder / "FilePrefix"
        if raw and prefix.is_file():
            if prefix.stat().st_size != PREFIX_SIZE:
                raise ValueError("Неверный префикс 64-разрядного контейнера.")
            data = prefix.read_bytes()
        else:
            data = PREFIX
        if len(data) != PREFIX_SIZE:
            raise ValueError("Неверный префикс 64-разрядного контейнера.")
        out.write(data)
    if not raw:
        header = fmt.header.pack(fmt.end, 512, len(entries) if prepared else 0, 0)
    if len(header) != fmt.header.size:
        raise ValueError("Неверный размер FileHeader.")
    out.write(header)
    table = io.BytesIO()
    table_size = len(entries) * fmt.row.size
    capacity = max(table_size, 65536 if wide else 512)
    out.write(fmt.page_header(table_size, capacity))
    table_start = out.tell()
    out.seek(capacity, 1)
    for entry in entries:
        name = block_name(entry.stem if raw else entry.name)
        if raw:
            if entry.stat().st_size > 65536:
                raise ValueError("Слишком большой заголовок блока.")
            attr = entry.read_bytes()
            if attr[20:].decode("utf-16-le").partition("\0")[0] != name:
                raise ValueError("Имя блока не совпадает с заголовком.")
            entry = entry.with_suffix(".data")
        else:
            stamp = (entry.stat().st_mtime_ns // 100_000) + 621355968000000
            attr = struct.pack("<QQI", stamp, stamp, 0) + name.encode("utf-16-le") + bytes(4)
        start = out.tell() - fmt.base
        out.write(fmt.page_header(len(attr), len(attr)))
        out.write(attr)
        pos = out.tell()
        if pos - fmt.base >= fmt.end:
            raise ValueError("Контейнер превышает допустимый размер формата.")
        table.write(fmt.row.pack(start, pos - fmt.base, fmt.end))
        out.seek(fmt.page, 1)
        directory = entry.is_dir() and not raw
        with tempfile.TemporaryFile() if directory else entry.open("rb") as source:
            if directory:
                write_container(entry, source, compress=False, nested=True)
                source.seek(0)
            if compress and not raw:
                transform(iter(lambda: source.read(CHUNK), b""), out, True)
            else:
                shutil.copyfileobj(source, out, CHUNK)
        length = out.tell() - pos - fmt.page
        if length >= fmt.end:
            raise ValueError("Блок превышает допустимый размер формата.")
        out.write(bytes(max(0, 512 - length)))
        end = out.tell()
        out.seek(pos)
        out.write(fmt.page_header(length, max(512, length)))
        out.seek(end)
    out.seek(table_start)
    out.write(table.getbuffer())
    out.seek(0, 2)


def convert(action, source, target, args):
    if action in ("build", "pack"):
        with target.open("xb") as out:
            write_container(source, out, raw=action == "pack", compress=not args.get("no_pack"))
    elif action in ("inflate", "deflate"):
        with source.open("rb") as stream, target.open("xb") as out:
            transform(iter(lambda: stream.read(CHUNK), b""), out, action == "deflate")
    else:
        with source.open("rb") as stream:
            Reader(stream).extract(target, action == "unpack", args.get("blocks", []))
