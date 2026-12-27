"use strict"

// The two charts share one snapshot. Each chart is narrowed only by the opposite selection.
const mcpActivity = (() => {
  const palette = {
    service:["#265dc4","#007c70","#7552b7","#a86208","#43687c","#b43d60","#047aa5","#83512a"],
    client:["#5146aa","#b94e30","#087495","#ac3872","#397334","#7e5624","#335b95","#9c3446"],
  }
  const filters = {service:null, client:null}
  const colors = {service:new Map(), client:new Map()}
  let root, timer, request, snapshot, failure="", paused=false, tools=false, details=false
  const plural = (n,a,b,c) => n%100>=11 && n%100<=14 ? c : n%10===1 ? a : n%10>=2 && n%10<=4 ? b : c
  const count = n => n+" "+plural(n,"вызов","вызова","вызовов")
  const label = key => key || "Клиент не указан"
  const service = row => tools ? row.tool : row.service
  const keyOf = (axis,row) => axis==="client" ? row.client_name : service(row)
  const attr = (axis,key) => `data-ma="${axis}" data-key="${esc(key)}"`
  const swatch = (axis,key) => `<i class="ma-dot" style="background:${colors[axis].get(key)}"></i>`

  function groups(rows,axis) {
    const grouped = new Map()
    for (const row of rows) {
      const key = keyOf(axis,row)
      if (!grouped.has(key)) grouped.set(key,[])
      grouped.get(key).push(row)
    }
    const result = Array.from(grouped,([key,items])=>({key,items,n:items.length}))
    return result.sort((a,b)=>b.n-a.n || a.items[0].id-b.items[0].id)
  }
  function prepareColors(rows,axis) {
    const entries = groups(rows,axis)
    const active = new Set(entries.map(entry=>entry.key))
    const map = colors[axis]
    for (const key of map.keys()) if (!active.has(key)) map.delete(key)
    const used = new Set(map.values())
    for (const {key} of entries) {
      if (map.has(key)) continue
      let color = key ? palette[axis].find(c=>!used.has(c)) : "#606c7e"
      for (let i=0; !color; i++) {
        const candidate = `hsl(${(i*137.508)%360} 54% 36%)`
        if (!used.has(candidate)) color=candidate
      }
      used.add(color)
      map.set(key,color)
    }
  }

  function pie(axis,entries,total,mini=false) {
    const radius = mini ? 99 : 97
    const inside = mini ? 0 : 57
    const point = (angle,r) => [100+r*Math.sin(angle),100-r*Math.cos(angle)].map(x=>x.toFixed(4)).join(" ")
    let offset=0
    const slices = entries.map(({key,n})=>{
      const size = n/total*Math.PI*2
      const gap = n===total ? .00001 : Math.min(size/10,mini ? .02 : .013)
      const a=offset+gap, b=offset+size-gap, large=Number(b-a>Math.PI)
      offset+=size
      const path=`M${point(a,radius)} A${radius} ${radius} 0 ${large} 1 ${point(b,radius)} L${point(b,inside)} `+
        (inside ? `A${inside} ${inside} 0 ${large} 0 ${point(a,inside)} ` : "")+"Z"
      const [x,y]=point((a+b)/2,77).split(" ")
      const dim = !mini && filters[axis]!==null && filters[axis]!==key
      return `<path d="${path}" fill="${colors[axis].get(key)}" class="${dim?"ma-dim":""}"
        ${mini?"":attr(axis,key)}><title>${esc(label(key))} · ${count(n)}</title></path>`+
        (!mini && size>.16+String(n).length*.12 ? `<text x="${x}" y="${y}">${n}</text>` : "")
    }).join("")
    return `<svg class="ma-pie" viewBox="0 0 200 200" aria-hidden="true">${slices}</svg>`
  }
  function clientNote(items) {
    const versions = new Set(items.map(item=>item.client_version))
    const owners = new Set(items.map(item=>item.owner))
    const ver = versions.size===1 ? items[0].client_version :
      versions.size+" "+plural(versions.size,"версия","версии","версий")
    const owner = owners.size===1 ? items[0].owner :
      owners.size+" "+plural(owners.size,"владелец","владельца","владельцев")
    return `<small>${esc([ver,owner].filter(Boolean).join(" · "))}</small>`
  }

  function chart(axis,rows) {
    const entries = groups(rows,axis)
    const clients = axis==="client"
    const active = entries.filter(entry=>entry.key).length
    const unit = clients ? plural(active,"клиент","клиента","клиентов") :
      tools ? plural(active,"инструмент","инструмента","инструментов") : plural(active,"сервис","сервиса","сервисов")
    const title = clients ? "Клиенты" : tools ? "Инструменты" : "Сервисы"
    const other = filters[clients?"service":"client"]
    const note = other===null ? "" : esc(label(other))+" · "
    const legend = entries.map(({key,items,n})=>{
      const share=(100*n/rows.length).toLocaleString("ru-RU",{maximumFractionDigits:1})
      return `<button type="button" class="ma-entry" ${attr(axis,key)} aria-pressed="${filters[axis]===key}">
        ${swatch(axis,key)}<span>${esc(label(key))}${clients ? clientNote(items) : ""}</span>
        <b>${n}</b><span class="ma-share">${share} %</span></button>`
    }).join("")
    return `<section class="ma-chart" aria-label="${title}">
      <div class="ma-line"><h2>${title}</h2><small>${note}${count(rows.length)}</small></div>
      <div class="ma-pair">
        <div class="ma-wheel">${pie(axis,entries,rows.length)}
          <div class="ma-hub"><b>${active}</b><small>${clients && !active && rows.length ? "известных" : unit}</small></div>
        </div>
        <div class="ma-legend">${legend || "<small>Нет активных вызовов</small>"}</div>
      </div></section>`
  }

  function matrix(rows) {
    const clients = groups(rows,"client")
    const headers = clients.map(({key})=>`<th scope="col">${swatch("client",key)}${esc(label(key))}</th>`).join("")
    const body = groups(rows,"service").map(({key,items,n})=>{
      const parts = groups(items,"client")
      const amounts = new Map(parts.map(item=>[item.key,item.n]))
      const cells = clients.map(({key:client})=>{
        const amount=amounts.get(client)
        if (!amount) return '<td class="ma-none">—</td>'
        return `<td><button type="button" ${attr("match",key)} data-client="${esc(client)}"
          aria-label="${esc(key)}, ${esc(label(client))}, ${count(amount)}">
          <span>${swatch("client",client)}${esc(label(client))}</span>${amount}</button></td>`
      }).join("")
      return `<tr><th scope="row"><button type="button" ${attr("service",key)} aria-pressed="${filters.service===key}">
        ${swatch("service",key)}${esc(key)}</button></th><td class="ma-mini">${pie("client",parts,n,true)}</td>
        ${cells}<td class="ma-total"><button type="button" ${attr("expand",key)} aria-label="Все вызовы · ${esc(key)}">
        ${n}${ico("dropdown")}</button></td></tr>`
    }).join("")
    return `<div class="ma-layout ${clients.length>5?"ma-many":""}">
      <table class="ma-matrix" aria-label="Распределение вызовов">
      <colgroup><col style="width:24%"><col style="width:60px"><col span="${clients.length}"><col style="width:9%"></colgroup>
      <thead><tr><th scope="col" colspan="2">${tools?"Инструмент":"Сервис"}</th>${headers}<th scope="col">Всего</th></tr></thead>
      <tbody>${body}</tbody></table></div>`
  }

  function calls(rows) {
    const now = Date.parse(snapshot.sampled_at)
    return table(["Клиент и версия","Владелец токена","Сервис","Инструмент","База 1С","Прошло"],rows.map(row=>{
      const age=Math.max(0,Math.floor((now-Date.parse(row.started))/1000))
      return {cells:[
        swatch("client",row.client_name)+esc(label(row.client_name))+
          (row.client_version ? '<div class="sub">'+esc(row.client_version)+'</div>' : ""),
        esc(row.owner)+'<div class="sub">'+esc(row.token_id)+'</div>',
        esc(row.service),"<code>"+esc(row.tool)+"</code>",esc(row.base_name || row.base_id || "—"),
        (age>=60 ? Math.floor(age/60)+" мин " : "")+age%60+" с",
      ]}
    }),"","ma-calls")
  }
  function toggle(cmd,active,choices,title) {
    return `<div class="ma-switch" role="group" aria-label="${title}">${choices.map((name,i)=>
      `<button type="button" ${attr(cmd,i)} aria-pressed="${i===Number(active)}">${name}</button>`).join("")}</div>`
  }
  function chip(axis) {
    const key=filters[axis]
    return key===null ? "" : `<button type="button" class="ma-chip" ${attr(axis,key)}
      aria-label="Снять фильтр «${esc(label(key))}»">${esc(label(key))}${ico("close")}</button>`
  }
  function markup() {
    const rows = snapshot?.calls || []
    const time = snapshot ? snapshot.sampled_at.slice(11,19) : ""
    const status = failure ? "Данные устарели" : paused ? "Пауза" : "Сейчас"
    const bar = `<div class="ma-line">
      <div class="ma-flex" role="status">${snapshot ? `<span class="ma-status ${paused||failure?"ma-old":""}">${status} · ${count(rows.length)}</span>
        <small title="Время сервера">${esc(time)}</small>` : failure ? "" : "Загрузка…"}</div>
      <div class="ma-flex">${toggle("mode",tools,["Сервисы","Инструменты"],"Группировка команд MCP")}
        <button type="button" class="btn" data-ma="auto" aria-pressed="${!paused}" title="${paused?"Включить":"Приостановить"} автообновление">
          ${ico(paused?"run":"pause")}Авто · 5 с</button>
        <button type="button" class="btn" data-ma="refresh">${ico("refresh")}Обновить</button>
      </div></div>${failure ? `<p class="ma-error" role="alert">${esc(failure)} Нажмите «Обновить», чтобы повторить запрос.</p>` : ""}`
    if (!snapshot) return bar
    const byClient = rows.filter(row=>filters.client===null || row.client_name===filters.client)
    const byService = rows.filter(row=>filters.service===null || service(row)===filters.service)
    const chosen = byClient.filter(row=>filters.service===null || service(row)===filters.service)
    const narrowed = filters.service!==null || filters.client!==null
    const journal = '<a href="#mcp?view=journal">Открыть журнал MCP</a>'
    const empty = narrowed ? 'По этому фильтру вызовов нет.' : 'Сейчас нет выполняемых вызовов. Быстрые вызовы могут завершиться между обновлениями.'
    return bar+`<div class="ma-charts">${chart("service",byClient)}${chart("client",byService)}</div>
      <section class="ma-section">
        <div class="ma-line">
          <div class="ma-flex"><h2>${details?"Вызовы MCP":"Кто чем пользуется"}</h2>
            ${narrowed ? `<small>${count(chosen.length)} из ${rows.length}</small>${chip("service")}${chip("client")}` : ""}
          </div>${toggle("detail",details,["Распределение","Вызовы"],"Отображение активных вызовов")}
        </div>
        ${chosen.length ? details ? calls(chosen) : matrix(chosen) : `<p class="ma-empty">${empty} ${journal}</p>`}
      </section>
      <div class="ma-line ma-foot"><small>Только выполняемые вызовы · Имя и версию сообщает клиент</small>
        ${narrowed ? '<button type="button" data-ma="clear">Сбросить фильтры</button>' : chosen.length ? journal : ""}
      </div>`
  }
  function draw() {
    prepareColors(snapshot?.calls || [],"service")
    prepareColors(snapshot?.calls || [],"client")
    const html = markup()
    if (root.content===html) return
    const active = document.activeElement
    const focus = root.contains(active) && active.dataset.ma ? active : null
    const scroll = [...root.querySelectorAll(".ma-legend")].map(el=>el.scrollTop)
    root.innerHTML=html
    root.content=html
    root.querySelectorAll(".ma-legend").forEach((el,i)=>{el.scrollTop=scroll[i] || 0})
    if (focus) {
      const button=[...root.querySelectorAll("button")].find(el=>
        el.className===focus.className && el.dataset.ma===focus.dataset.ma &&
        el.dataset.key===focus.dataset.key && el.dataset.client===focus.dataset.client)
      const next = button || root.querySelector('[data-ma="refresh"]')
      next.focus({preventScroll:true})
    }
  }
  async function load() {
    if (!root || request) return
    const current = new AbortController()
    request=current
    const deadline=setTimeout(()=>current.abort(),12000)
    try {
      const data=await api("/api/mcp/activity",undefined,state.token,current.signal)
      if (request!==current) return
      if (!Array.isArray(data.calls) || !data.sampled_at) throw new Error("Сервер не вернул данные об активности MCP.")
      snapshot=data
      failure=""
    } catch (error) {
      if (request!==current) return
      failure=current.signal.aborted ? "Сервер не ответил за 12 секунд." : error.message
    } finally {
      clearTimeout(deadline)
      if (request===current) request=null
    }
    draw()
  }
  function click(event) {
    const target = event.target.closest("[data-ma]")
    if (!target) return
    const {ma,key,client}=target.dataset
    switch (ma) {
      case "refresh": return void load()
      case "auto":
        paused=!paused
        if (paused && snapshot) { request?.abort(); request=null }
        else void load()
        break
      case "mode":
        if (tools!==(key==="1")) { tools=!tools; filters.service=null; colors.service.clear() }
        break
      case "detail": details=key==="1"; break
      case "service":
      case "client": filters[ma]=filters[ma]===key ? null : key; break
      case "match": filters.client=client; filters.service=key; details=true; break
      case "expand": filters.service=key; details=true; break
      case "clear": filters.service=filters.client=null; break
    }
    draw()
  }
  function poll() {
    if (!paused && !document.hidden && !modal.open && !pending) void load()
  }
  function mount(element) {
    if (root===element) return
    root=element
    root.addEventListener("click",click)
    draw()
    if (!timer) {
      document.addEventListener("visibilitychange",poll)
      timer=setInterval(poll,5000)
      void load()
    }
  }
  function leave() {
    clearInterval(timer)
    document.removeEventListener("visibilitychange",poll)
    request?.abort()
    root=timer=request=snapshot=null
    failure=""
    paused=tools=details=false
    filters.service=filters.client=null
  }
  return {mount,leave}
})()
