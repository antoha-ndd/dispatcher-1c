"""MCP schemas and validated inputs for native 1C data writes."""
from datetime import datetime
import math
import re
import uuid


OBJECT = "write_infobase_object"
CREATE = "create_document"
UPDATE = "update_document"
POST = "post_document"
UNPOST = "unpost_document"
TABLE = "write_tabular_section"
RECORDS = "write_register_records"
CONSTANT = "set_infobase_constant"
OBJECTS = ("Справочник", "Документ", "ПланСчетов", "ПланВидовХарактеристик",
           "ПланВидовРасчета", "ПланОбмена", "БизнесПроцесс", "Задача")
REGISTERS = ("РегистрСведений", "РегистрНакопления", "РегистрБухгалтерии", "РегистрРасчета",
             "Последовательность")
IDENTIFIER = r"[^\W\d]\w{0,127}"
UUID = dict(type="string", format="uuid")
SYSTEM_VALUES = ("AccumulationRecordType.Receipt", "AccumulationRecordType.Expense",
                 "AccountingRecordType.Debit", "AccountingRecordType.Credit",
                 "AccountType.Active", "AccountType.Passive", "AccountType.ActivePassive")


def shape(**properties):
    return dict(type="object", properties=properties, required=list(properties), additionalProperties=False)


def source_schema(kinds):
    return dict(type="string", maxLength=250, description="Вид.Имя, допустимые виды — " + ", ".join(kinds))


VALUE = dict(oneOf=[
    dict(type="string", maxLength=16000), dict(type="boolean"), dict(type="number"),
    shape(date=dict(type="string", description="ГГГГ-ММ-ДД или ГГГГ-ММ-ДДTчч:мм:сс без часового пояса.")),
    shape(ref=source_schema(OBJECTS), id=UUID),
    shape(enum=dict(type="string", description="Перечисление.Имя.Значение")),
    shape(uuid=UUID), shape(system=dict(type="string", enum=list(SYSTEM_VALUES))),
    shape(types=dict(type="string", description="ОписаниеТипов 1С, например Строка,Число.")),
])
FIELDS = dict(type="object", minProperties=1, maxProperties=128, additionalProperties=VALUE)
ROWS = dict(type="array", minItems=1, maxItems=1000, items=FIELDS)
TABLE_ROWS = dict(ROWS, minItems=0, description="Полный новый набор строк. Пустой массив очищает таблицу.")
TABLES = dict(type="object", minProperties=1, maxProperties=32, additionalProperties=TABLE_ROWS)
DOCUMENT = dict(source=source_schema(("Документ",)), item_id=UUID)
SPECS = {
    OBJECT: (
        "Создать или изменить объект 1С по UUID. Запись без проведения. Указанные табличные части "
        "заменяются целиком, остальные сохраняются. Поля см. describe_infobase.",
        dict(source=source_schema(OBJECTS), create=dict(type="boolean"),
             item_id=dict(**UUID, description="При создании можно пропустить. Для изменения обязателен."),
             folder=dict(type="boolean", description="Создать группу справочника или ПВХ."),
             fields=FIELDS, tables=TABLES),
        ("source", "create")),
    CREATE: ("Создать непроведённый документ. Передайте fields или tables. Без item_id будет назначен новый UUID.",
             dict(DOCUMENT, fields=FIELDS, tables=TABLES), ("source",)),
    UPDATE: ("Изменить непроведённый документ по UUID. Передайте fields или tables. "
             "Указанные табличные части заменяются целиком.",
             dict(DOCUMENT, fields=FIELDS, tables=TABLES), ("source", "item_id")),
    POST: ("Провести записанный документ по UUID. Уже проведённый документ повторно не проводится.",
           dict(DOCUMENT, posting_mode=dict(type="string", enum=["non_operational", "operational"],
                                            default="non_operational")), ("source", "item_id")),
    UNPOST: ("Отменить проведение документа по UUID без удаления документа.",
             DOCUMENT, ("source", "item_id")),
    TABLE: ("Заменить одну табличную часть существующего объекта. Для очистки передайте rows: [].",
            dict(source=source_schema(OBJECTS), item_id=UUID, table=dict(type="string", pattern=f"^{IDENTIFIER}$"),
                 rows=TABLE_ROWS), ("source", "item_id", "table", "rows")),
    RECORDS: (
        "Записать строки регистра или последовательности. append добавляет, replace заменяет набор одного "
        "документа, upsert записывает одну строку независимого регистра сведений по полному ключу.",
        dict(source=source_schema(REGISTERS), rows=ROWS,
             recorder=dict(**shape(ref=source_schema(("Документ",)), id=UUID),
                           description="Обязателен для подчинённых записей."),
             recalculation=dict(type="string", description="Имя перерасчёта регистра расчёта."),
             mode=dict(type="string", enum=["append", "replace", "upsert"], default="append")),
        ("source", "rows")),
    CONSTANT: ("Установить значение константы 1С.", dict(source=source_schema(("Константа",)), value=VALUE),
               ("source", "value")),
}


def identifier(name):
    if not isinstance(name, str) or not re.fullmatch(IDENTIFIER, name):
        raise ValueError("Укажите допустимое имя метаданных или реквизита 1С.")
    return name


def source(value, kinds):
    if isinstance(value, str) and len(value) <= 250:
        group, _, name = value.partition(".")
        for kind in kinds:
            if group.casefold() == kind.casefold():
                return kind + "." + identifier(name)
    raise ValueError("Ожидается Вид.Имя. Допустимые виды — " + ", ".join(kinds))


