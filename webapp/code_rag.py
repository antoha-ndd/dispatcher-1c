"""Local BSL retrieval. Publish immutable, per-card FTS5 snapshots after complete exports."""
from contextlib import closing
from datetime import datetime, timedelta
from pathlib import Path
import json
import re
import sqlite3
import subprocess
import tempfile
import time
import uuid

import designer_code
import engine
import job_control
import server_profiles
import work_cleanup


READ_TOOLS = ("rag_status", "rag_search")
REBUILD = "rag_reindex"
TOOLS = (*READ_TOOLS, REBUILD)
CLOCK = r"(?:[01][0-9]|2[0-3]):[0-5][0-9]"
SETTINGS = dict(type="object", additionalProperties=False, properties=dict(
    enabled=dict(type="boolean", default=False),
    time=dict(type="string", pattern=CLOCK, default="03:00", description="Ежедневно, местное время сервера."),
    extensions=dict(type="boolean", default=False)))
DEFAULTS = dict(enabled=False, time="03:00", extensions=False)


def specs(tool):
    return {
        "rag_status": tool("Состояние локального индекса BSL, расписание и результат последней индексации.", {}),
        "rag_search": tool("Контекст для ответа по коду 1С. Поиск по идентификаторам и словам с путями и строками. "
                           "Без extension ищет во всех проиндексированных источниках, пустая строка — основная конфигурация.",
                           dict(query=dict(type="string", minLength=1, maxLength=400),
                                extension=dict(type="string", maxLength=128),
                                prefix=dict(type="string", maxLength=400),
                                limit=dict(type="integer", minimum=1, maximum=20, default=5)), ("query",)),
        REBUILD: tool("Поставить включённый индекс BSL в очередь обновления. Результат в rag_status.", {}, admin=True),
    }


def prepare(db):
    db.execute("""CREATE TABLE IF NOT EXISTS code_rag (
        base_id TEXT PRIMARY KEY, enabled INTEGER, clock TEXT, extensions INTEGER,
        revision TEXT, snapshot TEXT DEFAULT '', indexed REAL, due REAL, running INTEGER DEFAULT 0,
        error TEXT DEFAULT '', modules INTEGER DEFAULT 0, chunks INTEGER DEFAULT 0)""")
    db.execute("UPDATE code_rag SET running=0, due=0 WHERE running")


def following(clock, now):
    hour, minute = map(int, clock.split(":"))
    local = datetime.fromtimestamp(now)
    target = local.replace(hour=hour, minute=minute, second=0, microsecond=0)
    if target <= local:
        target += timedelta(days=1)
    return target.timestamp()


def public(row):
    if not row:
        return dict(DEFAULTS, state="disabled")
    def stamp(t):
        return datetime.fromtimestamp(t).astimezone().isoformat(timespec="seconds") if t else None
    state = ("disabled" if not row["enabled"] else "indexing" if row["running"] else
             "error" if row["error"] else "queued" if row["due"] <= time.time() else "ready")
    return dict(enabled=bool(row["enabled"]), time=row["clock"], extensions=bool(row["extensions"]),
                state=state, indexed_at=stamp(row["indexed"]), next_at=stamp(row["due"]),
                error=row["error"], modules=row["modules"], chunks=row["chunks"])


def settings(db, base_id):
    return public(db.execute("SELECT * FROM code_rag WHERE base_id=?", (base_id,)).fetchone())


def save(db, base_id, data, *, reset=False):
    if reset:
        db.execute("DELETE FROM code_rag WHERE base_id=?", (base_id,))
    if not isinstance(data, dict) or data.keys() - DEFAULTS.keys():
        raise ValueError("Проверьте параметры индексации BSL.")
    previous = settings(db, base_id)
    merged = previous | data
    clock, enabled, extensions = (merged[k] for k in ("time", "enabled", "extensions"))
    if (type(enabled) is not bool or type(extensions) is not bool or
            not isinstance(clock, str) or not re.fullmatch(CLOCK, clock)):
        raise ValueError("Проверьте включение RAG и время в формате ЧЧ:ММ.")
    if all(previous[k] == merged[k] for k in DEFAULTS):
        return
    if enabled and previous["enabled"] and extensions == previous["extensions"]:
        db.execute("""UPDATE code_rag SET clock=?,due=CASE WHEN due>? AND error='' THEN ? ELSE due END
                      WHERE base_id=?""", (clock, time.time(), following(clock, time.time()), base_id))
        return
    db.execute("""INSERT OR REPLACE INTO code_rag(base_id,enabled,clock,extensions,revision,due)
                  VALUES(?,?,?,?,?,0)""", (base_id, enabled, clock, extensions, uuid.uuid4().hex))


def invalidate(db, base_id):
    if not db.execute("SELECT 1 FROM code_rag WHERE enabled LIMIT 1").fetchone():
        return
    ids = server_profiles.aliases(db).get(base_id,[base_id])
    db.executemany("""UPDATE code_rag SET revision=?,due=0,error='',running=0
                      WHERE base_id=? AND enabled""", [(uuid.uuid4().hex,i) for i in ids])


