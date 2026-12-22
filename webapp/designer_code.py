"""Explore BSL modules exported by Designer, with source line numbers."""
from pathlib import Path, PureWindowsPath
import re
import stat


IDENTIFIER = r"[^\W\d]\w*"
OBJECT_TYPES = dict(zip(
    ("Конфигурация Справочник Документ ЖурналДокументов Перечисление Отчет Обработка "
     "ОбщийМодуль ОбщаяФорма ОбщаяКоманда Константа РегистрСведений РегистрНакопления "
     "РегистрБухгалтерии РегистрРасчета ПланСчетов ПланВидовХарактеристик ПланВидовРасчета "
     "ПланОбмена БизнесПроцесс Задача Подсистема Форма Команда Роль").split(),
    ("Configuration Catalog Document DocumentJournal Enum Report DataProcessor CommonModule "
     "CommonForm CommonCommand Constant InformationRegister AccumulationRegister AccountingRegister "
     "CalculationRegister ChartOfAccounts ChartOfCharacteristicTypes ChartOfCalculationTypes "
     "ExchangePlan BusinessProcess Task Subsystem Form Command Role").split(),
))
OBJECT_TYPES = {name.casefold(): value for name, value in OBJECT_TYPES.items()}
DECLARATION = re.compile(rf"^\s*(процедура|функция|procedure|function)\s+({IDENTIFIER})\s*\(", re.I)
END = re.compile(r"^\s*(?:конецпроцедуры|конецфункции|endprocedure|endfunction)\b", re.I)
SIGNATURE_END = re.compile(r'^(?:"(?:[^"]|"")*"|[^")])*\)\s*(?:(экспорт|export)\b)?', re.I)


def relative_path(name):
    normalized = name.replace("\\", "/")
    parts = normalized.split("/")
    if (len(name) > 400 or any(not part or part in (".", "..") or part.endswith((".", " "))
                               or re.search(r'[\x00-\x1f<>:"|?*]', part)
                               or PureWindowsPath(part).is_reserved() for part in parts)):
        raise ValueError("Укажите относительный путь внутри рабочей папки агента.")
    return Path(*parts)


def workspace_path(root, name):
    relative = relative_path(name)
    target = root / relative
    for path in (root, *reversed(list(target.parents)[:len(relative.parts)-1]), target):
        if path.exists() or path.is_symlink():
            if getattr(path.lstat(), "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT:
                raise ValueError("Рабочий путь содержит перенаправление файловой системы.")
    if not target.resolve().is_relative_to(root.resolve()):
        raise ValueError("Путь выходит за пределы рабочей папки агента.")
    return target


def walk_files(root, *, modules=False):
    if not root.is_dir():
        return
    for folder, dirs, files in root.walk():
        dirs[:] = sorted((name for name in dirs if not getattr(
            (folder / name).lstat(), "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT),
            key=str.casefold)
        for name in sorted(files, key=str.casefold):
            if modules and not name.lower().endswith(".bsl"):
                continue
            path = folder / name
            info = path.lstat()
            if stat.S_ISREG(info.st_mode) and not getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT:
                yield path, info


def metadata_names(names):
    result = []
    for name in names:
        parts = name.split(".")
        if (len(parts) != 1 and len(parts) % 2) or not all(re.fullmatch(IDENTIFIER, p) for p in parts):
            raise ValueError("Укажите имя метаданных, например Справочник.Номенклатура или Catalog.Номенклатура.Form.Форма.")
        for index in range(0, len(parts), 2):
            parts[index] = OBJECT_TYPES.get(parts[index].casefold(), parts[index])
        result.append(".".join(parts))
    return dict.fromkeys(result)


def source_lines(path):
    if path.stat().st_size > 16 * 1024 * 1024:
        raise ValueError("Модуль больше 16 МБ.")
    return path.read_text(encoding="utf-8-sig").splitlines()


def symbols(lines):
    found = []
    current = None
    directives = []
    signature = None
    for number, line in enumerate(lines, 1):
        stripped = line.strip()
        if match := DECLARATION.match(line):
            if current is not None:
                current["end_line"] = number - 1
            current = dict(name=match[2], kind="function" if match[1].casefold() in ("функция", "function")
                           else "procedure", start_line=number, end_line=len(lines),
                           exported=False, directives=directives)
            found.append(current)
            signature = line[match.end():]
            directives = []
        elif current is not None and END.match(line):
            current["end_line"] = number
            current = signature = None
        elif signature is not None:
            signature += " " + stripped.split("//", 1)[0]
            if len(signature) > 16384:
                signature = None
        elif stripped.startswith("&"):
            directives.append(stripped)
        elif stripped and not stripped.startswith("//"):
            directives = []
        if signature is not None and (closing := SIGNATURE_END.match(signature)):
            current["exported"] = bool(closing[1])
            signature = None
    return found


def inspect_files(workspace, tool, args):
    root = workspace_path(workspace, args.get("dir_name", "src"))
    if not root.is_dir():
        raise ValueError("Выгрузка не найдена. Сначала вызовите metadata_export или config_dump_to_xml.")
    if tool == "metadata_read_module":
        path = workspace_path(root, args["path"])
        if path.suffix.casefold() != ".bsl" or not path.is_file():
            raise ValueError("Файл BSL не найден в указанной выгрузке.")
        lines = source_lines(path)
        start = args.get("start_line", 1)
        stop = len(lines)
        if name := args.get("symbol"):
            matches = [item for item in symbols(lines) if item["name"].casefold() == name.casefold()]
            if not matches:
                raise ValueError("Процедура или функция не найдена.")
            if len(matches) > 1:
                raise ValueError("Найдено несколько объявлений. Выберите нужное по номеру строки.")
            start = max(start, matches[0]["start_line"])
            stop = matches[0]["end_line"]
        end = min(start + args.get("limit", 200) - 1, stop)
        source = "\n".join(lines[start-1:end])
        if len(source) > 65536:
            raise ValueError("Фрагмент больше 65 536 символов. Уменьшите число строк.")
        return dict(path=args["path"], start_line=start, end_line=max(start - 1, end),
                    next_line=end + 1 if end < stop else None, line_count=len(lines), source=source)
    if tool == "metadata_analyze_module":
        path = workspace_path(root, args["path"])
        if path.suffix.casefold() != ".bsl" or not path.is_file():
            raise ValueError("Файл BSL не найден в указанной выгрузке.")
        lines = source_lines(path)
        declarations = symbols(lines)
        offset, limit = args.get("offset", 0), args.get("limit", 200)
        return dict(path=args["path"], line_count=len(lines), symbols=declarations[offset:offset+limit],
                    next_offset=offset+limit if len(declarations) > offset+limit else None)

    term = args.get("text", "").casefold()
    prefix = args.get("prefix", "").casefold()
    offset, limit = args.get("offset", 0), args.get("limit", 100)
    found = []
    current = 0
    for path, info in walk_files(root, modules=True):
        relative = path.relative_to(root).as_posix()
        if prefix and not relative.casefold().startswith(prefix):
            continue
        if tool == "metadata_search_code":
            if info.st_size > 16 * 1024 * 1024:
                continue
            rows = (dict(path=relative, line=number, text=line[:1000]) for number, line
                    in enumerate(source_lines(path), 1) if term in line.casefold())
        else:
            rows = (dict(path=relative, size=info.st_size),)
        for item in rows:
            if current >= offset:
                if len(found) == limit:
                    return dict(items=found, next_offset=current)
                found.append(item)
            current += 1
    return dict(items=found, next_offset=None)
