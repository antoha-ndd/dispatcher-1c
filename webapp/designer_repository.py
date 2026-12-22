"""Batch Designer repository operations for one registered base and its saved repositories."""
from contextlib import nullcontext
from pathlib import Path
import re
from subprocess import TimeoutExpired
from tempfile import TemporaryDirectory
import uuid
from xml.etree import ElementTree as ET

import config_repositories
import designer_code
import engine
import repository_locks
import update_policy


READ_TOOLS = ("repository_version", "repository_locks")
WRITE_TOOLS = ("repository_connect", "repository_disconnect", "repository_lock", "repository_unlock",
               "repository_commit", "repository_set_label")
TOOLS = READ_TOOLS + WRITE_TOOLS
MISSING = re.compile(r"объекты, отсутствующие в обеих конфигурациях|objects .*both configurations", re.I)


def tools(Tool):
    extension = dict(type="string", pattern=designer_code.IDENTIFIER, minLength=1, maxLength=128,
                     description="Имя расширения с хранилищем в карточке. Пропустите для основной конфигурации.")
    common = dict(extension=extension, timeout=dict(type="integer", minimum=1, maximum=3600))
    flag = dict(type="boolean")
    revision = dict(type="integer", minimum=1, maximum=2147483647)
    text = dict(type="string", minLength=1, maxLength=1024)
    label = dict(text, maxLength=128)
    selected = dict(common, objects=dict(type="array", minItems=1, maxItems=500,
                    items=dict(text, maxLength=400), description="Полные имена, например Справочник.Товары. "
                    "Для корня укажите Конфигурация. По умолчанию без подчинённых объектов."),
                    include_children=flag)
    return {
        "repository_version": Tool("Получить номер, автора, комментарий и метку указанной или последней версии.",
                                   dict(common, revision=revision)),
        "repository_locks": Tool("Показать захваты пользователя из карточки. Нужен доступ к папке хранилища.",
                                 dict(extension=extension, offset=dict(type="integer", minimum=0),
                                      limit=dict(type="integer", minimum=1, maximum=500))),
        "repository_connect": Tool("Подключить к хранилищу из карточки. replace_configuration=true заменит "
                                   "местную конфигурацию версией из хранилища после сохранения CF/CFE.",
                                   dict(common, replace_configuration=flag), admin=True),
        "repository_disconnect": Tool("Отключить от хранилища без принудительного снятия захватов.",
                                      common, admin=True),
        "repository_lock": Tool("Захватить указанные объекты для редактирования в хранилище.",
                                selected, ("objects",), admin=True),
        "repository_unlock": Tool("Отменить захват объектов. discard_changes=true сбросит их локальные "
                                  "изменения после сохранения CF/CFE.",
                                  dict(selected, discard_changes=flag), ("objects",), admin=True),
        "repository_commit": Tool("Поместить захваченные объекты с комментарием. При наличии label поставить "
                                  "метку на проверенную новую версию. keep_locked оставляет захват.",
                                  dict(selected, comment=text, label=label, label_comment=text, keep_locked=flag),
                                  ("objects", "comment"), admin=True),
        "repository_set_label": Tool("Установить метку конкретной версии и проверить её по отчёту хранилища.",
                                     dict(common, revision=revision, label=label, label_comment=text),
                                     ("revision", "label"), admin=True),
    }


def _profile(db, base_id, extension):
    if extension:
        saved = db.execute("""SELECT extension, path, user, directory FROM extension_repositories
                              WHERE base_id=? AND extension_key=?""", (base_id, extension.casefold())).fetchone()
        data = dict(saved) if saved else {}
    else:
        settings = update_policy.settings(db, "base", base_id)
        data = {field: settings.get("repo_" + field, "") for field in ("path", "user", "directory")}
    if not data.get("path") or not data.get("user"):
        raise ValueError("Настройте хранилище для выбранной конфигурации или расширения в карточке базы.")
    row = config_repositories.normalized(data, main=not extension)
    row["password"] = config_repositories.password(db, base_id, row)
    return row


def _selection(args, folder):
    root = ET.Element("Objects", xmlns="http://v8.1c.ru/8.3/config/objects", version="1.0")
    child = dict(includeChildObjects="true" if args.get("include_children") else "false")
    names = designer_code.metadata_names(args["objects"])
    if not names or len({name.casefold() for name in names}) != len(args["objects"]):
        raise ValueError("Укажите непустой список объектов без повторений.")
    if any(n.casefold() == "configuration" for n in names):
        ET.SubElement(root, "Configuration", child)
    for name in names:
        if name.casefold() == "configuration":
            continue
        if "." not in name or name.split(".", 1)[0].casefold() == "configuration":
            raise ValueError("Для корня укажите Конфигурация, для остальных объектов — полные имена.")
        ET.SubElement(root, "Object", fullName=name, **child)
    path = folder / "objects.xml"
    ET.ElementTree(root).write(path, encoding="utf-8", xml_declaration=True)
    return path


