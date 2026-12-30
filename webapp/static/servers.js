"use strict"

// The URL owns the tab, server and drill-down. Never substitute another profile
// for an unavailable server, even if it is the only one left in the catalog.
const oneCServers=(()=>{
  let root,signature,timer,period=0
  const lists={session:"session",process:"process",bases:"bases",licenses:"licenses",lock:"session",windows:"windows"}
  const admin=["server","rule","manager","service","service-setting","counter","limit","profile","admin","agent-admin","binary-data-storage"]
  const option=(value,title,current)=>'<option value="'+esc(value)+'"'+(current===value?' selected':'')+'>'+esc(title)+'</option>'
  function leave(){
    clearInterval(timer)
    root=null
    overviewTools.leave()
    clusterTools.leave()
    clusterDashboard.leave()
  }
  function mount(el){
    const profiles=(state.servers||[]).filter(s=>s.ras_port||s.temporary)
    const key=JSON.stringify([profiles,state.platforms,state.user?.rights])
    if(root===el && key===signature)return
    leave()
    root=el
    signature=key
    const url=new URLSearchParams(location.hash.split("?")[1])
    const tabs={session:"Сеансы",process:"Процессы",bases:"Базы",licenses:"Лицензии",lock:"Блокировки",
      connection:"Соединения",overview:"Обзор",manage:"Администрирование",events:"Журнал команд",
      ...(panelAccounts.can("windows")?{windows:"Службы Windows"}:{}),...(state.user.admin&&!nodeId?{debug:"Отладка"}:{}),watch:"Дежурный экран"}
    const tab=Object.hasOwn(tabs,url.get("tab"))?url.get("tab"):"session"
    const view=tab==="manage"?(admin.includes(url.get("view"))?url.get("view"):"server"):tab
    const objects=tab==="lock" && url.get("view")==="objects"
    const list=Object.hasOwn(lists,tab)&&!objects?lists[tab]:""
    const watch=tab==="watch", windows=tab==="windows"
    let server=url.get("server")||""
    if(watch&&!server)server=clusterDashboard.preferred(profiles)
    const available=profiles.some(s=>s.id===server)
    const single=!!server&&available&&!windows&&tab!=="debug"
    const fleet=!nodeId&&panelAccounts.can("remote")&&url.get("fleet")==="1"
    const peer=fleet&&!server&&/^\/nodes\/[a-f0-9]{64}\|[a-f0-9]{32}$/.test(url.get("peer"))?url.get("peer"):""
    const versions=[...new Set((state.platforms||[]).map(p=>p.split(/[\\/]/).at(-3)).filter(Boolean))]
    const version=server&&versions.includes(url.get("version"))?url.get("version"):""
    const scope=(id,ver)=>({...(id?{server:id}:{}),...(ver?{version:ver}:{}),...(fleet?{fleet:"1"}:{})})
    const href=(next,extra={})=>{
      if(peer&&!extra.server){
        const [prefix,id]=peer.split("|")
        if(next==="watch")return prefix+"/#monitor?tab=watch&server="+id
        if(!Object.hasOwn(lists,next)||extra.view==="objects")
          return prefix+"/#servers?"+new URLSearchParams({tab:next,server:id,...extra})
        extra={peer,...extra}
      }
      return "#servers?"+new URLSearchParams({tab:next,...scope(server,version),...extra})
    }
    const link=(next,title,active,extra={})=>'<a href="'+esc(href(next,extra))+'" class="rac-tab'+
      (active?' active" aria-current="page':'')+'">'+esc(title)+'</a>'
    const setup=panelAccounts.can("settings")?'<a class="btn" href="#settings/servers">Настроить серверы</a>':""
    const picker=windows||tab==="debug"?'<span class="sub">Компьютер Диспетчера</span>':
      '<label>Сервер 1С<select id="rac-server">'+option("","Все серверы",server||peer)+
      (peer?'<option data-peer="1" value="'+esc(peer)+'" selected>Связанный сервер</option>':"")+
      (server&&!available?option(server,"Сервер недоступен",server):"")+
      profiles.map(s=>option(s.id,s.name+" · "+s.host+":"+s.cluster_port,server)).join("")+'</select></label>'
    const rac=single&&!watch?'<label>Версия RAC<select id="rac-version">'+option("","Автоматически",version)+
      versions.map(v=>option(v,v,version)).join("")+'</select></label>':""
    const active=windows||(!server&&!!list)||single
    const controls=active&&!watch?'<label>Автообновление<select id="rac-interval">'+
      [0,15,30,60,300].map(n=>option(String(n),n===300?"5 минут":n?n+" с":"Вручную",String(period))).join("")+
      '</select></label><button class="btn primary" type="button" id="rac-reload">Обновить</button>':""
    const peers=list&&!server&&!windows&&!nodeId&&panelAccounts.can("remote")?
      '<label class="ov-check"><input id="ov-fleet" type="checkbox" '+(fleet?"checked":"")+'>Связанные диспетчеры</label>':""
    const secondary=tab==="manage"?'<label class="rac-section">Администрирование<select id="rac-more">'+
      admin.map(k=>option(k,clusterTools.tabs[k],view)).join("")+'</select></label>':
      tab==="lock"?'<nav class="rac-tabs rac-subtabs" aria-label="Вид блокировок">'+
        link("lock","Ожидания сеансов",!objects)+link("lock","Объекты блокировок",objects,{view:"objects"})+'</nav>':""
    el.innerHTML='<div class="watch-chrome">'+head(routes.servers,setup)+
      '<section class="panel rac-bar servers-bar">'+picker+peers+rac+controls+'</section>'+
      '<nav class="rac-tabs server-tabs" aria-label="Серверы 1С">'+Object.entries(tabs).map(([k,v])=>link(k,v,k===tab)).join("")+'</nav>'+
      '<label class="rac-section server-mobile">Вкладка<select id="server-tab">'+
      Object.entries(tabs).map(([k,v])=>option(k,v,tab)).join("")+'</select></label>'+
      secondary+'</div><div id="server-pane"></div>'
    $("#server-tab",el).onchange=e=>location.assign(href(e.target.value))
    const pane=$("#server-pane",el)
    if(tab==="debug")return debugTools.services(pane)
    const sub=view!==tab?{view}:objects?{view:"objects"}:{}
    const navigate=id=>{
      const next=!id&&(!list||watch)?"session":tab
      location.hash="#servers?"+new URLSearchParams({tab:next,...scope(id,""),...(next===tab?sub:{})})
    }
    const pickerControl=$("#rac-server",el)
    if(pickerControl)pickerControl.onchange=e=>{
      const value=e.target.value
      if(value.startsWith("/nodes/")){location.hash=href(tab,{peer:value});return}
      if(watch&&value)clusterDashboard.remember(value)
      navigate(value)
    }
    if(rac)$("#rac-version",el).onchange=e=>{
      url.set("version",e.target.value)
      location.hash="#servers?"+url
    }
    if(peers)$("#ov-fleet",el).onchange=e=>{
      if(e.target.checked)url.set("fleet","1")
      else {url.delete("fleet");url.delete("peer")}
      location.hash="#servers?"+url
    }
    if(tab==="manage")$("#rac-more",el).onchange=e=>{location.hash=href(tab,{view:e.target.value})}
    if(watch)return clusterDashboard.mount(pane,{profiles,server,href})
    if(!active){
      const choices=profiles.map(s=>'<a class="btn" href="'+esc(href(tab,{...sub,server:s.id,version:""}))+'">'+esc(s.name)+'</a>').join("")
      pane.innerHTML=empty("cluster",!profiles.length?"Нет профилей с RAS":server?"Сервер недоступен":"Выберите сервер 1С",
        !profiles.length?"Укажите адрес и порт RAS в настройках сервера.":"Раздел «"+tabs[tab]+"» работает с одним профилем.",choices)
      return
    }
    const reload=$("#rac-reload",el)
    function schedule(){
      clearInterval(timer)
      if(period)timer=setInterval(()=>{if(!document.hidden&&!modal.open&&!reload.disabled)reload.click()},period*1000)
    }
    $("#rac-interval",el).onchange=e=>{period=+e.target.value;schedule()}
    const ctx={url,tab,view,list,server,version,href,peer,fleet:fleet&&!server,reload,picker:pickerControl}
    if(list){
      pane.innerHTML='<div id="monitor-tools"></div>'
      overviewTools.mount(pane.firstChild,"servers",ctx)
    }else{
      pane.innerHTML='<div id="cluster-tools"></div>'
      clusterTools.mount(pane.firstChild,ctx)
    }
    schedule()
  }
  return {mount,leave}
})()
