"""MCP contracts for 1C platform users, separate from application catalogs."""
import re

import mcp_access
import mcp_data


LIST = "list_infobase_users"
GET = "get_infobase_user"
CREATE = "create_infobase_user"
UPDATE = "update_infobase_user"
ACTIVE = "set_infobase_user_active"
PASSWORD = "set_infobase_user_password"
DELETE = "delete_infobase_user"
WRITES = frozenset((CREATE, UPDATE, ACTIVE, PASSWORD, DELETE))

NAME = dict(type="string", minLength=1, maxLength=128)
FLAG = dict(type="boolean")
TARGET = dict(user_id=mcp_data.UUID, expected_name=dict(NAME, description="Точное имя из get_infobase_user."))
SECRET = dict(type="string", minLength=1, maxLength=128, writeOnly=True,
              description="Новый непустой пароль. Не возвращается в ответе.")
PROFILE = dict(name=NAME, full_name=dict(type="string", maxLength=256), show_in_list=FLAG,
               roles=dict(type="array", maxItems=2048, uniqueItems=True,
                          items=NAME,
                          description="Полный список имён ролей конфигурации. [] снимает все роли."))
METHODS = ("standard", "os", "openid", "openid_connect", "access_token", "qr_code", "email")
SPECS = {
    LIST: ("Пользователи информационной базы 1С. Поиск по началу имени или полного имени.",
           dict(prefix=dict(type="string", maxLength=128),
                offset=dict(type="integer", minimum=0, maximum=1000000, default=0),
                limit=dict(type="integer", minimum=1, maximum=500, default=100)), ()),
    GET: ("Прочитать пользователя ИБ 1С, способы входа, роли и признак права администрирования.",
          dict(user_id=mcp_data.UUID), ("user_id",)),
    CREATE: ("Создать пользователя ИБ с аутентификацией 1С. Для первого пользователя нужны first_user=true "
             "и права администрирования и внешнего соединения. Затем обновите доступ в карточке базы.",
             dict(**PROFILE, new_password=SECRET, first_user=FLAG), ("name", "roles", "new_password")),
    UPDATE: ("Изменить имя, полное имя, видимость и/или заменить роли пользователя ИБ 1С. "
             "Пропущенные поля сохраняются.", dict(**TARGET, **PROFILE), tuple(TARGET)),
    ACTIVE: ("Запретить новые входы, отключив способы аутентификации, либо разрешить вход с явно указанными "
             "methods из get_infobase_user. Текущие сеансы сохраняются.",
             dict(**TARGET, active=FLAG, methods=dict(type="array", items=dict(type="string", enum=list(METHODS)),
                                                     minItems=1, maxItems=len(METHODS), uniqueItems=True)),
             (*TARGET, "active")),
    PASSWORD: ("Задать новый пароль 1С без изменения способов входа.",
               dict(**TARGET, new_password=SECRET), (*TARGET, "new_password")),
    DELETE: ("Удалить пользователя ИБ 1С по UUID и текущему имени.", TARGET, tuple(TARGET)),
}
RIGHTS = {name: mcp_access.CONFIG_WRITE if name in WRITES else mcp_access.CONFIG_READ for name in SPECS}


def options(tool, args):
    _, schema, required = SPECS[tool]
    allowed = {"base_id", *schema}
    if tool in WRITES:
        allowed.add("confirm")
        if args.get("confirm") is not True:
            raise ValueError("Подтвердите изменение пользователя ИБ.")
    if not args.keys() <= allowed or not set(required) <= args.keys():
        raise ValueError("Проверьте параметры пользователя ИБ.")
    if tool == UPDATE and not args.keys() & PROFILE.keys():
        raise ValueError("Укажите изменяемые свойства пользователя ИБ.")
    result = {}
    for key, rule in schema.items():
        value = args.get(key, rule.get("default"))
        if key not in args and "default" not in rule:
            continue
        if key == "user_id":
            value = mcp_data.item_uuid(value)
        elif rule["type"] == "string":
            if (not isinstance(value, str) or not rule.get("minLength", 0) <= len(value) <= rule["maxLength"]
                    or re.search(r"[\x00-\x1f\x7f\ud800-\udfff]", value)
                    or key in ("name", "expected_name") and value != value.strip()
                    or key == "new_password" and not value.strip()):
                raise ValueError(f"Проверьте поле {key} пользователя ИБ.")
        elif rule["type"] == "array":
            if (not isinstance(value, list) or not rule.get("minItems", 0) <= len(value) <= rule["maxItems"]
                    or not all(isinstance(item, str) for item in value)
                    or len({item.casefold() for item in value}) != len(value)):
                raise ValueError(f"Проверьте список {key} пользователя ИБ.")
            if key == "roles":
                value = [mcp_data.identifier(item) for item in value]
            elif any(item not in METHODS for item in value):
                raise ValueError("Проверьте способы аутентификации.")
        elif rule["type"] == "boolean":
            if type(value) is not bool:
                raise ValueError(f"Укажите логическое значение {key}.")
        elif type(value) is not int or not rule["minimum"] <= value <= rule["maximum"]:
            raise ValueError("Проверьте границы страницы пользователей ИБ.")
        result[key] = value
    if tool == ACTIVE and result["active"] != ("methods" in result):
        raise ValueError("Передайте methods только при включении входа и укажите хотя бы один способ.")
    return result
