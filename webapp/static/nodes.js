"use strict"

// A tab owns its target. No global selection, cookie or fallback to local APIs.
const nodeId = location.pathname.match(/^\/nodes\/([a-f0-9]{64})\/$/)?.[1] || ""
const nodePrefix = nodeId ? "/nodes/"+nodeId : ""
const nodeMcpUrl = location.origin+nodePrefix+"/mcp"
const nodeDirectory = (() => {
  let directory, busy=false, loading=false
  const picker=document.getElementById("node-switch")
  const groupCode=value=>value.match(/.{4}/g).join(" ")
  const label=peer=>peer.name+" · "+peer.id.slice(0,8)
  const current=()=>directory?.peers.find(peer=>peer.id===nodeId)
  const codeText=peer=>groupCode(peer.code)
  const localSettings="/#nodes"
  const needsAnswer=p=>(p.state==="pending" && !p.outgoing) || p.incoming
  function badge() {
    const link=document.querySelector('#nav a[href$="#nodes"]')
    if (!link || !directory) return
    const n=directory.peers.filter(needsAnswer).length
    link.querySelector("span").textContent=n ? "Связи ("+n+")" : "Связи"
    link.setAttribute("aria-label",n ? "Связи, входящих запросов "+n : "Связи")
  }
  const mcpLink=peer=>location.origin+"/nodes/"+peer.id+"/mcp"

  function update() {
    const local=directory.name+" · здесь"
    const options=['<option value="">'+esc(local)+'</option>']
    const selected=current()
    badge()
    if (nodeId && !selected?.managing) {
      location.replace(localSettings)
      return
    }
    for (const peer of directory.peers.filter(p=>p.managing)) {
      options.push('<option value="'+peer.id+'"'+(!peer.online ? " disabled" : "")+'>'+
        esc(label(peer)+(peer.online ? "" : " · нет связи"))+'</option>')
    }
    options.push('<option value="settings">Связи…</option>')
    const markup=options.join("")
    if (picker.dataset.options!==markup) {
      picker.innerHTML=markup
      picker.dataset.options=markup
      picker.value=nodeId
    }
    picker.title=nodeId ? "Удалённый диспетчер · "+(selected ? label(selected) : nodeId) : local
    picker.classList.toggle("remote",Boolean(nodeId))
    picker.disabled=false
    document.title=$("#crumb").textContent+" · "+(nodeId ? selected ? label(selected) : nodeId.slice(0,8) : "Диспетчер 1С")
    const box=$("#node-settings")
    if (!box || nodeId) return
    if (!box.querySelector("#node-save")) box.innerHTML=settings()
    const rows=box.querySelector("#node-rows")
    const peers=[...directory.peers].sort((a,b)=>Number(needsAnswer(b))-Number(needsAnswer(a)))
    const html=peers.length ? table(["Сервер","Адрес","Доступность","Связь","Управление","Действия"],peers.map(row),"","node-table") :
      '<p class="sub node-body">Отправьте запрос по адресу другого сервера или включите приём подключений на этом компьютере.</p>'
    if (rows.dataset.render!==html) {
      rows.innerHTML=html
      rows.dataset.render=html
    }
    $("#node-listener").textContent=directory.error || (directory.listening ?
      "Приём включён · "+directory.address+":"+directory.port+" · TLS" : "Приём отключён")
  }

  picker.onchange=()=>{
    const choice=picker.value
    picker.value=nodeId
    location.assign(choice==="settings" ? localSettings : (choice ? "/nodes/"+choice : "")+"/#bases")
  }

  async function load() {
    if (busy || loading || document.hidden) return
    loading=true
    try {
      const res=await fetch("/api/nodes",{cache:"no-store"})
      if (!res.ok) throw new Error()
      const data=await res.json()
      if (!busy) { directory=data; update() }
    } catch {
      picker.title="Список диспетчеров недоступен"
      if (!directory && $("#node-settings")) $("#node-settings").textContent="Нет связи с локальным диспетчером. Повторяем подключение…"
    } finally { loading=false }
  }

  function row(p) {
    const btn=(cmd,title,kind="")=>'<button type="button" class="btn '+kind+'" data-node="'+cmd+'">'+title+'</button>'
    const until=t=>'<div class="sub">До '+new Date(t*1000).toLocaleString("ru-RU",{day:"2-digit",month:"2-digit",hour:"2-digit",minute:"2-digit"})+'</div>'
    let state, control="Нет", actions=""
    if (p.state==="pending") {
      state=(p.outgoing ? "Запрос отправлен" : "Запрос связи")+
        '<div class="sub">Код сверки</div><strong class="node-code">'+codeText(p)+'</strong>'+until(p.expires)
      actions=p.outgoing ? btn("remove","Отменить запрос") :
        btn("accept","Принять","primary")+btn("reject","Отклонить")
    } else if (p.state==="linked") {
      state="Связаны"
      if (p.managing) {
        control="Вы управляете"
        actions=(p.online ? '<a class="btn primary" href="/nodes/'+p.id+'/#bases">Управлять</a>' : "")+
          btn("mcp","Скопировать URL MCP")+btn("end","Отказаться от управления")
      } else if (p.managed) {
        control="Управляет вами"
        actions=btn("end","Отозвать управление","danger")
      } else if (p.incoming || p.requested) {
        control=(p.incoming ? "Запрос управления" : "Запрос отправлен")+until(p.deadline)
        actions=p.incoming ? btn("allow","Разрешить","primary")+btn("end","Отклонить") : btn("end","Отменить запрос")
      } else if (p.online) actions=btn("request","Запросить управление","primary")
      actions+=btn("remove","Удалить связь")
    } else if (p.state==="blocked") {
      state="Заблокирован"
      actions=btn("unblock","Разблокировать")
    } else {
      state="Запрос отклонён"
      actions=btn("remove","Убрать")
    }
    if (p.state!=="blocked") actions+=btn("block","Заблокировать","danger")
    return {attrs:' data-peer="'+p.id+'"',cells:[
      '<strong>'+esc(p.name)+'</strong><div class="sub" title="'+p.id+'">'+p.id.slice(0,8)+'</div>',
      esc(p.host ? p.host+":"+p.port : p.ip)+'<div class="sub">'+(p.outgoing ? "Исходящая" : "Входящая")+'</div>',
      '<span class="node-status '+(p.online ? "online" : "")+'" title="'+esc(p.error)+'">'+(p.online ? "На связи" : "Нет связи")+'</span>',
      state,control,'<div class="actions">'+actions+'</div>'
    ]}
  }

  function settings() {
    return panel("Связанные серверы",'<div id="node-rows" aria-live="polite"></div>')+
      '<div class="node-forms">'+panel("Новая связь",'<form class="form node-body" id="node-join" data-form="node-join">'+
        '<div class="formcols"><label>Адрес сервера<input name="host" required placeholder="IP или DNS-имя"></label>'+
        '<label>Порт TLS<input type="number" name="port" min="1" max="65535" value="8793" required></label></div>'+
        '<small>Сверьте код с администратором второго сервера. После принятия связи каждая сторона сможет отдельно запросить управление. Запросы действуют 24 часа.</small>'+
        '<div class="actions"><button type="submit" class="btn primary">Отправить запрос</button></div></form>')+
      panel("Это рабочее место",'<form class="form node-body" id="node-save" data-form="node-save">'+
        '<label>Имя диспетчера<input required maxlength="60" name="name" value="'+esc(directory.name)+'"></label>'+
        '<label class="risk-check neutral"><input type="checkbox" name="enabled"'+(directory.enabled ? " checked" : "")+
        '><span>Принимать подключения от других диспетчеров</span></label>'+
        '<div class="formcols"><label>Локальный IPv4<input name="address" required value="'+esc(directory.address)+'">'+
        '<small>0.0.0.0 — все сетевые интерфейсы</small></label>'+
        '<label>Порт TLS<input type="number" min="1" max="65535" name="port" required value="'+directory.port+'"></label></div>'+
        '<div class="actions"><button type="submit" class="btn primary">Сохранить</button>'+
        '<span class="sub" id="node-listener"></span></div></form>')+
      '</div>'
  }

  async function run(cmd, button, data={}) {
    if (busy || nodeId) return
    const peer=directory.peers.find(item=>item.id===button.closest("[data-peer]")?.dataset.peer)
    if (peer) {
      data={id:peer.id, code:peer.code, request:peer.request}
      const name="«"+label(peer)+"»"
      const prompt={
        accept:"Код на обоих серверах совпадает? Сверьте его с администратором "+name+" перед принятием связи.\n\n"+codeText(peer),
        allow:"Разрешить "+name+" полное управление этим компьютером до отзыва? Это включает Windows, базы 1С и выдачу токенов MCP.",
        remove:peer.state==="linked" && "Удалить связь с "+name+"? Потребуется новый запрос связи.",
        end:(peer.managing || peer.managed) && "Завершить управление? Сеансы и передачи прервутся. Выданные через связь токены MCP перестанут работать.",
        block:"Заблокировать сертификат "+name+" и все подключения с IP "+peer.ip+"? Связи с другими серверами по этому адресу тоже будут удалены."
      }[cmd]
      if (prompt && !confirm(prompt)) return
    }
    button.disabled=busy=true
    const form=button.form
    try {
      if (cmd==="mcp") {
        await navigator.clipboard.writeText(mcpLink(peer))
        showNotice("Адрес MCP скопирован.")
        return
      }
      const result=await api("/api/nodes/"+cmd,data)
      if (form) {
        dirtySettings.delete(form)
        form.classList.remove("is-dirty")
      }
      if (!button.isConnected) return
      if (cmd==="join") {
        form.reset()
        $("#node-rows").scrollIntoView({block:"start"})
      }
      directory=result
      update()
      showNotice(({save:"Настройки сохранены.",join:"Запрос отправлен. Сверьте код на двух диспетчерах.",
        accept:"Связь принята.",reject:"Запрос отклонён.",remove:"Запись удалена.",request:"Запрос управления отправлен.",
        allow:"Управление разрешено.",end:peer?.requested || peer?.incoming ? "Запрос закрыт." : "Управление завершено.",
        block:"Сертификат и IP заблокированы.",unblock:"Блокировка снята. Можно отправить новый запрос."})[cmd])
    } catch (e) { showNotice(e.message,true) }
    finally { busy=false; button.disabled=false; void load() }
  }

  document.addEventListener("click",event=>{
    const button=event.target.closest("#node-settings [data-node]")
    if (button) void run(button.dataset.node,button)
  })
  document.addEventListener("submit",event=>{
    const form=event.target.closest("#node-settings form")
    if (!form) return
    event.preventDefault()
    event.stopImmediatePropagation()
    const data=Object.fromEntries(new FormData(form))
    data.port=Number(data.port)
    if (form.id==="node-save") data.enabled=form.elements.enabled.checked
    void run(form.id.slice(5),form.querySelector("button[type=submit]"),data)
  })

  return {
    badge,
    page:()=>head("Связи")+(nodeId ? panel("Связи диспетчеров",'<div class="node-body">Связи настраиваются только локально. <a href="'+localSettings+'">К настройкам рабочего места</a></div>') :
      '<div id="node-settings">Загрузка связей…</div>'),
    render(){ if (directory) update(); else void load() },
    start(){
      void load()
      setInterval(()=>{if (!document.hidden) void load()},1800)
    },
    title:()=>nodeId ? (current() ? label(current()) : nodeId.slice(0,8)) : "",
  }
})()

function reportMarkup(content) {
  if (!nodeId) return content
  const template=document.createElement("template")
  template.innerHTML=content
  for (const element of template.content.querySelectorAll("*")) {
    if (!/^(A|DIV|SECTION|SPAN|H[2-5]|STRONG|PRE|UL|OL|LI|P|DL|DT|DD|DETAILS|SUMMARY|CODE|BR|SMALL|B|TIME)$/.test(element.tagName)) {
      element.remove()
      continue
    }
    const href=element.getAttribute("href") || ""
    for (const attr of Array.from(element.attributes))
      if (!["class","data-report-section","open","download"].includes(attr.name)) element.removeAttribute(attr.name)
    const match=href.match(/^\/api\/jobs\/([a-f0-9]{32})\/report\.html$/)
    if (element.tagName==="A" && (match || /^\/api\/artifacts\/[a-f0-9]{32}$/.test(href))) {
      element.href=nodePrefix+href
      if (match) { element.dataset.cmd="report"; element.dataset.id=match[1] }
    }
  }
  return template.innerHTML
}
