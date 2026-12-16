"""Validated update preferences, inherited from application to group, base and run."""
from base64 import b64decode, b64encode
from datetime import datetime
import json
from pathlib import Path
import re

import engine


VERSION_PATTERN = re.compile(r"[0-9]{1,5}(?:\.[0-9]{1,5}){1,3}")
ALL = ("global", "group", "base")
BASE = ("base",)
RUN = (*ALL, "run")
SCHEMA = []


def field(key, label, group, kind="text", default="", *, scopes=ALL, choices=None, maximum=999, help=""):
    SCHEMA.append(dict(key=key, label=label, group=group, kind=kind, default=default, scopes=scopes,
                       choices=[dict(value=value,label=text) for value,text in (choices or ())],
                       min=0, max=maximum, help=help))


field("source_dirs","Дополнительные папки обновлений","Источники","paths",[],
      help="Одна абсолютная папка на строку. На уровне базы или группы список заменяет общие папки.")
field("download_dir","Папка распаковки загружаемых релизов","Источники","path")
field("search_online","Искать обновления на сайте 1С","Источники","bool",True)
field("its_login","Логин 1С:ИТС","Источники")
field("its_password","Пароль 1С:ИТС","Источники","secret")
field("its_branch","Предпочитаемая ветка каталога","Источники","choice","current",
      choices=[("current","Совместимая с выбранной платформой"),("recommended","Рекомендованная поставщиком")])
field("test_source_dir","Отдельная папка ознакомительных релизов","Источники","path",
      help="Поместите в неё полученные с портала тестовые CF и CFU. Они будут зарегистрированы по отдельному заданию.")
field("test_min_version","Нижняя граница ознакомительных версий","Источники","version")
field("allow_test","Разрешить ознакомительные релизы в автоматическом маршруте","Источники","bool",False,scopes=RUN)
field("max_steps","Максимум релизов за запуск","Маршрут","int",0,scopes=RUN,help="0 означает всю выбранную цепочку.")
field("route","Правило выбора цепочки","Маршрут","choice","shortest",scopes=RUN,
      choices=[("shortest","Кратчайшая"),("sequential","С промежуточными релизами")])
field("cf_route","Использование полных CF в цепочке","Маршрут","choice","off",scopes=RUN,
      choices=[("off","Штатные CFU"),("key","CF по ключевым релизам"),("direct","Прямой переход на старший CF")])
field("package_priority","Приоритет пакетов конфигурации","Маршрут","choice","cfu",scopes=RUN,
      choices=[("cfu","Сначала обновления CFU"),("cf","Сначала полные CF")],
      help="При одинаково подходящих маршрутах. Полные CF учитываются, если разрешены правилами цепочки.")
field("paused","Бессрочная приостановка обновления","Маршрут","bool",False,scopes=BASE)
field("paused_to","Приостановить до указанного времени","Маршрут","datetime",scopes=BASE)
field("max_version","Разовый предел версии","Маршрут","version",scopes=("run",))
field("deadline","Остановить перед следующим релизом после указанного времени","Маршрут","datetime",scopes=("run",))
field("platform_min","Переопределить минимальную платформу","Платформа","version",scopes=RUN)
field("platform_docs","Искать версию платформы в документации релиза","Платформа","bool",True,scopes=RUN)
field("platform_unknown","Если минимальная версия неизвестна","Платформа","choice","allow",scopes=RUN,
      choices=[("allow","Продолжить"),("error","Остановиться")])
field("platform_mismatch","Если версия платформы ниже минимума","Платформа","choice","error",scopes=RUN,
      choices=[("error","Остановиться"),("warn","Предупреждение"),("skip_bsp","Предупреждение без запуска БСП")])
field("session_mode","Политика занятых баз","Применение","choice","terminate",scopes=RUN,
      choices=[("platform","Штатная блокировка платформы"),("skip","Проверить и пропустить занятую"),("wait","Дождаться освобождения"),
               ("cluster","Блокировать вход в кластерную базу"),("terminate","Освободить базу перед работами")],
      help="На сервере диспетчер завершает сеансы выбранной базы. В файловой базе устанавливает блокировку входа и ожидает выхода клиентов. В карточке можно отключить этот режим.")