def item_uuid(value, *, allow_empty=False):
    if isinstance(value, str) and re.fullmatch(r"[a-fA-F0-9]{8}(?:-[a-fA-F0-9]{4}){3}-[a-fA-F0-9]{12}", value):
        result = uuid.UUID(value)
        if allow_empty or result.int:
            return str(result)
    raise ValueError("Проверьте UUID объекта 1С.")


def typed_value(value):
    if (type(value) is bool or type(value) is int and abs(value) < 2**53
            or type(value) is float and math.isfinite(value)
            or isinstance(value, str) and len(value) <= 16000 and "\0" not in value):
        return value
    if isinstance(value, dict):
        if value.keys() == {"ref", "id"}:
            return dict(ref=source(value["ref"], OBJECTS), id=item_uuid(value["id"], allow_empty=True))
        if len(value) == 1:
            tag, data = next(iter(value.items()))
            if tag == "uuid":
                return dict(uuid=item_uuid(data, allow_empty=True))
            if tag == "date" and isinstance(data, str) and re.fullmatch(r"\d{4}-\d\d-\d\d(T\d\d:\d\d:\d\d)?", data):
                try:
                    return dict(date=datetime.fromisoformat(data).isoformat())
                except ValueError:
                    pass
            if tag == "enum" and isinstance(data, str):
                group, _, member = data.rpartition(".")
                return dict(enum=source(group, ("Перечисление",)), member=identifier(member))
            if tag == "system" and data in SYSTEM_VALUES:
                return value
            if tag == "types" and isinstance(data, str) and len(data) <= 1024:
                for part in data.split(","):
                    for name in part.strip().split("."):
                        identifier(name)
                return value
    raise ValueError("Проверьте значение 1С. Допустимы строка, число, булево, date, ref с id, enum, uuid, system, types.")


def named(values, limit):
    if not isinstance(values, dict) or not 1 <= len(values) <= limit:
        raise ValueError(f"Передайте от 1 до {limit} именованных полей.")
    seen = set()
    for key, value in values.items():
        name = identifier(key).casefold()
        if name in seen:
            raise ValueError("Имя повторяется без учёта регистра.")
        seen.add(name)
        yield key, value


def fields(values, *, limit=128):
    return [dict(name=name, value=typed_value(value)) for name, value in named(values, limit)]


def rows(items, *, allow_empty=False):
    if not isinstance(items, list) or len(items) > 1000 or not items and not allow_empty:
        raise ValueError("Проверьте массив строк (до 1000).")
    return [dict(fields=fields(row)) for row in items]


def options(tool, args):
    if args["confirm"] is not True:
        raise ValueError("Подтвердите запись данных 1С.")
    if tool == CONSTANT:
        return dict(source=source(args["source"], ("Константа",)), value=typed_value(args["value"]))
    if tool in (POST, UNPOST):
        result = dict(source=source(args["source"], ("Документ",)), item_id=item_uuid(args["item_id"]))
        if tool == POST:
            mode = args.get("posting_mode", "non_operational")
            if mode not in ("non_operational", "operational"):
                raise ValueError("Укажите режим проведения non_operational или operational.")
            result["posting_mode"] = mode
        return result
    if tool == TABLE:
        section = dict(name=identifier(args["table"]), rows=rows(args["rows"], allow_empty=True))
        return dict(source=source(args["source"], OBJECTS), create=False, folder=False,
                    item_id=item_uuid(args["item_id"]), fields=[], tables=[section])
    if tool in (OBJECT, CREATE, UPDATE):
        target = source(args["source"], OBJECTS if tool == OBJECT else ("Документ",))
        create = args["create"] if tool == OBJECT else tool == CREATE
        folder = args.get("folder", False)
        if type(create) is not bool or type(folder) is not bool:
            raise ValueError("create и folder должны быть логическими значениями.")
        if folder and (not create or not target.startswith(("Справочник.", "ПланВидовХарактеристик."))):
            raise ValueError("Группы создаются только для справочников и планов видов характеристик.")
        key = str(uuid.uuid4()) if create and "item_id" not in args else item_uuid(args.get("item_id"))
        attributes = fields(args["fields"]) if "fields" in args else []
        tables = [dict(name=k, rows=rows(v, allow_empty=True))
                  for k, v in named(args["tables"], 32)] if "tables" in args else []
        if not attributes and not tables:
            raise ValueError("Укажите реквизиты или табличные части.")
        return dict(source=target, create=create, folder=folder, item_id=key, fields=attributes, tables=tables)

    if tool != RECORDS:
        raise ValueError("Неизвестная операция записи.")
    target = source(args["source"], REGISTERS)
    mode = args.get("mode", "append")
    records = rows(args["rows"])
    result = dict(source=target, rows=records, mode=mode)
    if "recalculation" in args:
        if not target.startswith("РегистрРасчета."):
            raise ValueError("Перерасчёты доступны только для регистра расчёта.")
        result["recalculation"] = identifier(args["recalculation"])
    if "recorder" in args:
        recorder = args["recorder"]
        if not isinstance(recorder, dict) or recorder.keys() != {"ref", "id"}:
            raise ValueError("Укажите ссылку на документ-регистратор.")
        result["recorder"] = dict(ref=source(recorder["ref"], ("Документ",)), id=item_uuid(recorder["id"]))
    elif mode == "replace" or not target.startswith("РегистрСведений."):
        raise ValueError("Укажите документ-регистратор. Замена без отбора запрещена.")
    if mode not in ("append", "replace", "upsert") or mode == "upsert" and ("recorder" in args or len(records) != 1):
        raise ValueError("Проверьте режим записи. upsert принимает одну независимую запись.")
    return result
