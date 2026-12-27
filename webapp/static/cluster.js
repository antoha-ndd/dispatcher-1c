/* Console for a saved server profile. Identity always comes from a fresh RAC response. */
const clusterTools = (() => {
  const tabs = {
    overview:"Обзор", infobase:"Базы", session:"Сеансы", connection:"Соединения", lock:"Блокировки",
    process:"Процессы", server:"Рабочие серверы", rule:"Требования", license:"Лицензии",
    manager:"Менеджеры", service:"Сервисы", "service-setting":"Настройки сервисов",
    counter:"Счётчики", limit:"Ограничения", profile:"Профили безопасности",
    admin:"Администраторы кластера", "agent-admin":"Администраторы агента",
    "binary-data-storage":"Хранилища двоичных данных", events:"Журнал команд"
  }
  const main = Object.keys(tabs).slice(0,8)
  const columns = {
    session:"session-id base user-name host app-id worker last-active-at calls-last-5min cpu-time-last-5min",
    process:"pid host port turned-on running count connections memory-size avg-call-time started-at",
    infobase:"name count descr", server:"name agent-host agent-port using port-range infobases-limit connections-limit",
    connection:"conn-id base session-number application host worker connected-at",
    lock:"number base username object descr locked", license:"number base user-name host app-id license-type short-presentation",
    manager:"pid host port using descr", service:"name descr main-only manager",
    rule:"position object-type infobase-name application-ext rule-type priority",
    events:"created action target fields result"
  }
  const labels = {
    alias:"Псевдоним",auth:"Вход","os-user":"Пользователь ОС",config:"Конфигурация",priv:"Привилегии",
    "service-name":"Сервис","service-data-dir":"Каталог данных",setting:"Настройка",storage:"Хранилище",
    "collection-time":"Период",group:"Группировка","filter-type":"Отбор",filter:"Условие",counter:"Счётчик",
    "error-message":"Сообщение",duration:"Длительность","cpu-time":"Время ЦП",memory:"Память",
    name:"Имя",descr:"Описание",host:"Компьютер",port:"Порт",base:"База",username:"Пользователь",count:"Сеансы",
    "user-name":"Пользователь","session-id":"№",number:"Сеанс",worker:"PID",pid:"PID","app-id":"Приложение",
    "last-active-at":"Активность","started-at":"Начало","calls-last-5min":"Вызовы / 5 мин",
    "cpu-time-last-5min":"ЦП / 5 мин","cpu-time-total":"ЦП всего","duration-current":"Текущий вызов",
    "client-ip":"IP клиента","blocked-by-dbms":"Блокировка СУБД","blocked-by-ls":"Блокировка 1С",
    "turned-on":"Включён",running:"Работает",connections:"Соединения","memory-size":"Память, КБ",
    "avg-call-time":"Ср. вызов","conn-id":"№","session-number":"Сеанс",application:"Приложение",
    "connected-at":"Подключение",object:"Объект",locked:"Блокировка","agent-host":"Узел","agent-port":"Агент",
    "port-range":"Порты",using:"Роль","infobases-limit":"Баз / процесс","connections-limit":"Соед. / процесс",
    "main-only":"Центральный","license-type":"Тип","short-presentation":"Лицензия",
    "infobase-name":"База","application-ext":"Уточнение","rule-type":"Назначение",priority:"Приоритет",
    "object-type":"Тип объекта",position:"Позиция",created:"Дата",action:"Действие",target:"UUID объекта",
    fields:"Параметры",result:"Результат",cluster_id:"UUID кластера",cluster:"Кластер",infobase:"База",
    session:"Сеанс",process:"Процесс",connection:"Соединение",manager:"Менеджер",server:"Сервер",rule:"Требование",
    "db-server":"Сервер БД","db-name":"Имя БД",dbms:"СУБД",locale:"Язык",hibernate:"Спящий сеанс",
    "restart-schedule":"Расписание перезапуска","security-level":"Уровень безопасности",reserve:"Резервный",
    "current-service-name":"Текущий сервис","calls-all":"Всего вызовов","bytes-all":"Передано, байт"
  }
  const actions = {
    interrupt:["Прервать вызов","Текущий серверный вызов завершится с ошибкой. Сеанс останется открытым."],
    terminate:["Завершить сеанс","Пользователь будет отключён. Несохранённые данные могут быть потеряны."],
    disconnect:["Разорвать соединение","Обмен с клиентом прервётся. Клиент может подключиться повторно."],
    "turn-off":["Выключить процесс","Кластер перестанет назначать этому процессу новые соединения."],
    "add-rule":["Добавить требование","Чтобы перераспределить нагрузку, отдельно примените требования."],
    "remove-rule":["Удалить требование","Требование будет удалено из списка рабочего сервера."],
    "apply-rules":["Применить требования","Это затронет все рабочие серверы кластера. Полное применение может прервать работу пользователей."],
    "edit-cluster":["Параметры кластера","Изменения затронут все рабочие серверы кластера."],
    "edit-server":["Параметры рабочего сервера","Изменения повлияют на распределение нагрузки."],
    "edit-rule":["Изменить требование","После сохранения отдельно примените требования."],
    "edit-infobase":["Параметры базы","Запрет начала сеансов не завершает действующие сеансы. Время указывается по часам сервера."]
  }
  const details = new Set(["cluster","infobase","session","connection","process","server","manager","rule"])
  const collator = new Intl.Collator("ru",{numeric:true,sensitivity:"base"})
  const option = (v,t,selected) => '<option value="'+esc(v)+'"'+(selected===v?' selected':'')+'>'+esc(t)+'</option>'
  const button = (cmd,t,id="",style="rac-link") => '<button class="'+style+'" type="button" data-rac="'+
    esc(cmd)+'" data-key="'+esc(id)+'">'+esc(t)+'</button>'
  const label = k => labels[k] || tabs[k] || k
  const get = selector => root.querySelector(selector)
  const ask = data => api("/api/cluster",{server_id:server,version,...data})
  let root,server,version,view,scope,snapshot,filter,query,sort,reverse,offset,timer,epoch=0,loading=false
  let child='',objectFilter='',credentials=null,credentialContext=''
  let all=[], visible=[],interval=0
  function leave() {
    clearInterval(timer)
    epoch++
    credentials=null
    root=null
    snapshot=null
    all=visible=[]
    loading=false
  }
  function mount(el) {
    const servers=(state.servers||[]).filter(s=>s.ras_port || s.temporary)
    const key=JSON.stringify([servers,state.platforms])
    if (root===el && root.dataset.profiles===key) return
    leave()
    root=el
    root.dataset.profiles=key
    root.onclick=click
    root.onchange=change
    if (!servers.length) {
      root.innerHTML=head("Кластеры 1С")+empty("cluster","Нет серверов с настроенным RAS",
        "Укажите адрес и порт сервера администрирования в настройках 1С.",
        '<a class="btn primary" href="#settings/servers">Серверы 1С</a>')
      return
    }
    const requested=new URLSearchParams(location.hash.split("?")[1]).get("server")
    server=servers.find(s=>s.id===requested)?.id || servers[0].id
    version=""
    const versions=[...new Set((state.platforms||[]).map(p=>p.split(/[\\/]/).at(-3)).filter(Boolean))]
    root.innerHTML=head("Кластеры 1С",'<a class="btn" href="#monitor?tab=watch&server='+encodeURIComponent(server)+'">Дежурный экран</a><a class="btn" href="#monitor">Все серверы</a><a class="btn" href="#settings/servers">Настроить серверы</a>')+
      '<section class="panel rac-bar"><label>Сервер 1С<select id="rac-server">'+servers.map(s=>
        option(s.id,s.name+" · "+s.host+":"+s.cluster_port,server)).join("")+'</select></label>'+
      '<label>Версия RAC<select id="rac-version">'+option("","Автоматически","")+versions.map(v=>option(v,v)).join("")+
      '</select></label><span id="rac-status" role="status"></span><label>Обновление<select id="rac-interval">'+
      [0,15,30,60].map(n=>option(n,n?"Раз в "+n+" с":"Вручную",interval)).join("")+'</select></label>'+
      button("reload","Обновить","","btn")+'</section><nav class="rac-tabs" aria-label="Разделы кластера"></nav>'+
      '<div id="rac-feedback" role="status"></div><div id="rac-body"></div>'
    const sessionId=new URLSearchParams(location.hash.split("?")[1]).get("session")
    if(requested===server && /^[a-f0-9-]{36}$/i.test(sessionId||"")){
      go("session",{key:"session",id:sessionId,title:"Сеанс из мониторинга"})
    }else go("overview")
    timer=setInterval(()=>{
      if (interval && !loading && !document.hidden && !modal.open && Date.now()-last>=interval*1000) refresh(true)
    },1000)
  }
  function change(e) {
    const v=e.target.value
    switch (e.target.id) {
      case "rac-server": location.hash="cluster?server="+encodeURIComponent(v); break
      case "rac-version": version=v; go("overview"); break
      case "rac-interval": interval=Number(v); break
      case "rac-more": if (v) go(v); break
      case "rac-scope": go(view,{},v,child); break
      case "rac-child": go(view,{},scope,v); break
    }
  }
  function go(next,where={},parent="",section="") {
    credentials=null
    child=section
    objectFilter=""
    view=next
    filter=where
    scope=parent
    query=sort=""
    reverse=false
    offset=0
    snapshot=null
    get(".rac-tabs").innerHTML=main.map(v=>button("tab",tabs[v],v,"rac-tab"+(v===view?" active":""))).join("")+
      '<select aria-label="Другие разделы" id="rac-more" class="'+(main.includes(view)?"":"active")+'">'+
      option("","Ещё…","")+Object.keys(tabs).slice(main.length).map(v=>option(v,tabs[v],view)).join("")+'</select>'
    get("#rac-feedback").textContent=""
    refresh()
  }
  let last=0
  async function refresh(auto=false) {
    const ticket=++epoch
    loading=true
    const status=get("#rac-status")
    status.textContent="Запрашиваю данные…"
    if (!snapshot) get("#rac-body").innerHTML='<p class="sub">Загрузка раздела «'+esc(tabs[view])+'»…</p>'
    try {
      const data=await ask(pageArgs())
      if (epoch!==ticket) return
      snapshot=data
      scope=data.scope||""
      status.textContent=(data.endpoint?(data.temporary?"Временный RAS · ":"RAS ")+data.endpoint+" · RAC "+data.version+(data.remote_version?" · сервер "+data.remote_version:"")+" · "+(data.warning||""):"")+new Date().toLocaleTimeString("ru")
      if (view==="overview") overview()
      else listing(auto)
    } catch (e) {
      if (ticket!==epoch) return
      status.textContent="Ошибка запроса"
      snapshot=null
      get("#rac-body").innerHTML='<div class="notice err">'+esc(e.message)+'</div>'
    } finally {
      if (epoch===ticket) { loading=false;last=Date.now() }
    }
  }
  function decorate(rows,type,d) {
    const sessions=d.sessions||d.session
    const bases=d.bases||Object.fromEntries((d.infobase||[]).map(r=>[r.infobase,r.name]))
    const pids=d.pids||Object.fromEntries((d.process||[]).map(r=>[r.process,r.pid]))
    const lookup=new Map(), counts=new Map()
    for (const s of sessions||[]) {
      lookup.set(s.session,s)
      counts.set(s[type],(counts.get(s[type])||0)+1)
    }
    return rows.map(r=>{
      const s=lookup.get(r.session)
      const row={...r}
      if (type==="session" || type==="connection") row.worker=pids[r.process]||""
      if (type==="infobase" || type==="process") row.count=sessions?counts.get(r[type])||0:"—"
      if (type==="rule" && !row["object-type"]) row["object-type"]="Все объекты"
      if (type==="process") row["turned-on"]=r["turned-on"]??r["is-enable"]
      if (type==="lock" || type==="license") {
        row.number=s?.["session-id"]
        row.username=s?.["user-name"]
      }
      if (columns[type]?.includes(" base ")) row.base=bases[r.infobase||s?.infobase]||""
      return row
    })
  }
  function show(k,v) {
    if (v==null || v==="") return "—"
    if (k==="action") return actions[v]?.[0]||v
    if (["running","turned-on","main-only","hibernate","reserve"].includes(k))
      return ({yes:"Да",no:"Нет","1":"Да","0":"Нет"})[v]||v
    if (k==="rule-type") return ({auto:"Авто",never:"Не назначать",always:"Назначать"})[v]||v
    if (k==="using") return ({main:"Центральный",normal:"Рабочий"})[v]||v
    if (k==="memory-size" && /^\d+$/.test(v)) return Number(v).toLocaleString("ru")
    if (k.endsWith("-at") || k==="created") return date(v,true)
    return v
  }
  function links(type,row,index) {
    let html=button("detail","Открыть",index)
    if (["infobase","process"].includes(type)) html+=button("sessions","Сеансы",index)+button("connections","Соединения",index)
    if (type==="session") html+=button("locks","Блокировки",index)
    if (type==="server") html+=button("rules","Требования",index)+button("settings","Сервисы",index)
    return html+rowCommands(type,index)
  }
  function grid(type,rows,keys,mini=false) {
    if (!rows.length) return '<p class="rac-none">Нет записей</p>'
    return '<div class="rac-scroll"><table><thead><tr>'+keys.map(k=>'<th scope="col">'+(mini?esc(label(k)):
      button("sort",label(k)+(sort===k?(reverse?" ↓":" ↑"):""),k,"rac-sort"))+'</th>').join("")+
      '<th scope="col">Действия</th></tr></thead><tbody>'+rows.map((r,i)=>'<tr>'+keys.map((k,j)=>{
        const value=show(k,r[k])
        const cell=j===0?button("detail",value,visible.length+i):esc(value)
        return '<td title="'+esc(value)+'">'+cell+'</td>'
      }).join("")+'<td class="rac-links">'+links(type,r,visible.length+i)+'</td></tr>').join("")+'</tbody></table></div>'
  }
  function overview() {
    const d=snapshot,c=d.cluster
    visible=[]
    let html='<section class="panel"><div class="rac-line"><h2>'+esc(c.name||c.host)+' <small>'+esc(c.host+":"+c.port)+
      '</small></h2>'+button("cluster","Параметры кластера","","btn")+'</div><div class="rac-stats">'+
      ["infobase","session","connection","lock","process","server"].map(k=>
        '<button type="button" data-rac="tab" data-key="'+k+'"><strong>'+esc(d[k]?.length??d[k]??"—")+'</strong>'+tabs[k]+'</button>').join("")+
      '</div></section>'
    for (const [k,v] of Object.entries(d.errors)) html+='<div class="notice err">'+esc(tabs[k]+" · "+v)+'</div>'
    function block(type,title,rows,keys) {
      html+='<section class="panel"><div class="rac-line"><h2>'+title+'</h2>'+button("tab","Все записи",type)+'</div>'+
        grid(type,rows,keys.split(" "),true)+'</section>'
      visible.push(...rows.map(row=>({row,type})))
    }
    if (d.process) block("process","Рабочие процессы",decorate(d.process,"process",d).slice(0,8),
      "pid host port turned-on count connections memory-size avg-call-time")
    if (d.session) block("session","Сеансы по времени ЦП за 5 минут",decorate(d.session,"session",d)
      .sort((a,b)=>parseFloat(b["cpu-time-last-5min"])-parseFloat(a["cpu-time-last-5min"])).slice(0,6),
      "session-id base user-name host app-id worker cpu-time-last-5min")
    get("#rac-body").innerHTML=html
  }
  function pageArgs() {
    return {view,scope,child,query:objectFilter,...(credentials?{credentials,context:credentialContext}:{})}
  }
  function pageControls(data) {
    if (!data.commands) return ""
    const cmds=Object.entries(data.commands).filter(([,v])=>!v.row)
    const login=["agent-admin","binary-data-storage"].includes(view)
    const group=Object.entries(data.children)
    const options=group.map(([v,name])=>option(v,name,child)).join("")
    const parent=child&&view!=="service-setting"
    const back=child?button("parent","← "+tabs[view],"","btn"):""
    const inside=child?'<strong>'+esc(data.parent)+'</strong><select id="rac-child" aria-label="Раздел объекта">'+options+'</select>':""
    const services=!child && view==="service-setting" && scope?button("transfer","План переноса","","btn"):""
    const auth=login?button("credentials",credentials?"Сменить пользователя":"Реквизиты "+(view==="agent-admin"?"агента":"ИБ"),"","btn"):""
    const filterBox=parent&&view==="counter"?'<form id="rac-object"><input name="filter" value="'+esc(objectFilter)+
      '" placeholder="infobase=Trade;user=Иван" aria-label="Отбор объектов RAC"><button type="submit" class="btn">Применить отбор</button></form>':""
    const buttons=cmds.map(([k,v])=>button("manage",v.title,k,"btn")).join("")
    const error=data.loginError?'<div class="notice err">'+esc(data.loginError)+'</div>':""
    return auth||buttons||child||services?'<div class="rac-tools">'+back+inside+auth+services+buttons+filterBox+'</div>'+error:""
  }
  function rowCommands(type,index) {
    if (type!==view || !snapshot.commands) return ""
    let extra=""
    if (!child && type==="profile") extra=button("child","Права",index)
    if (!child && type==="counter") extra=button("child","Значения",index)
    const rowOps=Object.entries(snapshot.commands).filter(([,v])=>v.row)
    if (!rowOps.length || canInspect()) return extra
    return extra+button("menu","Действия",index)
  }
  function canInspect() {
    return !child && ["service-setting","counter","limit","binary-data-storage"].includes(view)
  }
  async function menu(index) {
    const {row,type}=visible[index]
    const id=snapshot.ids[all.indexOf(row)]
    let detailRow=row,objectRevision
    if (canInspect()) {
      const expected=snapshot.revision,request=epoch
      openModal(tabs[type],'<p class="sub">Получаю свойства объекта…</p>')
      const generation=modalGeneration
      try {
        const d=await ask({...pageArgs(),context:snapshot.context,inspect:id})
        if (generation!==modalGeneration || request!==epoch || !modal.open) return
        if (d.revision!==expected || snapshot.revision!==expected) throw new Error("Список изменился. Обновите раздел.")
        detailRow=d.row
        objectRevision=d.object_revision
      } catch(e) {
        if (generation===modalGeneration && modal.open) openModal(tabs[type],'<p class="notice err">'+esc(e.message)+'</p>')
        return
      }
    }
    const title=row.alias||row.name||row["service-name"]||row["agent-host"]||id
    const cmds=Object.entries(snapshot.commands).filter(([,op])=>op.row).map(([k,op])=>
      button("manage",op.title,k,"rac-item"+(op.typed?" destructive":""))).join("")
    openModal("Действия · "+title,'<div id="rac-menu">'+cmds+'</div>'+properties(detailRow))
    $("#rac-menu").onclick=e=>{
      const el=e.target.closest("[data-rac]")
      if (el) management(el.dataset.key,index,detailRow,objectRevision)
    }
  }
  function loginPage() {
    const agent=view==="agent-admin"
    const key=agent?"agent":"ib"
    openModal(agent?"Администратор агента":"Администратор базы",
      '<form class="form" id="rac-access"><strong>'+esc(snapshot.parent)+'</strong><span>Реквизиты используются до выхода из этого раздела или смены объекта.</span>'+
      '<label>Пользователь<input autocomplete="off" name="'+key+'-user" maxlength="256"></label>'+
      '<label>Пароль<input autocomplete="new-password" type="password" name="'+key+'-pwd" maxlength="512"></label>'+
      '<div class="actions"><button type="submit" class="btn primary">Подключиться</button>'+
      (credentials?'<button type="button" class="btn" id="rac-forget">Забыть реквизиты</button>':"")+'</div></form>')
    const apply=value=>{
      credentials=value
      credentialContext=snapshot.context
      dirtyModal=false
      modal.close()
      refresh()
    }
    $("#rac-access").onsubmit=e=>{e.preventDefault();apply(Object.fromEntries(new FormData(e.target)))}
    if ($("#rac-forget")) $("#rac-forget").onclick=()=>apply(null)
  }
  function currentValue(row,k,spec) {
    const value=row[k]??row[k.replace(/[A-Z]/g,c=>"-"+c.toLowerCase())]??""
    if (typeof spec==="object" && spec.yes) return ({"1":"yes","0":"no"})[value]??value
    return value
  }
  function control(k,label,spec,initial,editing) {
    const req=!editing && (["name","ranges","period","utc"].includes(spec)||
      ["auth","dbms","group","filter-type","action","access","agent-port","counter"].includes(k))
    const attrs=' data-param="'+esc(k)+'"'+(req?' required':"")
    const blank=initial==="" || !Object.hasOwn(spec,initial)
    const options=typeof spec==="object"?(blank?option("",initial||(!req?"По умолчанию":"Выберите…"),""):"")+
      Object.entries(spec).map(([v,t])=>option(v,t,initial)).join(""):""
    const input=typeof spec==="object"?'<select'+attrs+'>'+options+'</select>':
      '<input'+attrs+' maxlength="'+(spec==="password"?"512":"2048")+'" value="'+esc(spec==="password"?"":initial)+'" '+
      (spec==="password"?'type="password" autocomplete="new-password"':spec==="utc"?'type="datetime-local" step="1"':
        ["number","port","inet-port"].includes(spec)?'inputmode="numeric" pattern="[0-9]+"':"")+'>'
    return '<label>'+esc(label)+(req?" *":"")+input+'</label>'
  }
  function management(op,index,detailRow,objectRevision) {
    const d=snapshot,spec=d.commands[op],entry=visible[index]
    const row=spec.row?detailRow:{}
    const target=spec.row?d.ids[all.indexOf(entry.row)]:""
    const title=row.alias||row.name||row["service-name"]||row["agent-host"]||target
    const keys=Object.keys(spec.fields)
    const inputs=keys.map(k=>{
      const [name,type]=spec.fields[k]
      return control(k,name,type,spec.defaults[k]??currentValue(row,k,type),op==="edit")
    }).join("")
    const hint=spec.warning?'<p>'+esc(spec.warning)+'</p>':""
    const path=[d.cluster.name||d.cluster.host,d.endpoint,child?d.children[child]:tabs[view],scope?d.parent:"",title].filter(Boolean)
    const phrase=spec.typed?'<label>Введите для подтверждения <strong id="rac-required"></strong>'+
      '<input name="phrase" autocomplete="off" required></label>':""
    const args=pageArgs(),ticket=epoch
    openModal(spec.title,'<form id="rac-form" class="form"><strong>'+esc(path.join(" · "))+'</strong>'+
      (target&&target!==title?'<small>'+esc(target)+'</small>':"")+
      (row["infobase-name"]?'<small>База · '+esc(row["infobase-name"])+'</small>':"")+
      (inputs?'<div class="rac-fields">'+inputs+'</div>':"")+hint+phrase+
      '<label class="rac-confirm"><input type="checkbox" name="confirm" required>Подтверждаю действие для выбранного объекта</label>'+
      '<div class="actions"><button type="button" class="btn" data-cmd="close">Отмена</button>'+
      '<button class="btn '+(spec.typed?"danger":"primary")+'" type="submit">'+esc(spec.title)+'</button></div>'+
      '<span role="status" id="rac-progress"></span></form>')
    const form=$("#rac-form"),error=$("#form-error")
    const inputsList=[...form.querySelectorAll("[data-param]")]
    const required=()=>title||form.querySelector('[data-param="name"]')?.value.trim()||d.parent
    function sync(e) {
      if (spec.typed) $("#rac-required").textContent=required()
      if (e && e.target.name!=="confirm") form.elements.confirm.checked=false
    }
    sync()
    form.oninput=sync
    form.onsubmit=async e=>{
      e.preventDefault()
      if (form.ariaBusy==="true") return
      const changes={}
      for (const input of inputsList) {
        const k=input.dataset.param
        let v=input.value
        if (input.type==="datetime-local" && v.length===16) v+=":00"
        if (op==="edit"?currentValue(row,k,spec.fields[k][1])!==v:v!=="") changes[k]=v
      }
      const phrase=form.elements.phrase?.value||""
      if (spec.typed && phrase!==required()) {
        error.textContent="Проверьте имя для подтверждения."
        error.hidden=false
        error.focus()
        return
      }
      const payload={...args,action:"manage",operation:op,target,context:d.context,
        revision:d.revision,object_revision:objectRevision,confirm:form.elements.confirm.checked,phrase,changes}
      form.ariaBusy="true"
      form.querySelectorAll("input,select,button").forEach(i=>i.disabled=true)
      error.hidden=true
      $("#rac-progress").textContent="Выполняется команда RAC. Закрытие окна не отменит операцию. Результат появится в журнале команд."
      try {
        const answer=await ask(payload)
        if (form.isConnected) { dirtyModal=false;modal.close() }
        if (epoch===ticket) {
          get("#rac-feedback").textContent=answer.message
          refresh()
        }
      } catch(ex) {
        if (form.isConnected) {
          form.querySelectorAll("input,select,button").forEach(i=>i.disabled=false)
          form.elements.confirm.checked=false
          form.ariaBusy="false"
          $("#rac-progress").textContent=""
          error.hidden=false
          error.textContent=ex.message+" Проверьте журнал команд перед повтором."
          error.focus()
        } else if (epoch===ticket) get("#rac-feedback").textContent=ex.message
      }
    }
  }
  function listing(auto) {
    const d=snapshot
    all=decorate(d.rows,view,d)
    const controls=d.options?'<select id="rac-scope" aria-label="Объект">'+d.options.map(r=>
      option(r.server||r.infobase,r.name||r["agent-host"]||r.infobase,scope)).join("")+'</select>':""
    const rule=view==="rule" && scope
    const tools=pageControls(d)
    if (!auto || !get("#rac-list") || controls!==get("#rac-parent").dataset.markup || tools!==get("#rac-list").dataset.tools) {
      get("#rac-body").innerHTML='<section class="panel"><div class="rac-line"><h2>'+tabs[view]+'</h2>'+
        '<div id="rac-parent" data-markup="'+esc(controls)+'">'+controls+'</div>'+
        (rule?button("insert","Добавить","","btn")+button("apply","Применить требования","","btn"):"")+
        '<input id="rac-search" type="search" placeholder="Поиск по таблице" aria-label="Поиск по таблице" value="'+esc(query)+'">'+
        '<span id="rac-limit"></span></div>'+tools+'<div id="rac-list"></div></section>'
      get("#rac-list").dataset.tools=tools
      if (get("#rac-object")) get("#rac-object").onsubmit=e=>{
        e.preventDefault()
        objectFilter=e.target.elements.filter.value
        offset=0
        refresh()
      }
      get("#rac-search").oninput=e=>{query=e.target.value;offset=0;draw()}
    }
    draw()
  }
  function draw() {
    const {key,id,title}=filter
    get("#rac-limit").innerHTML=key?button("reset",title+" ×"):""
    const words=query.trim().toLowerCase().split(/\s+/).filter(Boolean)
    const filtered=all.filter(row=>{
      if (key && row[key]!==id) return false
      if (!words.length) return true
      const text=Object.entries(row).map(([k,v])=>v+" "+show(k,v)).join(" ").toLowerCase()
      return words.every(w=>text.includes(w))
    })
    if (sort) filtered.sort((a,b)=>collator.compare(a[sort]??"",b[sort]??"")*(reverse?-1:1))
    const keys=columns[view]?.split(" ")||[...new Set(all.flatMap(Object.keys))].slice(0,7)
    const list=get("#rac-list"),scroll=list.querySelector(".rac-scroll")
    const x=scroll?.scrollLeft||0,y=scroll?.scrollTop||0
    const n=filtered.length
    offset=Math.min(offset,Math.max(0,Math.floor((n-1)/100)*100))
    const part=filtered.slice(offset,offset+100)
    visible=[]
    list.innerHTML=grid(view,part,keys)+'<div class="rac-foot">'+(n? (offset+1)+"–"+(offset+part.length)+" из "+n:"Записей нет")+
      (offset?button("prev","Назад"):"")+(offset+100<n?button("next","Далее"):"")+'</div>'
    visible=part.map(row=>({row,type:view}))
    get(".rac-scroll")?.scrollTo(x,y)
  }
  function properties(row,fields={}) {
    return '<dl class="rac-props">'+Object.entries(row).map(([k,v])=>{
      const [name,spec]=fields[k]||[label(k)]
      const value=typeof spec==="object"?spec[normal(k,v)]:""
      return '<dt title="'+esc(k)+'">'+esc(name)+'</dt><dd>'+esc(value||show(k,v))+'</dd>'
    }).join("")+'</dl>'
  }
  function click(event) {
    const el=event.target.closest("[data-rac]")
    if (!el) return
    const {rac:cmd,key}=el.dataset
    const {row,type}=visible[Number(key)]||{}
    if (loading && ["menu","detail","manage","insert","apply","cluster"].includes(cmd)) return
    switch (cmd) {
      case "manage": management(key); break
      case "menu": menu(Number(key)); break
      case "credentials": loginPage(); break
      case "child": go(view,{},snapshot.ids[all.indexOf(row)],Object.keys(snapshot.children)[0]); break
      case "parent": go(view,{},view==="service-setting"?scope:""); break
      case "transfer": go(view,{},scope,"transfer"); break
      case "reload": refresh(); break
      case "tab": go(key); break
      case "cluster": detail("cluster",snapshot.cluster); break
      case "sort": reverse=sort===key?!reverse:false;sort=key;offset=0;draw();break
      case "next": offset+=100;draw();break
      case "prev": offset-=100;draw();break
      case "reset": filter={};offset=0;draw();break
      case "rules": go("rule",{},row.server);break
      case "settings": go("service-setting",{},row.server);break
      case "sessions": case "connections":
        go(cmd==="sessions"?"session":"connection",{key:type,id:row[type],title:row.name||"PID "+row.pid});break
      case "locks": go("lock",{key:"session",id:row.session,title:"Сеанс "+row["session-id"]});break
      case "detail": if (canInspect()) menu(Number(key)); else detail(type,row);break
      case "insert": editor("add-rule","rule",scope,{...snapshot,row:{}});break
      case "apply": detail("cluster",snapshot.cluster,"apply-rules");break
    }
  }
  function caption(kind,row) {
    return [row.name,row["session-id"] && "№ "+row["session-id"],row["user-name"],row.host,
      row.pid && "PID "+row.pid,row["conn-id"] && "№ "+row["conn-id"],row["object-type"],row["infobase-name"]]
      .filter(Boolean).join(" · ") || label(kind)
  }
  async function detail(kind,item,operation,login={}) {
    if (!details.has(kind)) {
      openModal(tabs[kind],properties(item))
      return
    }
    const target=item[kind], ticket=epoch
    openModal(label(kind),'<p class="sub">Получаю данные из RAS…</p>')
    const generation=modalGeneration
    try {
      const data=await ask({...login,view:"detail",kind,target,scope,context:snapshot.context})
      if (!modal.open || generation!==modalGeneration || ticket!==epoch) return
      if (operation) return editor(operation,kind,target,data)
      const row=data.row
      data.login=login
      let cmds=({session:["interrupt","terminate"],connection:["disconnect"],process:["turn-off"],
        cluster:["edit"],server:["edit"],infobase:["edit"],rule:["edit","remove-rule"]})[kind]||[]
      if (kind==="process" && (row["turned-on"]??row["is-enable"])==="no") cmds=[]
      openModal(label(kind)+" · "+caption(kind,row),'<div id="rac-commands" class="actions">'+cmds.map(cmd=>
        button(cmd,cmd==="edit"?"Изменить параметры":actions[cmd][0],"",cmd==="edit"?"btn primary":"btn danger")
      ).join("")+(kind==="infobase"?button("login","Войти как…"):"")+'</div>'+properties(row,data.fields))
      $("#rac-commands").onclick=e=>{
        const cmd=e.target.closest("[data-rac]")?.dataset.rac
        if (cmd==="login") return loginForm(item)
        if (cmd) editor(cmd,kind,target,data)
      }
    } catch(e) {
      if (generation!==modalGeneration || !modal.open || ticket!==epoch) return
      if (kind==="infobase") return loginForm(item,e.message)
      openModal(label(kind),'<div class="notice err">'+esc(e.message)+'</div>')
    }
  }
  function loginForm(item,message="") {
    openModal("Параметры базы · "+item.name,(message?'<p class="notice err">'+esc(message)+'</p>':"")+
      '<form class="form" id="rac-login"><p>Если нужны права администратора базы, укажите его реквизиты для этой карточки. Диспетчер не сохранит пароль.</p>'+
      '<label>Пользователь базы<input name="ib_user" autocomplete="off" required maxlength="256"></label>'+
      '<label>Пароль<input type="password" name="ib_password" autocomplete="new-password" maxlength="512"></label>'+
      '<div class="actions"><button type="submit" class="btn primary">Открыть параметры</button></div></form>')
    $("#rac-login").onsubmit=e=>{
      e.preventDefault()
      detail("infobase",item,null,Object.fromEntries(new FormData(e.target)))
    }
  }
  function normal(k,v="") {
    if (["denied-from","denied-to"].includes(k)) return !v||v.startsWith("0001-")?"":v.slice(0,19).replace(" ","T")
    if (["disable-local-speech-to-text","allow-access-right-audit-events-recording","kill-problem-processes","kill-by-memory-with-dump","reserve-working-processes"].includes(k))
      return ({"1":"yes","0":"no"})[v]??v
    return v??""
  }
  function field(key,[name,spec],value) {
    const attrs=' data-field="'+esc(key)+'"'
    const input=typeof spec==="object"?'<select'+attrs+'>'+
      (Object.hasOwn(spec,value)?"":option(value,value||"Выберите…",value))+
      Object.entries(spec).map(([v,t])=>option(v,t,value)).join("")+'</select>':
      '<input'+attrs+' value="'+esc(value)+'" maxlength="512" '+(spec==="date"?'type="datetime-local" step="1"':
        spec==="int"||spec==="bytes"?'inputmode="numeric" pattern="[0-9]+" required':spec==="name"?'required':"")+'>'
    return '<label>'+esc(name)+input+'</label>'
  }
  function editor(action,kind,target,d) {
    const add=action==="add-rule",edit=action==="edit"
    const [title,warning]=actions[edit?"edit-"+kind:action]
    const before=add?{position:String(d.rows.length),"rule-type":"auto",priority:"0"}:d.row
    const worker=d.options?.find(s=>s.server===scope) || snapshot.options?.find(s=>s.server===scope)
    let formHtml=""
    if (edit||add) {
      formHtml=Object.entries(d.fields).filter(([k])=>add||k in before||["denied-message","denied-from","denied-to","security-profile-name","safe-mode-security-profile-name"].includes(k) && kind==="infobase")
        .map(([k,s])=>field(k,s,normal(k,before[k]))).join("")
      if (kind==="cluster") formHtml+='<details class="rac-agent"><summary>Администратор агента, если требуется</summary>'+
        '<label>Пользователь<input name="agent_user" autocomplete="off"></label>'+
        '<label>Пароль для этой команды<input name="agent_password" type="password" autocomplete="new-password"></label></details>'
    }
    if (["interrupt","terminate"].includes(action)) formHtml='<label>Сообщение пользователю<input name="message" maxlength="512"></label>'
    if (action==="apply-rules") formHtml='<label>Режим<select name="mode"><option value="partial">Частичное</option>'+
      '<option value="full">Полное</option></select></label>'
    const context=[d.cluster.name||d.cluster.host,d.endpoint,worker?.name,!add&&kind!=="cluster"&&caption(kind,d.row)].filter(Boolean)
    openModal(title,'<form id="rac-form" class="form"><strong>'+esc(context.join(" · "))+'</strong><small>'+esc(target)+
      '</small><div class="rac-fields">'+formHtml+'</div><p>'+esc(warning)+'</p>'+
      '<label class="rac-confirm"><input type="checkbox" name="confirm" required>Подтверждаю действие для выбранного объекта</label>'+
      '<div class="actions"><button type="button" class="btn" data-cmd="close">Отмена</button><button type="submit" class="btn '+
      (edit||add?"primary":"danger")+'">'+esc(edit?"Сохранить":title)+'</button></div></form>')
    const form=$("#rac-form"), error=$("#form-error")
    form.oninput=e=>{if (e.target.name!=="confirm") form.elements.confirm.checked=false}
    form.onsubmit=async e=>{
      e.preventDefault()
      if (form.ariaBusy==="true") return
      const changes={}
      for (const input of form.querySelectorAll("[data-field]")) {
        const key=input.dataset.field
        let v=input.value
        if (input.type==="datetime-local" && v.length===16) v+=":00"
        if (add?v!=="":normal(key,before[key])!==v) changes[key]=v
      }
      const payload={...d.login,...Object.fromEntries(new FormData(form)),kind,action,target,scope,changes,
        context:d.context,revision:d.revision,confirm:form.elements.confirm.checked}
      const ticket=epoch
      form.ariaBusy="true"
      form.querySelectorAll("input,select,button").forEach(i=>i.disabled=true)
      error.hidden=true
      try {
        const answer=await ask(payload)
        if (form.isConnected) { dirtyModal=false;modal.close() }
        if (epoch===ticket) {
          get("#rac-feedback").textContent=answer.message
          refresh()
        }
      } catch(ex) {
        if (form.isConnected) {
          form.querySelectorAll("input,select,button").forEach(i=>i.disabled=false)
          form.elements.confirm.checked=false
          form.ariaBusy="false"
          error.hidden=false
          error.textContent=ex.message
          error.focus()
        } else if (epoch===ticket) get("#rac-feedback").textContent=ex.message
      }
    }
  }
  return {mount,leave}
})()
