"""Private v8unpack subprocess. Only operate on a disposable project snapshot."""
import codecs
from contextlib import ExitStack
import importlib
import json
import multiprocessing
import os
from pathlib import Path
import pkgutil
import sys
import tempfile
import warnings

# Run with -I, including for multiprocessing. Never import code from the project.
sys.path.insert(0, str(Path(__file__).resolve().parent))
import mcp_files
import v8container

warnings.filterwarnings("ignore", category=SyntaxWarning)


def inside(value):
    parts = mcp_files.relative_parts(value)
    if not parts:
        raise ValueError("Ожидается непустой путь внутри проекта.")
    return Path.cwd().joinpath(*parts)


def restrict():
    """Install in the coordinator and every Saby pool child before reading user data."""
    import v8unpack

    for module in pkgutil.walk_packages(v8unpack.__path__, "v8unpack."):
        importlib.import_module(module.name)
    for encoding in ("utf-8-sig", "cp1251", "utf-16", "utf-16-le", "cp866", "cp437"):
        codecs.lookup(encoding)
    home = Path.cwd().parent
    tempfile.tempdir = str(home / "scratch")
    prefix = os.path.normcase(str(home)) + os.sep
    one = {"open", "os.remove", "os.rmdir", "os.mkdir", "os.listdir", "os.scandir",
           "os.chmod", "os.utime", "os.truncate", "shutil.rmtree"}
    two = {"os.rename", "shutil.copyfile", "shutil.copymode", "shutil.copystat", "shutil.move"}
    forbidden = {"os.link", "os.symlink", "os.chdir", "os.system", "subprocess.Popen", "socket.connect"}

    def audit(event, args):
        if event in forbidden:
            raise PermissionError("Недопустимая операция v8unpack.")
        if event not in one and event not in two:
            return
        for path in args[:2 if event in two else 1]:
            if isinstance(path, int):
                continue
            path = os.fsdecode(path or ".")
            # Refuse UNC, device aliases and alternate streams before any filesystem lookup.
            drive, rest = os.path.splitdrive(path)
            if (drive and os.path.normcase(drive) != os.path.normcase(home.drive)
                    or ":" in rest or any(p and p not in (".", "..") and p[-1] in ". "
                                          for p in rest.replace("\\", "/").split("/"))):
                raise PermissionError("Недопустимый путь v8unpack.")
            full = os.path.normcase(os.path.abspath(path))
            reserved = os.path.isreserved(full) if hasattr(os.path, "isreserved") else Path(full).is_reserved()
            if not full.startswith(prefix) or reserved:
                raise PermissionError("Путь v8unpack выходит за пределы временной копии.")
    sys.addaudithook(audit)


def saby(action, source, target, args, processes):
    import v8unpack
    index = str(inside(args["index"])) if args.get("index") else None
    if action == "index":
        if index and Path(index) != target:
            target.write_bytes(Path(index).read_bytes())
        v8unpack.update_index(str(source), str(target), args.get("core"))
        return
    if index and not v8unpack.helper.check_index(index):
        raise ValueError("Индекс v8unpack пуст.")
    options = dict(args.get("options", {}))
    for key in ("prefix", "version", "auto_include", "descent"):
        if args.get(key):
            options[key] = args[key]
    if "descent" in options:
        value = options["descent"]
        if isinstance(value, str) and "." in value:
            parts = value.split(".")
            if len(parts) != 4 or any(not p.isdecimal() or len(p) > 3 for p in parts):
                raise ValueError("Укажите descent в формате 3.0.75.100.")
            value = int("".join(p.zfill(3) for p in parts))
        options["descent"] = mcp_files.number(int(value), 1, 999999999999)
    fn = v8unpack.extract if action == "extract" else v8unpack.build
    clear = v8unpack.helper.clear_dir
    try:
        if action == "extract" and options.get("descent"):
            # OrganizerFile clears the output even when a previous version is needed.
            def preserve_versions(path):
                if Path(path) == target:
                    target.mkdir(exist_ok=True)
                else:
                    clear(path)
            v8unpack.helper.clear_dir = preserve_versions
        with tempfile.TemporaryDirectory() as work:
            fn(str(source), str(target), temp_dir=work, index=index, options=options, processes=processes)
    finally:
        v8unpack.helper.clear_dir = clear
    if action == "compile":
        with target.open("rb") as stream:
            if not sum(1 for _ in v8container.Reader(stream).entries()):
                raise ValueError("Нет блоков в собранном файле 1С.")