field("session_wait","Время на выход пользователей в минутах","Применение","int",5,maximum=120,scopes=RUN)
field("session_message","Сообщение при блокировке","Применение",default="Обслуживание информационной базы 1С")
field("publication_suspend","Сценарий приостановки публикации во время обновления","Применение","path",scopes=BASE)
field("publication_resume","Сценарий восстановления публикации","Применение","path",scopes=BASE)
field("dynamic","Разрешить динамическое обновление","Применение","bool",False,scopes=RUN)
field("modified","Режим поддержки доработанной базы","Применение","choice","standard",scopes=RUN,
      choices=[("standard","Штатное обновление"),("review","Остановиться между изменением конфигурации и применением к БД")])
field("restructure","Механизм реструктуризации","Применение","choice","default",scopes=RUN,
      choices=[("default","По настройкам платформы"),("v1","v1"),("v2","v2")])
field("warnings_fatal","Считать предупреждения платформы ошибками","Применение","bool",False,scopes=RUN)
field("maxdop_enabled","Временно изменить MAXDOP всего экземпляра SQL Server","Применение","bool",False,scopes=BASE,
      help="Меняет настройки всех баз экземпляра на время операции и восстанавливает исходное значение.")
field("maxdop","Временный MAXDOP","Применение","int",0,maximum=64,scopes=BASE)
field("bsp_mode","Прикладные обработчики БСП","Обработчики","choice","inherit",scopes=RUN,
      choices=[("inherit","По переключателю карточки"),("none","Вручную при входе"),
               ("com","Штатное обновление и подтверждение через COM"),("client","Клиент с ожиданием"),
               ("client_min","Клиент с минимальным ожиданием"),("client_nowait","Запустить клиент и продолжить")])
field("bsp_wait","Минимальное ожидание клиента в секундах","Обработчики","int",30,maximum=3600,scopes=RUN)
field("bsp_com_method","COM-процедура БСП","Обработчики","com_method",scopes=BASE,
      help="Дополнительный вызов для режимов клиента. Укажите экспортный ОбщийМодуль.Метод без аргументов, который возвращается после выполнения обработчиков.")
field("extension_com_names","Имена расширений для временного отключения через COM","Обработчики","lines",[],scopes=BASE,
      help="По одному имени на строку. После обработчиков диспетчер восстанавливает только ранее активные расширения.")
field("extension_suspend","Сценарий временного выключения расширений","Обработчики","path",
      help="Сохраните исходные состояния расширений в папке задания. Заполняется вместе со сценарием включения.")
field("extension_resume","Сценарий восстановления состояний расширений","Обработчики","path")
field("patch_dir","Папка исправлений EF","Исправления и расширения","path")
field("patch_apply","Устанавливать подходящие локальные EF","Исправления и расширения","bool",False)
field("patch_preclear","Снимать установленные EF перед сменой версии","Исправления и расширения","bool",False)
field("patch_revoke","Снимать исправления из revoked.txt","Исправления и расширения","bool",False)
field("patch_online","Получать и обслуживать исправления из каталога 1С","Исправления и расширения","bool",False)
field("extension_files","Расширения для обновления по завершении","Исправления и расширения","lines",[],
      help="Одна строка в формате ИмяРасширения=C:\\Папка\\Файл.cfe.")
field("repo_path","Адрес хранилища конфигурации","Хранилище",scopes=BASE)
field("repo_user","Пользователь хранилища","Хранилище",scopes=BASE)
field("repo_directory","Папка хранилища для чтения захватов","Хранилище","path",scopes=BASE)
field("repo_password","Пароль хранилища","Хранилище","secret",scopes=BASE)
field("repo_revisions","Ревизии в порядке применения","Хранилище",scopes=("base","run"),
      help="Номера через запятую. Пустое поле означает последнюю ревизию.")
