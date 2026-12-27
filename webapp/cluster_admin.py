"""Panel administration for one registered 1C cluster via rac.exe and RAS."""
from contextlib import nullcontext
from datetime import datetime
import hashlib
import json
from pathlib import Path
import re
import threading

import engine
import maintenance
import rac_io
import mcp_cluster
import mcp_designer
import server_profiles

# Editable properties are shared with the web forms. Never accept a command line,
# an executable, credentials for a different endpoint, or arbitrary RAC switches.
BOOL = {"yes":"Да", "no":"Нет"}
LOCK = {"on":"Запрещено", "off":"Разрешено"}
FIELDS = {
    "cluster": {
        "name": ("Название кластера", "name"),
        "load-balancing-mode": ("Приоритет распределения", {"performance":"Производительность","memory":"Свободная память"}),
        "session-fault-tolerance-level": ("Уровень отказоустойчивости", "int"),
        "lifetime-limit": ("Период перезапуска процессов, с", "int"),
        "expiration-timeout": ("Принудительное завершение через, с", "int"),
        "max-memory-size": ("Предел памяти процесса, КБ", "int"),
        "max-memory-time-limit": ("Допустимое превышение памяти, с", "int"),
        "errors-count-threshold": ("Отклонение числа ошибок, %", "int"),
        "kill-problem-processes": ("Завершать проблемные процессы", BOOL),
        "kill-by-memory-with-dump": ("Дамп при превышении памяти", BOOL),
        "restart-schedule": ("Расписание перезапуска RAC", "text"),
        "allow-access-right-audit-events-recording": ("Запись событий аудита прав", BOOL),
        "security-level": ("Уровень защиты соединения", {"0":"Незащищённое","1":"При установке","2":"Постоянно"}),
        "ping-period": ("Период проверки связи, мс", "int"),
        "ping-timeout": ("Ожидание ответа, мс", "int"),
    },
    "server": {
        "using": ("Роль сервера", {"main":"Центральный","normal":"Рабочий"}),
        "restart-schedule": ("Расписание перезапуска RAC", "text"),
        "service-principal-name": ("Имя субъекта службы", "text"),
        "infobases-limit": ("Баз на рабочий процесс", "int"),
        "connections-limit": ("Соединений на процесс", "int"),
        "memory-limit": ("Предел памяти, КБ", "int"),
        "safe-working-processes-memory-limit": ("Память рабочих процессов, байт", "bytes"),
        "safe-call-memory-limit": ("Безопасная память на вызов, байт", "bytes"),
        "critical-total-memory": ("Критический объём памяти, байт", "bytes"),
        "temporary-allowed-total-memory": ("Допустимый объём памяти, байт", "bytes"),
        "temporary-allowed-total-memory-time-limit": ("Допустимое превышение, с", "int"),
        "dedicate-managers": ("Размещение сервисов", {"all":"Отдельные менеджеры","none":"Один менеджер"}),
    },
    "infobase": {
        "descr": ("Описание", "text"),
        "sessions-deny": ("Начало сеансов", LOCK),
        "denied-from": ("Начало запрета", "date"),
        "denied-to": ("Конец запрета", "date"),
        "denied-message": ("Сообщение при запрете входа", "text"),
        "scheduled-jobs-deny": ("Регламентные задания", LOCK),
        "security-profile-name": ("Профиль безопасности", "text"),
        "safe-mode-security-profile-name": ("Профиль безопасного режима", "text"),
        "disable-local-speech-to-text": ("Запрет локального распознавания речи", BOOL),
        "configuration-unload-delay-by-working-process-without-active-users": ("Задержка выгрузки конфигурации, с", "int"),
        "minimum-scheduled-jobs-start-period-without-active-users": ("Минимальный период заданий без пользователей, с", "int"),
        "maximum-scheduled-jobs-start-shift-without-active-users": ("Максимальный сдвиг заданий, с", "int"),
        "license-distribution": ("Выдача лицензий", {"deny":"Запретить","allow":"Разрешить"}),
        "reserve-working-processes": ("Резервирование рабочих процессов", BOOL),
    },
    "rule": {
        "position": ("Позиция в списке, с нуля", "int"),
        "object-type": ("Тип объекта (пусто — все объекты)", "text"),
        "infobase-name": ("Имя базы (пусто — все базы)", "text"),
        "application-ext": ("Уточнение приложения", "text"),
        "rule-type": ("Распределение", {"auto":"Автоматически","always":"Назначать","never":"Не назначать"}),
        "priority": ("Приоритет", "int"),
    },
}
LISTS = {"session","process","connection","lock","server","manager","service","counter","limit","profile"}
SCOPED = {"rule":"server","service-setting":"server","binary-data-storage":"infobase"}
ACTIONS = {"terminate":"session", "interrupt":"session", "disconnect":"connection", "turn-off":"process",
           "add-rule":"rule", "remove-rule":"rule", "apply-rules":"cluster"}
