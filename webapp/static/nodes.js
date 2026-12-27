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
    if (directory.links || directory.peers.length) options.push('<option value="settings">Связи…</option>')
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
    if (!box.querySelector("#node-rows")) box.innerHTML=settings()
    const rows=box.querySelector("#node-rows")
    const peers=[...directory.peers].sort((a,b)=>Number(needsAnswer(b))-Number(needsAnswer(a)))
    const html=peers.length ? table(["Сервер","Адрес","Доступность","Связь","Управление","Действия"],peers.map(row),"","node-table") :
      '<p class="sub node-body">Отправьте запрос по адресу другого сервера или включите приём подключений на этом компьютере.</p>'
    if (rows.dataset.render!==html) {
      const focused=document.activeElement?.closest("#node-rows [data-node]")
      rows.innerHTML=html
      rows.dataset.render=html
      if (focused) {
        const id=focused.closest("[data-peer]").dataset.peer
        rows.querySelector('[data-peer="'+id+'"] [data-node="'+focused.dataset.node+'"]')?.focus({preventScroll:true})
      }
    }
    if (!directory.links) return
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
      if (res.status===401) return panelAccounts.invalidate()
      if (!res.ok) throw new Error()
      const data=await res.json()
      if (!panelAccounts.sameAccount(data.identity)) return
      if (!busy) { directory=data; update() }
    } catch {
      picker.title="Список диспетчеров недоступен"
      if (!directory && $("#node-settings")) $("#node-settings").textContent="Нет связи с локальным диспетчером. Повторяем подключение…"
    } finally { loading=false }
  }

  function recoveryInfo(p) {
    if (p.state!=="linked") return ""
    if (!p.outgoing) return p.online ? "" : '<div class="sub">'+
      (directory.listening ? "Ожидаем подключения с другой стороны" : "Приём отключён")+'</div>'
    const r=p.recovery
    if (!r) return ""
    let text=""
    if (r.status==="connecting") text=r.attempts ? "Подключаемся, попытка "+r.attempts+"…" : "Подключаемся…"
    else if (r.status==="waiting") {
      const n=(r.attempts+1)+(r.max_attempts ? " из "+r.max_attempts : "")
      text="Попытка "+n+" в\u00a0"+new Date(r.next_at*1000).toLocaleTimeString("ru-RU")
    } else if (r.status==="exhausted") text="Лимит попыток исчерпан ("+r.attempts+")"
    else if (!r.enabled) text="Восстановление вручную"
    return (text ? '<div class="sub node-retry">'+esc(text)+'</div>' : "")+
      (directory.links ? '<button type="button" class="textbtn" data-node="recovery">Восстановление связи</button>' : "")
  }

  function recoveryForm(peer) {
    const r=peer.recovery
    openModal("Восстановление связи",'<form class="form" id="node-recovery">'+
      '<strong>'+esc(label(peer))+'</strong>'+
      '<label class="risk-check neutral"><input type="checkbox" name="enabled"'+(r.enabled ? " checked" : "")+
      '><span>Автоматически подключаться после обрыва</span></label>'+
      '<div class="formcols"><label>Первая пауза, с<input type="number" name="initial_delay" min="1" max="3600" required value="'+r.initial_delay+'"></label>'+
      '<label>Максимальная пауза, с<input type="number" name="max_delay" min="1" max="3600" required value="'+r.max_delay+'"></label></div>'+
      '<small id="node-pause-hint">Укажите от 1 до 3600 секунд. После каждой неудачи пауза удваивается до максимума. Для постоянной паузы задайте одинаковые значения.</small>'+
      '<label>Лимит попыток<input type="number" name="max_attempts" min="0" max="1000" required value="'+r.max_attempts+'">'+
      '<small>От 1 до 1000 или 0 без ограничения. После подключения счётчик обнуляется.</small></label>'+
      '<small id="node-manual-hint" hidden>При запуске Диспетчер подключится один раз. После обрыва нажмите «Подключиться сейчас» в строке сервера.</small>'+
      actions("Сохранить")+'</form>')
    const form=$("#node-recovery"), fields=form.elements
    const sync=()=>{
      for (const input of form.querySelectorAll('input[type="number"]')) input.disabled=!fields.enabled.checked
      $("#node-manual-hint").hidden=fields.enabled.checked
      $("#node-pause-hint").hidden=!fields.enabled.checked
      fields.max_delay.setCustomValidity(fields.initial_delay.valueAsNumber>fields.max_delay.valueAsNumber ?
        "Максимальная пауза не может быть короче первой." : "")
    }
    form.oninput=sync
    sync()
    form.onsubmit=event=>{
      event.preventDefault()
      if (busy || pending) return
      const data={id:peer.id,code:peer.code,enabled:fields.enabled.checked}
      for (const key of ["initial_delay","max_delay","max_attempts"])
        data[key]=data.enabled ? fields[key].valueAsNumber : r[key]
      void run("recovery",form.querySelector('[type="submit"]'),data)
    }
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
      } else if (p.online && !p.version) control="Обновите оба диспетчера до 1.6.57 или новее"
      else if (p.online) actions=btn("request","Запросить управление","primary")
      if (directory.updates && (p.managing || p.managed)) {
        actions+=btn("auto-update",p.auto_update?"Отключить обновление":"Включить обновление")
        if (p.managing && p.auto_update && p.online && p.version!==directory.version)
          actions+=btn("retry-update","Проверить обновление")
      }
      actions+=btn("remove","Удалить связь")
      if (!p.online && p.recovery && p.recovery.status!=="connecting")
        actions=btn("reconnect","Подключиться сейчас","primary")+actions
    } else if (p.state==="blocked") {
      state="Заблокирован"
      actions=btn("unblock","Разблокировать")
    } else {
      state="Запрос отклонён"
      actions=btn("remove","Убрать")
    }
    if (!directory.links) actions=p.managing ? (p.online ? '<a class="btn primary" href="/nodes/'+p.id+'/#bases">Управлять</a>' : "")+btn("mcp","Скопировать URL MCP") : ""
    else if (p.state!=="blocked") actions+=btn("block","Заблокировать","danger")
    return {attrs:' data-peer="'+p.id+'"',cells:[
      '<strong>'+esc(p.name)+'</strong><div class="sub" title="'+p.id+'">'+p.id.slice(0,8)+'</div>',
      esc(p.host ? p.host+":"+p.port : p.ip)+'<div class="sub">'+(p.outgoing ? "Исходящая" : "Входящая")+'</div>',
      '<span class="node-status '+(p.online ? "online" : "")+'" title="'+esc(p.error)+'">'+(p.online ? "На связи" : "Нет связи")+'</span>'+recoveryInfo(p),
      state+(p.version?'<div class="sub">Версия '+esc(p.version)+'</div>':""),
      control+((p.managing || p.managed) ? '<div class="sub">'+esc(p.auto_update ? p.update_note || "Автообновление включено" : "Автообновление выключено")+'</div>':""),
      '<div class="actions">'+actions+'</div>'
    ]}
  }

  function settings() {
    if (!directory.links) return panel("Доступные серверы",'<div id="node-rows"></div>')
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
      if (cmd==="recovery") return recoveryForm(peer)
      data={id:peer.id, code:peer.code, request:peer.request}
      if (cmd==="auto-update") data.enabled=!peer.auto_update
      const name="«"+label(peer)+"»"
      const prompt={
        accept:"Код на обоих серверах совпадает? Сверьте его с администратором "+name+" перед принятием связи.\n\n"+codeText(peer),
        allow:"Разрешить "+name+" полное управление этим компьютером до отзыва? Пользователи этого сервера смогут входить со своими правами, вплоть до управления Windows и выдачи токенов MCP. По умолчанию сервер также устанавливает обновления Диспетчера.",
        remove:peer.state==="linked" && "Удалить связь с "+name+"? Потребуется новый запрос связи.",
        end:(peer.managing || peer.managed) && "Завершить управление? Сеансы и передачи прервутся. Выданные через связь токены MCP перестанут работать.",
        block:"Заблокировать сертификат "+name+" и все подключения с IP "+peer.ip+"? Связи с другими серверами по этому адресу тоже будут удалены."
      }[cmd]
      if (prompt && !confirm(prompt)) return
    }
    button.disabled=busy=true
    const form=button.form
    if (cmd==="recovery") pending=true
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
      if (cmd==="recovery") modal.close()
      if (cmd==="join") {
        form.reset()
        $("#node-rows").scrollIntoView({block:"start"})
      }
      directory=result
      update()
      showNotice(({save:"Настройки сохранены.",join:"Запрос отправлен. Сверьте код на двух диспетчерах.",
        accept:"Связь принята.",reject:"Запрос отклонён.",remove:"Запись удалена.",request:"Запрос управления отправлен.",
        allow:"Управление разрешено.",end:peer?.requested || peer?.incoming ? "Запрос закрыт." : "Управление завершено.",
        "auto-update":"Настройка обновления сохранена.","retry-update":"Запрошена проверка версии.",
        recovery:"Настройки восстановления сохранены.",reconnect:"Подключаемся к серверу…",
        block:"Сертификат и IP заблокированы.",unblock:"Блокировка снята. Можно отправить новый запрос."})[cmd])
    } catch (e) {
      const error=cmd==="recovery" && button.isConnected && $("#form-error")
      if (error) {
        error.textContent=e.message
        error.hidden=false
        error.focus()
      } else showNotice(e.message,true)
    } finally {
      if (cmd==="recovery") pending=false
      busy=false
      button.disabled=false
      void load()
    }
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
      document.addEventListener("visibilitychange",load)
      window.addEventListener("pageshow",event=>{if (event.persisted) void load()})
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