def forget(db, base_id):
    """A snapshot created with different credentials must not be used, even as stale data."""
    db.execute("""UPDATE code_rag SET revision=?,due=0,error='',running=0,snapshot='',indexed=NULL,
                  modules=0,chunks=0 WHERE base_id=? AND enabled""", (uuid.uuid4().hex,base_id))


# Split CamelCase and Russian identifiers while keeping the original for precise matches.
BOUNDARY = re.compile(r"(?<=[а-яёa-z0-9])(?=[А-ЯЁA-Z])|(?<=[А-ЯЁA-Z])(?=[А-ЯЁA-Z][а-яёa-z])|_+")


def split_words(text):
    return BOUNDARY.sub(" ", text)


def fragments(lines):
    start = 1
    for symbol in designer_code.symbols(lines) + [dict(start_line=len(lines)+1, end_line=len(lines), name="")]:
        for first, last, name in ((start, symbol["start_line"]-1, ""),
                                  (symbol["start_line"], symbol["end_line"], symbol["name"])):
            while first <= last:
                stop = min(first + 79, last)
                text = "\n".join(lines[first-1:stop])
                while len(text) > 6000 and first < stop:
                    stop = (first + stop) // 2
                    text = "\n".join(lines[first-1:stop])
                if text.strip():
                    for offset in range(0, len(text), 6000):
                        yield first, stop, name, text[offset:offset+6000]
                first = stop + 1
        start = symbol["end_line"] + 1


def build(path, sources, stopping):
    modules = chunks = 0
    with closing(sqlite3.connect(path)) as index, index:
        index.execute("""CREATE VIRTUAL TABLE code USING fts5(
            symbol,path,words,source,extension UNINDEXED,first UNINDEXED,last UNINDEXED,
            tokenize='unicode61 remove_diacritics 0')""")
        for extension, folder in sources:
            for file, _ in designer_code.walk_files(folder, modules=True):
                if stopping.is_set():
                    raise InterruptedError()
                relative = file.relative_to(folder).as_posix()
                modules += 1
                for first, last, symbol, source in fragments(designer_code.source_lines(file)):
                    words = split_words(symbol + " " + relative + " " + source)
                    index.execute("INSERT INTO code VALUES(?,?,?,?,?,?,?)",
                                  (symbol, relative, words, source, extension, first, last))
                    chunks += 1
    return modules, chunks


def retrieve(path, args):
    query = args["query"]
    words = list(dict.fromkeys(re.findall(r"[^\W_]+", (query+" "+split_words(query)).casefold())))
    if not words or len(words) > 32:
        raise ValueError("Укажите от 1 до 32 поисковых слов.")
    expression = " OR ".join('"' + word + '"' + ("*" if len(word) >= 4 else "") for word in words)
    if not path.is_file():
        raise ValueError("Файл индекса отсутствует. Запустите rag_reindex.")
    with closing(sqlite3.connect(path.as_uri()+"?mode=ro&immutable=1", uri=True)) as index:
        index.row_factory = sqlite3.Row
        index.create_function("fold", 1, str.casefold)
        rows = index.execute("""SELECT symbol,path,source,extension,first start_line,last end_line,
                                -bm25(code,9,4,1,2) score FROM code WHERE code MATCH ?
                                AND (? IS NULL OR fold(extension)=?)
                                AND (?='' OR instr(fold(path),?)=1)
                                ORDER BY score DESC, rowid LIMIT ?""",
                             (expression, args.get("extension"), args.get("extension","").casefold(),
                              args.get("prefix",""), args.get("prefix","").casefold(), args.get("limit", 5)))
        return [dict(row) for row in rows]


def call(desk, name, args):
    base_id = args["base_id"]
    with desk.db() as db:
        if name == REBUILD:
            db.execute("BEGIN IMMEDIATE")
        row = db.execute("SELECT * FROM code_rag WHERE base_id=?", (base_id,)).fetchone()
        status = public(row)
        if name == "rag_status":
            return status
        if not status["enabled"]:
            raise ValueError("RAG выключен в настройках этой базы.")
        if name == REBUILD:
            if not row["running"]:
                db.execute("UPDATE code_rag SET due=0,error='' WHERE base_id=?", (base_id,))
            desk.wake.set()
            return settings(db, base_id)
        if not row["snapshot"]:
            raise ValueError("Индекс ещё не построен. Проверьте rag_status.")
    items = retrieve(desk.root / "code-rag" / row["snapshot"], args)
    with desk.db() as db:
        if not db.execute("SELECT 1 FROM code_rag WHERE base_id=? AND enabled AND snapshot=? AND revision=?",
                          (base_id,row["snapshot"],row["revision"])).fetchone():
            raise ValueError("Индекс изменился во время поиска. Повторите запрос.")
    return dict(items=items, indexed_at=status["indexed_at"], state=status["state"], stale=status["state"]!="ready")