SENSITIVE = re.compile(r"password|pwd|secret|permission-code|denied-parameter|connection-string|token", re.I)
WRITE_LOCK = threading.Lock()
ZERO = mcp_cluster.ZERO_DATE


def prepare(db):
    db.execute("""CREATE TABLE IF NOT EXISTS cluster_events(
        id INTEGER PRIMARY KEY, created TEXT NOT NULL, server_id TEXT NOT NULL,
        cluster_id TEXT NOT NULL, action TEXT NOT NULL, target TEXT NOT NULL,
        fields TEXT NOT NULL, result TEXT NOT NULL)""")
    db.execute("UPDATE cluster_events SET result='Не подтверждено' WHERE result='Выполняется'")


def safe(row):
    return {key:value for key,value in row.items() if not SENSITIVE.search(key)}


def checked_text(value, limit=512):
    if not isinstance(value, str) or len(value)>limit or any(ord(char)<32 for char in value):
        raise ValueError("Недопустимый текст параметра RAC.")
    return value.strip()


def normalized(field, value):
    if field in ("denied-from","denied-to"):
        return "" if not value or value==ZERO else value[:19].replace(" ","T")
    if field in ("allow-access-right-audit-events-recording","disable-local-speech-to-text","kill-problem-processes","kill-by-memory-with-dump","reserve-working-processes"):
        return {"1":"yes","0":"no"}.get(value,value)
    return value


def validate(kind, changes, current, *, new=False):
    if not isinstance(changes,dict) or not changes or not changes.keys() <= FIELDS[kind].keys():
        raise ValueError("Выберите доступные параметры для изменения.")
    result={}
    for key, raw in changes.items():
        label, spec = FIELDS[kind][key]
        value = checked_text(raw)
        if not new and key not in current and kind!="infobase":
            raise ValueError("Этот параметр недоступен в текущей версии RAC.")
        if spec in ("int","bytes"):
            maximum = 2**63-1 if spec=="bytes" else 2**31-1
            if not re.fullmatch(r"[0-9]{1,19}",value) or int(value)>maximum:
                raise ValueError(f"{label}. Требуется неотрицательное целое число.")
            value=str(int(value))
        elif spec=="date":
            if value:
                try:
                    value=datetime.strptime(value,"%Y-%m-%dT%H:%M:%S").isoformat()
                except ValueError:
                    raise ValueError(f"{label}. Проверьте дату и время.") from None
            else:
                value=ZERO
        elif isinstance(spec,dict) and value not in spec or spec=="name" and not value:
            raise ValueError(f"{label}. Проверьте значение.")
        if new or normalized(key,current.get(key,""))!=normalized(key,value):
            result[key]=value
    if not result:
        raise ValueError("Значения не изменились.")
    if kind=="infobase" and {"denied-from","denied-to"} & result.keys():
        merged=current | result
        start,end=(normalized(k,merged.get(k,"")) for k in ("denied-from","denied-to"))
        if start and end and start>=end:
            raise ValueError("Конец запрета должен быть позже начала.")
    if kind=="rule" and new and not {"position","rule-type"} <= result.keys():
        raise ValueError("Укажите позицию и распределение.")
    return result