field("rib_exchange","Сценарий получения изменений из главного узла РИБ","Хранилище","path",scopes=BASE,
      help="Локальный .ps1 вызывает настроенный штатный обмен базы. Затем диспетчер применяет полученную конфигурацию.")
field("rib_com_method","COM-процедура обмена РИБ","Хранилище","com_method",scopes=BASE,
      help="ОбщийМодуль.Метод без аргументов. После завершения обмена диспетчер применяет полученную конфигурацию.")
field("backup_before","Архивировать базу перед обновлением","Контроль и копии","bool",True,scopes=RUN,
      help="Одна копия базы перед первым пакетом на всю цепочку. При включённом автооткате используется копия DT.")
field("backup_copy","Дополнительная выгрузка конфигурации","Контроль и копии","choice","off",scopes=RUN,
      choices=[("off","Выключена"),("cf_step","CF после каждого релиза"),("cf_final","CF в конце")])
field("backup_dir","Папка для дополнительных выгрузок","Контроль и копии","path")
field("rollback","Автоматический откат DT при ошибке обновления","Контроль и копии","bool",False,scopes=RUN)
field("check_before","Проверка базы перед обновлением","Контроль и копии","choice","off",scopes=RUN,
      choices=[("off","Выключена"),("logical","Логическая целостность"),("refs","Логическая и ссылочная целостность")])
field("check_after","Проверка базы после обновления","Контроль и копии","choice","off",scopes=RUN,
      choices=[("off","Выключена"),("logical","Логическая целостность"),("refs","Логическая и ссылочная целостность"),("compress","Проверка и сжатие")])
DEFINITIONS = {spec["key"]: spec for spec in SCHEMA}
LEGACY_BACKUP_COPY = {"dt_step":"off","dt_final":"off","both_step":"cf_step","both_final":"cf_final"}
RETIRED = ("notification", "smtp_host", "smtp_port", "smtp_login", "smtp_password", "smtp_sender", "smtp_recipient",
           "min_age", "unknown_age", "catalog_name", "com_agent", "rac_host", "rac_user", "rac_password",
           "merge_settings", "final_cf", "bsp_adapter", "before_operation", "before_lock", "before_update",
           "after_release", "after_update", "after_unlock", "after_operation")


def validate(values, scope, *, deletions=False):
    if not isinstance(values, dict):
        raise ValueError("Настройки обновления должны быть объектом JSON.")
    output = {}
    for key, value in values.items():
        spec = DEFINITIONS.get(key)
        if not spec or scope not in spec["scopes"]:
            raise ValueError(f"Недоступный параметр в выбранной группе настроек: {key}")
        if deletions and value is None:
            output[key] = None
            continue
        kind = spec["kind"]
        if kind == "bool":
            valid = type(value) is bool
        elif kind == "int":
            valid = type(value) is int and spec["min"] <= value <= spec["max"]
        elif kind == "choice":
            if key=="backup_copy" and isinstance(value,str):
                value=LEGACY_BACKUP_COPY.get(value,value)
            valid = value in [item["value"] for item in spec["choices"]]
        elif kind in ("lines","paths"):
            valid = isinstance(value,list) and len(value)<=100 and all(
                valid_text(item) and item.strip() and (kind=="lines" or Path(item).is_absolute()) for item in value)
        else:
            valid = valid_text(value) and (not value or valid_value(kind,value))
        if not valid:
            raise ValueError("Проверьте значение поля «"+spec["label"]+"».")
        output[key] = value
    return output


def valid_text(value):
    return isinstance(value,str) and len(value)<=2048 and all(ord(ch)>=32 for ch in value)


def valid_value(kind,value):
    if kind == "path":
        return Path(value).is_absolute()
    if kind == "version":
        return VERSION_PATTERN.fullmatch(value) is not None
    if kind == "com_method":
        return re.fullmatch(r"[^\W\d]\w*\.[^\W\d]\w*", value) is not None
    if kind == "datetime":
        if not re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}",value):
            return False
        try:
            datetime.fromisoformat(value)
        except ValueError:
            return False
    if kind == "url":
        try:
            return engine.checked_url(value).hostname == "releases.1c.ru"
        except ValueError:
            return False
    return True