def _parse_report(report):
    # Read the header only. Object lists for the first revision can be very large.
    with report.open("rb") as stream:
        raw = stream.read(65536)
    encoding = "utf-16" if raw.startswith((b"\xff\xfe", b"\xfe\xff")) else "utf-8-sig"
    try:
        lines = raw.decode(encoding).splitlines()
    except UnicodeDecodeError as exc:
        if exc.end == len(raw):
            lines = raw.decode(encoding, errors="replace").splitlines()
        else:
            lines = raw.decode("cp1251", errors="replace").splitlines()
    result = dict(label="", comment="", label_comment="")
    for index, line in enumerate(lines):
        key, _, value = line.partition(":")
        key = key.strip().casefold()
        if key in ("версия", "version") and value.strip().isdigit():
            result["revision"] = int(value.strip())
        elif key in ("пользователь", "user"):
            result["user"] = value.strip()
        elif key in ("метка", "label"):
            result["label"] = value.strip()
        elif key in ("комментарий метки", "label comment", "комментарий", "comment"):
            field = "comment" if key in ("комментарий", "comment") else "label_comment"
            body = [value.strip()] if value.strip() else []
            for entry in lines[index+1:]:
                if entry.startswith("\t") or entry.casefold().startswith(("комментарий:", "comment:")):
                    break
                body.append(entry)
            result[field] = "\n".join(body).strip()[:4096]
            if field == "comment":
                break
    if not result.get("revision") or not result.get("user"):
        raise ValueError("Не удалось определить версию и автора по отчёту 1С.")
    return result


