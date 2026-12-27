"use strict"

// Read-only wall display. Every request stays on the selected Dispatcher's node.
const clusterDashboard = (() => {
  const paths={
   expand:'<path d="M3 9V3h6m6 0h6v6m0 6v6h-6m-6 0H3v-6"/>',
   shrink:'<path d="M3 9h6V3m6 0v6h6m0 6h-6v6m-6 0v-6H3"/>',
   srv:'<rect x="3" y="3" width="18" height="7" rx="2"/><rect x="3" y="14" width="18" height="7" rx="2"/><path d="M7 6.5h.1M7 17.5h.1"/>',
   lock:'<rect x="4" y="10" width="16" height="11" rx="2.5"/><path d="M7.5 10V7a4.5 4.5 0 0 1 9 0v3M12 14.5v2.2"/>',
   moon:'<path d="M20 14A9 9 0 0 1 10 3a9 9 0 0 0 10 11Z"/>',
   sun:'<circle cx="12" cy="12" r="4"/><path d="M12 2v2m0 16v2M2 12h2m16 0h2M5 5l1 1m12 12 1 1M5 19l1-1M18 6l1-1"/>',
   sliders:'<path d="M3 6h7m5 0h6M3 12h2m5 0h11M3 18h10m5 0h3"/><circle cx="12.5" cy="6" r="2.5"/><circle cx="7.5" cy="12" r="2.5"/><circle cx="15.5" cy="18" r="2.5"/>',
   go:'<path d="m9 6 6 6-6 6"/>',down:'<path d="m6 9 6 6 6-6"/>',arrow:'<path d="M4 12h16m-7-7 7 7-7 7"/>',
   ok:'<circle cx="12" cy="12" r="9"/><path d="m8 12 3 3 5-6"/>',
   warn:'<path d="M10.3 4a2 2 0 0 1 3.4 0l8 14a2 2 0 0 1-1.7 3H4a2 2 0 0 1-1.7-3ZM12 9v4m0 3v.2"/>',
   play:'<circle cx="12" cy="12" r="9"/><path d="m10 8.5 5 3.5-5 3.5Z"/>',
   cpu:'<rect x="5" y="5" width="14" height="14" rx="2"/><rect x="9" y="9" width="6" height="6" rx=".7"/><path d="M9 2v3m6-3v3M9 19v3m6-3v3M2 9h3m-3 6h3m14-6h3m-3 6h3"/>',
   ram:'<rect x="2" y="6" width="20" height="11" rx="1"/><path d="M6 10v3m4-3v3m4-3v3m4-3v3M6 17v2m4-2v2m4-2v2m4-2v2"/>',
   key:'<circle cx="8" cy="12" r="5"/><path d="M13 12h9m-2 0v4m-4-4v3M6 12h.05"/>',
   x:'<path d="m6 6 12 12M6 18 18 6"/>',check:'<path d="m5 13 4 4L19 7"/>',
   off:'<path d="m3 3 18 18M9 5a18 18 0 0 1 13 4M2 9a16 16 0 0 1 4-2m7 3a13 13 0 0 1 6 3M5 13a11 11 0 0 1 4-2m-1 6a6 6 0 0 1 8 0m-4 3h.1"/>',
   time:'<circle cx="12" cy="12" r="9"/><path d="M12 7v5l3 2"/>'
  };
  const ic=(k,c='')=>'<svg class="ico '+c+'" viewBox="0 0 24 24" aria-hidden="true">'+paths[k]+'</svg>';

  const ranges = {15:"15 мин",30:"30 мин",60:"1 час",1440:"Сутки",10080:"7 дней",43200:"30 дней"}
  const btn = (key,html,css="",label="",attrs="") =>
    `<button type="button" class="${css}" data-watch="${esc(key)}" ${label?`aria-label="${esc(label)}" title="${esc(label)}"`:""} ${attrs}>${html}</button>`
  const link = (href,label) => `<a class="btn" href="${esc(href)}">${esc(label)}</a>`
  const unit = text => `<span class="unit">${esc(text)}</span>`
  const dot = cls => `<i class="dot ${cls}"></i>`
  const rail = value => `<div class="rail" aria-hidden="true"><i style="width:${Math.max(0,Math.min(100,value||0))}%"></i></div>`
  const clock = (stamp, short=false) => new Date(stamp*1000).toLocaleTimeString("ru-RU",
    {hour:"2-digit",minute:"2-digit",second:short?undefined:"2-digit"})
  const calendar = stamp => new Date(stamp*1000).toLocaleDateString("ru-RU",{day:"2-digit",month:"2-digit"})
  const pad = x => String(x).padStart(2,"0")
  const elapsed = n => (n>=3600?Math.floor(n/3600)+":":"")+pad(Math.floor(n/60)%60)+":"+pad(Math.floor(n%60))
  const gb = bytes => (bytes/1073741824).toLocaleString("ru-RU",{maximumFractionDigits:1})
  const val = v => esc(v??"—")
  const stored = key => {try{return localStorage.getItem("desk.watch."+nodePrefix+"."+key)}catch{return null}}
  function save(key,v){try{localStorage.setItem("desk.watch."+nodePrefix+"."+key,String(v))}catch{}}
  function word(n,forms){
    return forms[n%100>=11&&n%100<=14?2:n%10===1?0:n%10>=2&&n%10<=4?1:2]
  }
  const count = n=> n+" "+word(n,["сеанс","сеанса","сеансов"])
  const statusIcon = {lock:["lock","bad"],off:["off","gold"],warn:["warn","gold"],ok:["ok","positive"],info:["play","calm"]}
  let cleanup
  function leave(){
    cleanup?.()
    cleanup=null
  }

  function mount(el,url,tabs){
    leave()
    const life=new AbortController(), opts={signal:life.signal}
    const local=()=>!life.signal.aborted&&el.isConnected
    const profiles=(state.servers||[]).filter(s=>s.ras_port||s.temporary)
    const selection=url.get("server")||stored("server")
    const profile=profiles.find(s=>s.id===selection)||(!selection&&profiles.length===1?profiles[0]:null)
    const server=profile?.id||""
    const pref=k=>server+"."+k
    let period=Number(stored(pref("period")))||30, minutes=Number(stored(pref("minutes")))||60
    if(![15,30,60].includes(period))period=30
    if(!Object.hasOwn(ranges,minutes))minutes=60
    let dark=stored("theme")!=="light", wall=false, data=null, host=null, lastContact=0, problem=""
    let busy=false, timer, tick, tone, heard="", accepted="", lastStale=false, resourceTimer
    let warnCPU=Number(stored(pref("cpu")))||80, warnRAM=Number(stored(pref("ram")))||90
    let sound=stored(pref("sound"))==="true"
    const cluster="#cluster?server="+encodeURIComponent(server)
    const href=(tab,id)=>"#monitor?"+new URLSearchParams({tab,server,...(id?{q:id}:{})})
    const linkToSession=id=>cluster+"&session="+encodeURIComponent(id)
    const watching=()=>data?.sample
    const now=()=>data?data.now+Math.max(0,Math.floor((Date.now()-lastContact)/1000)):Math.floor(Date.now()/1000)
    const stale=()=>!!(problem||data?.error||!watching()||now()-watching().stamp>2*period+5)
    el.innerHTML=`<div class="watch-chrome">
      ${head(routes.monitor,server?link(cluster,"Открыть кластер"):"")}
      <nav class="rac-tabs" aria-label="Представление">${Object.entries(tabs).map(([k,v])=>
        `<a href="${esc(href(k))}" class="rac-tab${k==="watch"?" active":""}" ${k==="watch"?'aria-current="page"':""}>${esc(v)}</a>`).join("")}</nav>
      ${profiles.length?`<div class="watch-picker"><label>Сервер 1С
        <select id="watch-server"><option value="">Выберите профиль</option>${profiles.map(p=>
          `<option value="${esc(p.id)}" ${server===p.id?"selected":""}>${esc(p.name+" · "+p.host+":"+p.cluster_port)}</option>`).join("")}</select></label>
        ${server?btn("reload","Обновить","btn")+btn("wide","На весь экран","btn primary"):""}
        <span class="sub" id="watch-info" role="status"></span></div>`:""}</div><div id="watch-board"></div>`
    const board=$("#watch-board",el)
    const info=$("#watch-info",el)
    $("#watch-server",el)?.addEventListener("change",e=>{
      const id=e.target.value
      if(!id){e.target.value=server;return}
      save("server",id)
      location.hash="#monitor?tab=watch&server="+encodeURIComponent(id)
    },opts)
    cleanup=()=>{
      life.abort()
      clearTimeout(timer)
      clearInterval(tick)
      clearTimeout(resourceTimer)
      if($(".watch-dialog",modal)&&modal.open)modal.close()
      if(wall)wide(false)
      tone?.close().catch(()=>{})
    }
    if(!profile){
      board.innerHTML=profiles.length?empty("monitor","Выберите сервер 1С",selection?
        "Выбранный профиль недоступен. Укажите другой сервер в списке выше.":"Дежурный экран показывает один профиль выбранного Диспетчера.",""):
        empty("cluster","Нет профилей с RAS","Настройте сервер администрирования в профиле 1С.",
            panelAccounts.can("settings")?link("#settings/servers","Серверы 1С"):"")
      return
    }
    board.innerHTML='<div class="panel rac-line" role="status">Получаю данные кластера…</div>'
    function wide(on){
      wall=on
      document.body.classList.toggle("watch-mode",on)
      if(on){
        window.scrollTo(0,0)
        if(!document.fullscreenElement)document.documentElement.requestFullscreen?.().catch(()=>{})
      }else if(document.fullscreenElement===document.documentElement){
        document.exitFullscreen().catch(()=>{})
      }
      if(local())render()
    }
    document.addEventListener("fullscreenchange",()=>{
      if(wall&&!document.fullscreenElement)wide(false)
    },opts)
    document.addEventListener("keydown",ev=>{
      if(wall&&ev.key==="Escape"&&!modal.open)wide(false)
    },opts)

    function header(){
      const s=watching()
      const name=(nodeId?nodeDirectory.title()+" / ":"")+profile.name
      const summary=stale()&&s?"Снимок "+clock(s.stamp):s?
        s.bases.length+" "+word(s.bases.length,["база","базы","баз"])+" · "+s.processes.length+" rphost":""
      const status=problem?"Нет связи":data?.error?"Сбой опроса":stale()?"Нет данных":"RAS"
      return `<div class="head">
        <div class="logo flex"><span class="mark">1С</span><span class="brand-text">Диспетчер</span></div>
        <div class="server flex" title="${esc(name+" · "+profile.host+":"+profile.cluster_port)}">${ic("srv","dim")}<b>${esc(name)}</b></div>
        <div class="vitals">${esc(summary)}</div>
        ${btn("status",dot(stale()?"gold":"positive")+status+` <span class="dim">· ${period} с</span>`,"sync flex","Источники и время последнего опроса")}
        <time class="time">${clock(now())}</time><div class="tools flex">
        ${btn("theme",ic(dark?"sun":"moon"),"icon-btn",dark?"Светлая тема":"Тёмная тема")}
        ${btn("settings",ic("sliders"),"icon-btn","Настроить мониторинг")}
        ${btn("wide",ic(wall?"shrink":"expand"),"icon-btn",wall?"Выйти из полноэкранного режима":"На весь экран")}</div></div>`
    }
    function alert(){
      const s=watching()
      if(stale())return {id:"lost",kind:"lost",icon:"off",title:problem?"Нет связи с Диспетчером":"Нет свежих данных кластера",
        msg:s?`Последний замер в ${clock(s.stamp)} · показаны сохранённые значения`:(problem||data?.error||"Ожидается ответ RAS"),
        since:s?.stamp,action:"status"}
      const waits=s.affected.filter(r=>r.ls||r.dbms).sort((a,b)=>a.since-b.since)
      if(waits.length){
        const r=waits[0], base=s.bases.find(b=>b.id===r.base), n=base.waiting
        const common=r.holder&&waits.filter(t=>t.base===r.base).every(t=>t.holder===r.holder)
        const extra=s.waiting-n
        const msg=common?`Блокировку 1С удерживает ${r.owner_bg?"фоновый ":""}сеанс № ${r.ls}`:
          "Первое ожидание · "+(r.ls?"блокировка 1С":"СУБД")+" · сеанс № "+(r.no||"—")
        const summary=count(n)+" "+word(n,["ждёт","ждут","ждут"])+" блокировку"
        return {id:"wait:"+r.id+":"+r.since+":"+s.waiting,icon:"lock",base,summary,title:base.name+" · "+summary,
          msg:msg+(extra?" · в других базах ждут ещё "+extra:""),since:r.since,action:"incident"}
      }
      if(s.long)return {id:"long:"+s.long,kind:"lost",icon:"time",title:"Вызовы дольше 60 с · "+s.long,
        msg:"Максимальная длительность "+elapsed(Math.floor(Math.max(...s.bases.map(b=>b.max_call))/1000)),action:"incident"}
      const resource=host?.local&&((host.cpu??0)>=warnCPU||100*(1-host.free/host.total)>=warnRAM)
      const low=!data.license_error&&data.licenses?.pools.some(p=>p.capacity&&p.used>=p.capacity*.9)
      if(resource||low)return {id:resource?"resource":"licenses",kind:"lost",icon:"warn",
        title:resource?"Повышенная нагрузка на сервер":"Заканчиваются лицензии",
        msg:resource?"Проверьте загрузку процессора и памяти":"В одном из пулов осталось не более 10 % мест",action:resource?"resources":"licenses"}
      if(s.missing.length||s.warning||data.license_error||!s.processes.length||!s.bases.length)
        return {kind:"lost",icon:"warn",title:"Проверьте данные кластера",msg:s.warning||
          (s.missing.length?"Нет части показателей · "+s.missing.join(", "):data.license_error?"Не получены данные лицензий":!s.bases.length?"В кластере нет зарегистрированных баз":"Нет рабочих процессов"),action:"status"}
      return {kind:"normal",icon:"ok",title:"Нет сеансов в ожидании",msg:"Блокировок и вызовов дольше 60 с не обнаружено",action:"events"}
    }
    function banner(a){
      const label=a.action==="events"?"События":a.action==="incident"?"Разобрать":"Подробнее"
      const title=a.base?`<span class="alert-base">${esc(a.base.name)}</span><span class="alert-summary">${esc(a.summary)}</span>`:esc(a.title)
      return `<div class="banner ${a.kind||""}" role="status"><div class="seal">${ic(a.icon)}</div>
        <div><h1 title="${esc(a.title)}">${title}</h1><p class="more">${esc(a.msg)}${accepted&&accepted===a.id?" · Принято":""}</p></div>
        ${a.since?`<div class="elapsed"><b>${elapsed(Math.max(0,(stale()?now():watching().stamp)-a.since))}</b><span>${stale()?"без данных":"с "+clock(a.since)}</span></div>`:""}
        ${btn(a.action,label+ic("arrow"),"action"+(a.since?"":" push"))}</div>`
    }

    function chart(alarm){
      const s=watching(), rows=data.points
      const end=data.now, start=end-minutes*60
      const peak=rows.reduce((n,r)=>Math.max(n,r[1]),0)
      const max=Math.max(4,Math.ceil(peak*1.08/4)*4)
      const x=t=>100*(t-start)/(end-start), y=v=>100-100*v/max
      const groups=[]
      let gap=0
      for(const row of rows){
        const last=groups.at(-1)
        let interrupted=false
        while(gap<data.gaps.length&&data.gaps[gap]<=row[0]){interrupted=true;gap++}
        if(!last||interrupted||row[0]-last.at(-1)[0]>Math.max(data.step*2,period*2+5))groups.push([])
        groups.at(-1).push(row)
      }
      const grid=Array.from({length:5},(_,i)=>`<path d="M0 ${50*i}H1000" stroke="var(--grid)" vector-effect="non-scaling-stroke"/>`).join("")
      const line=(index,color)=>groups.filter(g=>g.length>1).map(g=>{
        const d=g.map((r,j)=>(j?"L":"M")+(x(r[0])*10).toFixed(2)+" "+(y(r[index])*2).toFixed(2)).join(" ")
        return (index===1?`<path d="${d} L${x(g.at(-1)[0])*10} 200H${x(g[0][0])*10}Z" fill="url(#watch-fill)"/>`:"")+
          `<path d="${d}" fill="none" stroke="var(--${color})" stroke-width="${index===1?2.7:2}" stroke-linejoin="round" vector-effect="non-scaling-stroke"/>`
      }).join("")
      const dots=groups.flatMap(g=>g.length===1||g===groups.at(-1)?[1,2].map(j=>
        `<i class="enddot${j===2?" bgdot":""}" style="top:${y(g.at(-1)[j])}%;left:${x(g.at(-1)[0])}%"></i>`):[]).join("")
      const ys=Array.from({length:5},(_,i)=>`<span class="tick yt" style="top:${i*25}%">${max*(4-i)/4}</span>`).join("")
      const steps=minutes===15?5:6
      const xs=Array.from({length:steps+1},(_,i)=>{
        const t=start+i*(end-start)/steps
        return `<span class="tick xt ${i===0?"first-t":i===steps?"last-t":i%2?"skip-t":""}" style="left:${100*i/steps}%">${minutes>1440?calendar(t):clock(t,true)}</span>`
      }).join("")
      let mark=""
      if(alarm.base&&alarm.since>=start&&alarm.since<=end){
        // A later change in the count or a different base must never move this marker.
        const {base,since}=alarm
        const idx=data.events.findIndex(e=>e.kind==="lock"&&e.base===base.id&&e.stamp===since)
        const label=base.name+" · "+clock(since)
        mark=`<div class="observation" style="width:${100-x(since)}%">${btn(idx<0?"incident":"event:"+idx,
          ic("lock")+"<span>"+esc(base.name)+"</span>"+clock(since),"flag flex"+(x(since)<50?" at-start":""),label)}</div>`
      }
      const periods=[15,30,60].map(m=>btn("range:"+m,ranges[m],"","","aria-pressed="+(minutes===m))).join("")
      return `<div class="sessions plain${stale()?" faded":""}"><div class="apart">
        <h2>Сеансы 1С</h2><div class="period flex">${periods}<select aria-label="История по дням" id="watch-range">
        <option value="60">История</option>${[1440,10080,43200].map(m=>`<option value="${m}" ${m===minutes?"selected":""}>${ranges[m]}</option>`).join("")}</select></div></div>
        <div class="chart-num"><span class="big">${s.total}</span><span class="chart-key flex"><i class="calm"></i>Всего</span>
        <span class="chart-key flex"><i style="color:var(--trace)"></i>Фоновые <b>${s.background}</b></span>
        <span class="chart-key dim">Пик <b>${rows.length?peak:"—"}</b></span></div>
        <div class="plot" role="group" aria-label="Динамика сеансов за ${ranges[minutes]}">
        <svg viewBox="0 0 1000 200" preserveAspectRatio="none" aria-hidden="true"><defs>
        <linearGradient id="watch-fill" x1="0" x2="0" y1="0" y2="1"><stop stop-color="var(--linechart)" stop-opacity=".28"/><stop offset="1" stop-color="var(--linechart)" stop-opacity=".01"/></linearGradient>
        </defs>${grid}${line(1,"linechart")}${line(2,"trace")}</svg>${ys}${xs}${dots}${mark}
        ${rows.length<2?`<span class="no-history">${rows.length?"История накапливается":"Нет замеров за период"}</span>`:""}</div></div>`
    }
    function roster(alarm){
      const s=watching(), max=Math.max(1,...s.bases.map(b=>b.total))
      const rank=b=>b===alarm.base?0:b.waiting?1:b.long?2:3
      const order=s.bases.map((b,j)=>({b,j})).sort((a,b)=>rank(a.b)-rank(b.b))
      return `<div class="roster plain${stale()?" faded":""}"><div class="db-line db-top">
        <h2>${btn("bases","Базы"+(s.bases.length>6?" · "+s.bases.length:""),"","Все базы")}</h2><span>Сеансы</span><span>Ждут</span></div>
        <div class="rows">${order.map(({b,j})=>{
          const wait=b.waiting||(s.missing.includes("ожидания")?"—":0)
          return btn("db:"+j,`<span class="flex">${dot(b.waiting?"bad":b.long?"gold":s.missing.length?"dim":"positive")}<span class="db-name">${esc(b.name)}</span></span>`+
            rail(100*b.total/max)+`<span class="num">${b.total}</span><span class="${b.waiting?"num tag":"dim"}">${wait}</span>`+ic("go","dim"),
            "db-line db-row",b.name+" · "+count(b.total)+" · ждут "+wait)
        }).join("")||'<p class="coverage">Нет зарегистрированных баз</p>'}</div></div>`
    }
    function meters(){
      const localHost=host?.local, l=data.licenses, cap=l?.capacity, cpu=host?.cpu
      const ram=localHost?100*(1-host.free/host.total):0
      const unavailable=!panelAccounts.can("windows")?"Нет прав Windows":host?.local===false?"Удалённый сервер":"Нет замера Windows"
      const meter=(key,i,label,value,sub,n,limit,extra="")=>btn(key,
        `<span class="flex m-label">${ic(i)}${label}</span><span class="m-value ${value.replace(/<[^>]*>/g,"").length>12?"compact":""}">${value}</span>`+
        rail(n)+`<span class="dim">${esc(sub)}</span>`,"meter"+(n>=limit?" over":"")+extra)
      return '<div class="meters plain">'+
        meter("resources","cpu","Процессор",cpu==null?"—":cpu+unit(" %"),
          localHost?cpu==null?"Первый замер…":"Логических ядер · "+host.cores:unavailable,cpu,warnCPU)+
        meter("resources","ram","Память",localHost?gb(host.total-host.free)+unit(" / "+gb(host.total)+" ГБ"):"—",
          localHost?"Свободно "+gb(host.free)+" ГБ":unavailable,ram,warnRAM)+
        meter("licenses","key","Лицензии",l?l.used+unit(cap?" / "+cap:""):"—",
          data.license_error?"Ошибка опроса":cap?"Остаток ≈ "+(cap-l.used)+" мест":"Лимит неизвестен",
          cap?l.used*100/cap:0,90,stale()||data.license_error?" faded":"")+"</div>"
    }
    function feed(){
      return `<div class="feed plain"><div class="apart"><h2>События</h2>${btn("events","Все события "+ic("arrow"),"link flex")}</div>
        ${data.events.slice(0,3).map((e,i)=>btn("event:"+i,`<span class="dim">${minutes>1440?calendar(e.stamp)+" ":""}${clock(e.stamp)}</span>`+
          ic(...statusIcon[e.kind])+`<span>${esc(e.label)}</span>`,"event",e.label)).join("")||'<p class="coverage">За этот период событий нет</p>'}</div>`
    }
    function beep(){
      try{
        tone??=new AudioContext()
        if(tone.state==="suspended")tone.resume().catch(()=>{})
        const osc=tone.createOscillator(), gain=tone.createGain()
        osc.frequency.value=740
        gain.gain.value=.055
        gain.gain.exponentialRampToValueAtTime(.001,tone.currentTime+.36)
        osc.connect(gain).connect(tone.destination)
        osc.start()
        osc.stop(tone.currentTime+.4)
      }catch{showNotice("Браузер не разрешил звуковой сигнал.",true)}
    }
    function render(){
      const s=watching(), a=alert()
      const focused=board.contains(document.activeElement)?document.activeElement:null
      const offset=a.base&&heard!==a.id?0:$(".rows",board)?.scrollTop||0
      const mode=dark?"dark":"light"
      board.innerHTML=`<div class="cw" data-tone="${mode}">${header()}
        <div class="surface wall">${banner(a)}${s?chart(a)+roster(a)+meters()+feed():
          '<div class="plain coverage watch-waiting">Нет успешного замера. Проверьте подключение к RAS и выбранный профиль. '+btn("reload","Повторить","action")+'</div>'}
        </div></div>`
      if($(".rows",board))$(".rows",board).scrollTop=offset
      if(focused)$(focused.id?"#"+CSS.escape(focused.id):`[data-watch="${CSS.escape(focused.dataset.watch||"")}"]`,board)?.focus({preventScroll:true})
      lastStale=stale()
      info.textContent=(s?"Замер "+clock(s.stamp)+" · ":"")+(data?.continuous?"Фоновый сбор включён":"При открытом экране")+" · Время браузера"
      if(sound&&a.id&&heard!==a.id&&accepted!==a.id)beep()
      heard=a.id||""
      if(!a.id)accepted=""
    }

    function show(action,context){
      const snap=context||{data,host,alarm:alert()}
      const result=snap.data, s=result?.sample, machine=snap.host, a=snap.alarm
      const [what,idx]=action.split(":")
      const note=t=>`<p class="watch-note">${esc(t)}</p>`
      const row=(key,title,right)=>btn(key,`<span>${esc(title)}</span><span>${val(right)} ›</span>`)
      const list=items=>`<div class="watch-list">${items.join("")}</div>`
      const dl=items=>`<dl class="rac-props">${items.map(([k,v])=>`<dt>${esc(k)}</dt><dd>${val(v)}</dd>`).join("")}</dl>`
      const panel=(title,body,controls="")=>{
        const stamp=s?`<span class="sub">${esc(profile.name)} · Снимок ${calendar(s.stamp)} ${clock(s.stamp)}</span>`:""
        openModal(title,`<div class="watch-dialog">${stamp}${body}<div class="watch-controls">${controls}</div></div>`)
        const box=$(".watch-dialog",modal)
        box.onclick=ev=>{
          const key=ev.target.closest("[data-watch]")?.dataset.watch
          if(ev.target.closest("a"))modal.close()
          if(!key)return
          if(key==="ack"){
            accepted=a.id
            modal.close()
            render()
          }else if(key==="reload"){
            modal.close()
            refresh({manual:true})
          }else if(key==="beep")beep()
          else show(key,snap)
        }
      }
      const cta=(cmd,t)=>btn(cmd,t,"btn primary")
      const byBase=id=>s.bases.find(b=>b.id===id)
      const details=entries=>list(entries.map(r=>row("session:"+s.affected.indexOf(r),
        (byBase(r.base)?.name||"")+" · № "+(r.no||"—")+(r.background?" · Фоновый":""),
        r.dbms||r.ls?(r.dbms?"СУБД ":"1С ")+elapsed(s.stamp-r.since):"Вызов "+elapsed(Math.floor(r.call/1000)))))
      const ack=a.id&&a.id!==accepted?cta("ack","Принять"):""
      const available=!!s&&!result.error&&data?.cluster===result.cluster&&!stale()
      switch(what){
        case "settings":{
          panel("Настроить мониторинг",`<form id="watch-settings" class="form">
            <label>Интервал опроса<select name="interval">${[15,30,60].map(n=>`<option value="${n}" ${n===period?"selected":""}>${n} с</option>`).join("")}</select></label>
            <label class="watch-check"><input type="checkbox" name="pin" ${result?.continuous?"checked":""} ${result?"":"disabled"}>Собирать при закрытом экране</label>
            <small>Фоновый сбор и его интервал действуют для всего профиля на этом Диспетчере. История хранится 30 дней.</small>
            <label>Предупреждать при загрузке ЦП, %<input type="number" name="cpu" min="1" max="100" required value="${warnCPU}"></label>
            <label>Предупреждать при занятой памяти, %<input type="number" name="ram" min="1" max="100" required value="${warnRAM}"></label>
            <label class="watch-check"><input type="checkbox" name="sound" ${sound?"checked":""}>Звук при новой тревоге на этом экране</label>
            <div class="watch-controls">${btn("beep","Проверить звук","btn")}<button class="btn primary" type="submit">Сохранить</button></div>
          </form>`)
          const form=$("#watch-settings",modal)
          form.onsubmit=async ev=>{
            ev.preventDefault()
            if(busy){$("#form-error",modal).hidden=false;$("#form-error",modal).textContent="Дождитесь окончания опроса.";return}
            const f=form.elements
            const settings={period:+f.interval.value,cpu:+f.cpu.value,ram:+f.ram.value,sound:f.sound.checked}
            if(settings.sound&&!sound)beep()
            const pin=f.pin.checked
            const change=result&&(pin!==result.continuous||pin&&settings.period!==result.period)
            form.querySelector('[type="submit"]').disabled=true
            const ok=await refresh({period:settings.period,...(change?{continuous:pin,target:result.target}:{})})
            if(!local())return
            if(!ok){
              if(form.isConnected){
                $("#form-error",modal).hidden=false
                $("#form-error",modal).textContent=problem
                form.querySelector('[type="submit"]').disabled=false
              }
              return
            }
            warnCPU=settings.cpu;warnRAM=settings.ram;sound=settings.sound
            for(const [k,v] of Object.entries(settings))save(pref(k),v)
            if(form.isConnected)modal.close()
            render()
          }
          break
        }
        case "status":
          panel("Источники данных",dl([["Профиль",profile.name],["Сервер",profile.host+":"+profile.cluster_port],
            ["Версия агента",s?.version||"—"],["Опрос RAS",result?.error||problem||"Успешно"],
            ["Последний снимок",s?clock(s.stamp):"Нет данных"],["Лицензии",result?.license_error?"Ошибка":result?.licenses?clock(result.licenses.stamp):"Нет данных"],
            ["Windows",machine?.local?clock(machine.stamp):!panelAccounts.can("windows")?"Нет прав":machine?.local===false?"Удалённый сервер":"Нет замера"],
            ["Фоновый сбор",result?.continuous?"Включён":"Выключен"]])+
            (s?.warning?note(s.warning):"")+(s?.missing.length?note("Отсутствуют данные · "+s.missing.join(", ")):"")+
            note("Время указано в часовом поясе браузера. Ошибка опроса RAS сама по себе не означает остановку кластера."),
            btn("settings","Настроить","btn")+cta("reload","Обновить"))
          break
        case "bases":
          panel("Базы кластера",list(s.bases.map((b,j)=>row("db:"+j,b.name,count(b.total)))),link(href("bases"),"Открыть список баз"))
          break
        case "db":{
          const b=s.bases[idx]
          panel(b.name,dl([["Сеансы",b.total],["Фоновые",b.background],["Спящие",b.sleeping],["Конфигуратор",b.designer],
            ["Ждут блокировку",b.waiting||(s.missing.includes("ожидания")?null:0)],
            ["Вызовы дольше 60 с",b.long||(s.missing.includes("длительность вызова")?null:0)]])+
            details(s.affected.filter(r=>r.base===b.id)),b.id&&available?link(href("session",b.id),"Сеансы базы"):"")
          break
        }
        case "incident":{
          const waits=s.affected.filter(r=>r.ls||r.dbms).sort((a,b)=>a.since-b.since)
          const ids=[...new Map(waits.filter(r=>r.holder).map(r=>[r.holder,r])).values()]
          const owners=available?ids.map(r=>link(linkToSession(r.holder),"Открыть № "+r.ls)).join(""):""
          const long=s.affected.filter(r=>!r.ls&&!r.dbms).sort((a,b)=>b.call-a.call)
          panel(waits.length?"Ожидания в кластере":"Долгие вызовы",
            (waits.length?note("Время ожидания отсчитывается с первого наблюдения. Длительность вызова может быть больше.")+details(waits):"")+
            (long.length?"<h3>Вызовы дольше 60 с без ожидания</h3>"+details(long):"")+
            note("«Принять» отмечает событие на этом экране. Сеансы продолжают работать."),owners+ack)
          break
        }
        case "session":{
          const r=s.affected[idx]
          panel("Сеанс № "+(r.no||"—"),dl([["База",byBase(r.base)?.name],["PID",r.pid],["Вызов, мс",r.call],["Время СУБД, мс",r.sql],
            ["Блокировка 1С",r.ls||"—"],["Ожидание СУБД",r.dbms||"—"],["Наблюдаем с",clock(r.since)],
            ["Блокирующий сеанс",r.holder?"№ "+r.ls+(r.owner_pid?" · PID "+r.owner_pid:""):"Не установлен"]]),
            (available?link(linkToSession(r.id),"Сеанс в консоли")+(r.holder?link(linkToSession(r.holder),"Открыть № "+r.ls):""):"")+cta("incident","К списку"))
          break
        }
        case "resources":
          panel("Сервер и рабочие процессы",(machine?.local?dl([["Загрузка ЦП",machine.cpu==null?"Идёт замер":machine.cpu+" %"],
            ["Свободно памяти",gb(machine.free)+" ГБ"],["Всего памяти",gb(machine.total)+" ГБ"]]):
            note(!panelAccounts.can("windows")?"Нужно право на просмотр Windows.":"Нет данных Windows с узла профиля. Показаны процессы кластера по RAC."))+
            list(s.processes.map((p,j)=>row("process:"+j,(p.host||"")+" · PID "+(p.pid||"—"),count(p.total)))),
            link(href("process"),"Процессы")+(a.action==="resources"?ack:""))
          break
        case "process":{
          const p=s.processes[idx]
          panel("Рабочий процесс · PID "+p.pid,dl([["Узел",p.host],["Память, КБ",p.memory],["Состояние",p.running],
            ["Соединения",p.connections],["Сеансы",p.total]]),available?link(href("session",p.id),"Сеансы процесса"):"")
          break
        }
        case "licenses":{
          const l=result.licenses
          panel("Клиентские лицензии",(l?dl([["Замер",clock(l.stamp)],["Назначения",l.used],
            ...l.peaks.map(p=>["Пик за "+p.days+" дн.",p.peak]),...l.pools.map((p,i)=>["Пул "+(i+1),p.used+" / "+(p.capacity??"лимит неизвестен")+(p.expires?" · до "+p.expires:"")])]):"")+
            note(result.license_error?"Опрос не завершён. Предыдущие значения могут устареть.":"Остаток на основном экране рассчитывается для одного известного клиентского пула."),
            link(href("licenses"),"Учёт лицензий")+(a.action==="licenses"?ack:""))
          break
        }
        case "events":
          panel("События · "+ranges[minutes],list(result.events.map((e,j)=>row("event:"+j,e.label,calendar(e.stamp)+" "+clock(e.stamp))))+
            note(result.events.length?"До 100 последних событий за выбранный период.":"За выбранный период событий нет."))
          break
        case "event":{
          const e=result.events[idx], b=e.base?s.bases.findIndex(b=>b.id===e.base):-1
          panel(calendar(e.stamp)+" · "+clock(e.stamp),note(e.label),btn("events","Все события","btn")+(b>=0?cta("db:"+b,"База сейчас"):""))
          break
        }
      }
    }

    async function readMachine(target){
      if(!panelAccounts.can("windows"))return
      try{
        const result=await api("/api/cluster/watch/windows",{server_id:server,target})
        if(!local()||target!==data.target)return
        host=result
      }catch{if(local())host=null}
    }
    async function refresh(extra={}){
      if(!local()||busy)return false
      clearTimeout(timer)
      clearTimeout(resourceTimer)
      busy=true
      const reload=$('[data-watch="reload"]',el)
      reload.disabled=true
      info.textContent="Получаю данные…"
      try{
        const res=await api("/api/cluster/watch",{server_id:server,minutes,period,target:data?.target,...extra})
        if(!local()||res.server!==server)return false
        if(data&&data.cluster!==res.cluster){accepted=heard="";host=null}
        data=res
        minutes=extra.minutes||minutes
        lastContact=Date.now()
        period=data.period
        problem=""
        await readMachine(data.target)
        if(!local())return false
        if(host?.local&&host.cpu==null)resourceTimer=setTimeout(async()=>{
          await readMachine(data.target)
          if(local())render()
        },1200)
        return true
      }catch(e){
        if(!local())return false
        problem=e.message
        host=null
        return false
      }finally{
        busy=false
        if(local()){
          reload.disabled=false
          render()
          timer=setTimeout(()=>refresh(),period*1000)
        }
      }
    }
    async function selectRange(m){
      if(!busy&&await refresh({minutes:m}))save(pref("minutes"),minutes)
    }
    el.addEventListener("change",e=>{
      if(e.target.id==="watch-range")selectRange(+e.target.value)
    },opts)
    el.addEventListener("click",ev=>{
      const key=ev.target.closest("[data-watch]")?.dataset.watch
      if(!key)return
      if(key.startsWith("range:"))selectRange(+key.split(":")[1])
      else if(key==="theme"){dark=!dark;save("theme",dark?"dark":"light");render()}
      else if(key==="wide")wide(!wall)
      else if(key==="reload")refresh({manual:true})
      else show(key)
    },opts)
    tick=setInterval(()=>{
      if(!local())return
      const time=$("time",board)
      if(time)time.textContent=clock(now())
      if(!data)return
      if(stale()!==lastStale)render()
      else if(stale()&&watching()){
        const delta=$(".elapsed b",board)
        if(delta)delta.textContent=elapsed(Math.max(0,now()-watching().stamp))
      }
    },1000)
    document.addEventListener("visibilitychange",()=>{
      if(!document.hidden&&Date.now()-lastContact>=period*1000)refresh()
    },opts)
    refresh()
  }
  return {mount,leave}
})()
