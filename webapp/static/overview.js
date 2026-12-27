"use strict"

// The selected Dispatcher owns every command. Additional nodes contribute
// observations only. Their information is discarded on leaving the view.
const overviewTools=(()=>{
  let root,timer,epoch=0
  const e=val=>val==null||val===""?"—":esc(val)
  const button=(action,label,key="",style="rac-link")=>'<button type="button" class="'+style+'" data-ov="'+action+'" data-val="'+esc(key)+'">'+esc(label)+'</button>'
  const link=(href,text)=>'<a class="rac-link" href="'+esc(href)+'">'+esc(text)+'</a>'
  const secondary=t=>'<small class="sub">'+esc(t)+'</small>'
  const flag=(text,tone="")=>'<span class="ov-flag '+tone+'">'+esc(text)+'</span>'
  const wait=r=>Number(r["blocked-by-dbms"])>0 || Number(r["blocked-by-ls"])>0
  const designer=r=>r["app-id"]==="Designer"
  const background=r=>/BackgroundJob/i.test(r["app-id"])
  const status=r=>r.latest?.ok===0?"Не прошла проверку":!r.latest?"Нет копий":
    r.attempt?.status==="error" || r.attempt?.status==="interrupted"?"Ошибка копирования":
    r.latest.delivery==="error"?"Ошибка доставки":r.latest.age==null?"Дата неизвестна":r.latest.age>r.hours?"Просрочена":
    !r.scheduled?"Без расписания":"В срок"
  const filters={
    session:[["Конфигуратор",designer],["Фоновые",background],["С блокировками",wait],
      ["Спящие",r=>["yes","1","true","on"].includes(r.hibernate)],["Вызов от 60 с",r=>Number(r["duration-current"])>=60000]],
    coverage:[["Требуют внимания",r=>status(r)!=="В срок"],["Без копий",r=>!r.latest],
      ["Просрочены",r=>r.latest?.age>r.hours],["Без расписания",r=>!r.scheduled],
      ["Ошибки доставки",r=>r.latest?.delivery==="error"],["Не проверены повторно",r=>r.latest && !r.latest.checked]],
    history:[["Проверены",r=>r.ok===1],["Ошибка проверки",r=>r.ok===0],["Без проверки",r=>r.ok==null]],
    bases:[["Без карточки",r=>!r.card],["С сеансами",r=>r.sessions>0],["Вход запрещён",r=>r["sessions-deny"]==="on"]],
    licenses:[["Клиентские",r=>r.owner==="session"],["Серверные",r=>r.owner==="process"],
      ["HASP",r=>/hasp/i.test(r["license-type"]+" "+r.label)]],
    windows:[["Процессы",r=>r.kind==="process"],["Службы",r=>r.kind==="service"],["Без службы",r=>r.kind==="component"],["Ключи и файлы",r=>["hasp","file"].includes(r.kind)]]
  }
  function leave(){
    if(typeof clusterDashboard!=="undefined") clusterDashboard.leave()
    ++epoch
    clearInterval(timer)
    root=null
  }

  function form(title,body,submit,handler,danger=false){
    openModal(title,'<form id="ov-dialog" class="form">'+body+'<div class="form-actions"><button type="submit" class="btn '+(danger?"danger":"primary")+'">'+esc(submit)+'</button></div></form>')
    const form=$("#ov-dialog")
    form.onsubmit=async ev=>{
      ev.preventDefault()
      if(!form.reportValidity() || form.querySelector("button").disabled) return
      form.querySelector("button").disabled=true
      const gen=modalGeneration
      try{
        const message=await handler(Object.fromEntries(new FormData(form)))
        if(modalGeneration===gen && modal.open) modal.close()
        if(message) showNotice(message)
      }catch(err){
        if(!form.isConnected) return showNotice(err.message,true)
        const box=$("#form-error",modal)
        box.hidden=false
        box.textContent=err.message
        form.querySelector("button").disabled=false
      }
    }
  }

  function mount(el,pageName){
    if(el===root) return
    leave()
    root=el
    const backups=pageName==="backups", url=new URLSearchParams(location.hash.split("?")[1])
    const tabs=backups?{coverage:"По базам",history:"История и проверка"}:
      {session:"Сеансы",...(typeof clusterDashboard!=="undefined"?{watch:"Дежурный экран"}:{}),process:"Процессы",licenses:"Лицензии",bases:"Базы кластера",
       ...(panelAccounts.can("windows")?{windows:"Службы и процессы Windows"}:{})}
    const tab=Object.hasOwn(tabs,url.get("tab"))?url.get("tab"):Object.keys(tabs)[0]
    if(tab==="watch"){
      el.onclick=el.onchange=el.oninput=null
      return clusterDashboard.mount(el,url,tabs)
    }
    const fleet=!backups && tab!=="windows"
    const local=()=>el===root && el.isConnected
    const get=selector=>el.querySelector(selector)
    const sourcePath=r=>r.prefix+"/#cluster?server="+encodeURIComponent(r.server)
    const scope=(r)=>link(sourcePath(r),r.profile)+secondary(r.node+" · "+r.version)
    let query=url.get("q")||"", filter="", rows=[], info=[], selected=new Map(), busy=false, offset=0
    let report=null,order="",reverse=false
    const refreshLabel=button("reload","Обновить","","btn primary")
    const jump=backups?(panelAccounts.can("schedules")?'<a class="btn" href="#schedules">Расписание</a>':""):
      '<a class="btn" href="#cluster">Открыть кластер</a>'
    el.innerHTML=head(routes[pageName],jump+refreshLabel)+
      '<nav class="rac-tabs" aria-label="Представление">'+Object.entries(tabs).map(([k,v])=>
        '<a href="#'+pageName+'?tab='+k+'" class="rac-tab'+(tab===k?' active" aria-current="page':'')+'">'+esc(v)+'</a>').join("")+'</nav>'+
      '<section class="panel ov-panel"><div class="rac-bar">'+
      '<label>Поиск<input class="filter" id="ov-search" type="search" value="'+esc(query)+'" placeholder="'+
      (backups?"База или файл":"База, пользователь, процесс")+'"></label>'+
      (fleet?'<label>Сервер<select id="ov-server"><option value="">Все серверы</option></select></label>':"")+
      (fleet&&!nodeId&&panelAccounts.can("remote")?'<label class="ov-check"><input id="ov-fleet" type="checkbox">Связанные диспетчеры</label>':"")+
      '<label>Автообновление<select id="ov-period"><option value="0">Вручную</option><option value="30">30 секунд</option><option value="60">1 минута</option><option value="300">5 минут</option></select></label>'+
      '</div><div class="ov-meta" role="status"></div><div class="ov-errors"></div><div class="ov-stats"></div>'+
      '<div class="ov-filter"></div><div class="ov-select"></div><div class="ov-table"></div><div class="ov-pages"></div></section>'
    const progress=get(".ov-meta")
    const selectedOnly=()=>rows.filter(r=>selected.has(r.key))
    const checks=filters[tab]||[]
    const poolText=(p,s)=>{
      const left=p.places!=null && s.complete?p.places-p.count:null
      const until=p.expires?Math.ceil((Date.parse(p.expires+"T23:59:59")-Date.now())/86400000):null
      const alert=left!=null&&left<=Math.ceil(p.places*.1)||until!=null&&until<=30
      return '<div><strong>'+esc(p.label)+'</strong>'+secondary(s.node+" · "+s.name)+'</div><div>'+
        flag("Назначений "+p.count)+flag(left==null?"Остаток неизвестен":"Расчётный остаток "+left+" из "+p.places,alert?"warn":"")+
        (p.reported?flag("По RAC до "+p.reported):"")+
        (p.expires?flag("До "+p.expires,until<=30?"warn":""):"")+
        (s.prefix===nodePrefix?button("capacity","Учёт мест",s.key+"|"+p.pool):"")+'</div>'
    }
    function summary(){
      let html=""
      if(report){
        const good=report.bases.filter(b=>b.latest && b.latest.age!=null && b.latest.age<=b.hours && b.latest.ok!==0).length
        html='<p><strong>По журналу свежая копия у '+good+' из '+report.bases.length+' баз</strong> · Файлов '+report.count+' · '+archiveBytes(report.size)+
          (report.count>500?" · в истории последние 500":"")+'</p>'
      }
      if(tab==="licenses"){
        html='<p>Назначения по данным RAC. Общие ключи разных серверов не суммируются. Пики учитывают только успешные опросы за время наблюдения.</p>'+
          info.filter(s=>!chosen()||s.key===chosen()).map(s=>'<div class="ov-source"><strong>'+esc(s.node+" · "+s.name)+'</strong>'+
            secondary("Пик клиентских назначений за 1 / 7 / 30 дней — "+s.peaks.map(p=>p.peak??"—").join(" / ")+" · минут с данными "+s.samples)+'</div>'+
            s.pools.map(p=>'<div class="ov-pool">'+poolText(p,s)+'</div>').join("")).join("")
      }
      if(tab==="windows") html='<p>Компьютер выбранного Диспетчера. «Без службы» показывает найденные компоненты платформы без совпадения по пути службы. '+link("#server?tab=services","Управление службами")+'</p>'
      if(tab==="bases") html='<p>Сопоставление регистраций с карточками по адресу кластера, профилю и имени базы.</p>'
      replaceContent(get(".ov-stats"),html)
    }
    const value=(r,key)=>r[key]??""
    function waitingOn(r){
      if(!wait(r))return "—"
      return [["blocked-by-dbms","СУБД"],["blocked-by-ls","1С"]].map(([key,title])=>{
        const number=r[key]
        if(!(Number(number)>0))return ""
        const matches=rows.filter(candidate=>candidate.origin===r.origin&&candidate.cluster===r.cluster&&
          candidate.infobase===r.infobase&&candidate["session-id"]===number&&candidate.session!==r.session)
        if(matches.length!==1)return flag(title+" "+number,"warn")
        const owner=matches[0]
        return '<span class="ov-flag warn">'+button("details",title+" · № "+number,owner.key)+'</span>'+secondary(owner["user-name"]||owner.host)
      }).join("")
    }
    function columns(){
      const cols={
        coverage:[["name","База",r=>'<strong>'+e(r.name)+'</strong>'+secondary(r.connection)],
          ["condition","Состояние",r=>flag(status(r),status(r)==="В срок"?"good":"warn")+(r.attempt?.status==="error"?secondary(r.attempt.message):"")],
          ["hours","Срок",r=>button("deadline",r.hours+" ч",r.key)],["finished","Последняя копия",r=>r.latest?esc(date(r.latest.finished))+secondary(r.latest.kind.toUpperCase()+" · "+(r.latest.size==null?"Нет размера":archiveBytes(r.latest.size))):"—"],
          ["delivery","Доставка",r=>r.latest?.delivery?badge(r.latest.delivery):"—"],
          ["scheduled","Расписание",r=>panelAccounts.can("schedules")?link("#schedules?base="+r.id,r.scheduled?"Включено":"Настроить"):r.scheduled?"Есть":"Нет"],
          ["","Действия",r=>(panelAccounts.can("jobs")?btn("Копия","backup-base","download","",r.id):"")+
            (r.kind==="server"&&panelAccounts.can("jobs")&&panelAccounts.can("cluster")?button("ibcmd","DT · ibcmd",r.key):"")+
            btn("Файлы","copies","","",r.id)+link("#jobs?base="+r.id,"Журнал")]],
        history:[["name","База и файл",r=>'<strong>'+e(r.name)+'</strong>'+secondary(r.file)],["finished","Дата",r=>esc(date(r.finished))],["kind","Формат",r=>esc(r.kind.toUpperCase())],
          ["size","Размер",r=>r.size==null?"—":archiveBytes(r.size)],["checked","Повторная проверка",r=>r.checked?flag(r.ok?"Прошла":"Ошибка",r.ok?"good":"warn")+secondary(date(r.checked)):"—"],
          ["","Действия",r=>(panelAccounts.can("jobs")&&r.size!=null?button("verify","Проверить",r.key)+
            (["bak","pgdump"].includes(r.kind)?button("restore","В новую БД",r.key):""):"")+btn("Отчёт","report","jobs","",r.job_id)]],
        session:[["","",r=>r.prefix===nodePrefix?'<label class="ov-tick"><input type="checkbox" data-row="'+esc(r.key)+'" aria-label="Выбрать сеанс '+esc(r["session-id"])+'" '+(selected.has(r.key)?"checked":"")+'></label>':""],
          ["user-name","Сеанс",r=>button("details",r["user-name"]||"№ "+r["session-id"],r.key)+secondary("№ "+r["session-id"]+" · "+(r.host||""))],
          ["base","База"],["profile","Сервер",scope],["app-id","Приложение",r=>designer(r)?flag("Конфигуратор","warn"):background(r)?"Фоновое":e(r["app-id"])],
          ["pid","PID"],["blocked-by-dbms","Ожидание",waitingOn],
          ["duration-current","Вызов, мс"],["cpu-time-last-5min","ЦП / 5 мин"],["last-active-at","Активность",r=>esc(date(r["last-active-at"]))]],
        process:[["pid","PID",r=>button("process",""+(r.pid||"—"),r.key)],["host","Узел"],["profile","Сервер",scope],["port","Порт"],["memory-size","Память, КБ"],
          ["connections","Соединения"],["sessions","Сеансы"],["avg-call-time","Ср. вызов"],["bases","Базы",r=>e(r.bases.join(", "))]],
        windows:[["name","Объект"],["kind","Тип",r=>({process:"Процесс",service:"Служба",component:"Компонент",hasp:"USB",file:"Лицензия"})[r.kind]],["pid","PID"],["version","Версия"],["cpu","ЦП, %"],
          ["memory","Память",r=>r.memory?archiveBytes(Number(r.memory)):"—"],["uptime","Работает",r=>r.uptime==null?"—":Math.floor(r.uptime/3600)+" ч "+Math.floor(r.uptime%3600/60)+" мин"],
          ["ports","Порты",r=>e(r.ports?.join(", "))],["service","Служба"],["state","Состояние",r=>e(({Running:"Работает",Stopped:"Остановлена",Paused:"Приостановлена"})[r.state]||r.state)]],
        licenses:[["label","Лицензия"],["owner","Назначение",r=>r.owner==="session"?"Клиент":"Сервер"],["profile","Сервер",scope],["base","База"],["user-name","Пользователь"],["host","Компьютер"],["session-id","Сеанс"],["pid","PID"]],
        bases:[["name","Имя ИБ"],["profile","Сервер",scope],["sessions","Сеансы",r=>r.sessions?button("baseSessions",r.sessions,r.key):e(r.sessions)],
          ["sessions-deny","Запрет входа",r=>r["sessions-deny"]==="on"?flag("Включён","warn"):r["sessions-deny"]==="off"?"Нет":"Нет данных"],["card","Карточка",r=>r.card?link(r.prefix+"/#jobs?base="+r.card,"Журнал базы"):flag("Нет в реестре","warn")],["descr","Описание"],
          ["","Действия",r=>r.card && r.prefix===nodePrefix && info.some(s=>s.prefix===nodePrefix&&s.cluster!==r.cluster)?button("transfer","Перенос регистрации",r.key):""]]
      }
      return cols[tab]
    }

    const collator=new Intl.Collator("ru",{numeric:true,sensitivity:"base"})
    const chosen=()=>get("#ov-server")?.value||""
    function subset(){
      const words=query.toLowerCase().trim().split(/\s+/)
      return rows.filter(r=>(!chosen()||r.origin===chosen()) && words.every(w=>r.search.includes(w)))
    }
    function display(){
      if(!local()) return
      const candidates=subset()
      const current=checks.find(f=>f[0]===filter)
      const list=current?candidates.filter(current[1]):candidates
      if(order) list.sort((a,b)=>collator.compare(value(a,order),value(b,order))*(reverse?-1:1))
      const names=columns()
      const controls=[["Все",()=>true],...checks].map(([label,fn],i)=>
        button("filter",label+" · "+candidates.filter(fn).length,i?label:"","rac-tab"+((i?label:"")===filter?" active":""))).join("")
      replaceContent(get(".ov-filter"),controls)
      offset=Math.min(offset,Math.max(0,Math.floor((list.length-1)/100)*100))
      const part=list.slice(offset,offset+100)
      if(tab==="session"){
        replaceContent(get(".ov-select"),(part.some(r=>r.prefix===nodePrefix)?button("pick","Выбрать страницу"):"")+
          (selected.size?button("clear","Снять выделение")+button("end","Завершить выбранные · "+selected.size,"","btn danger"):""))
      }
      const cols=names.map(([key,label])=>'<th scope="col"'+(key===order&&order?' aria-sort="'+(reverse?"descending":"ascending")+'"':"")+'>'+
        (key?button("sort",label+(key===order?(reverse?" ↓":" ↑"):""),key,"rac-sort"):esc(label))+'</th>').join("")
      const host=get(".ov-table")
      if(!list.length){
        replaceContent(host,'<p class="ov-none">'+(busy?"Загрузка…":rows.length?"Нет совпадений. Измените отбор.":backups?"Пока нет записей.":"Нет данных по выбранным источникам.")+'</p>')
      }else{
        replaceContent(host,'<table><thead><tr>'+cols+'</tr></thead><tbody></tbody></table>')
        const body=get(".ov-table tbody")
        const previous=new Map([...body.rows].map(tr=>[tr.dataset.key,tr]))
        part.forEach((r,i)=>{
          const tr=previous.get(r.key)||document.createElement("tr")
          previous.delete(r.key)
          tr.dataset.key=r.key
          if(body.rows[i]!==tr) body.insertBefore(tr,body.rows[i]||null)
          names.forEach(([key,label,fmt],index)=>{
            const cell=tr.cells[index]||tr.insertCell()
            cell.dataset.label=label
            const html=fmt?fmt(r):e(r[key])
            if(cell.dataset.render!==html){
              if(key===""&&tab==="session"&&cell.querySelector("input"))
                cell.querySelector("input").checked=selected.has(r.key)
              else cell.innerHTML=html
              cell.dataset.render=html
            }
          })
        })
        previous.forEach(tr=>tr.remove())
      }
      replaceContent(get(".ov-pages"),(offset?button("prev","Назад"):"")+
        (list.length?(offset+1)+"–"+(offset+part.length)+" из "+list.length:"")+
        (offset+100<list.length?button("more","Далее"):""))
    }
    const tell=messages=>{get(".ov-errors").replaceChildren(...messages.map(text=>{
      const p=document.createElement("p");p.className="notice err";p.textContent=text;return p
    }))}
    // Separate CSRF tokens, identifiers, connection failures and profile lists per node.
    async function readAt(prefix,path,data,token){
      if(prefix===nodePrefix)return api(path,data)
      const response=await fetch(prefix+path,{method:data?"POST":"GET",cache:"no-store",
        headers:{"Content-Type":"application/json","X-CSRF":token||""},body:data?JSON.stringify(data):undefined})
      if(!response.ok) throw new Error("Запрос недоступен ("+response.status+"). Проверьте права и версию Диспетчера.")
      return response.json()
    }
    async function readClusters(failures){
      const sites=[{prefix:nodePrefix,node:nodeId?nodeDirectory.title():"Здесь"}]
      if(get("#ov-fleet")?.checked){
        try{
          const d=await api("/api/nodes")
          for(const p of d.peers.filter(p=>p.managing&&/^[a-f0-9]{64}$/.test(p.id))){
            if(!p.online){failures.push(p.name+" · нет связи");continue}
            sites.push({prefix:"/nodes/"+p.id,node:p.name+" · "+p.id.slice(0,8)})
          }
        }catch(error){failures.push(error.message)}
      }
      const work=[], result=[]
      await Promise.all(sites.map(async ({prefix,node})=>{
        try{
          const catalog=await readAt(prefix,"/api/cluster/catalog")
          if(!catalog.servers.length) failures.push(node+" · нет профилей с RAS. Откройте настройки серверов 1С.")
          for(const s of catalog.servers) work.push(async ()=>{
            try{
              const item=await readAt(prefix,"/api/cluster/monitor",{server_id:s.id,section:tab},catalog.token)
              if(item.server!==s.id) throw new Error("Профиль изменился")
              for(const msg of [item.warning,...Object.values(item.errors)].filter(Boolean))
                failures.push(node+" · "+s.name+" · "+msg)
              result.push({...item,prefix,node,key:prefix+"|"+s.id})
            }catch(err){failures.push(node+" · "+s.name+" · "+err.message)}
          })
        }catch(err){failures.push(node+" · "+err.message)}
      }))
      await Promise.all(Array.from({length:4},async()=>{while(local()&&work.length)await work.shift()()}))
      return result.sort((a,b)=>collator.compare(a.node+a.name,b.node+b.name))
    }
    function decorate(r){
      r.search=Object.entries(r).filter(([k])=>!["key","context","revision"].includes(k)).map(([,v])=>v).join(" ").toLowerCase()
      return r
    }
    async function refresh(){
      if(!local()||busy)return
      const ticket=epoch, failures=[]
      busy=true
      progress.textContent="Получаю данные…"
      get('[data-ov="reload"]').disabled=true
      if(get('[data-ov="end"]'))get('[data-ov="end"]').disabled=true
      try{
        let result
        if(backups){
          report=await api("/api/backups/overview")
          const names=new Map(report.bases.map(b=>[b.id,b.name]))
          result=tab==="coverage"?report.bases.map(b=>({...b,key:b.id,condition:status(b),finished:b.latest?.finished,delivery:b.latest?.delivery})):
            report.copies.map(r=>({...r,file:r.name,name:names.get(r.base_id),key:r.id}))
        }else if(!fleet){
          result=(await api("/api/cluster/windows",{})).rows.map((r,i)=>({...r,key:[r.kind,r.pid,r.name,r.version,i].join("|")}))
        }else{
          info=await readClusters(failures)
          if(ticket!==epoch)return
          const saved=chosen()||(!get("#ov-server").dataset.options&&url.get("server")?nodePrefix+"|"+url.get("server"):"")
          const picker=get("#ov-server")
          const current=new Set(info.map(s=>s.key))
          const stale=saved&&!current.has(saved)
          const markup='<option value="">Все серверы</option>'+info.map(s=>'<option value="'+esc(s.key)+'">'+esc(s.node+" · "+s.name)+'</option>').join("")+
            (stale?'<option value="'+esc(saved)+'">Сервер недоступен</option>':"")
          if(picker.dataset.options!==markup){
            picker.innerHTML=markup
            picker.dataset.options=markup
            picker.value=saved
          }
          result=info.flatMap(s=>s.rows.map((r,i)=>({...r,key:[s.key,s.cluster,tab==="session"?r.session:tab==="process"?r.process:tab==="bases"?r.infobase:i].join("|"),
            origin:s.key,server:s.server,profile:s.name,node:s.node,prefix:s.prefix,version:s.version,cluster:s.cluster,context:s.context})))
        }
        if(!local()||ticket!==epoch)return
        rows=result.map(decorate)
        const valid=new Map(rows.map(r=>[r.key,r]))
        for(const [key,old] of selected){
          const current=valid.get(key)
          if(!current||old.context!==current.context||old.revision!==current.revision)selected.delete(key)
        }
        progress.textContent=(fleet?"Профилей загружено "+info.length+" · ":"")+"Обновлено в "+new Date().toLocaleTimeString("ru-RU")+
          (failures.length?" · данные неполные":"")
        summary()
        tell(failures)
      }catch(err){
        if(!local()||ticket!==epoch)return
        rows=[];info=[];report=null;selected.clear()
        progress.textContent="Не удалось обновить"
        tell([err.message]);summary()
      }finally{
        busy=false
        if(local()&&ticket===epoch){get('[data-ov="reload"]').disabled=false;display();if(get('[data-ov="end"]'))get('[data-ov="end"]').disabled=false}
      }
    }
    function terminate(){
      const group=selectedOnly()
      if(busy)return showNotice("Дождитесь обновления списка сеансов.")
      if(!group.length||group.some(r=>r.prefix!==nodePrefix))return
      form("Завершить сеансы · "+group.length,
        '<p>Пользователи потеряют несохранённые данные. Будут отключены только перечисленные сеансы, включая выделенные до смены фильтра.</p>'+
        (group.some(r=>designer(r)||background(r))?'<strong class="notice err">Есть Конфигуратор или фоновое задание. Работа может прерваться.</strong>':"")+
        '<ul>'+group.map(r=>'<li>'+[r.profile,r.base,r["session-id"],r["user-name"],r["app-id"],r.host].map(e).join(" · ")+'</li>').join("")+'</ul>'+
        '<label>Сообщение при отключении<input name="message" maxlength="512" required value="Проводится обслуживание базы."></label>'+
        '<label class="risk-check"><input type="checkbox" required>Подтверждаю отключение выбранных сеансов</label>',"Завершить",async data=>{
          const issues=[]
          for(const r of group){
            if(!local())break
            try{
              await api("/api/cluster",{server_id:r.server,context:r.context,action:"terminate",kind:"session",target:r.session,revision:r.revision,confirm:true,message:data.message})
            }catch(err){issues.push(r.profile+" · № "+r["session-id"]+" · "+err.message)}
          }
          selected.clear()
          await refresh()
          if(issues.length && local()) tell(issues)
          return "Завершение сеансов. Проверьте результат в журнале команд."
        },true)
    }
    function transfer(r){
      const sites=info.filter(s=>s.prefix===nodePrefix&&s.cluster!==r.cluster)
      form("Перенос регистрации · "+r.name,'<p>Исходный сервер · '+esc(r.profile)+'</p>'+
        '<label>Целевой кластер<select name="destination">'+sites.map(s=>'<option value="'+esc(s.server)+'">'+esc(s.name+" · "+s.version)+'</option>').join("")+'</select></label>'+
        '<p>Заранее сделайте копию. Запретите вход без ограничения по датам и регламентные задания на исходном сервере. Завершите сеансы и остановите расписания Диспетчера.</p>',"Проверить",async data=>{
        const plan={server_id:r.server,context:r.context,infobase:r.infobase,destination:data.destination}
        const id=modalGeneration
        const review=await api("/api/cluster/registration",{...plan,step:"preview"})
        if(!local()||modalGeneration!==id||!modal.open)return
        const p=review.params
        form("Подключить существующую БД",'<p>'+esc(r.profile+" → "+review.destination+" · "+review.server+":"+review.port)+'</p>'+
          '<p>'+esc([p.dbms,p["db-server"],p["db-name"],p["db-user"],p.locale].filter(Boolean).join(" · "))+'</p>'+
          '<p>На новом сервере вход станет доступен, регламентные задания останутся запрещены. Переносятся параметры подключения. Остальные настройки проверьте вручную.</p>'+
          '<p>После проверки новой регистрации снимите старую с регистрации без удаления БД и измените карточку. Не открывайте вход одновременно на обоих серверах.</p>'+
          '<label>Пароль СУБД, если нужен<input type="password" name="password" autocomplete="new-password"></label>'+
          '<label>Введите имя базы «'+esc(p.name)+'»<input name="repeat" required></label>'+
          '<label class="risk-check"><input type="checkbox" required>Подтверждаю регистрацию на новом сервере</label>',"Зарегистрировать",async credentials=>{
            const result=await api("/api/cluster/registration",{...plan,step:"register",stamp:review.stamp,confirm:true,...credentials})
            await refresh()
            return result.message+" Исходная регистрация сохранена. Проверьте обе регистрации."
          },true)
      })
    }
    function sendCopy(r,action,extra={}){
      return api("/api/backups/check",{action,id:r.id,base_id:r.base_id,...extra}).then(res=>{
        if(local())location.hash="jobs?base="+r.base_id
        return "Задание добавлено · "+res.id.slice(0,8)
      })
    }
    function restore(r){
      const options=state.sql_profiles.filter(p=>p.kind===(r.kind==="bak"?"mssql":"postgres"))
      if(!options.length)return showNotice("Сохраните профиль соответствующей СУБД в настройках.",true)
      form("Восстановить в новую БД",'<p>'+esc(r.name)+" · "+esc(r.file)+'</p>'+
        '<label>Целевой сервер<select name="profile">'+options.map(p=>'<option value="'+esc(p.id)+'">'+esc(p.name+" · "+p.host)+'</option>').join("")+'</select></label>'+
        '<label>Имя новой БД<input name="target" required pattern="[a-zA-Z][a-zA-Z0-9_]{0,62}" placeholder="Restore_01"></label>'+
        '<label>Повторите имя новой БД<input name="repeat" required></label>'+
        '<p>Используйте изолированный сервер. Регистрация в 1С не создаётся. При ошибке новая БД может остаться на сервере.</p>'+
        '<label class="risk-check"><input type="checkbox" required>Подтверждаю создание новой БД</label>',"Восстановить",data=>
        sendCopy(r,"restore_database_new",{...data,host:idOf(options,data.profile).host,confirm:true}))
    }

    el.oninput=ev=>{
      if(ev.target.id==="ov-search"){query=ev.target.value;offset=0;display()}
    }
    el.onchange=ev=>{
      const control=ev.target
      if(control.id==="ov-period"){
        clearInterval(timer)
        if(+control.value)timer=setInterval(()=>{if(!document.hidden&&!modal.open)refresh()},+control.value*1000)
      }
      if(control.id==="ov-fleet"){
        if(busy){control.checked=!control.checked;return}
        get("#ov-server").value=""
        selected.clear()
        offset=0
        refresh()
      }
      if(control.id==="ov-server"){offset=0;summary();display()}
      if(control.dataset.row){
        const r=rows.find(r=>r.key===control.dataset.row)
        if(r && control.checked)selected.set(r.key,r)
        else selected.delete(control.dataset.row)
        display()
      }
    }
    el.onclick=async ev=>{
      const b=ev.target.closest("[data-ov]")
      if(!b)return
      const {ov,val}=b.dataset
      const r=rows.find(item=>item.key===val)
      try{
        switch(ov){
          case "reload":return refresh()
          case "filter":filter=val;offset=0;break
          case "sort":reverse=order===val&&!reverse;order=val;offset=0;break
          case "prev":offset-=100;break
          case "more":offset+=100;break
          case "clear":selected.clear();break
          case "pick":
            for(const control of el.querySelectorAll("input[data-row]")){
              const item=rows.find(x=>x.key===control.dataset.row)
              if(item){selected.set(item.key,item);control.checked=true}
            }
            break
          case "end":return terminate()
          case "transfer":return transfer(r)
          case "baseSessions":location.assign(r.prefix+"/#monitor?tab=session&server="+encodeURIComponent(r.server)+"&q="+encodeURIComponent(r.infobase));return
          case "process":location.assign(r.prefix+"/#monitor?tab=session&server="+encodeURIComponent(r.server)+"&q="+encodeURIComponent(r.process));return
          case "details":return openModal("Сеанс № "+r["session-id"],
            '<div class="form"><p>'+[r.node,r.profile,r.base,r["user-name"],r.host].map(e).join(" · ")+'</p>'+
            '<dl class="rac-props">'+[["Приложение",r["app-id"]],["Рабочий процесс",r.worker+" · PID "+r.pid],
             ["Начало",date(r["started-at"],true)],["Последняя активность",date(r["last-active-at"],true)],
             ["Ожидание СУБД",r["blocked-by-dbms"]],["Ожидание 1С",r["blocked-by-ls"]],["ЦП за 5 минут",r["cpu-time-last-5min"]],
             ["Вызовы за 5 минут",r["calls-last-5min"]],["Текущий расход памяти",r["memory-current"]],["UUID",r.session]].map(([k,v])=>'<dt>'+esc(k)+'</dt><dd>'+e(v)+'</dd>').join("")+'</dl>'+
             link(sourcePath(r),"Открыть кластер")+" · "+link(r.prefix+"/#monitor?tab=licenses&server="+encodeURIComponent(r.server)+"&q="+encodeURIComponent(r.session),"Назначения лицензий")+'</div>')
          case "deadline":return form("Срок актуальности · "+r.name,
            '<label>Максимальный возраст копии, ч<input type="number" name="hours" min="1" max="87600" value="'+r.hours+'" required></label>'+
            '<p>Задаёт только порог предупреждения. Расписание и срок хранения не изменятся.</p>',"Сохранить",
            async data=>{await api("/api/backups/deadline",{base_id:r.id,hours:+data.hours});await refresh()})
          case "capacity":{
            const s=info.find(x=>val.startsWith(x.key+"|"))
            const pool=s.pools.find(x=>s.key+"|"+x.pool===val)
            return form("Учёт мест · "+s.name,'<p>'+esc(pool.label)+'. Количество мест укажите по документам. Запись относится к наблюдаемому источнику в этом кластере.</p>'+
              '<label>Количество мест<input type="number" min="1" max="1000000" required name="places" value="'+esc(pool.places)+'"></label>'+
              '<label>Действует по<input type="date" name="expires" value="'+esc(pool.expires)+'"></label>',"Сохранить",
              async data=>{await api("/api/cluster/monitor",{section:"capacity",server_id:s.server,context:s.context,
                pool:pool.pool,places:+data.places,expires:data.expires});await refresh()})
          }
          case "ibcmd":return form("Выгрузить DT · "+r.name,
            '<p>'+esc(r.connection)+'</p><p>Нужны ibcmd.exe, профиль СУБД и RAS. База должна быть свободна, в том числе от внешних подключений к СУБД. Параметры запуска с паролями могут быть видны администраторам компьютера.</p>'+
            '<label class="risk-check"><input type="checkbox" required>Подтверждаю монопольный доступ и запрет входа на время выгрузки.</label>',"Выгрузить",
            async()=>{await api("/api/backups/ibcmd",{base_id:r.id,connection:r.connection,confirm:true});if(local())location.hash="jobs?base="+r.id})
          case "verify":b.disabled=true;await sendCopy(r,"verify_archive");return
          case "restore":return restore(r)
        }
        display()
      }catch(err){b.disabled=false;showNotice(err.message,true)}
    }
    refresh()
  }
  return {mount,leave}
})()
