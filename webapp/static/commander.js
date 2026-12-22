"use strict"

// Per-session state. Directory snapshots are shared, selection and navigation are independent.
function createCommander({request,run,edit,download,message,monitor,available,connected}) {
  const join=(dir,name)=>dir.replace(/\\$/,"")+"\\"+name
  const collator=new Intl.Collator("ru",{numeric:true,sensitivity:"base"})
  const panes=["Левая","Правая"].map((label,id)=>({
    label,id,folder:null,selected:new Set(),matches:[],cursor:null,key:"name",dir:1
  }))
  const other=p=>panes[1-p.id]
  const fields={name:"Имя",size:"Размер",modified:"Изменён"}
  const keys={F2:["rename","Переименовать"],F3:["preview","Просмотр"],F4:["edit","Правка"],F5:["copy","Копировать"],
    F6:["move","Переместить"],F7:["mkdir","Папка"],F8:["delete","Удалить"]}
  const icon=(action,label,name)=>`<button type="button" class="iconbtn" data-file="${action}" aria-label="${label}" title="${label}">${ico(name)}</button>`
  const button=(action,label,name="",style="")=>btn(label,action,name,style).replace("data-cmd","data-file")
  const ref=(p,row)=>({path:join(p.folder.path,row.name),revision:row.revision})
  const selection=p=>p.selected.size?[...p.selected]:p.cursor?[p.cursor]:[]
  let host,active=panes[0],clipboard

  function layout(p) {
    return `<section class="fm-pane" data-pane="${p.id}" aria-label="${p.label} панель">
      <form class="fm-path">
        <select class="filter" aria-label="Диск" name="drive"></select>
        ${icon("up","На уровень выше","up")}
        <input class="filter" name="path" aria-label="Путь на сервере" placeholder="C:\\…" autocomplete="off" spellcheck="false" required>
        <button type="submit" class="iconbtn" title="Перейти" aria-label="Перейти">${ico("chevron")}</button>
        ${icon("refresh","Обновить папку","refresh")}
      </form>
      <div class="fm-find"><strong>${p.label} панель</strong>
        <input type="search" class="filter" name="filter" aria-label="Поиск в папке" placeholder="Поиск в папке…" autocomplete="off">
      </div>
      <div class="fm-scroll" tabindex="0" aria-label="Список файлов"></div>
      <div class="fm-info"><span></span><span></span></div>
    </section>`
  }
  async function mount(container) {
    host=container
    host.innerHTML=`<div class="fm">
      <div class="fm-tools">
        ${button("choose","Загрузить с ПК","upload","primary")}
        <input type="file" id="srv-upload" multiple hidden>
        ${button("download","Скачать","download")}${button("create","Новый файл","add")}
        <button type="button" class="btn" data-history aria-expanded="false" aria-controls="fm-operations">Операции · 0</button>
        <div class="fm-clipboard">
          ${button("remember","В буфер","","subtle")}${button("cut","Вырезать","","subtle")}
          ${button("paste","Вставить","","subtle")}${icon("cancel","Очистить буфер","close")}
        </div>
      </div>
      <div class="fm-operation-error" role="alert" hidden></div>
      <section id="fm-operations" class="fm-operations" aria-label="Файловые операции" hidden>
        <div class="fm-no-jobs">Нет недавних операций</div><div class="fm-op-rows"></div>
      </section>
      <div class="fm-switch">${panes.map(p=>`<button type="button" data-file="switch" data-id="${p.id}">${p.label}</button>`).join("")}</div>
      <div class="fm-panes">${panes.map(layout).join("")}</div>
      <div class="fm-keys">${Object.entries(keys).map(([key,[action,label]])=>
        `<button type="button" class="btn${action==="delete"?" danger":""}" data-file="${action}"><kbd>${key}</kbd>${label}</button>`).join("")}
      </div>
      <div class="fm-help">Tab переключает панели · Пробел выделяет файлы · Перетащите файлы с компьютера в нужную папку</div>
    </div>`
    for (const p of panes) {
      p.node=$(`[data-pane="${p.id}"]`,host)
      p.list=$(".fm-scroll",p.node)
      p.search=$('[type="search"]',p.node)
      const form=$("form",p.node)
      p.path=form.elements.path
      p.drive=form.elements.drive
      form.onsubmit=e=>{
        e.preventDefault()
        e.stopPropagation()
        run(()=>load(p,p.path.value.trim(),true))
      }
      p.drive.onchange=()=>{
        if (available()) run(()=>load(p,p.drive.value,true))
        else p.drive.value=p.folder?.path.slice(0,3) || ""
      }
      p.path.onblur=()=>{
        if (p.folder && p.path.value===p.folder.path) p.path.scrollLeft=p.path.scrollWidth
      }
      p.search.oninput=()=>{if (p.folder) {p.selected.clear();p.cursor=null;draw(p)}}
      p.node.addEventListener("focusin",()=>activate(p))
      p.node.onpointerdown=()=>activate(p)
      p.list.onchange=e=>{
        if (e.target.matches("[data-all]")) selectAll(p,e.target.checked)
        if (e.target.matches("[data-select]")) {
          point(p,+e.target.dataset.select)
          toggle(p,p.cursor)
        }
      }
      p.node.ondragover=e=>{
        if (!e.dataTransfer.types.includes("Files")) return
        e.preventDefault()
        const ready=available() && p.folder
        e.dataTransfer.dropEffect=ready?"copy":"none"
        p.node.classList.toggle("fm-drop",!!ready)
      }
      p.node.ondragleave=e=>{if (!p.node.contains(e.relatedTarget)) p.node.classList.remove("fm-drop")}
      p.node.ondrop=e=>{
        e.preventDefault()
        p.node.classList.remove("fm-drop")
        if (!p.folder || !available()) return
        activate(p)
        if ([...e.dataTransfer.items].some(item=>item.webkitGetAsEntry?.()?.isDirectory))
          return message("Для загрузки выберите файлы внутри папки.",true)
        const files=[...e.dataTransfer.files]
        if (files.length) run(()=>upload(p,files))
      }
    }
    const picker=$("#srv-upload",host)
    picker.onchange=()=>{
      const files=[...picker.files]
      picker.value=""
      if (files.length) run(()=>upload(active,files))
    }
    host.onclick=e=>{
      const control=e.target.closest("[data-file]")
      const row=e.target.closest("[data-index]")
      if (row && !e.target.closest("input,label")) point(active,+row.dataset.index)
      if (control) run(()=>act(active,control.dataset.file,control))
      else if (row && !e.target.closest("input,label")) active.list.focus({preventScroll:true})
    }
    host.onkeydown=keyboard
    monitor.attach(host,refreshWhenIdle)
    message("Чтение папок…")
    await refresh()
    if (connected()) active.list.focus({preventScroll:true})
  }
  function refreshWhenIdle() {
    if (!host.isConnected || !connected()) return
    if (!available()) return setTimeout(refreshWhenIdle,300)
    run(refresh)
  }
  function activate(p) {
    active=p
    for (const pane of panes) {
      pane.node.classList.toggle("fm-active",p===pane)
      $(`[data-file="switch"][data-id="${pane.id}"]`,host).setAttribute("aria-pressed",p===pane)
    }
    controls()
  }
  function controls() {
    const chosen=selection(active)
    const single=chosen.length===1
    const file=single && !chosen[0].directory
    const enabled={rename:single,preview:file,edit:file,download:chosen.length,
      choose:active.folder,create:active.folder,mkdir:active.folder,copy:chosen.length && other(active).folder,
      move:chosen.length && other(active).folder,delete:chosen.length,paste:clipboard && active.folder,
      remember:chosen.length,cut:chosen.length}
    for (const [action,enabledNow] of Object.entries(enabled)) {
      const control=$(`[data-file="${action}"]`,host)
      control.disabled=!enabledNow
      if (action==="copy" || action==="move") control.title="В другую панель · "+(other(active).folder?.path || "Папка недоступна")
    }
    const paste=$('[data-file="paste"]',host)
    paste.hidden=$('[data-file="cancel"]',host).hidden=!clipboard
    if (clipboard) paste.textContent=(clipboard.action==="move"?"Переместить сюда":"Вставить")+" · "+clipboard.items.length
    for (const action of ["remember","cut"]) $(`[data-file="${action}"]`,host).hidden=!!clipboard || !active.selected.size
  }
  function display(p,result) {
    if (p.folder?.path!==result.path) p.search.value=""
    p.folder=result
    p.path.value=p.path.title=result.path
    p.path.scrollLeft=p.path.scrollWidth
    const heading=$(".fm-find strong",p.node)
    heading.textContent=p.label+" · "+(result.path.split("\\").pop() || result.path)
    heading.title=result.path
    p.drive.innerHTML=result.drives.map(d=>`<option ${result.path.startsWith(d)?"selected":""}>${esc(d)}</option>`).join("")
    $('[data-file="up"]',p.node).disabled=result.parent===result.path
    p.selected.clear()
    p.cursor=null
    draw(p)
  }
  async function load(p,path,focus=false) {
    message("Чтение папки…")
    try {
      const result=await request("list",{path})
      display(p,result)
      if (focus) p.list.focus({preventScroll:true})
      message()
    } catch (error) {
      if (p.folder) {
        p.path.value=p.folder.path
        p.drive.value=p.folder.path.slice(0,3)
      }
      throw error
    }
  }
  async function refresh() {
    // When both panels point at the same directory they share one immutable snapshot.
    const snapshots=new Map()
    const errors=[]
    for (const p of panes) {
      const path=p.folder?.path
      try {
        if (!snapshots.has(path)) snapshots.set(path,await request("list",{path}))
        display(p,snapshots.get(path))
      } catch (e) {
        if (!connected()) throw e
        p.folder=p.cursor=null
        p.selected.clear()
        p.matches=[]
        p.list.textContent="Папка недоступна. Введите другой путь."
        $(".fm-info",p.node).innerHTML="<span></span><span></span>"
        errors.push(`${p.label} панель. ${e.message}`)
      }
    }
    activate(active)
    if (document.activeElement===document.body) active.list.focus({preventScroll:true})
    message(errors.join(" "),!!errors.length)
  }
  function draw(p) {
    const needle=p.search.value.trim().toLowerCase()
    p.matches=p.folder.rows.filter(row=>row.name.toLowerCase().includes(needle))
    const {dir,key}=p
    p.matches.sort((a,b)=>Number(b.directory)-Number(a.directory) ||
      dir*(key==="size"?a.size-b.size:collator.compare(a[key],b[key])) || collator.compare(a.name,b.name))
    p.count=100
    render(p)
    p.list.scrollTop=0
  }
  function render(p) {
    const headings=Object.entries(fields).map(([field,label])=>{
      const sorted=p.key===field
      return `<th scope="col" ${sorted?`aria-sort="${p.dir===1?"ascending":"descending"}"`:""}>
        <button type="button" data-file="sort" data-field="${field}">${label}${sorted?ico(p.dir===1?"up":"down"):""}</button></th>`
    }).join("")
    p.list.innerHTML=`<table aria-label="${p.label} панель"><thead><tr>
      <th><input type="checkbox" data-all aria-label="Выбрать всё" ${p.matches.length?"":"disabled"}></th>
      ${headings}<th aria-label="Скачивание"></th></tr></thead><tbody>
      ${p.matches.slice(0,p.count).map((row,i)=>`<tr data-index="${i}" ${row===p.cursor?'class="fm-current"':""}>
        <td><input type="checkbox" data-select="${i}" aria-label="Выбрать ${esc(row.name)}" ${p.selected.has(row)?"checked":""}></td>
        <td><button type="button" class="fm-name" data-file="open" title="${esc(row.name)}">${ico(row.directory?"folder":"report")}<span>${esc(row.name)}</span></button></td>
        <td>${row.directory?"Папка":archiveBytes(row.size)}</td>
        <td title="${esc(date(row.modified,true))}">${esc(date(row.modified))}</td>
        <td>${row.directory?"":icon("get","Скачать","download")}</td>
      </tr>`).join("")}</tbody></table>
      ${p.matches.length?"":`<p class="fm-empty">${p.search.value?"Совпадений нет":"Список пуст"}</p>`}
      ${p.matches.length>p.count?button("more","Показать ещё","","subtle"):""}`
    info(p)
  }
  function info(p) {
    const all=$("[data-all]",p.node)
    all.checked=!!p.matches.length && p.selected.size===p.matches.length
    all.indeterminate=p.selected.size>0 && !all.checked
    const selected=[...p.selected]
    const bytes=selected.some(row=>row.directory)?"":" · "+archiveBytes(selected.reduce((n,r)=>n+r.size,0))
    const chosen=p.selected.size?`Выбрано ${p.selected.size}${bytes}`:""
    const [summary,space]=$(".fm-info",p.node).children
    summary.textContent=[chosen,`Показано ${Math.min(p.count,p.matches.length)} из ${p.matches.length}`,
      p.folder.skipped?`Пропущено ${p.folder.skipped}`:""].filter(Boolean).join(" · ")
    space.textContent=p.folder.free==null?"":"Свободно "+archiveBytes(p.folder.free)
    controls()
  }
  function point(p,index,scroll=false) {
    if (!p.matches[index]) return
    $(".fm-current",p.list)?.classList.remove("fm-current")
    p.cursor=p.matches[index]
    if (index>=p.count) { p.count=index+100;render(p) }
    const row=$(`[data-index="${index}"]`,p.list)
    row.classList.add("fm-current")
    if (scroll) row.scrollIntoView({block:"nearest"})
    controls()
  }
  function toggle(p,row) {
    if (p.selected.has(row)) p.selected.delete(row)
    else p.selected.add(row)
    $(`[data-select="${p.matches.indexOf(row)}"]`,p.list).checked=p.selected.has(row)
    info(p)
  }
  function selectAll(p,on) {
    if (!p.folder) return
    p.selected=new Set(on?p.matches:[])
    if (!on) {
      p.cursor=null
      $(".fm-current",p.list)?.classList.remove("fm-current")
    }
    for (const box of p.list.querySelectorAll("[data-select]")) box.checked=on
    info(p)
  }

  function keyboard(e) {
    if (e.target.closest(".fm-operations,[data-history]")) return
    if (e.target.closest("input:not([type=checkbox]),select,textarea") || e.altKey || e.metaKey) return
    const p=active, i=p.matches.indexOf(p.cursor)
    const inList=p.list.contains(e.target)
    if (e.ctrlKey && inList && ["KeyA","KeyC","KeyX","KeyV"].includes(e.code)) {
      if (window.getSelection()?.toString()) return
      e.preventDefault()
      if (e.code==="KeyA") return selectAll(p,true)
      return run(()=>act(p,{KeyC:"remember",KeyX:"cut",KeyV:"paste"}[e.code]))
    }
    if (e.ctrlKey || e.shiftKey) return
    if (e.key==="Tab" && inList && (e.target===p.list || e.target.closest("tbody"))) {
      e.preventDefault()
      activate(other(p))
      active.list.focus({preventScroll:true})
      return
    }
    if (e.key in keys || e.key==="Delete") {
      e.preventDefault()
      if (!e.repeat) run(()=>act(p,keys[e.key]?.[0] || "delete"))
      return
    }
    if (!inList || !p.folder) return
    if (e.key==="Escape") {
      selectAll(p,false)
      return p.path.focus()
    }
    if (e.key==="Backspace") {
      e.preventDefault()
      return run(()=>load(p,p.folder.parent,true))
    }
    if (["ArrowUp","ArrowDown","Home","End"].includes(e.key)) {
      e.preventDefault()
      p.list.focus({preventScroll:true})
      const last=p.matches.length-1
      const next={ArrowDown:i+1,ArrowUp:i-1,Home:0,End:last}[e.key]
      return point(p,Math.min(last,Math.max(0,next)),true)
    }
    if (e.target!==p.list || !p.matches.length) return
    if (e.key===" " || e.key==="Insert" || e.key==="Enter") {
      e.preventDefault()
      if (!p.cursor) point(p,0)
      if (e.key==="Enter") return run(()=>act(p,"open"))
      toggle(p,p.cursor)
      if (e.key==="Insert") point(p,Math.min(p.matches.length-1,Math.max(0,i)+1),true)
    }
  }

  async function upload(p,files) {
    const accepted=[], items=[]
    for (const file of files) {
      const existing=p.folder.rows.find(row=>row.name.toLowerCase()===file.name.toLowerCase())
      if (existing?.directory) throw new Error(`В папке уже есть каталог «${file.name}».`)
      if (existing && !confirm(`Заменить «${existing.name}» в папке ${p.folder.path}?`)) continue
      items.push({path:join(p.folder.path,file.name),size:file.size,revision:existing?.revision})
      accepted.push(file)
    }
    if (items.length) await monitor.start({action:"upload",items},accepted)
  }
  async function batch(action,items,destination) {
    const removing=action==="delete"
    const title=removing?"Удалить без корзины, включая содержимое папок":action==="copy"?"Копировать":"Переместить"
    const names=items.slice(0,8).map(item=>item.path)
    if (items.length>8) names.push(`…ещё ${items.length-8}`)
    if (!confirm(`${title}? Выбрано: ${items.length}\n${names.join("\n")}${removing?"":`\n\nКуда: ${destination}`}`)) return
    await monitor.start({action,items,destination,confirm:true})
    if (clipboard?.items===items) {clipboard=null;controls()}
  }
  async function act(p,action,control) {
    const chosen=selection(p), first=chosen[0]
    if (action==="switch") {
      activate(panes[control.dataset.id])
      return active.list.focus({preventScroll:true})
    }
    if (action==="refresh") return load(p,p.folder?.path || p.path.value,true)
    if (!p.folder || (!control && $(`[data-file="${action}"]`,host)?.disabled)) return
    switch (action) {
      case "up": return load(p,p.folder.parent,true)
      case "choose": return $("#srv-upload",host).click()
      case "sort":
        p.dir=p.key===control.dataset.field?-p.dir:1
        p.key=control.dataset.field
        draw(p)
        return $(`[data-field="${p.key}"]`,p.node).focus({preventScroll:true})
      case "more": p.count+=100;return render(p)
      case "get": return download(ref(p,p.cursor))
      case "download":
        if (chosen.length===1 && !first.directory) return download(ref(p,first))
        return download({items:JSON.stringify(chosen.map(row=>ref(p,row)))})
      case "open":
        if (p.cursor.directory) return load(p,join(p.folder.path,p.cursor.name),true)
        return edit(p.cursor,ref(p,p.cursor))
      case "preview": case "edit": return edit(first,ref(p,first),action==="preview")
      case "remember": case "cut":
        clipboard={action:action==="cut"?"move":"copy",items:chosen.map(row=>ref(p,row))}
        return selectAll(p,false)
      case "cancel": clipboard=null;return controls()
      case "paste": return batch(clipboard.action,clipboard.items,p.folder.path)
      case "copy": case "move": case "delete":
        if (action!=="delete" && p.folder.path.toLowerCase()===other(p).folder.path.toLowerCase())
          throw new Error("В обеих панелях открыта одна папка. Выберите другую папку назначения.")
        return batch(action,chosen.map(row=>ref(p,row)),other(p).folder?.path)
      case "create": case "mkdir": case "rename": {
        const name=prompt(action==="rename"?"Новое имя":action==="mkdir"?"Имя папки":"Имя файла",action==="rename"?first.name:"")
        if (!name) return
        if (/[\\/]/.test(name)) throw new Error("Укажите только имя без пути.")
        const path=join(p.folder.path,name)
        await request(action,action==="rename"?{...ref(p,first),destination:path}:{path})
        await refresh()
        if (action==="create") {
          const item=p.folder?.rows.find(row=>row.name===name)
          if (item) await edit(item,ref(p,item))
        }
      }
    }
  }
  return {mount,refresh,get path(){return active.folder?.path}}
}

