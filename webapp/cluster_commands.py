"""Typed RAC operations on the contents of an existing cluster."""
from contextlib import nullcontext
from datetime import datetime, timezone
import re

import cluster_admin as core
import engine
import mcp_cluster
import mcp_designer
import server_profiles

VIEWS = {"infobase","server","profile","admin","agent-admin","counter","limit",
         "service-setting","binary-data-storage"}
ACL = {"directory":"Каталоги", "com":"COM-классы", "addin":"Внешние компоненты",
       "module":"Внешние модули", "app":"Приложения", "inet":"Интернет"}
METRICS = {
    "duration":"Длительность вызовов", "cpu-time":"Время ЦП", "memory":"Память",
    "read":"Чтение с диска", "write":"Запись на диск", "duration-dbms":"Длительность вызовов СУБД",
    "dbms-bytes":"Обмен с СУБД", "service":"Вызовы сервисов", "call":"Серверные вызовы",
    "number-of-active-sessions":"Активные сеансы", "number-of-sessions":"Все сеансы",
}
ANALYZE = {"analyze":"Учитывать","not-analyze":"Не учитывать"}
FILTER = {"all":"Все","all-selected":"Только выбранные","all-but-selected":"Кроме выбранных"}
REACTIONS = {"none":"Без действия","set-low-priority-thread":"Понизить приоритет",
             "interrupt-current-call":"Прервать вызов","interrupt-session":"Завершить сеанс"}
DBMS = {"MSSQLServer":"MS SQL Server","PostgreSQL":"PostgreSQL","IBMDB2":"IBM DB2","OracleDatabase":"Oracle"}
LEVEL = {"0":"Незащищённое","1":"Только при установке","2":"Постоянно"}
NAME = {"name":("Имя","name")}
DESCR = {"descr":("Описание","text")}
AGENT = {"agent-user":("Администратор агента","text"),"agent-pwd":("Пароль агента","password")}
BASE_LOGIN = {"ib-user":("Администратор ИБ, если нужен","text"),"ib-pwd":("Пароль ИБ","password")}
ADMIN = NAME | {"auth":("Вход",{"pwd":"Пароль","os":"ОС","pwd,os":"Пароль или ОС"}),
                "pwd":("Пароль нового администратора","password"), "os-user":("Пользователь ОС","text")} | DESCR
DB = {"dbms":("СУБД",DBMS),"db-server":("Сервер БД","name"),"db-name":("База данных в СУБД","name"),
      "db-user":("Пользователь СУБД","text"),"db-pwd":("Пароль СУБД","password")}
IB = NAME | DB | {"locale":("Язык и страна","name"),"date-offset":("Смещение дат","number"),
                  "security-level":("Защита соединения",LEVEL)} | DESCR | {
    k:core.FIELDS["infobase"][k] for k in ("scheduled-jobs-deny","license-distribution")}
WORKER = {"agent-host":("Узел агента","name"),"agent-port":("Порт агента","port"),
          "port-range":("Порты процессов, например 1560:1591","ranges"),"name":("Название","text"),
          "using":("Роль",{"normal":"Рабочий","main":"Центральный"}),"cluster-port":("Порт кластера","port"),
          "add-prohibiting-assignment-rule":("Запретить назначения при добавлении",core.BOOL)}
PROFILE = NAME | DESCR | {
    "config":("Доступ из конфигурации",core.BOOL),"priv":("Установка привилегированного режима",core.BOOL),
    "full-privileged-mode":("Полный привилегированный режим",core.BOOL),
    "privileged-mode-roles":("Роли привилегированного режима через ;","text"),
    "crypto":("Средства криптографии",core.BOOL),"right-extension":("Расширение прав",core.BOOL),
    "right-extension-definition-roles":("Роли для расширения прав через ;","text"),
    "all-modules-extension":("Расширение всех модулей",core.BOOL),
    "modules-available-for-extension":("Разрешённые модули через ;","text"),
    "modules-not-available-for-extension":("Запрещённые модули через ;","text")}