def export(desk, base, folder):
    sources = []
    for ext in range(1 + base["extensions"]):
        if desk.stopping.is_set():
            raise InterruptedError()
        target = folder / ("extensions" if ext else "main")
        target.mkdir()
        argv = ["/DumpConfigToFiles", target]
        if ext:
            argv.append("-AllExtensions")
        stop = job_control.StopRequest()
        stop.requested = desk.stopping
        token = job_control.current.set(stop)
        try:
            engine.designer(base, base["platform"] or desk.default, argv, folder, f"rag-{ext}", timeout=3600)
        finally:
            job_control.current.reset(token)
        if ext:
            sources.extend((item.name, item) for item in target.iterdir() if item.is_dir())
        else:
            sources.append(("", target))
    if not all((root / "Configuration.xml").is_file() for _,root in sources):
        raise ValueError("Неполная выгрузка конфигурации.")
    return sources


def cleanup(desk):
    folder = desk.root / "code-rag"
    if not work_cleanup.local_directory(folder):
        return
    # Only the single background slot calls cleanup. No active export is in this folder.
    for path in work_cleanup.directories(folder,re.compile(r"export-[a-z0-9_]{8}")):
        work_cleanup.remove_old(path, time.time(), directory=True)
    with desk.db() as db:
        keep = {r[0] for r in db.execute("SELECT snapshot FROM code_rag WHERE enabled")}
    for path in folder.glob("*.sqlite3*"):
        if re.fullmatch(r"[a-f0-9]{32}\.sqlite3(?:-journal)?", path.name) and path.name not in keep:
            try:
                path.unlink()
            except OSError:
                pass  # An existing reader can still be closing its immutable snapshot.


def refresh_one(desk):
    """Called by the single background refresh slot, never by an HTTP worker."""
    now = time.time()
    with desk.db() as db:
        if not db.execute("SELECT 1 FROM code_rag WHERE enabled AND due<=?", (now,)).fetchone():
            return False
        db.execute("BEGIN IMMEDIATE")
        row = db.execute("""SELECT b.*,r.revision,r.extensions FROM code_rag r JOIN bases b ON b.id=r.base_id
            JOIN registry_bases g ON g.base_id=b.id WHERE r.enabled AND NOT r.running AND r.due<=?
            AND b.kind IN ('file','server') AND b.id NOT IN (SELECT value FROM json_each(?))
            AND NOT EXISTS (SELECT 1 FROM jobs WHERE base_id=b.id AND status IN ('queued','running'))
            AND NOT EXISTS (SELECT 1 FROM designer_reservations WHERE base_id=b.id)
            ORDER BY r.due,r.rowid LIMIT 1""", (now, json.dumps(server_profiles.blocked_aliases(db, queued=True)))).fetchone()
        if row is None or desk.stopping.is_set():
            return False
        base = dict(row)
        key = (base["id"],base["revision"])
        db.execute("INSERT INTO designer_reservations VALUES (?)", (base["id"],))
        db.execute("UPDATE code_rag SET running=1 WHERE base_id=? AND revision=?", key)
    try:
        folder = desk.root / "code-rag"
        folder.mkdir(exist_ok=True)
        if not work_cleanup.local_directory(folder):
            raise OSError("Каталог индекса недоступен.")
        path = folder / (uuid.uuid4().hex+".sqlite3")
        with tempfile.TemporaryDirectory(dir=folder, prefix="export-") as stage:
            sources = export(desk, base, Path(stage))
            modules, chunks = build(path, sources, desk.stopping)
        with desk.db() as db:
            db.execute("BEGIN IMMEDIATE")
            clock = db.execute("SELECT clock FROM code_rag WHERE base_id=? AND revision=?", key).fetchone()
            if clock:
                finished = time.time()
                db.execute("""UPDATE code_rag SET running=0,error='',indexed=?,due=?,snapshot=?,modules=?,chunks=?
                            WHERE base_id=? AND revision=?""",
                           (finished, following(clock[0],finished), path.name, modules, chunks, *key))
    except (job_control.Interrupted, InterruptedError):
        with desk.db() as db:
            db.execute("UPDATE code_rag SET running=0,due=0 WHERE base_id=? AND revision=?",key)
    except Exception as exc:
        # Never copy Designer output, paths, credentials or code into the public card.
        message = ("Истекло время выгрузки 1С." if isinstance(exc,subprocess.TimeoutExpired) else
                   "Не удалось записать индекс SQLite." if isinstance(exc,sqlite3.Error) else
                   "Проверьте доступ Конфигуратора, размер модулей и свободное место.")
        with desk.db() as db:
            db.execute("UPDATE code_rag SET running=0,error=?,due=? WHERE base_id=? AND revision=?",
                       (message, time.time()+900, *key))
    finally:
        desk.designer.release(base["id"])
    cleanup(desk)
    return True