function createFileMonitor(request) {
  const names={copy:"Копирование",move:"Перемещение",delete:"Удаление",upload:"Загрузка на сервер",
    download:"Скачивание",rename:"Переименование",create:"Создание файла",mkdir:"Создание папки",write:"Сохранение"}
  const states={running:"Выполняется",pausing:"Приостановка…",paused:"На паузе",cancelling:"Отмена…",
    finishing:"Завершение…",cancelled:"Отменено",failed:"Ошибка",done:"Готово"}
  const finished=job=>["done","cancelled","failed"].includes(job.status)
  const uploads=new Set(), pending=new Set(), seen=new Map()
  let host,onChange,timer,sequence=0,expanded=false,waiting=false

  function notice(text) {
    if (!host?.isConnected) return
    const note=$(".fm-operation-error",host)
    note.hidden=!text
    note.textContent=text
  }
  function updateRow(row,job) {
    const current=job.current || job.source
    const path=job.destination && job.action!=="upload"?`${current} → ${job.destination}`:current
    const count=job.count?`${job.processed} из ${job.count}`:""
    const size=job.unit==="bytes" && job.total!=null?`${archiveBytes(job.completed)} из ${archiveBytes(job.total)}`:count
    const detail=job.unit==="bytes" && job.count>1?`${size} · Объекты ${count}`:size
    const percent=job.status==="done"?100:job.total==null?(finished(job)?0:null):
      Math.min(99,Math.floor(100*(job.total?job.completed/job.total:job.processed/(job.count || 1))))
    const label=job.status!=="running"?states[job.status]:
      job.phase==="preparing"?"Подсчёт…":job.phase==="removing"?"Удаление исходников":states.running
    row.dataset.status=job.status
    $(".fm-op-title",row).textContent=names[job.action]+" · "+(current.split("\\").pop() || current)
    const location=$(".fm-op-path",row)
    location.textContent=location.title=path
    $(".fm-op-state",row).textContent=label
    $(".fm-op-detail",row).textContent=detail
    $(".fm-op-percent",row).textContent=percent==null?"":percent+"%"
    const bar=$("progress",row)
    if (percent==null) bar.removeAttribute("value")
    else bar.value=percent
    const error=$(".fm-op-problem",row)
    error.hidden=!job.error
    error.textContent=job.error
    const toggle=$("[data-control=toggle]",row)
    toggle.textContent=job.status==="paused" || job.status==="pausing"?"Продолжить":"Пауза"
    $(".fm-op-buttons",row).hidden=finished(job)
    for (const btn of row.querySelectorAll("button"))
      btn.disabled=pending.has(job.id) || ["cancelling","finishing"].includes(job.status)
  }
  function render(jobs) {
    const list=$(".fm-operations",host)
    const active=jobs.filter(j=>!finished(j))
    const recent=jobs.filter(finished)
    const button=$("[data-history]",host)
    button.textContent=active.length?`Операции · ${active.length}`:"Операции"
    button.title=expanded?"Скрыть завершённые операции":"Показать недавние операции"
    button.setAttribute("aria-expanded",String(expanded))
    button.classList.toggle("fm-running",!!active.length)
    const visible=expanded?[...active,...recent]:active
    list.hidden=!visible.length && !expanded
    $(".fm-no-jobs",list).hidden=!!visible.length
    const rows=$(".fm-op-rows",list)
    const keep=new Set(visible.map(job=>job.id))
    for (const el of [...rows.children]) if (!keep.has(el.dataset.operation)) el.remove()
    visible.forEach((job,index)=>{
      let row=$(`[data-operation="${job.id}"]`,rows)
      if (!row) {
        row=document.createElement("article")
        row.dataset.operation=job.id
        row.innerHTML=`<div class="fm-op-name"><strong class="fm-op-title"></strong><span class="fm-op-path"></span></div>
          <div class="fm-op-progress">
            <span class="fm-op-state"></span><strong class="fm-op-percent"></strong>
            <progress max="100" aria-label="Выполнено"></progress><span class="fm-op-detail"></span>
          </div>
          <div class="fm-op-buttons"><button type="button" class="btn subtle" data-control="toggle"></button>
            <button type="button" class="btn subtle danger" data-control="cancel">Прервать</button></div>
          <div class="fm-op-problem" role="alert" hidden></div>`
      }
      if (rows.children[index]!==row) rows.insertBefore(row,rows.children[index] || null)
      updateRow(row,job)
    })
  }
  function wake(delay=0) {
    clearTimeout(timer)
    if (host?.isConnected) timer=setTimeout(poll,delay)
  }
  async function poll() {
    const id=++sequence
    try {
      const {operations}=await request("operations",{}, {background:true})
      if (id!==sequence || !host?.isConnected) return
      if (waiting) {notice("");waiting=false}
      let changed=false
      for (const job of operations) {
        const previous=seen.get(job.id)
        if (finished(job) && previous && !finished(previous)) {
          if (job.action!=="download") changed=true
          if (job.status!=="done") expanded=true
        }
        if (job.status==="failed" && !previous && job.action==="download") expanded=true
      }
      seen.clear()
      for (const job of operations) seen.set(job.id,job)
      render(operations)
      if (changed) onChange()
      wake(operations.some(j=>!finished(j))?400:3500)
    } catch (e) {
      if (id!==sequence) return
      waiting=true
      notice("Не удалось обновить список операций. "+e.message)
      wake(3000)
    }
  }
  async function control(e) {
    const button=e.target.closest("[data-control]")
    if (!button) return
    const id=button.closest("[data-operation]").dataset.operation
    const job=seen.get(id)
    if (!job || pending.has(id)) return
    const command=button.dataset.control==="cancel"?"cancel":
      ["paused","pausing"].includes(job.status)?"resume":"pause"
    if (command==="cancel" && !confirm(`Прервать операцию «${names[job.action]}»?\n${job.current || job.source}\nУже завершённые действия сохранятся.`)) return
    pending.add(id)
    render([...seen.values()])
    try {
      await request("operation-control",{id,command},{background:true})
      notice("")
    } catch(e) {notice(e.message)}
    finally {pending.delete(id);wake()}
  }
  function attach(container,refresh) {
    sequence++
    host=container
    onChange=refresh
    $("[data-history]",host).onclick=()=>{
      expanded=!expanded
      render([...seen.values()])
      wake()
    }
    $(".fm-operations",host).onclick=control
    render([...seen.values()])
    wake()
  }
  function detach() {
    sequence++
    clearTimeout(timer)
    host=onChange=null
    seen.clear()
    expanded=false
  }
  async function send(id,files) {
    uploads.add(id)
    let offset=0
    try {
      for (const file of files) {
        for (let i=0;i<file.size;i+=2*1024**2) {
          const block=file.slice(i,i+2*1024**2)
          const reply=await request("upload-part",{}, {file:block,background:true,
            headers:{"Content-Type":"application/octet-stream","X-Operation":id,"X-Offset":String(offset)}})
          offset+=block.size
          if (reply.offset!==offset) throw new Error("Смещение загрузки изменилось.")
        }
      }
    } catch (error) {
      try {
        const status=await request("operation-control",{id,command:"cancel"},{background:true})
        if (status.status==="failed") notice(status.error)
      } catch {notice("Передача прервалась. "+error.message)}
    } finally {uploads.delete(id);wake()}
  }
  async function start(data,files) {
    const job=await request("operation-start",data,{background:true})
    // Even an atomic rename may have completed before its first poll.
    sequence++
    seen.set(job.id,{...job,status:"running"})
    if (files) send(job.id,files)
    wake()
  }
  window.addEventListener("pagehide",()=>{
    for (const id of uploads) request("operation-control",{id,command:"cancel"},{background:true,keepalive:true}).catch(()=>{})
  })
  return {attach,detach,start,wake,get sending(){return uploads.size>0}}
}