ACL_FIELDS = {
    "directory":{"alias":("Логический URL","name"),"physicalPath":("Физический путь","text"),
                 "allowedRead":("Чтение",core.BOOL),"allowedWrite":("Запись",core.BOOL)},
    "com":NAME | {"fileName":("Файл или моникер","text"),"id":("UUID класса","uuid"),"host":("Компьютер","text")},
    "addin":NAME | {"hash":("Хеш компоненты","text")},
    "module":NAME | {"hash":("Хеш модуля","text")},
    "app":NAME | {"wild":("Шаблон имени приложения","text")},
    "inet":NAME | {"protocol":("Протокол","text"),"url":("Адрес ресурса","text"),"port":("Порт, 0 — стандартный","inet-port")}}
COUNTER = NAME | DESCR | {
    "collection-time":("Период накопления или current-call","period"),
    "group":("Группировка",{"users":"Пользователи","data-separation":"Области данных"}),
    "filter-type":("Отбор",FILTER),"filter":("Условие отбора","text")
} | {k:(v,ANALYZE) for k,v in METRICS.items()}
LIMIT = NAME | DESCR | {"counter":("Счётчик","name"), "action":("При превышении",REACTIONS),
                        "error-message":("Сообщение об ошибке","text")} | {k:(v,"number") for k,v in METRICS.items()}
DIR = {"service-data-dir":("Каталог данных на сервере","text")}
SETTING = {"service-name":("Имя сервиса","name"),"infobase-name":("Имя базы, пусто — все","text")} | DIR
PATH = {"server-path":("Путь к файлу копии на сервере 1С","name")}
FULL = {"full-backup-server-path":("Путь к исходной полной копии","name")}
STORAGE = "binary-data-storage"
SERVICE = "service-setting"
SECRET = {"pwd","agent-pwd","db-pwd","ib-pwd"}
OBJECT = {"object":("Отбор, например infobase=Trade;user=Иван","text")}


def operation(title, fields=None, *, row=False, warning="", typed=False, defaults=None):
    return dict(title=title, fields=fields or {}, row=row, warning=warning, typed=typed, defaults=defaults or {})


