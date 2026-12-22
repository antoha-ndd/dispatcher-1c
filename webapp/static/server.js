"use strict"

// Tokens, directory contents and command history live only in this page.
const serverTools = (() => {
  const tabs={list:"Файлы",terminal:"Терминал",processes:"Процессы",services:"Службы Windows"}
  const serviceState={Running:"Работает",Stopped:"Остановлена",Paused:"Приостановлена",
    "Start Pending":"Запускается","Stop Pending":"Останавливается"}
  const startup={Auto:"Авто",Manual:"Вручную",Disabled:"Отключена"}
  const columns={
    processes:[["name","Процесс"],["pid","PID"],["session","Сеанс"],["memory","Память"],["cpu","Время ЦП, с"]],
    services:[["display","Служба"],["state","Состояние"],["mode","Запуск"],["pid","PID"],["account","Учётная запись"]]
  }
  const button=(label,action,icon="",style="",disabled=false)=>
    btn(label,action,icon,style,"",disabled).replace("data-cmd","data-server")
  const submit=label=>`<button type="submit" class="btn primary">${esc(label)}</button>`
  const byId=id=>document.getElementById("srv-"+id)
  const collator=new Intl.Collator("ru",{numeric:true,sensitivity:"base"})
  let root, auth, view, commander, terminal, busy, editor, serial=0
  const monitor=createFileMonitor(request)
  let rows=[], sorted, filter="", count=100

  async function request(action,body={},options={}) {
    const requestPage=serial
    const session=!options.background && (action==="logout" || action.startsWith("terminal-") || view!=="list") && auth?.session
    const url="/api/server/"+action
    const headers={"Content-Type":"application/json","X-CSRF":state.token,...options.headers}
    if (session) headers["X-Server-Session"]=session
    const response=await fetch(url,{
      method:"POST",cache:"no-store",credentials:"same-origin",keepalive:action==="logout" || !!options.keepalive,
      headers,body:options.file ?? JSON.stringify(body)
    })
    const data=await response.json()
    if (!options.background && requestPage!==serial) throw new Error("Раздел закрыт.")
    if (!response.ok) {
      if (response.status===403 && session && auth?.session===session) {
        lock()
        if (view!=="list" && root?.isConnected) byId("view").replaceChildren()
      }
      throw new Error(data.error || "Запрос отклонён.")
    }
    return data
  }
  function message(text="",error=false) {
    const note=byId("message")
    if (!note) return
    note.textContent=text
    note.classList.toggle("err",error)
    note.hidden=!text
  }
  async function run(task) {
    if (busy) return
    const id=serial
    busy=true
    message()
    root.setAttribute("aria-busy","true")
    try { await task() }
    catch (e) {
      if (root?.isConnected && serial===id) {
        const inline=byId("problem")
        if (inline) inline.textContent=e.message
        else message(e.message,true)
      }
    } finally {
      if (id===serial) { busy=false; root?.removeAttribute("aria-busy") }
    }
  }
  function lock() {
    if (terminal) clearTimeout(terminal.timer)
    auth=terminal=null
    byId("admin")?.remove()
  }
  function logout() {
    if (auth) request("logout").catch(()=>{})
    lock()
  }
  function leave() {
    if (!root) return true
    if (busy || (editor && editor.text!==byId("text")?.value) || terminal?.id) {
      if (!confirm("Покинуть раздел? Терминал закроется, несохранённые правки будут потеряны. Начатые файловые операции могут продолжиться.")) return false
    }
    root=null
    monitor.detach()
    commander=editor=null
    rows=[]
    serial++
    logout()
    return true
  }
  function mount(element) {
    if (root===element) return
    root=element
    busy=false
    lock()
    root.onclick=e=>{
      const control=e.target.closest("[data-server]")
      if (control) run(()=>act(control.dataset.server,control))
    }
    root.onsubmit=e=>{
      e.preventDefault()
      run(()=>act(e.target.id.slice(4)))
    }
    root.oninput=e=>{
      if (e.target===byId("search")) {filter=e.target.value;count=100;draw()}
    }
    run(()=>show("list"))
  }
  async function show(tab) {
    view=tab
    filter=""
    sorted={key:columns[tab]?.[0][0],dir:1}
    rows=[]
    const admin=auth?`<span id="srv-admin"><span class="sub">${esc(auth.user)}</span> ${button("Завершить сеанс","logout")}</span>`:""
    root.innerHTML=head(auth?.host || "Сервер",admin)+
      `<nav class="view-switch" aria-label="Инструменты сервера">${Object.entries(tabs).map(([id,title])=>
        `<button type="button" data-server="${id}" ${tab===id?'aria-current="page"':""}>${title}</button>`).join("")}</nav>
      <div id="srv-message" class="notice" role="status" hidden></div><div id="srv-view"></div>`
    if (view!=="list" && !auth) {
      message("Подключаемся к серверу…")
      auth=await request("login")
      return show(tab)
    }
    if (view==="terminal") return showTerminal()
    if (view==="list") {
      commander ??= createCommander({request,run,edit,download,message,monitor,
        available:()=>!busy && !editor, connected:()=>view==="list" && !!root})
      return commander.mount(byId("view"))
    }
    byId("view").innerHTML=`<section class="panel">
      <div class="srv-bar">
        <input id="srv-search" class="filter" type="search" aria-label="Поиск" placeholder="${view==="processes"?"Название или PID":"Название, PID или учётная запись"}">
        ${button("Обновить","refresh","refresh")}
      </div>
      <div id="srv-results"></div></section>`
    await load()
  }
  async function load() {
    message("Чтение данных сервера…")
    rows=(await request(view)).rows
    count=100
    draw()
    message()
  }
  function cells(row) {
    if (view==="processes") return [esc(row.name),row.pid,row.session,archiveBytes(row.memory),row.cpu??"—",
      row.protected?'<span class="sub">Защищён</span>':button("Завершить","terminate","stop","danger subtle")]
    const running=row.state==="Running", stopped=row.state==="Stopped", enabled=row.mode!=="Disabled"
    const actions=row.protected?'<span class="sub">Защищена</span>':
      (running && row.canStop?button("Остановить","stop","stop","subtle")+(enabled?button("Перезапустить","restart","refresh","subtle"):""):
        stopped && enabled?button("Запустить","start","run","subtle"):"—")
    return [esc(row.display)+`<div class="sub">${esc(row.name)}</div>`,
      `<span class="${running?"srv-ok":""}">${esc(serviceState[row.state] || row.state)}</span>`,
      esc(startup[row.mode] || row.mode),row.pid||"—",esc(row.account).replace("\\","\\<wbr>"),`<div class="srv-controls">${actions}</div>`]
  }
  function draw() {
    const needle=filter.trim().toLowerCase()
    const matches=rows.map((row,i)=>({row,i})).filter(({row:r})=>
      [r.name,r.display,r.pid,r.account,serviceState[r.state]].some(x=>String(x??"").toLowerCase().includes(needle)))
    const {key,dir}=sorted
    matches.sort(({row:a},{row:b})=>dir*(typeof a[key]==="number" && typeof b[key]==="number"?a[key]-b[key]:collator.compare(a[key]??"",b[key]??"")))
    const labels=columns[view].map(([,label])=>label).concat("Действия")
    const target=byId("results")
    target.innerHTML=(matches.length ? table(labels,matches.slice(0,count).map(({row,i})=>({
        attrs:` data-row="${i}"`,cells:cells(row)
      })),"","srv-"+view) : empty("search",needle?"Совпадений нет":"Список пуст"))+
      `<div class="panel-foot"><span>Показано ${Math.min(count,matches.length)} из ${matches.length}</span>
      ${matches.length>count?button("Показать ещё","more","","subtle"):""}</div>`
    target.querySelectorAll("th").forEach((th,i)=>{
      if (i===labels.length-1) return
      const [field,label]=columns[view][i]
      const active=key===field
      if (active) th.setAttribute("aria-sort",dir===1?"ascending":"descending")
      th.innerHTML=`<button type="button" data-server="sort" data-field="${field}">${label}${active?ico(dir===1?"up":"down"):""}</button>`
    })
  }

  function download(ref) {
    // Let the browser stream directly to disk, without a key or filename in the URL.
    const form=document.createElement("form")
    form.method="post"
    form.action="/api/server/download"
    form.target="_blank"
    form.rel="noopener"
    for (const [name,value] of Object.entries({...ref,csrf:state.token})) {
      const input=document.createElement("input")
      input.type="hidden"
      input.name=name
      input.value=value
      form.append(input)
    }
    root.append(form)
    form.submit()
    form.remove()
    monitor.wake(180)
  }
  async function edit(row,ref,preview=false) {
    const dialog=document.createElement("dialog")
    dialog.id="srv-editor"
    dialog.setAttribute("aria-labelledby","srv-title")
    dialog.innerHTML=`<div class="dialog-title"><h2 id="srv-title">${preview?"Просмотр · ":""}${esc(row.name)}</h2>${button("Закрыть","close","close")}</div>
      <div class="srv-bar"><label>Кодировка <select id="srv-encoding" class="filter">
        <option value="">Авто</option><option>utf-8</option><option>utf-8-sig</option><option>utf-16</option><option>cp1251</option><option>cp866</option>
      </select></label>${button("Прочитать","reread","refresh")}${button("Скачать","editor-download","download")}
      ${preview?"":button("Сохранить","save","check","primary",true)}</div>
      <div id="srv-problem" role="alert"></div><textarea id="srv-text" disabled spellcheck="false" aria-label="Текст файла"></textarea>`
    root.append(dialog)
    byId("text").readOnly=preview
    dialog.oncancel=e=>{e.preventDefault();if(!busy) closeEditor()}
    dialog.onkeydown=e=>{
      if (e.ctrlKey && e.key.toLowerCase()==="s") {e.preventDefault();run(()=>act("save"))}
    }
    dialog.showModal()
    editor={...ref,text:""}
    await readEditor()
  }
  function discardText() {
    return editor.text===byId("text").value || confirm("Отменить несохранённые изменения?")
  }
  function closeEditor() {
    if (!discardText()) return
    byId("editor").close()
    byId("editor").remove()
    editor=null
  }
  async function readEditor() {
    if (!discardText()) return
    const {path,revision}=editor
    const data=await request("read",{path,revision,encoding:byId("encoding").value})
    const field=byId("text")
    field.value=data.text
    editor={path,revision,encoding:data.encoding,digest:data.digest,text:field.value}
    byId("encoding").value=data.encoding
    field.disabled=false
    field.focus()
    byId("problem").textContent=""
    if (!field.readOnly) $('[data-server="save"]',byId("editor")).disabled=false
  }
  async function save() {
    if (!editor.digest || byId("text").readOnly) return
    if (editor.encoding!==byId("encoding").value) throw new Error("Сначала прочитайте файл в выбранной кодировке.")
    const field=byId("text")
    field.readOnly=true
    try {
      await request("write",{...editor,text:field.value})
      editor.text=field.value
    } finally {field.readOnly=false}
    closeEditor()
    await commander.refresh()
    message("Файл сохранён.")
  }
  function showTerminal() {
    const active=!!terminal?.id
    byId("view").innerHTML=`<section class="panel">
      <div class="srv-bar"><select id="srv-shell" aria-label="Оболочка" class="filter" ${active?"disabled":""}>
      <option value="cmd">CMD</option><option value="powershell">PowerShell</option></select>
      ${active?button("Остановить","term-stop","stop","danger"):button("Запустить","term-start","run","primary")}
      ${button("Очистить","term-clear","","subtle")}
      <span class="sub">${active?"Начальная папка":"Рабочая папка"} · ${esc(terminal?.path || commander?.path || "Профиль Диспетчера")}</span></div>
      <pre id="srv-log" tabindex="0" aria-label="Вывод терминала"></pre>
      <form class="srv-bar" id="srv-send"><input class="filter" id="srv-line" aria-label="Команда" placeholder="Введите команду" autocapitalize="off" autocomplete="off" spellcheck="false" ${active?"":"disabled"}>
      ${active?submit("Отправить"):""}</form></section>
      <p class="sub">Построчный ввод. Стрелки вверх и вниз открывают историю команд. Остановка завершит оболочку и дочерние процессы.</p>`
    if (terminal) {
      byId("log").textContent=terminal.log
      byId("shell").value=terminal.shell
      byId("log").scrollTop=byId("log").scrollHeight
    }
    if (active) {
      byId("line").focus()
      byId("line").onkeydown=e=>{
        if (!["ArrowUp","ArrowDown"].includes(e.key)) return
        e.preventDefault()
        terminal.index=Math.max(0,Math.min(terminal.history.length,terminal.index+(e.key==="ArrowUp"?-1:1)))
        e.target.value=terminal.history[terminal.index] || ""
      }
    }
  }
  async function poll(term) {
    if (term!==terminal || !term.id) return
    try {
      const output=await request("terminal-read",{id:term.id,...term.offset})
      if (term!==terminal || !term.id) return
      for (const stream of ["stdout","stderr"]) {
        const part=output[stream]
        if (part.truncated) term.log+="\n[Часть вывода пропущена]\n"
        term.offset[stream]=part.next_offset
        const bytes=Uint8Array.from(atob(part.data),c=>c.charCodeAt(0))
        term.log=(term.log+term.decoder[stream].decode(bytes,{stream:!part.eof})).slice(-300000)
      }
      if (output.stdout.eof && output.stderr.eof) {
        term.id=null
        term.log+="\n"+(output.error || "Терминал завершён · "+(output.exit_code??output.state))
        if (view==="terminal") showTerminal()
        return
      }
      const log=byId("log")
      if (log && log.textContent!==term.log) {
        const follow=log.scrollHeight-log.scrollTop-log.clientHeight<45
        log.textContent=term.log
        if (follow) log.scrollTop=log.scrollHeight
      }
      term.timer=setTimeout(()=>poll(term),view==="terminal"?400:2000)
    } catch(e) {
      if (terminal===term && term.id) {
        message("Нет ответа терминала. "+e.message,true)
        term.timer=setTimeout(()=>poll(term),3000)
      }
    }
  }
  async function act(action,control) {
    if (Object.hasOwn(tabs,action)) return show(action)
    const row=rows[control?.closest("tr")?.dataset.row]
    switch(action) {
      case "logout":
        if (terminal?.id && !confirm("Завершить терминал и выйти?")) return
        logout()
        return show("list")
      case "refresh": return load()
      case "more": count+=100;return draw()
      case "sort":
        sorted={key:control.dataset.field,dir:sorted.key===control.dataset.field?-sorted.dir:1}
        draw()
        return $(`[data-field="${sorted.key}"]`,root)?.focus({preventScroll:true})
      case "close": return closeEditor()
      case "editor-download": return download({path:editor.path,revision:editor.revision})
      case "reread": return readEditor()
      case "save": return save()
      case "term-start": {
        const shell=byId("shell").value, path=commander?.path
        const {id}=await request("terminal-start",{shell,path})
        terminal={shell,path,id,offset:{},log:"",history:[],index:0,decoder:{stdout:new TextDecoder(),stderr:new TextDecoder()}}
        showTerminal()
        return poll(terminal)
      }
      case "term-clear":
        if (terminal) terminal.log=""
        byId("log").textContent=""
        return
      case "term-stop":
        if (!confirm("Завершить оболочку и все её дочерние процессы?")) return
        await request("terminal-stop",{id:terminal.id})
        clearTimeout(terminal.timer)
        terminal.id=null
        return showTerminal()
      case "send": {
        const input=byId("line"),line=input.value
        await request("terminal-send",{id:terminal.id,line})
        terminal.history.push(line)
        terminal.index=terminal.history.length
        if (line===input.value) input.value=""
        input.focus()
        return
      }
      case "terminate":
        if (!confirm(`Завершить ${row.name} (PID ${row.pid})? Несохранённые данные будут потеряны.`)) return
        message("Завершение процесса…")
        await request("terminate",{pid:row.pid,started:row.started,confirm:true})
        return load()
      case "start": case "stop": case "restart":
        if (!confirm(`${control.textContent} службу «${row.display}» (${row.name})?`)) return
        message("Ожидание ответа службы…")
        await request("service",{name:row.name,action,confirm:true})
        return load()
    }
  }
  window.addEventListener("beforeunload",e=>{
    if (monitor.sending || root && (busy || terminal?.id || (editor && editor.text!==byId("text")?.value))) {e.preventDefault();e.returnValue=""}
  })
  window.addEventListener("pagehide",()=>{if(auth) logout()})
  return {mount,leave}
})()
