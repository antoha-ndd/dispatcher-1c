"""Per-base configuration and extension repositories. Never expose saved passwords to the browser."""
import re
from pathlib import Path
from subprocess import TimeoutExpired
from tempfile import TemporaryDirectory
from urllib.parse import urlsplit

import engine
import repository_locks
import server_profiles
import update_policy


def prepare(db):
    db.execute("""CREATE TABLE IF NOT EXISTS extension_repositories(
        base_id TEXT NOT NULL, extension_key TEXT NOT NULL, extension TEXT NOT NULL,
        path TEXT NOT NULL, user TEXT NOT NULL, directory TEXT NOT NULL, secret BLOB NOT NULL,
        PRIMARY KEY(base_id, extension_key))""")


def snapshot(db):
    result = {}
    for row in db.execute("""SELECT base_id, extension, path, user, directory, length(secret)>0 has_password
                             FROM extension_repositories ORDER BY extension_key"""):
        result.setdefault(row["base_id"], []).append(dict(row))
    return result


def normalized(data, *, main=False):
    if not isinstance(data, dict):
        raise ValueError("Проверьте параметры хранилища.")
    fields = {}
    for key in ("extension", "path", "user", "directory", "password"):
        value = data.get(key, "")
        if not update_policy.valid_text(value):
            raise ValueError("Недопустимое значение в настройках хранилища.")
        fields[key] = value if key == "password" else value.strip()
    clear = data.get("clear_password", False)
    if type(clear) is not bool or (clear and fields["password"]):
        raise ValueError("Выберите удаление пароля или введите новый пароль.")
    fields["clear_password"] = clear
    extension = fields["extension"]
    if (main and extension) or (not main and not re.fullmatch(r"[^\W\d]\w{0,127}", extension)):
        raise ValueError("Введите имя расширения из Конфигуратора без .cfe.")
    path, user, directory = fields["path"], fields["user"], fields["directory"]
    if not (path and user) or user.startswith(("/", "-")):
        raise ValueError("Укажите путь и логин хранилища.")
    if not Path(path).is_absolute():
        try:
            url = urlsplit(path)
            valid = (url.scheme in ("tcp", "http", "https") and url.hostname and url.username is None
                     and url.port != 0 and url.path.strip("/") and not url.fragment and not url.query
                     and "\\" not in path and " " not in url.netloc)
        except ValueError:
            valid = False
        if not valid:
            raise ValueError("Укажите полный путь к каталогу или адрес tcp://, http:// либо https:// без пароля.")
    if directory and not Path(directory).is_absolute():
        raise ValueError("Укажите полный путь к папке с 1cv8ddb.1CD.")
    return fields


def previous_extension(db, base_id, row):
    return db.execute("""SELECT secret FROM extension_repositories
                         WHERE base_id=? AND extension_key=? AND path=? AND user=?""",
                      (base_id, row["extension"].casefold(), row["path"], row["user"])).fetchone()


def save(db, base_id, changes):
    if not isinstance(changes, dict):
        raise ValueError("Проверьте настройки хранилищ.")
    if "main" in changes:
        main = changes["main"]
        if main is None:
            policy = dict.fromkeys(("repo_path", "repo_user", "repo_password", "repo_directory"))
        else:
            row = normalized(main, main=True)
            policy = dict(repo_path=row["path"], repo_user=row["user"], repo_directory=row["directory"] or None,
                          repo_password=None if row["clear_password"] else row["password"])
        update_policy.save(db, "base", base_id, policy)
    if "extensions" not in changes:
        return
    extensions = changes["extensions"]
    if not isinstance(extensions, list) or len(extensions) > 256:
        raise ValueError("Допустимо до 256 хранилищ расширений.")
    values = {}
    for data in extensions:
        row = normalized(data)
        key = row["extension"].casefold()
        if key in values:
            raise ValueError("Имя расширения повторяется. Для каждого расширения задайте одно хранилище.")
        old = previous_extension(db, base_id, row)
        secret = (old[0] if old and not row["clear_password"] and not row["password"]
                  else engine.protect(row["password"].encode()))
        values[key] = (base_id, key, row["extension"], row["path"], row["user"], row["directory"], secret)
    db.execute("DELETE FROM extension_repositories WHERE base_id=?", (base_id,))
    db.executemany("INSERT INTO extension_repositories VALUES (?,?,?,?,?,?,?)", values.values())


def password(db, base_id, row):
    if row["password"] or row["clear_password"]:
        return row["password"]
    if row["extension"]:
        old = previous_extension(db, base_id, row)
        return engine.protect(old[0], decrypt=True).decode() if old else ""
    policy = update_policy.settings(db, "base", base_id)
    if (policy.get("repo_path"), policy.get("repo_user")) == (row["path"], row["user"]):
        return update_policy.settings(db, "base", base_id, secrets=True).get("repo_password", "")
    return ""


def check_access(base, platform, row, root):
    with TemporaryDirectory(prefix="repository-check-", dir=root) as temp:
        folder = Path(temp)
        report = folder / "last.txt"
        args = ["/ConfigurationRepositoryF", row["path"], "/ConfigurationRepositoryN", row["user"]]
        if row["password"]:
            args += ["/ConfigurationRepositoryP", row["password"]]
        args += ["/ConfigurationRepositoryReport", report, "-NBegin", "-1", "-ReportFormat", "txt"]
        if row["extension"]:
            args += ["-Extension", row["extension"]]
        try:
            engine.designer(base, platform, args, folder, "repository-check", timeout=90)
        except TimeoutExpired:
            raise ValueError("Конфигуратор не ответил за 90 секунд. Доступ не подтверждён.") from None
        except engine.DesignerFailure as exc:
            detail = engine.redact_output(exc.output, engine.output_secrets(row["password"], ""))[-600:]
            raise ValueError("Конфигуратор не подтвердил доступ. " + (detail or "Проверьте вход в ИБ и хранилище.")) from None
        if not report.is_file() or not report.stat().st_size:
            raise ValueError("Конфигуратор не создал отчёт по последней версии. Доступ не подтверждён.")
        return {"ok": True}


def inspect(desk, data, *, check):
    profile = data.get("repository")
    row = normalized(profile, main=isinstance(profile, dict) and profile.get("extension") == "")
    with desk.db() as db:
        db.execute("BEGIN IMMEDIATE")
        base = dict(desk.require_active_base(db, data.get("base_id", "")))
        if base["kind"] not in ("file", "server"):
            raise ValueError("Хранилища доступны для баз 1С 8.")
        if check:
            desk.check_base_idle(db, base["id"])
            if base["id"] in server_profiles.blocked_aliases(db, queued=True):
                raise ValueError("Дождитесь завершения активной операции по этой базе.")
            row["password"] = password(db, base["id"], row)
            db.execute("INSERT INTO designer_reservations VALUES (?)", (base["id"],))
    if check:
        try:
            return check_access(base, base["platform"] or desk.default, row, desk.root)
        finally:
            desk.designer.release(base["id"])
    # Filesystem authorization is independent of Designer. No 1C session or lock is required.
    folder = row["path"] if Path(row["path"]).is_absolute() else row["directory"]
    if not folder:
        raise ValueError("Для сетевого адреса укажите папку этого хранилища с файлом 1cv8ddb.1CD.")
    return dict(user=row["user"], folder=folder, objects=repository_locks.read(folder, row["user"]))