def catalog(view,child):
    if view=="infobase":
        return {
            "register":operation("Подключить существующую БД",IB,defaults={"locale":"ru_RU","dbms":"MSSQLServer"},
                                 warning="Регистрирует существующую базу данных в кластере. Карточка Диспетчера не создаётся."),
            "create":operation("Создать новую БД",IB,defaults={"locale":"ru_RU","dbms":"MSSQLServer"},
                               warning="В СУБД будет создана новая база данных."),
            "detach":operation("Снять с регистрации",BASE_LOGIN,row=True,typed=True,
                               warning="База исчезнет из кластера. Данные в СУБД и карточка Диспетчера сохранятся."),
            "erase":operation("Очистить БД",BASE_LOGIN,row=True,typed=True,
                              warning="База будет снята с регистрации. Все данные в СУБД будут очищены без возможности отмены."),
            "drop":operation("Удалить БД",BASE_LOGIN,row=True,typed=True,
                             warning="Будут удалены регистрация в кластере и сама база в СУБД со всеми данными. Отменить нельзя.")}
    if view=="server":
        return {"add":operation("Добавить рабочий сервер",WORKER,
                                defaults={"agent-port":"1540","port-range":"1560:1591","using":"normal"}),
                "remove":operation("Убрать рабочий сервер",row=True,typed=True,
                                   warning="Сервер выйдет из кластера. Работа активных клиентов может прерваться.")}
    if view in ("admin","agent-admin"):
        where="агента" if view=="agent-admin" else "кластера"
        return {"add":operation("Добавить администратора "+where,ADMIN | (AGENT if view=="admin" else {}),
                               defaults={"auth":"pwd"},typed=True,warning="Пользователь получит административные полномочия. Проверьте способ входа."),
                "remove":operation("Удалить администратора "+where,row=True,typed=True,
                                  warning="Проверьте доступ оставшихся администраторов. Удаление последней записи меняет режим доступа.")}
    if view==STORAGE:
        result={}
        for prefix,verb in (("create","Создать"),("load","Восстановить")):
            for kind,label in (("full","полную"),("diff","дифференциальную")):
                restore=prefix=="load"
                result[f"{prefix}-{kind}-backup"]=operation(f"{verb} {label} копию",PATH | (FULL if kind=="diff" else {}),
                    typed=restore,warning=("Встроенное хранилище выбранной ИБ будет восстановлено из копии. "
                        "Текущие данные могут быть потеряны." if restore else
                        "Копия встроенного хранилища выбранной ИБ будет записана на сервере 1С. Укажите новый файл."))
        result["clear-unused-space"]=operation("Очистить неиспользуемые данные",{"by-universal-date":("Удалить до даты, UTC","utc")},
            row=True,typed=True,warning="Удаляет неиспользуемые данные этого хранилища до указанного времени UTC.")
        return result
    if view==SERVICE:
        if child:
            return {}
        return {"add":operation("Настроить сервис",SETTING),
                "edit":operation("Изменить каталог",DIR,row=True),
                "remove":operation("Убрать настройку",row=True,typed=True,warning="Удаляется настройка выбранного сервиса."),
                "apply":operation("Применить настройки",typed=True,
                                  warning="Проверьте список переноса. Необходимые файлы должны быть перенесены до применения настроек.")}
    if view=="counter" and child:
        return {}
    if view=="profile" and child:
        fields=ACL_FIELDS[child] | DESCR
        noun="правило"
    else:
        fields={"profile":PROFILE,"limit":LIMIT,"counter":COUNTER}[view]
        noun={"profile":"профиль","limit":"ограничение","counter":"счётчик"}[view]
    defaults={"collection-time":"current-call","group":"users","filter-type":"all"} if view=="counter" else {}
    result={"add":operation("Добавить "+noun,fields,defaults=defaults),
            "edit":operation("Изменить "+noun,{k:v for k,v in fields.items() if k not in ("name","alias")},row=True),
            "remove":operation("Удалить "+noun,row=True,typed=True,warning="Запись будет удалена из текущего кластера.")}
    if child:
        result["access"]=operation("Режим доступа",{"access":("Доступ",{"list":"По списку","full":"Полный доступ"})},
            typed=True,warning="При полном доступе перечень разрешённых объектов игнорируется.")
    if view=="counter":
        result["clear"]=operation("Сбросить значения",OBJECT,row=True,typed=True,
            warning="Если оставить отбор пустым, будут сброшены значения для всех объектов счётчика.")
    return result