def assemble(source, filename, nested):
    # Saby 1.2.13 writes the second TOC over the prefix and understates the
    # reserved page sizes. Use our writer for its already compressed blocks.
    folder = Path(source)
    if not nested or sorted(p.name for p in folder.iterdir()) not in (["0"], ["0", "1"]):
        raise ValueError("Неизвестный состав контейнера 1С.")
    # Recompressing the fixed compatibility stub can change its length across
    # zlib versions. The actual metadata starts at byte 0x1359 in a wide file.
    wide = (folder / "1").is_dir()
    with open(filename, "wb") as stream:
        v8container.write_container(folder / ("1" if wide else "0"), stream, compress=False,
                                    prepared=64 if wide else 32)


def listfile(request):
    modes = {"-u": "unpack", "-unp": "unpack", "-unpack": "unpack", "-pa": "pack", "-pack": "pack",
             "-i": "inflate", "-inflate": "inflate", "-und": "inflate", "-undeflate": "inflate",
             "-d": "deflate", "-deflate": "deflate", "-p": "parse", "-parse": "parse",
             "-b": "build", "-build": "build"}
    manifest = inside(request["manifest"])
    if manifest.stat().st_size > 1024**2:
        raise ValueError("Слишком большой файл команд.")
    try:
        lines = manifest.read_text(encoding="utf-8-sig")
    except UnicodeDecodeError:
        lines = manifest.read_text(encoding="cp1251")
    for number, line in enumerate(lines.splitlines(), 1):
        if not line.strip():
            continue
        parts = line.split(";")
        action = request.get("operation") or modes.get(parts.pop(0).lower())
        no_pack = request.get("no_pack", False)
        if action == "build" and parts and parts[0].lower() in ("-n", "-nopack"):
            no_pack = True
            parts.pop(0)
        if not action or len(parts) < 2:
            raise ValueError(f"Недопустимая команда в строке {number}.")
        blocks = [v8container.block_name(b) for b in parts[2:] if b]
        yield dict(action=action, path=parts[0], destination=parts[1], blocks=blocks, no_pack=no_pack)


def steps(request):
    if request["action"] == "batch":
        yield from request["steps"]
    elif request["action"] == "listfile":
        yield from listfile(request)
    elif request["action"] == "products":
        manifest = inside(request["manifest"])
        if manifest.stat().st_size > 4 * 1024**2:
            raise ValueError("Слишком большой файл продуктов.")
        products = json.loads(manifest.read_text(encoding="utf-8-sig"))
        selected = request.get("product")
        if selected:
            products = {selected: products[selected]}
        action = request["operation"]
        for code, product in products.items():
            if product.get("disable") and not selected:
                continue
            src = product["src"]
            index = product.get("index")
            options = dict(product.get("options") or {})
            if action == "compile":
                options["product"] = code
            yield dict(action=action, path=product["bin"] if action == "extract" else src,
                       destination={"index": index, "extract": src}.get(action, product.get("bin")),
                       index=index if action != "index" else None, options=options, core=request.get("core"))
    else:
        yield request


def main(request, stack):
    actions = list(steps(request))
    if not 1 <= len(actions) <= 100:
        raise ValueError("Укажите от 1 до 100 операций.")
    processes = request.get("processes", 2)
    if any(item["action"] in ("extract", "compile", "index") for item in actions):
        import v8unpack.helper
        v8unpack.v8unpack.container_build = assemble
        # Share a bounded pool across the batch. Start children before restricting file access.
        if any(item["action"] in ("extract", "compile") for item in actions):
            pool = stack.enter_context(multiprocessing.Pool(processes, initializer=restrict))
            v8unpack.helper.get_pool = lambda **kwargs: pool
            v8unpack.helper.close_pool = lambda *args: None
        restrict()
    for i, step in enumerate(actions, 1):
        try:
            action = step["action"]
            source, target = inside(step["path"]), inside(step["destination"])
            if source.is_relative_to(target) or target.is_relative_to(source):
                raise ValueError("Вход и результат не должны пересекаться.")
            target.parent.mkdir(parents=True, exist_ok=True)
            if action in ("extract", "compile", "index"):
                saby(action, source, target, step, processes)
            else:
                # Native lists can replace an intermediate file in the private project.
                if action in ("pack", "build", "deflate", "inflate") and target.is_file():
                    target.unlink()
                v8container.convert(action, source, target, step)
            if not target.exists() or target.is_file() and not target.stat().st_size and action != "inflate":
                raise ValueError("Результат не создан.")
        except Exception as exc:
            raise ValueError(f"Шаг {i}: {exc}") from None


if __name__ == "__main__":
    try:
        with ExitStack() as stack:
            main(json.load(sys.stdin), stack)
    except Exception as error:
        print(str(error)[-1800:], file=sys.stderr)
        sys.exit(1)
