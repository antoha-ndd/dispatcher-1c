"use strict"

const debugTools=(()=>{
  const button=(key,title,style="")=>`<button class="btn ${style}" type="button" data-dbg="${key}">${esc(title)}</button>`
  const option=(value,title)=>`<option value="${esc(value)}">${esc(title)}</option>`
  const rpc=(op,args={},base)=>api("/api/debug",{name:"debug_"+op,connection:base?.connection,
    arguments:base?{base_id:base.id,...args}:args})
  const types={ManagedClient:"Тонкий клиент",Client:"Толстый клиент",WebClient:"Веб-клиент",
    Server:"Сервер",ServerEmulation:"Файловый сервер",ComConnector:"COM",Job:"Фоновое задание",
    JobFileMode:"Задание файловой базы",HttpService:"HTTP-сервис",WebService:"Веб-сервис",OData:"OData"}

  async function services(el){
    el.innerHTML=`<section class="panel form dbg"><h2>Сервер отладки</h2>
      <div class="actions"><label>Служба агента 1С<select name="service"></select></label>
      ${button("refresh","Обновить")}</div><div role="status">Чтение служб…</div>
      <div data-mode></div><h3>Сеансы отладки Диспетчера</h3><div data-running></div>
      <h3>Открыть отладчик базы</h3><div class="actions"><label>База<select name="database">
      ${state.bases.filter(b=>["file","server"].includes(b.kind)).map(b=>option(b.id,b.name)).join("")}</select></label>
      ${button("open","Открыть")}</div></section>`
    const service=$("[name=service]",el), status=$("[role=status]",el), mode=$("[data-mode]",el)
    async function refresh(change=false){
      if(el.inert)return
      el.inert=true
      try{
        const name=service.value
        if(change){
          const enabled=mode.dataset.next==="true"
          if(!confirm((enabled?"Включить":"Отключить")+" HTTP-отладку и перезапустить службу «"+name+"»? Это прервёт работу всех баз службы."))return
          status.textContent="Перезапуск службы…"
          await rpc("server_mode",{service:name,enabled,restart:true,confirm:true})
        }
        mode.replaceChildren()
        const data=await rpc("services")
        $("[data-running]",el).innerHTML=data.sessions.map(s=>`<p>${esc(s.base)} · ${esc(s.host)}:${s.port} · На паузе ${s.stopped}</p>`).join("")||"Нет активных сеансов"
        service.innerHTML=data.items.map(s=>option(s.name,s.display_name)).join("")
        if(data.items.some(s=>s.name===name)) service.value=name
        if(!service.value){status.textContent="На этом компьютере нет служб агента 1С.";return}
        const info=await rpc("server_status",{service:service.value})
        status.textContent=[info.state,info.enabled?"HTTP включён":"HTTP отключён","Порт "+info.port,
          info.reachable?"Сервер отвечает":"Сервер не отвечает"].join(" · ")
        mode.dataset.next=String(!info.enabled)
        mode.innerHTML=button("mode",info.enabled?"Отключить и перезапустить службу":"Включить и перезапустить службу","danger")
      }catch(e){status.textContent=e.message}
      finally{el.inert=false}
    }
    service.onchange=()=>refresh()
    el.onclick=e=>{
      const k=e.target.closest("[data-dbg]")?.dataset.dbg
      if(k==="open"){
        const b=idOf(state.bases,$("[name=database]",el).value)
        if(b)open(b)
      }else if(k)refresh(k==="mode")
    }
    await refresh()
  }

  function open(base){
    openModal("Отладка · "+base.name,`<div class="dbg form">
      <div class="dbg-line"><strong>${esc(base.connection)}</strong><span data-health></span></div>
      <div role="alert" class="form-error" hidden></div>
      <div data-config></div>
      <div class="actions" data-top></div><div role="status" data-state>Проверка состояния…</div>
      <div class="form" data-work hidden>
        <details data-targets><summary>Предметы отладки и автоподключение</summary>
          <div class="actions">${button("targets","Обновить список")}<select aria-label="Предмет отладки" name="target"></select>
          ${button("attach","Подключить")}${button("detach","Отключить")}</div>
          <div class="dbg-types">${Object.entries(types).map(([id,t])=>`<label><input type="checkbox" value="${id}">${t}</label>`).join("")}</div>
          ${button("auto_attach","Применить автоподключение")}
        </details>
        <div class="actions dbg-toolbar">
          <select name="thread" aria-label="Остановленный поток"></select>
          ${button("continue","Продолжить · F5","primary")}${button("step_over","Шаг · F10")}
          ${button("step_into","Войти · F11")}${button("step_out","Выйти · Shift+F11")}${button("pause","Пауза")}
          ${button("snapshot","Снимок")}
        </div>
        <div class="dbg-grid"><div class="form">
          <div class="actions"><input name="search" aria-label="Поиск модуля" type="search" placeholder="Имя модуля…">
          ${button("modules","Найти")}<small data-count></small></div>
          <select name="path" aria-label="Модуль"></select>
          <div class="dbg-code" tabindex="0" aria-label="Исходный код"></div>
          <div class="actions"><label>Строка<input name="line" type="number" value="1" min="1"></label>
          ${button("source","Перейти")}<label>Условие<input name="condition" autocomplete="off" placeholder="Выражение 1С…"></label>
          ${button("point","Поставить точку")}</div>
          <details><summary>Сценарий проверки</summary><p>На свободном сеансе откроется клиент. В режиме службы запустите действие самостоятельно. На выбранной строке Диспетчер сверит значение переменной и продолжит выполнение.</p>
          <div class="actions"><label>Переменная<input name="variable"></label><label>Ожидаемое значение<input name="expected"></label>${button("scenario","Запустить проверку")}</div>
          <p data-check></p></details>
        </div><div class="form dbg-inspect">
          <h3>Стек вызовов</h3><div data-stack></div>
          <h3>Переменные</h3><div data-vars></div>
          <div class="actions"><input name="expression" aria-label="Выражение 1С" autocomplete="off" placeholder="Выражение 1С…">${button("evaluate","Вычислить")}</div>
          <output data-result></output>
          <h3>Точки останова</h3><div data-points></div>
          <div class="actions">${button("clear","Удалить все")}<input name="filter" aria-label="Текст ошибки" placeholder="Текст ошибки…">${button("errors","Останов по ошибке")}</div>
          <div data-shots></div>
        </div></div>
      </div></div>`)
    const root=$(".dbg",modal), get=q=>$(q,root), field=n=>get('[name="'+n+'"]')
    let session="",serviceMode=false,busy=false,thread=0,frame,previous="",points=[],errStop=false,selected,shot,paused=false
    const call=(op,args={},scoped=true)=>rpc(op,{...(scoped?{session_id:session}:{}),...args},base)
    const write=(op,args={})=>call(op,{confirm:true,...args})
    const status=t=>get("[data-state]").textContent=t
    const trouble=t=>{const el=get("[role=alert]");el.textContent=t;el.hidden=!t}
    const selection=()=>({thread_id:thread,...(frame!=null?{frame_id:frame}:{})})
    const position=()=>({path:field("path").value,line:+field("line").value})
    function config(c){
      get("[data-config]").innerHTML=`<details ${c.enabled?"":"open"}><summary>Доступ к тестовой базе · ${c.enabled?"разрешён":"закрыт"}</summary>
        <form class="form">
        <label class="risk-check neutral"><input name="enabled" type="checkbox" ${c.enabled?"checked":""}>Разрешаю отладку этой тестовой базы</label>
        <div class="formcols"><label>Пользователь 1С<input name="user" value="${esc(c.user)}" placeholder="Все пользователи" autocomplete="off"></label>
        <label>Максимальная пауза, с<input name="pauseTime" type="number" min="5" max="180" required value="${c.pause}"></label>
        <label ${base.kind==="file"?"hidden":""}>Порт отладки<input name="port" type="number" required min="1" max="65535" value="${c.port}"></label>
        <label>Параметр запуска /C<input name="parameter" value="${esc(c.parameter)}"></label></div>
        <label class="risk-check neutral"><input name="external" type="checkbox" ${c.external?"checked":""}>Подключить внешние обработки из debug-external/${esc(base.id)}</label>
        <div><button type="submit" class="btn">Сохранить настройки</button></div></form></details>`
    }
    async function init(){
      const c=await call("profile",{},false), s=await call("diagnose",{},false)
      session=s.session_id||""
      serviceMode=s.service_mode
      get("[data-health]").textContent=[s.platform||"Платформа не выбрана",s.adapter?"Адаптер установлен":"Нет адаптера",
        s.reachable==null?"":s.reachable?"Сервер доступен":"Сервер недоступен"].filter(Boolean).join(" · ")
      get("[data-work]").hidden=!!(!session)
      get("[data-config]").hidden=s.busy
      config(c)
      get("[data-top]").innerHTML=session?(serviceMode?"Откройте клиент 1С на рабочем столе":button("client","Запустить клиент"))+button("stop","Завершить отладку","danger"):
        button("init","Проверить подключение")+(s.enabled&&!s.busy&&s.adapter?button("start","Начать отладку","primary"):"")
      if(!session){status(s.busy?"База занята другим сеансом или готовится к отладке.":s.enabled?"При запуске Диспетчер проверит и выгрузит конфигурацию.":"Отладка отключена. Разрешайте её только на тестовых базах.");return}
      root.querySelectorAll(".dbg-types input").forEach(x=>x.checked=s.auto.includes(x.value))
      get("[data-targets]").open=!s.auto.length
      await targets()
      await listPoints()
      await modules()
      await update(s,true)
    }
    async function targets(){
      const d=await call("targets")
      field("target").innerHTML=d.items.map(i=>option(i.id,[i.type,i.user,"№ "+i.seance,i.threadId?"подключён":""].filter(Boolean).join(" · "))).join("")||option("","Нет доступных предметов")
    }
    async function modules(){
      const search=field("search").value
      const data=await call("modules",search?{search}:{})
      field("path").innerHTML=data.items.map(p=>option(p,p)).join("")
      get("[data-count]").textContent=data.items.length+" из "+data.total
      if(data.items.length)showCode(await call("source",{path:data.items[0]}))
      else get(".dbg-code").textContent="Совпадений нет"
    }
    function showCode(s){
      if(!s)return
      if(!Array.from(field("path").options).some(x=>x.value===s.path))field("path").add(new Option(s.path,s.path))
      field("path").value=s.path
      field("line").value=s.line
      const pane=get(".dbg-code")
      pane.innerHTML=s.lines.map((v,i)=>{
        const n=s.start+i, hit=points.some(p=>p.path===s.path&&p.line===n)
        return `<div class="${n===s.line?"is-current":""}"><button type="button" data-line="${n}" aria-pressed="${hit}" aria-label="Точка на строке ${n}">${n}</button><code>${esc(v)}</code></div>`
      }).join("")
      labelPoint()
      pane.scrollTop=Math.max(0,(s.line-s.start-5)*25)
    }
    async function listPoints(){
      points=(await call("breakpoint_list")).items
      get("[data-points]").innerHTML=points.map((p,i)=>button("goto"+i,p.path+" · "+p.line+(p.conditional?" · условие":""))).join("")||"Нет точек"
    }
    function variables(d){
      selected=d
      get("[data-vars]").innerHTML=(d.offset?"":button("locals","Локальные"))+d.variables.map((v,i)=>
        `<div class="dbg-var"><strong>${esc(v.name)}</strong><span>${esc(v.value)}</span>
        ${v.reference?button("expand"+i,"Раскрыть"):""}${button("edit"+i,"Изменить")}</div>`).join("")+
        (d.offset+100<d.total?button("more","Далее"):"")
    }
    async function inspect(){
      const d=await call("snapshot",selection())
      frame=d.frame.frame_id
      get("[data-stack]").innerHTML=d.frames.map(f=>button("frame"+f.frame_id,f.name,f.frame_id===frame?"primary":"")).join("")
      variables(d)
      showCode(d.source)
      if(d.exception)get("[data-result]").textContent=d.exception
      shot=d
    }
    async function update(s,force=false){
      if(s.session_id!==session){session="";return init()}
      paused=!!s.stops.length
      errStop=s.break_on_error
      get('[data-dbg="errors"]').textContent=errStop?"Отключить останов":"Останов по ошибке"
      if(!s.stops.some(x=>x.thread_id===thread))thread=s.stops[0]?.thread_id||0
      const current=s.stops.find(x=>x.thread_id===thread)
      status(s.host+":"+s.port+" · "+(paused?"Поток "+thread+" на паузе · продолжение через "+current.remaining+" с":"Ожидание остановки")+" · Закрытие окна оставляет сеанс активным")
      if(previous===String(thread)&&!force)return
      previous=String(thread)
      field("thread").innerHTML=s.stops.map(x=>option(x.thread_id,"Поток "+x.thread_id)).join("")||option("","Нет остановок")
      field("thread").value=thread||""
      root.querySelectorAll(".dbg-toolbar button").forEach(b=>b.disabled=b.dataset.dbg==="pause"?paused:!paused)
      get('[data-dbg="evaluate"]').disabled=!paused
      frame=null
      if(paused)await inspect()
      else{
        get("[data-stack]").textContent="Выполнение не приостановлено"
        get("[data-vars]").textContent="Доступны при остановке"
        get("[data-result]").textContent=""
      }
    }

    async function run(op){
      if(busy||!root.isConnected)return
      busy=true
      const poll=op==="poll"
      if(!poll){trouble("");root.setAttribute("aria-busy","true");root.inert=true}
      try{
        if(op==="init")return await init()
        if(op==="save"){
          const settings={enabled:field("enabled").checked,user:field("user").value.trim(),
            port:+field("port").value,pause:+field("pauseTime").value,external:field("external").checked,
            parameter:field("parameter").value.trim()}
          if(settings.enabled&&!confirm("Разрешить отладку и приостановку выполнения в тестовой базе «"+base.name+"»?"))return
          await call("save",{settings,confirm:true},false)
          return await init()
        }
        if(op==="start"||op==="stop"){
          if(op==="start"){
            status("Проверка конфигурации и подготовка исходных файлов…")
            await call("start",{confirm:true},false)
          }else await write("stop")
          return await init()
        }
        if(op==="poll"||op==="thread")return await update(await call("status",{},false),!poll)
        if(op==="modules")return await modules()
        if(op==="targets")return await targets()
        if(["attach","detach"].includes(op)){
          await write(op,{target_id:field("target").value})
          return await targets()
        }
        if(op==="auto_attach"){
          await write(op,{types:Array.from(root.querySelectorAll(".dbg-types input:checked"),x=>x.value)})
          get("[data-targets]").open=false
        }
        if(op==="client")await write("client")
        if(op==="source")return showCode(await call("source",position()))
        if(op.startsWith("goto")){
          const {path,line}=points[+op.slice(4)]
          return showCode(await call("source",{path,line}))
        }
        if(op==="point"||op==="clear"){
          const pos=position(),condition=field("condition").value
          if(op==="clear")await write("breakpoint_clear")
          else if(points.some(p=>p.path===pos.path&&p.line===pos.line))await write("breakpoint_remove",pos)
          else{
            if(condition&&!confirm("Вычисление условия может изменить данные. Установить точку?"))return
            await write("breakpoint_set",{...pos,...(condition?{condition}:{})})
          }
          await listPoints()
          if(pos.path)showCode(await call("source",pos))
        }
        if(op==="errors"){
          const text=field("filter").value
          await write("break_on_error",{enabled:!errStop,...(text?{text}:{})})
        }
        if(op==="pause")await write(op)
        if(["step_into","step_over","step_out","continue"].includes(op))await write(op,{thread_id:thread})
        if(op.startsWith("frame"))frame=+op.slice(5)
        if(op==="evaluate"){
          if(!confirm("Выражение может изменить данные базы. Вычислить?"))return
          const data=await write(op,{...selection(),expression:field("expression").value})
          get("[data-result]").textContent=data.result
          if(data.variablesReference)variables(await call("expand",{reference:data.variablesReference}))
        }
        if(op==="more")variables(await call("expand",{reference:selected.reference,offset:selected.offset+100}))
        if(op.startsWith("expand"))variables(await call("expand",{reference:selected.variables[+op.slice(6)].reference}))
        if(op.startsWith("edit")){
          const item=selected.variables[+op.slice(4)]
          const value=prompt("Новое значение «"+item.name+"» в виде выражения 1С",item.value)
          if(!value||!confirm("Присвоить результат выражения? Это может изменить данные."))return
          await write("set_variable",{name:item.name,reference:selected.reference,value})
        }
        if(op==="scenario"){
          if(!confirm(serviceMode?"Ждать запуск извне и проверить значение?":"Запустить тестовый клиент и проверить значение? Прикладной код может изменить базу."))return
          get("[data-check]").textContent="Ожидание точки…"
          const d=await write("scenario",{...position(),wait_only:serviceMode,variable:field("variable").value,expected:field("expected").value,timeout:25})
          get("[data-check]").textContent=d.matched?"Значение совпало":d.reason==="timeout"?"Точка не достигнута":"Значение не совпало"
          if(d.snapshot)saveShot(d.snapshot)
        }
        if(op==="snapshot"){await inspect();saveShot(shot)}
        if(op==="locals"||op.startsWith("frame")||op.startsWith("edit"))return await inspect()
        await update(await call("status",{},false),op.startsWith("step")||op==="continue")
      }catch(e){trouble(e.message);if(op==="start")status("Проверьте состояние перед повторным запуском.")}
      finally{busy=false;root.inert=false;root.removeAttribute("aria-busy")}
    }
    function saveShot(d){
      const box=document.createElement("details")
      box.innerHTML="<summary>Снимок · "+esc(d.frame.name)+"</summary><pre></pre>"
      $("pre",box).textContent=JSON.stringify(d,null,2)
      get("[data-shots]").prepend(box)
    }
    root.onsubmit=e=>{e.preventDefault();run("save")}
    root.onchange=e=>{
      if(e.target.name==="path"){field("line").value=1;run("source")}
      if(e.target.name==="thread"){thread=+e.target.value;run("thread")}
      if(e.target.name==="line")labelPoint()
    }
    function labelPoint(){
      const a=position()
      get('[data-dbg="point"]').textContent=points.some(p=>p.path===a.path&&p.line===a.line)?"Снять точку":"Поставить точку"
    }
    root.onclick=e=>{
      const b=e.target.closest("button")
      if(!b)return
      if(busy)return
      if(b.dataset.line){field("line").value=b.dataset.line;run("point").then(labelPoint)}
      if(b.dataset.dbg)run(b.dataset.dbg).then(labelPoint)
    }
    root.onkeydown=e=>{
      const op={F5:"continue",F10:"step_over",F11:e.shiftKey?"step_out":"step_into"}[e.key]
      if(op&&paused){e.preventDefault();run(op)}
      if(e.key==="Enter"&&e.target===field("search")){e.preventDefault();run("modules")}
    }
    const timer=setInterval(()=>{
      if(!root.isConnected||!modal.open){clearInterval(timer);return}
      if(session&&!document.hidden&&!busy&&!root.matches(":active"))run("poll")
    },1500)
    run("init")
  }
  return {open,services}
})()