def validated(fields,values,editing):
    if not isinstance(values,dict) or not values.keys()<=fields.keys():
        raise ValueError("Недопустимый набор параметров.")
    result={}
    for key,(name,spec) in fields.items():
        raw=values.get(key,"")
        if spec=="password":
            if not isinstance(raw,str) or len(raw)>512 or any(ord(c)<32 for c in raw):
                raise ValueError("Проверьте пароль.")
            if raw:
                result[key]=raw
            continue
        value=core.checked_text(raw,2048)
        if not value:
            if key in values and spec=="text":
                result[key]=""
            elif not editing and (spec in ("name","period","utc","ranges") or key in
                    ("auth","dbms","group","filter-type","action","access","agent-port")):
                raise ValueError("Заполните поле «"+name+"».")
            continue
        if isinstance(spec,dict):
            if value not in spec:
                raise ValueError("Проверьте поле «"+name+"».")
        elif spec in ("number","port","inet-port","period") and not (spec=="period" and value=="current-call"):
            if not re.fullmatch(r"[0-9]{1,19}",value) or int(value)>2**63-1:
                raise ValueError("Проверьте число в поле «"+name+"».")
            if spec in ("port","inet-port") and not int(spec=="port")<=int(value)<=65535:
                raise ValueError("Некорректный порт.")
        elif spec=="ranges":
            for pair in value.split(","):
                if not re.fullmatch(r"\d{1,5}:\d{1,5}",pair) or not 1<=int(pair.split(":")[0])<=int(pair.split(":")[1])<=65535:
                    raise ValueError("Укажите диапазоны портов через запятую, например 1560:1591.")
        elif spec=="uuid":
            value=mcp_cluster.object_id(value,key)
        elif spec=="utc":
            value=datetime.strptime(value,"%Y-%m-%dT%H:%M:%S").isoformat()
            if datetime.fromisoformat(value)>datetime.now(timezone.utc).replace(tzinfo=None):
                raise ValueError("Для очистки укажите прошедшее время UTC.")
        result[key]=value
    if editing and not result:
        raise ValueError("Нет изменений для сохранения.")
    for prefix in ("agent","ib","db"):
        if result.get(prefix+"-pwd") and not result.get(prefix+"-user"):
            raise ValueError("Укажите имя пользователя для введённого пароля.")
    if "auth" in result:
        if "pwd" in result["auth"] and not result.get("pwd"):
            raise ValueError("Укажите пароль нового администратора.")
        if "os" in result["auth"] and not result.get("os-user"):
            raise ValueError("Укажите пользователя ОС.")
    if "full-backup-server-path" in result and result["full-backup-server-path"].casefold()==result["server-path"].casefold():
        raise ValueError("Пути к полной и дифференциальной копиям должны различаться.")
    return result


def identifier(view,row,child=""):
    key={"server":"server","infobase":"infobase",SERVICE:"setting",STORAGE:"storage"}.get(view,"name")
    if child=="directory":
        key="alias"
    return row.get(key) or row.get(view) or row.get("name","")


def find(rows,view,target,child=""):
    if not target:
        raise ValueError("Не задан идентификатор объекта.")
    matches=[r for r in rows if identifier(view,r,child)==target]
    if len(matches)!=1:
        raise ValueError("Объект не найден однозначно. Обновите список.")
    return matches[0]


def switches(params):
    flags=[]
    for k,v in params.items():
        if k=="port-range":
            flags.extend("--port-range="+p for p in v.split(","))
        elif k=="add-prohibiting-assignment-rule":
            if v=="yes":
                flags.append("--"+k+"=yes")
        else:
            flags.append("--"+k+"="+v)
    return flags