class Repository:
    def __init__(self, base, platform, profile, folder, args):
        self.base = base
        self.platform = platform
        self.profile = profile
        self.folder = folder
        self.args = args
        self.suffix = ["-Extension", profile["extension"]] if profile["extension"] else []
        self.timeout = args.get("timeout", 900)

    def run(self, command, *params):
        row = self.profile
        argv = ["/ConfigurationRepositoryF", row["path"], "/ConfigurationRepositoryN", row["user"]]
        if row["password"]:
            argv += ["/ConfigurationRepositoryP", row["password"]]
        argv += ["/ConfigurationRepository" + command, *params, *self.suffix]
        try:
            output = engine.designer(self.base, self.platform, argv, self.folder, "repository-" + command,
                                     timeout=self.timeout, full_output=True)
            return engine.redact_output(output, engine.output_secrets(row["password"], ""))
        except engine.DesignerFailure as exc:
            detail = engine.redact_output(exc.output, engine.output_secrets(row["password"], ""))[-1200:]
            raise ValueError(detail or "Конфигуратор сообщил об ошибке хранилища.") from None
        except TimeoutExpired:
            raise ValueError("Истекло время операции с хранилищем. Проверьте историю и захваты перед повтором.") from None

    def version(self, revision=None):
        report = self.folder / "version.txt"
        report.unlink(missing_ok=True)
        bounds = ["-NBegin", str(revision), "-NEnd", str(revision)] if revision else ["-NBegin", "-1"]
        self.run("Report", report, *bounds, "-ReportFormat", "txt", "-IncludeCommentLinesWithDoubleSlash")
        if not report.is_file():
            raise ValueError("Конфигуратор не создал отчёт по версиям хранилища.")
        result = _parse_report(report)
        if revision and result["revision"] != revision:
            raise ValueError("Отчёт 1С не подтвердил запрошенную версию.")
        return result

    def label(self, revision):
        params = ["-v", str(revision), "-name", self.args["label"]]
        if "label_comment" in self.args:
            params.extend(["-comment", self.args["label_comment"]])
        self.run("SetLabel", *params)
        report = self.version(revision)
        if (report["label"] != self.args["label"] or
                "label_comment" in self.args and report["label_comment"] != self.args["label_comment"]):
            raise ValueError("Отчёт 1С не подтвердил метку или её комментарий.")
        return dict(ok=True, revision=revision, label=report["label"], label_verified=True)

    def commit(self, selection):
        args = self.args
        before = self.version()["revision"]
        flags = ["-keepLocked"] if args.get("keep_locked") else []
        output = self.run("Commit", "-Objects", selection, "-comment", args["comment"], *flags)
        # A successful command can be a no-op. Never label HEAD blindly after a competing commit.
        result = dict(ok=False, commit_command_succeeded=True, previous_revision=before, output=output[-1800:])
        try:
            if MISSING.search(output):
                raise ValueError("Часть объектов не найдена. Метка не устанавливалась. " + output[:800])
            after = self.version()
            if after["revision"] == before:
                return dict(result, new_revision=False, ok="label" not in args,
                            message="Новая версия не создана. Метка не устанавливалась.")
            if (after["revision"] != before + 1 or after["user"].casefold() != self.profile["user"].casefold()
                    or after["comment"] != args["comment"] or after["label"]):
                raise ValueError("Нельзя однозначно определить новую версию. Метка не устанавливалась.")
            result.update(new_revision=True, revision=after["revision"])
            if "label" in args:
                result.update(self.label(after["revision"]))
        except (ValueError, OSError) as exc:
            return dict(result, message="Команда помещения завершена. Проверьте историю перед повтором. " + str(exc))
        return dict(result, ok=True)

    def execute(self, name):
        args = self.args
        if name == "repository_version":
            return dict(ok=True, **self.version(args.get("revision")))
        if name == "repository_set_label":
            return self.label(args["revision"])
        if name == "repository_connect":
            output = self.run("BindCfg", *(["-forceReplaceCfg"] if args.get("replace_configuration") else []))
        elif name == "repository_disconnect":
            output = self.run("UnbindCfg")
        else:
            selection = _selection(args, self.folder)
            if name == "repository_commit":
                return self.commit(selection)
            flags = ["-force"] if args.get("discard_changes") else []
            action = {"repository_lock": "Lock", "repository_unlock": "UnLock"}[name]
            try:
                output = self.run(action, "-Objects", selection, *flags)
                if MISSING.search(output):
                    raise ValueError(output[:800])
            except ValueError as exc:
                raise ValueError(f"{exc} Возможна частичная обработка. Перед повтором проверьте захваты.") from None
        return dict(ok=True, output=output[-1800:])

    def backup(self, files):
        suffix = ".cfe" if self.suffix else ".cf"
        name = "backups/repository-" + uuid.uuid4().hex + suffix
        target = designer_code.workspace_path(files, name)
        target.parent.mkdir(parents=True, exist_ok=True)
        staged = self.folder / ("backup" + suffix)
        engine.designer(self.base, self.platform, ["/DumpCfg", staged, *self.suffix],
                        self.folder, "repository-backup", timeout=self.timeout)
        if not staged.is_file() or not staged.stat().st_size:
            raise ValueError("Конфигуратор не создал предоперационную копию.")
        staged.rename(target)
        return name


def call(manager, base_id, access, agent, name, args):
    if agent and agent.connected and name != "repository_locks":
        raise ValueError("Перед пакетной операцией хранилища выполните infobase_disconnect.")
    for key in ("comment", "label", "label_comment"):
        value = args.get(key)
        if value is not None and (not value.strip() or value != value.strip() or value.startswith(("-", "/"))
                                  or '"' in value):
            raise ValueError(f"Недопустимый текст {key}. Проверьте пробелы, кавычки и начало строки.")
    if "label_comment" in args and "label" not in args:
        raise ValueError("Для комментария метки укажите label.")
    with (nullcontext(agent.base) if agent else manager.local_operation(base_id, access)) as base:
        with manager.desk.db() as db:
            row = _profile(db, base_id, args.get("extension", ""))
        if name == "repository_locks":
            folder = row["path"] if Path(row["path"]).is_absolute() else row["directory"]
            if not folder:
                raise ValueError("Укажите в карточке папку хранилища с файлом 1cv8ddb.1CD.")
            items = repository_locks.read(folder, row["user"])
            offset = args.get("offset", 0)
            return dict(ok=True, total=len(items), items=items[offset:offset+args.get("limit", 100)])
        workspace = manager.desk.root / "mcp-designer" / base_id
        workspace.mkdir(parents=True, exist_ok=True)
        with TemporaryDirectory(prefix="repository-", dir=workspace) as temp:
            platform = agent.platform if agent else manager.platform(base)
            repo = Repository(base, platform, row, Path(temp), args)
            backup = repo.backup(workspace / "0") if args.get("replace_configuration") or args.get("discard_changes") else ""
            try:
                result = repo.execute(name)
            except (ValueError, OSError) as exc:
                if backup:
                    raise ValueError(f"{exc} Предоперационная копия: {backup}.") from None
                raise
            return dict(result, backup=backup) if backup else result