def prepare(db):
    db.execute("""CREATE TABLE IF NOT EXISTS update_policies(
                  scope TEXT NOT NULL, owner TEXT NOT NULL, values_json TEXT NOT NULL,
                  PRIMARY KEY(scope,owner))""")


def remove_retired(db):
    paths = tuple(f"$.{key}" for key in RETIRED)
    placeholders = ",".join("?" for _ in paths)
    condition = " OR ".join("json_type(values_json, ?) IS NOT NULL" for _ in paths)
    db.execute(f"UPDATE update_policies SET values_json=json_remove(values_json,{placeholders}) WHERE {condition}",
               (*paths,*paths))
    db.execute("""UPDATE update_policies SET values_json=json_remove(values_json,'$.modified')
                  WHERE json_extract(values_json,'$.modified')='settings'""")


def settings(db,scope,owner="", *, secrets=False):
    row=db.execute("SELECT values_json FROM update_policies WHERE scope=? AND owner=?",(scope,owner)).fetchone()
    if not row:
        return {}
    values=json.loads(row[0])
    for key in list(values):
        if key not in DEFINITIONS:
            del values[key]
        elif key=="backup_copy":
            values[key]=LEGACY_BACKUP_COPY.get(values[key],values[key])
        elif DEFINITIONS[key]["kind"]=="secret":
            if secrets:
                values[key]=engine.protect(b64decode(values[key]),decrypt=True).decode()
            else:
                del values[key]
    return values


def save(db,scope,owner,changes):
    changes=validate(changes,scope,deletions=True)
    row=db.execute("SELECT values_json FROM update_policies WHERE scope=? AND owner=?",(scope,owner)).fetchone()
    existing={k:v for k,v in json.loads(row[0]).items() if k in DEFINITIONS} if row else {}
    if scope=="base" and any(key in changes and changes[key]!=existing.get(key) for key in ("repo_path","repo_user")):
        existing.pop("repo_password",None)
        if "repo_path" in changes and changes["repo_path"]!=existing.get("repo_path"):
            existing.pop("repo_directory",None)
    for key,value in changes.items():
        if value is None:
            existing.pop(key,None)
        elif DEFINITIONS[key]["kind"]=="secret":
            if value:
                existing[key]=b64encode(engine.protect(value.encode())).decode()
        else:
            existing[key]=value
    db.execute("""INSERT INTO update_policies VALUES (?,?,?) ON CONFLICT(scope,owner)
                  DO UPDATE SET values_json=excluded.values_json""",(scope,owner,json.dumps(existing,ensure_ascii=False)))


def effective(db,base=None,override=None, *, secrets=False):
    result={field["key"]:field["default"] for field in SCHEMA}
    for scope, owner in (("global",""),("group",base["update_group"] if base else ""),("base",base["id"] if base else "")):
        if scope=="global" or owner:
            values=settings(db,scope,owner,secrets=secrets)
            for login,password in (("its_login","its_password"),("repo_user","repo_password")):
                if secrets and login in values and values[login]!=result[login] and password not in values:
                    result[password]=""
            result.update(values)
    result.update({k:v for k,v in (override or {}).items() if k in DEFINITIONS and not (k=="modified" and v=="settings")})
    if base is not None:
        if not base["run_bsp"]:
            result["bsp_mode"]="none"
        elif result["bsp_mode"]=="inherit":
            result["bsp_mode"]="client" if result["bsp_com_method"] else "com"
        if result["session_mode"]=="terminate" and not base["force_terminate_sessions"]:
            result["session_mode"]="platform"
        result["force_terminate_sessions"]=base["kind"]=="server" and result["session_mode"]=="terminate"
    result["backup_copy"]=LEGACY_BACKUP_COPY.get(result["backup_copy"],result["backup_copy"])
    return result