class Page:
    """Resolve scope and reconstruct the command schema from server-side constants."""
    def __init__(self,c,data):
        self.c=c
        self.view=view=core.checked_text(data.get("view"),32)
        if view not in VIEWS:
            raise ValueError("Раздел недоступен для этой команды.")
        self.child=child=core.checked_text(data.get("child",""),32)
        children={"profile":ACL,"counter":{"values":"Текущие значения","accumulated-values":"Накопленные значения"},
                  SERVICE:{"transfer":"Перенос каталогов"}}
        if child and child not in children.get(view,{}):
            raise ValueError("Неизвестный раздел объекта.")
        self.children=children.get(view,{})
        self.options=[]
        self.scope=""
        self.parent={}
        self.agent=[]
        self.login=None
        self.args=[c.arg]
        self.query=""
        self.actions=catalog(view,child)
        if data.get("credentials") and data.get("context")!=c.context:
            raise ValueError("Перечитайте данные подключения перед вводом реквизитов.")
        if view=="agent-admin":
            auth=validated(AGENT,data.get("credentials",{}),False)
            self.agent=switches(auth)
        if view in (STORAGE,SERVICE):
            self.options,self.scope=c.scope(view,data.get("scope"))
            if not self.scope:
                self.actions={}
                self.rows=[]
                return
            kind=core.SCOPED[view]
            self.parent=core.unique(self.options,kind,self.scope)
            self.args.append("--"+kind+"="+self.scope)
            if view==STORAGE:
                auth=validated(BASE_LOGIN,data.get("credentials",{}),False)
                if auth.get("ib-user"):
                    self.login=dict(user=auth["ib-user"],secret=engine.protect(auth.get("ib-pwd","").encode()))
                else:
                    self.login=c.card(self.scope)
        elif child:
            self.scope=core.checked_text(data.get("scope"))
            self.parent=find(c.rows(view),view,self.scope)
            if view=="counter":
                self.query=core.checked_text(data.get("query",""),2048)
        try:
            self.rows=[core.safe(row) for row in self.fetch()]
        except ValueError as exc:
            if view not in ("agent-admin",STORAGE) or "action" in data:
                raise
            self.login_error=str(exc)
            self.rows=[]
            self.actions={}
        if view=="limit":
            counters={identifier("counter",r):identifier("counter",r) for r in c.rows("counter") if identifier("counter",r)}
            for op in ("add","edit"):
                self.actions[op]["fields"]=dict(self.actions[op]["fields"])
                if counters:
                    self.actions[op]["fields"]["counter"]=("Счётчик",counters)

    def fetch(self):
        c=self.c
        if self.view=="profile" and self.child:
            return c.call("profile","acl","--name="+self.scope,self.child,"list",c.arg)
        if self.view=="counter" and self.child:
            extra=["--object="+self.query] if self.query else []
            return c.call("counter",self.child,c.arg,"--counter="+self.scope,*extra)
        if self.view=="agent-admin":
            return c.call("agent","admin","list",*self.agent)
        if self.view==SERVICE:
            command="get-service-data-dirs-for-transfer" if self.child else "list"
            return c.call(SERVICE,command,*self.args)
        if self.view==STORAGE:
            return c.call(STORAGE,"list",*self.args,base=self.login)
        if self.view=="infobase":
            c.base_list=None
        return c.rows(self.view)

    def inspect(self,target):
        row=find(self.rows,self.view,target,self.child)
        if self.child or self.view not in ("counter","limit",SERVICE,STORAGE):
            raise ValueError("Карточка недоступна для данного объекта.")
        key={SERVICE:"setting",STORAGE:"storage" if row.get("storage") else "name"}.get(self.view,self.view)
        records=self.c.call(self.view,"info",*self.args,"--"+key+"="+target,base=self.login)
        return row | core.safe(find(records,self.view,target))

    def stamp(self):
        return core.revision([self.c.context,self.view,self.scope,self.child,self.parent,self.rows])

    def describe(self,result,inspect_id=None):
        if inspect_id is not None:
            row=self.inspect(core.checked_text(inspect_id,2048))
            return dict(row=row,revision=self.stamp(),object_revision=core.revision(row))
        result.update(loginError=getattr(self,"login_error",""),rows=self.rows,revision=self.stamp(),commands=self.actions,scope=self.scope,
                      children=self.children,child=self.child,query=self.query,
                      ids=[identifier(self.view,r,self.child) for r in self.rows],
                      parent=self.parent.get("name") or self.parent.get("agent-host") or self.scope or self.c.cluster.get("name") or self.c.uuid)
        if self.view in (STORAGE,SERVICE):
            result["options"]=[core.safe(row) for row in self.options]
        if self.view=="infobase":
            try:
                result["sessions"]=[{"infobase":r.get("infobase","")} for r in self.c.rows("session")]
            except (OSError,ValueError):
                result["sessions"]=None
        return result

    def execute(self,data):
        c=self.c
        op=core.checked_text(data.get("operation"),36)
        if op not in self.actions or self.stamp()!=data.get("revision"):
            raise ValueError("Команда недоступна или список изменился. Обновите раздел.")
        spec=self.actions[op]
        values=validated(spec["fields"],data.get("changes",{}),op=="edit")
        target=core.checked_text(data.get("target",""),2048)
        row=find(self.rows,self.view,target,self.child) if spec["row"] else {}
        if op=="edit" and self.view in ("limit","counter",SERVICE):
            row=self.inspect(target)
            if data.get("object_revision")!=core.revision(row):
                raise ValueError("Свойства объекта изменились. Откройте карточку заново.")
        if not spec["row"] and target:
            raise ValueError("Для этой операции не требуется строка списка.")
        parent=self.parent.get("name") or self.parent.get("agent-host") or self.scope or c.cluster.get("name") or c.uuid
        title=row.get("alias") or row.get("name") or row.get("service-name") or row.get("agent-host") or target or values.get("name") or parent
        if spec["typed"] and data.get("phrase")!=title:
            raise ValueError("Введите точное имя выбранного объекта.")
        if op in ("add","register","create"):
            name=values.get("name") or values.get("alias")
            if name and any((r.get("name") or identifier(self.view,r,self.child)).casefold()==name.casefold() for r in self.rows):
                raise ValueError("Запись с таким именем уже существует.")
        if self.view=="limit" and op=="add" and not values.get("counter"):
            raise ValueError("Выберите счётчик.")
        if self.view=="server" and op=="remove" and len(self.rows)<=1:
            raise ValueError("Нельзя убрать последний рабочий сервер кластера.")
        if self.view=="counter" and op in ("add","edit"):
            for key in ("collection-time","filter-type","group","filter"):
                values.setdefault(key,row.get(key,""))
            validated({k:COUNTER[k] for k in ("collection-time","group","filter-type","filter")},
                      {k:values[k] for k in ("collection-time","group","filter-type","filter")},False)
            if not all(values[k] for k in ("collection-time","filter-type","group")):
                raise ValueError("Проверьте параметры накопления и отбора.")
            if values["filter-type"]!="all" and not values["filter"]:
                raise ValueError("Задайте условие отбора.")
        if self.view=="limit" and op in ("add","edit"):
            values.setdefault("action",row.get("action",""))
            if values["action"] not in REACTIONS:
                raise ValueError("Задайте действие при превышении.")
            if "counter" in values:
                find(c.rows("counter"),"counter",values["counter"])
        base_id=self.scope if self.view==STORAGE else target if self.view=="infobase" else ""
        card=c.card(base_id) if base_id else None
        lease=nullcontext(None)
        if card:
            token=mcp_designer.PanelOperation(id="web",owner="Консоль кластера",connection=card["connection"],grants={card["id"]:[]})
            lease=c.desk.designer.local_operation(card["id"],token)
        with lease as base:
            self.check_idle(base,card)
            if base_id and (self.view=="infobase" or op.startswith("load-")):
                if any(r.get("infobase","").lower()==base_id.lower() for r in c.rows("session")):
                    raise ValueError("В базе есть сеансы. Завершите их перед выполнением команды.")
            if base_id:
                current=core.unique(c.call("infobase","summary","list",c.arg),"infobase",base_id)
                if current.get("name")!=(self.parent if self.view==STORAGE else row).get("name"):
                    raise ValueError("Регистрация базы изменилась.")
            log_target=" / ".join(str(x) for x in (self.scope,self.child,target or title) if x)
            event=c.audit(spec["title"],log_target,values.keys()-SECRET)
            status="Не подтверждено"
            try:
                self.dispatch(op,target,values,base)
                status=self.verify(op,target,values)
                return dict(message=status)
            except (OSError,ValueError) as exc:
                raise ValueError(f"{exc} Перед повтором перечитайте состояние объекта.") from None
            finally:
                with c.desk.db() as db:
                    db.execute("UPDATE cluster_events SET result=? WHERE id=?",(status,event))

    def check_idle(self,base,card):
        c=self.c
        with c.desk.db() as db:
            if dict(server_profiles.find(db,c.id))!=c.profile or base and base["server_id"]!=card["server_id"]:
                raise ValueError("Настройки сервера изменились.")
            busy=db.execute("""SELECT b.id,b.connection FROM bases b WHERE kind='server' AND
                (EXISTS (SELECT 1 FROM jobs WHERE base_id=b.id AND status='running')
                 OR EXISTS (SELECT 1 FROM designer_reservations WHERE base_id=b.id AND b.id<>?))""",
                 (card["id"] if card else "",))
            if any(server_profiles.address(r["connection"])==(c.profile["host"],c.access["port"]) for r in busy):
                raise ValueError("В кластере выполняется задание Диспетчера.")

    def dispatch(self,op,target,values,base):
        c=self.c
        v=self.view
        params=dict(values)
        if v=="infobase":
            if op in ("register","create"):
                flags=["--create-database"] if op=="create" else []
                return c.call(v,"create",c.arg,*flags,*switches(params),timeout=1800)
            flags={"detach":[],"erase":["--clear-database"],"drop":["--drop-database"]}[op]
            if params.get("ib-user"):
                base=dict(user=params["ib-user"],secret=engine.protect(params.get("ib-pwd","").encode()))
            return c.call(v,"drop",c.arg,"--infobase="+mcp_cluster.object_id(target,v),*flags,base=base,timeout=1800)
        if v=="server":
            if op=="remove":
                return c.call(v,"remove",c.arg,"--server="+mcp_cluster.object_id(target,v))
            return c.call(v,"insert",c.arg,*switches(params))
        if v in ("admin","agent-admin"):
            entity="cluster" if v=="admin" else "agent"
            args=[c.arg] if v=="admin" else self.agent
            if op=="remove":
                return c.call(entity,"admin","remove",*args,"--name="+target)
            return c.call(entity,"admin","register",*args,*switches(params))
        if v==STORAGE:
            if op=="clear-unused-space":
                key="storage" if any(r.get("storage")==target for r in self.rows) else "name"
                params[key]=target
            return c.call(v,op,*self.args,*switches(params),base=self.login or base,timeout=14400)
        if v==SERVICE:
            cmd={"add":"insert","edit":"update","remove":"remove","apply":"apply"}[op]
            if target:
                params["setting"]=mcp_cluster.object_id(target,"setting")
            return c.call(v,cmd,*self.args,*switches(params),timeout=300)
        if v=="counter" and op=="clear":
            return c.call(v,"clear",c.arg,"--counter="+target,*switches(params))
        if v=="profile" and self.child:
            prefix=["--name="+self.scope,self.child]
            if op=="access":
                return c.call(v,"acl",*prefix,*switches(params),c.arg)
            if target:
                params["alias" if self.child=="directory" else "name"]=target
            return c.call(v,"acl",*prefix,"remove" if op=="remove" else "update",*switches(params),c.arg)
        if v not in ("profile","limit","counter"):
            raise ValueError("Неизвестный тип объекта.")
        if target:
            params["name"]=target
        return c.call(v,"remove" if op=="remove" else "update",c.arg,*switches(params))

    def verify(self,op,target,params):
        if self.view==STORAGE or op in ("apply","clear","access"):
            return "RAC завершил команду без ошибки. Проверьте результат в соответствующем разделе."
        try:
            rows=self.fetch()
        except (ValueError,OSError):
            return "RAC принял команду. Повторное чтение недоступно, проверьте права и обновите список."
        key=target or params.get("name") or params.get("alias")
        if not key or self.view in ("server","infobase",SERVICE) and not target:
            if self.view=="infobase":
                found=any(r.get("name","").casefold()==params["name"].casefold() for r in rows)
            else:
                found=any(identifier(self.view,r,"") not in {identifier(self.view,old,"") for old in self.rows} for r in rows)
        else:
            present=any(identifier(self.view,r,self.child)==key for r in rows)
            found=not present if op in ("remove","detach","erase","drop") else present
        if not found:
            raise ValueError("RAC пока не подтвердил изменение списка.")
        return "RAC завершил команду. Список перечитан."