def unique(rows, key, identifier):
    value=mcp_cluster.object_id(identifier,key)
    selected=[r for r in rows if r.get(key,"").lower()==value]
    if len(selected)!=1:
        raise ValueError("Объект не найден однозначно в этом кластере. Обновите список.")
    return selected[0]


def revision(row):
    return hashlib.sha256(json.dumps(row,sort_keys=True,ensure_ascii=False).encode()).hexdigest()


def enabled(row):
    return row.get("turned-on",row.get("is-enable",""))


SESSION_IDENTITY=("session","session-id","infobase","user-name","started-at","app-id","host")


class Cluster:
    def __init__(self,desk,data):
        self.desk=desk
        self.id=data.get("server_id")
        if not isinstance(self.id,str) or not mcp_cluster.PROFILE_ID.fullmatch(self.id):
            raise ValueError("Выберите сохранённый сервер 1С.")
        version=data.get("version") or None
        if version and (not isinstance(version,str) or not re.fullmatch(r"\d+(?:\.\d+){3}",version)):
            raise ValueError("Выберите установленную версию платформы.")
        self.platform=desk.designer.platform({"platform":""}, version)
        if not self.platform:
            raise ValueError("Платформа 1С не найдена. Установите компоненты администрирования RAC.")
        with desk.db() as db:
            self.profile=dict(server_profiles.find(db,self.id))
        self.access=server_profiles.profile_access(self.profile)
        if not self.access["ras"]:
            raise ValueError("Укажите порт RAS в настройках сервера 1С.")
        self.platform,self.remote_version,self.warning=rac_io.choose(self.platform,desk.platforms,self.access,bool(version))
        if data.get("action") and self.remote_version and self.warning:
            raise ValueError(self.warning)
        rows=self.call("cluster","list")
        matches=[row for row in rows if row.get("port")==str(self.access["port"])]
        if len(matches)!=1:
            raise ValueError("RAS не нашёл единственный кластер на порту профиля. Проверьте адрес и порт.")
        self.cluster=matches[0]
        self.uuid=mcp_cluster.object_id(self.cluster.get("cluster"),"cluster")
        self.arg="--cluster="+self.uuid
        self.context=revision([self.id,self.platform,self.access.get("temporary"),self.access["ras"],self.profile["host"],self.uuid,self.cluster["port"]])
        self.base_list=None
        self.login=None
        if data.get("ib_user") or data.get("ib_password"):
            user=checked_text(data.get("ib_user"),256)
            password=data.get("ib_password","")
            if not user or not isinstance(password,str) or len(password)>512 or "\0" in password:
                raise ValueError("Проверьте реквизиты администратора базы.")
            if data.get("kind")!="infobase" or data.get("context")!=self.context:
                raise ValueError("Проверьте подключение к базе.")
            self.login=dict(user=user,secret=engine.protect(password.encode()))
        if data.get("context") is not None and data["context"]!=self.context:
            raise ValueError("Подключение к кластеру изменилось. Обновите страницу.")

    def call(self,entity,action,*args,base=None,timeout=12):
        return maintenance.rac(self.platform,self.access,entity,action,*args,base=base,timeout=timeout)

    def bases(self):
        if self.base_list is None:
            self.base_list=[mcp_cluster.public_info(r) for r in self.call("infobase","summary","list",self.arg)]
        return self.base_list

    def card(self,identifier):
        if not identifier or identifier=="00000000-0000-0000-0000-000000000000":
            return None
        info=unique(self.bases(),"infobase",identifier)
        target=self.profile["host"],self.access["port"],info["name"].casefold()
        with self.desk.db() as db:
            candidates=[]
            for row in db.execute("SELECT * FROM bases WHERE kind='server'"):
                if server_profiles.target_key(row["connection"])!=target:
                    continue
                if row["server_id"]==self.id or (not row["server_id"] and
                        db.execute("SELECT COUNT(*) FROM servers_1c WHERE host=? AND cluster_port=?",target[:2]).fetchone()[0]==1):
                    candidates.append(dict(row))
        return candidates[0] if len(candidates)==1 else None

    def scope(self,view,identifier):
        kind=SCOPED[view]
        rows=self.bases() if kind=="infobase" else self.call("server","list",self.arg)
        if not rows:
            return rows,None
        target=unique(rows,kind,identifier or rows[0][kind])
        return rows,target[kind]

    def rows(self,view,scope=""):
        if view=="infobase":
            return self.bases()
        if view in LISTS:
            return self.call(view,"list",self.arg)
        if view=="license":
            return self.call("session","list",self.arg,"--licenses")
        if view=="admin":
            return self.call("cluster","admin","list",self.arg)
        if view=="agent-admin":
            return self.call("agent","admin","list")
        if view in SCOPED:
            key=SCOPED[view]
            identifier=mcp_cluster.object_id(scope,key)
            base=self.card(identifier) if key=="infobase" else None
            rows=self.call(view,"list",self.arg,"--"+key+"="+identifier,base=base)
            if view=="rule":
                for i,row in enumerate(rows):
                    row.setdefault("position",str(i))
            return rows
        raise ValueError("Раздел RAC недоступен.")

    def info(self,kind,identifier,scope=""):
        if kind=="cluster":
            return unique([self.cluster],"cluster",identifier)
        if kind=="rule":
            return unique(self.rows(kind,scope),kind,identifier)
        if kind not in {"infobase","server","session","process","connection","manager"}:
            raise ValueError("Выберите объект кластера.")
        key=mcp_cluster.object_id(identifier,kind)
        base=(self.login or self.card(key)) if kind=="infobase" else None
        rows=self.call(kind,"info",self.arg,"--"+kind+"="+key,base=base)
        row=unique(rows,kind,key)
        return mcp_cluster.public_info(row) if kind=="infobase" else safe(row)

    def detail(self,kind,identifier,scope):
        row=self.info(kind,identifier,scope)
        stable={"session":SESSION_IDENTITY,
                "process":("process","pid","host","port","started-at","turned-on","is-enable"),
                "connection":("connection","conn-id","process","infobase","connected-at")}
        token=revision({k:row.get(k) for k in stable[kind]} if kind in stable else row)
        return row,token

    def read(self,data):
        view=data.get("view","overview")
        if not isinstance(view,str):
            raise ValueError("Укажите раздел консоли.")
        result=dict(context=self.context,cluster=safe(self.cluster),endpoint=self.access["ras"],
                    version=Path(self.platform).parent.parent.name, remote_version=self.remote_version,
                    warning=self.warning, temporary=self.access.get("temporary",False))
        from cluster_commands import VIEWS, Page
        if view in VIEWS:
            return Page(self,data).describe(result,data.get("inspect"))
        if view=="detail":
            kind=checked_text(data.get("kind"),32)
            scope=data.get("scope","")
            if kind=="rule":
                self.scope(kind,scope)
            row,stamp=self.detail(kind,data.get("target"),scope)
            result.update(row=safe(row),revision=stamp,fields=FIELDS.get(kind,{}))
        elif view=="overview":
            result.update(fields=FIELDS["cluster"],revision=revision(self.cluster),errors={})
            for name in ("server","infobase","process","session","connection","lock"):
                try:
                    rows=self.rows(name)
                    result[name]=[safe(r) for r in rows] if name not in ("connection","lock") else len(rows)
                except (OSError,ValueError) as exc:
                    result["errors"][name]=str(exc)
        else:
            scope=""
            if view in SCOPED:
                options,scope=self.scope(view,data.get("scope"))
                result.update(options=[safe(r) for r in options],scope=scope)
            rows=self.rows(view,scope) if scope is not None else []
            result["rows"]=[safe(row) for row in rows]
            if view=="rule":
                result.update(fields=FIELDS["rule"],revision=revision(rows))
            if view in ("session","connection","lock","license","process"):
                result["bases"]={r["infobase"]:r.get("name","") for r in self.bases()}
                if view in ("session","connection"):
                    result["pids"]={r["process"]:r.get("pid","") for r in self.rows("process")}
                if view in ("lock","license","process"):
                    try:
                        result["sessions"]=[{k:r.get(k,"") for k in ("session","session-id","infobase","user-name","process")}
                                            for r in self.rows("session")]
                    except (OSError,ValueError):
                        result["sessions"]=None
        return result

    def audit(self,action,target,changes):
        now=datetime.now().isoformat(timespec="seconds")
        with self.desk.db() as db:
            cursor=db.execute("""INSERT INTO cluster_events
                (created,server_id,cluster_id,action,target,fields,result) VALUES (?,?,?,?,?,?,?)""",
                (now,self.id,self.uuid,action,target,", ".join(sorted(changes)),"Выполняется"))
            db.execute("DELETE FROM cluster_events WHERE id<=?",(cursor.lastrowid-2000,))
            return cursor.lastrowid

    def mutate(self,data):
        action=checked_text(data["action"],32)
        if action=="manage":
            from cluster_commands import Page
            if data.get("context")!=self.context or data.get("confirm") is not True:
                raise ValueError("Подтвердите операцию в выбранном кластере.")
            return Page(self,data).execute(data)
        kind=checked_text(data.get("kind"),32)
        if not (action=="edit" and kind in FIELDS or ACTIONS.get(action)==kind):
            raise ValueError("Эта операция RAC недоступна для выбранного объекта.")
        if data.get("context")!=self.context or data.get("confirm") is not True:
            raise ValueError("Подтвердите операцию в выбранном кластере.")
        target=mcp_cluster.object_id(data.get("target"),kind)
        scope=data.get("scope","")
        if kind=="rule":
            scope=mcp_cluster.object_id(scope,"server")
            self.scope(kind,scope)
            if action=="add-rule" and scope!=target:
                raise ValueError("Изменился рабочий сервер.")
        if action=="add-rule":
            existing=self.rows("rule",scope)
            row,stamp={},revision(existing)
        else:
            row,stamp=self.detail(kind,target,scope)
        if stamp!=data.get("revision"):
            raise ValueError("Состояние объекта изменилось. Обновите список и проверьте параметры.")
        changes={}
        if action in ("edit","add-rule"):
            changes=validate(kind,data.get("changes"),row,new=action=="add-rule")
        message=checked_text(data.get("message",""))
        mode=data.get("mode","partial")
        if action=="apply-rules" and mode not in ("partial","full"):
            raise ValueError("Укажите режим применения требований.")
        card=self.card(row.get("infobase")) if kind in ("infobase","session","connection") else None
        lease=nullcontext(None)
        if card:
            token=mcp_designer.PanelOperation(id="web",owner="Консоль кластера",connection=card["connection"],
                                              grants={card["id"]:[]})
            lease=self.desk.designer.local_operation(card["id"],token)
        with lease as base:
            with self.desk.db() as db:
                if dict(server_profiles.find(db,self.id))!=self.profile or base and base["server_id"]!=card["server_id"]:
                    raise ValueError("Настройки сервера изменились. Обновите страницу.")
                if kind in ("cluster","server","process","rule") and any(
                    server_profiles.address(r["connection"])==(self.profile["host"],self.access["port"])
                    for r in db.execute("""SELECT b.connection FROM bases b WHERE kind='server' AND
                        (EXISTS (SELECT 1 FROM jobs WHERE base_id=b.id AND status='running')
                         OR EXISTS (SELECT 1 FROM designer_reservations WHERE base_id=b.id))""")):
                    raise ValueError("В кластере выполняется задание Диспетчера. Дождитесь его завершения.")
            if kind in ("session","connection","infobase"):
                row,current_stamp=self.detail(kind,target,scope)
                if stamp!=current_stamp:
                    raise ValueError("Состояние объекта изменилось во время подготовки команды.")
            operation=action+"-"+kind if action=="edit" else action
            event=self.audit(operation,target,changes)
            status="Не подтверждено"
            try:
                status=self.execute(action,kind,target,scope,row,changes,self.login or base,message,mode,data)
                return dict(message=status)
            except (OSError,ValueError) as exc:
                raise ValueError(f"{exc} Перед повтором перечитайте состояние объекта.") from None
            finally:
                with self.desk.db() as db:
                    db.execute("UPDATE cluster_events SET result=? WHERE id=?",(status,event))

    def execute(self,action,kind,target,scope,row,changes,base,message,mode,data):
        flag="--"+kind+"="+target
        if action in ("interrupt","terminate"):
            command="terminate" if action=="terminate" else "interrupt-current-server-call"
            extra=["--error-message="+message] if message else []
            self.call(kind,command,self.arg,flag,*extra)
            if action=="interrupt":
                return "RAS принял запрос прерывания текущего вызова. Сеанс не завершается принудительно."
        elif action=="disconnect":
            process=mcp_cluster.object_id(row.get("process"),"process")
            self.call(kind,"disconnect",self.arg,"--process="+process,flag,base=base)
        elif action=="turn-off":
            if enabled(row)=="no":
                return "Процесс уже выключен."
            self.call(kind,"turn-off",self.arg,flag)
        elif action=="apply-rules":
            self.call("rule","apply",self.arg,"--"+mode)
            return "RAS принял команду применения требований ко всему кластеру."
        elif kind=="rule":
            server="--server="+scope
            if action=="remove-rule":
                self.call(kind,"remove",self.arg,server,flag)
            else:
                changes.setdefault("position",row.get("position","0"))
                options=[server] if action=="add-rule" else [server,flag]
                command="insert" if action=="add-rule" else "update"
                answer=self.call(kind,command,self.arg,*options,*[f"--{k}={v}" for k,v in changes.items()])
                if action=="add-rule":
                    if len(answer)!=1 or not answer[0].get("rule"):
                        return "RAS принял требование. Проверьте его позицию в списке перед применением."
                    target=mcp_cluster.object_id(answer[0]["rule"],"rule")
        else:
            options=[self.arg]
            if kind=="cluster":
                user=checked_text(data.get("agent_user",""),256)
                password=data.get("agent_password","")
                if not isinstance(password,str) or len(password)>512 or "\0" in password or password and not user:
                    raise ValueError("Проверьте реквизиты администратора агента.")
                if user:
                    options.extend(["--agent-user="+user,"--agent-pwd="+password])
            else:
                options.append(flag)
            self.call(kind,"update",*options,*[f"--{k}={v}" for k,v in changes.items()],base=base)
        if action in ("disconnect","terminate","turn-off","remove-rule"):
            remaining=[r for r in self.rows(kind,scope) if r.get(kind,"").lower()==target]
            if remaining and not (kind=="process" and enabled(remaining[0])=="no"):
                raise ValueError("Команда отправлена, но RAS пока не подтвердил результат.")
            return "Выполнено. Состояние проверено через RAS."
        if kind=="cluster":
            actual=unique(self.call("cluster","list"),"cluster",target)
        else:
            actual=self.info(kind,target,scope)
        mismatches=[k for k,v in changes.items() if normalized(k,actual.get(k,""))!=normalized(k,v)]
        if mismatches:
            raise ValueError("RAS не подтвердил поля " + ", ".join(mismatches)+".")
        return ("Требование сохранено. Для перераспределения примените требования." if kind=="rule"
                else "Параметры сохранены и проверены через RAS.")


def handle(desk,data):
    if data.get("view")=="events" and "action" not in data:
        with desk.db() as db:
            server=server_profiles.find(db,checked_text(data.get("server_id"),32))
            return dict(rows=[dict(r) for r in db.execute("""SELECT created,cluster_id,action,target,fields,result
                FROM cluster_events WHERE server_id=? ORDER BY id DESC LIMIT 200""",(server["id"],))])
    if "action" not in data:
        return Cluster(desk,data).read(data)
    if not WRITE_LOCK.acquire(blocking=False):
        raise ValueError("Уже выполняется команда управления кластером.")
    try:
        return Cluster(desk,data).mutate(data)
    finally:
        WRITE_LOCK.release()
