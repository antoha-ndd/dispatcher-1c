// Base administration is scoped to the connection shown when the panel opened.
function adminLinks(base) {
  if (!panelAccounts.can("cluster")) return ""
  if (!["file","server"].includes(base.kind)) return ""
  return '<div class="actions admin-links">'+Object.entries({
    ...(state.user.admin && !nodeId ? {debug:"Отладка"} : {}),
    extensions:"Расширения ИБ", jobs:"Задания 1С", events:"Журнал регистрации",
    ...(base.kind==="server" ? {sessions:"Сеансы и блокировки"} : {})
  }).map(([section,label])=>`<button type="button" class="btn" data-admin="${section}" data-base="${esc(base.id)}">${label}</button>`).join("")+'</div>'
}

function adminPanel(base, section) {
  if (section==="debug") return debugTools.open(base)
  const title={extensions:"Расширения ИБ",jobs:"Задания 1С",events:"Журнал регистрации",sessions:"Сеансы и блокировки"}
  const button=(label,action,id="",variant="")=>`<button type="button" class="btn ${variant}" data-admin-action="${action}" data-key="${esc(id)}">${esc(label)}</button>`
  const submit=label=>`<button type="submit" class="btn primary">${label}</button>`
  const stamp=state.server_now.slice(0,19)
  const filters={
    extensions:`<p>Проверка применимости через Конфигуратор сохраняет текущую активность. Успешная проверка не гарантирует стабильную работу через COM.</p>
      <div class="actions">${button("Обновить список","list") }${button("Проверить все","check")}</div>`,
    jobs:`<form class="actions"><label>Название или метаданные<input type="search" name="name" maxlength="128"></label>
      ${submit("Регламентные")}${button("Фоновые","background")}</form>`,
    events:`<form class="form"><p>По времени сервера 1С. Период до 31 дня, до 100 событий.</p>
      <div class="formcols"><label>С<input name="start" type="datetime-local" step="1" value="${stamp.slice(0,10)}T00:00:00" required></label>
      <label>По<input name="end" type="datetime-local" step="1" value="${stamp}" required></label>
      <label>Событие<input name="event" maxlength="128" placeholder="Точное имя"></label>
      <label>Уровень<select name="level"><option value="">Все</option><option value="error">Ошибки</option>
      <option value="warning">Предупреждения</option><option value="information">Информация</option>
      <option value="note">Примечания</option></select></label></div>${submit("Показать события")}</form>`,
    sessions:`<div class="actions">${button("Обновить сеансы","list") }${button("Параметры и блокировки","locks")}</div>
      <label>Сообщение для пользователей<input maxlength="250" name="message"></label>`,
  }
  openModal(title[section]+" · "+base.name,`<div class="form admin-panel">
    <strong>${esc(base.connection)}</strong>${filters[section]}<p role="status" data-admin-status></p>
    <div data-admin-result></div><div class="form" data-admin-rows></div></div>`)
  const panel=$(".admin-panel",modal)
  const rows=$("[data-admin-rows]",panel), status=$("[data-admin-status]",panel), result=$("[data-admin-result]",panel)
  const call=(name,args)=>api("/api/base-admin",{name,connection:base.connection,arguments:{...args,base_id:base.id}})
  let busy=false
  const card=(heading,lines,actions="")=>`<section class="light-section"><strong>${esc(heading)}</strong>
    ${lines.filter(Boolean).map(line=>'<div>'+esc(line)+'</div>').join("")}<div class="actions">${actions}</div></section>`
  const warning=message=>`<p class="form-error" role="alert">${esc(message)}</p>`
  const yes=flag=>flag===true ? "включено" : flag===false ? "отключено" : "неизвестно"
  const seconds=value=>value.length===16 ? value+":00" : value
  const scheduleFields={begin_time:"Начало",end_time:"Окончание",repeat_days:"Период в днях",repeat_seconds:"Период в секундах"}
  function scheduled(job) {
    const fields=Object.entries(scheduleFields).map(([field,label])=>{
      const time=field.endsWith("_time")
      const value=job.schedule?.[field] ?? ""
      return `<label>${label}<input name="${field}" type="${time?"time":"number"}" step="1" value="${esc(value)}"
        ${time?"":'min="0" max="'+(field==="repeat_days"?366:86400)+'"'}></label>`
    }).join("")
    return card(job.name || job.metadata,[job.method,job.id, "Использование · "+yes(job.enabled),
      job.user && "Пользователь · "+job.user, job.last_job?.state, job.last_job?.error],
      button("История запусков","background",job.id)+(base.kind==="server" ? button("Запустить","run",job.id) : ""))+
      `<details><summary>Изменить задание «${esc(job.name || job.metadata)}»</summary>
      <form class="form" data-job="${esc(job.id)}"><label class="risk-check neutral"><input type="checkbox" name="enabled" ${job.enabled?"checked":""}>Использовать</label>
      <div class="formcols">${fields}</div><small>Сохраняются только изменённые поля. Остальные параметры расписания сохранят прежние значения.</small>
      ${submit("Сохранить задание")}</form></details>`
  }
  async function load(action,key) {
    let data, html=""
    if (section==="extensions") {
      data=await call("list_infobase_extensions")
      html=data.items.map(ext=>`<section class="light-section"><label class="risk-check neutral"><input type="checkbox" name="extension" value="${esc(ext.name)}">
        <strong>${esc(ext.name)}</strong></label><p>${esc(ext.version)} · ${yes(ext.active)}</p>
        ${button("Проверить применимость","check",ext.name)}</section>`).join("")
      if (html) html=`<div class="actions">${button("Включить выбранные","enable") }${button("Отключить выбранные","disable","","danger")}</div>`+html
    } else if (action==="background" || action==="track") {
      data=await call("list_infobase_background_jobs",{limit:100,...(key ? {[action==="track"?"background_job_id":"scheduled_job_id"]:key} : {})})
      html=data.items.map(j=>card(j.name || j.method,[j.id,j.state,date(j.begin,true)+" — "+date(j.end,true),j.error])).join("")
    } else if (section==="jobs") {
      data=await call("list_infobase_scheduled_jobs",{name:$("[name=name]",panel).value,limit:100})
      html=data.items.map(scheduled).join("")
      if (data.cluster_warning || data.cluster_scheduled_jobs_denied)
        result.innerHTML+=warning(data.cluster_warning || "В кластере запрещено выполнение регламентных заданий.")
    } else if (section==="events") {
      const args=Object.fromEntries([...new FormData($("form",panel))].filter(([,v])=>v))
      data=await call("read_infobase_event_log",{...args,start:seconds(args.start),end:seconds(args.end),limit:100})
      html=data.items.map(e=>card(e.event,[date(e.date,true)+" · "+e.level,e.user,e.comment,e.data_presentation])).join("")
    } else if (action==="locks") {
      data=await call("get_cluster_infobase_settings")
      for (const [field,label] of [["scheduled-jobs-deny","Регламентные задания"],["sessions-deny","Начало новых сеансов"]]) {
        const denied=String(data.settings[field]).toLowerCase()
        const known=["on","off","true","false","yes","no","1","0"].includes(denied)
        const locked=["on","true","yes","1"].includes(denied)
        html+=card(label,[known ? (locked?"Запрещено":"Разрешено") : "Статус неизвестен"],
          known ? button(locked?"Снять блокировку":"Заблокировать",locked?"unlock":"lock",field) : "")
      }
      html+='<details><summary>Параметры ИБ в кластере</summary><pre>'+esc(JSON.stringify(data.settings,null,2))+'</pre></details>'
    } else {
      const offset=Number(key || 0)
      data=await call("list_infobase_sessions",{offset,limit:50})
      html=data.sessions.map(s=>card(s["user-name"] || "Сеанс",[s.host,s["app-id"],s.session],
        button("Завершить сеанс","terminate",s.session,"danger"))).join("")
      html+=(offset ? button("Назад","page",offset-50) : "")+(data.next_offset!=null ? button("Далее","page",data.next_offset) : "")
    }
    rows.innerHTML=html || "<p>Нет записей по заданным условиям.</p>"
    status.textContent=data.truncated ? "Показаны первые 100 записей. Уточните отбор." : ""
  }
  async function perform(action,key="",form=null) {
    if (busy) return
    const names=[...panel.querySelectorAll("input[name=extension]:checked")].map(x=>x.value)
    const message=$("[name=message]",panel)?.value.trim()
    const comment=message ? {message} : {}
    const tasks={
      enable:["set_infobase_extensions_active","Включить расширения", {names,active:true}],
      disable:["set_infobase_extensions_active","Отключить расширения", {names,active:false}],
      run:["run_infobase_scheduled_job","Запустить задание от имени пользователя карточки", {scheduled_job_id:key}],
      save:["update_infobase_scheduled_job","Изменить задание", {scheduled_job_id:key}],
      terminate:["terminate_infobase_session","Завершить сеанс с риском потери несохранённых данных", {session_id:key,...comment}]
    }
    if (action==="lock" || action==="unlock") {
      const jobs=key==="scheduled-jobs-deny"
      tasks[action]=[jobs?"set_infobase_scheduled_jobs_lock":"set_infobase_sessions_lock",
        (action==="lock"?"Запретить ":"Разрешить ")+(jobs?"регламентные задания":"новые сеансы"),
        {locked:action==="lock",...(jobs?{}:comment)}]
    }
    const task=tasks[action]
    if (task) {
      if (task[2].names && !names.length) {status.textContent="Выберите хотя бы одно расширение.";return}
      if (action==="save") {
        const schedule={}
        for (const field of form.elements) {
          if (field.name==="enabled" && field.checked!==field.defaultChecked) task[2].enabled=field.checked
          if (Object.hasOwn(scheduleFields,field.name) && field.value) {
            const parse=v=>field.type==="time"?seconds(v):Number(v)
            if (!field.defaultValue || parse(field.defaultValue)!==parse(field.value)) schedule[field.name]=parse(field.value)
          }
        }
        if (Object.keys(schedule).length) task[2].schedule=schedule
        if (Object.keys(task[2]).length===1) {status.textContent="Параметры задания не изменились.";return}
      }
      if (!confirm([base.name,base.connection,task[1]+"?",task[2].names?.join(", ") || key,
          action==="save"?JSON.stringify(task[2]):""].join("\n"))) return
    }
    busy=true
    rows.inert=true
    result.innerHTML=""
    status.textContent="Выполняется запрос к 1С…"
    status.scrollIntoView({block:"nearest"})
    let completed=false
    try {
      if (action==="check") {
        const r=await call("check_infobase_extension_applicability",key?{name:key}:{all_extensions:true})
        status.textContent=(key || "Все расширения")+" · "+(r.applicable?"Проверка применимости пройдена":"Платформа отклонила применение")
        result.innerHTML='<pre>'+esc(r.output)+'</pre>'
      } else if (task) {
        const r=await call(task[0],{...task[2],confirm:true})
        completed=true
        status.textContent=""
        result.innerHTML=(r.ok===false || r.terminated===false ? warning(r.error || "Действие не подтверждено.") : "<p>Команда выполнена.</p>")+
          (r.outcomes || []).map(x=>card(x.name,["Запрошено · "+yes(x.requested),"Фактически · "+yes(x.active),
            ({confirmed:"Проверено",unknown:"Результат неизвестен",mismatch:"Расхождение",not_started:"Не начато"})[x.status]])).join("")+
          (r.background_job_id ? button("Проверить запуск "+r.background_job_id,"track",r.background_job_id) : "")
        rows.innerHTML=""
        if (panel.isConnected && r.ok!==false) await load(["lock","unlock"].includes(action)?"locks":"list")
      } else await load(action,key)
    } catch (e) {
      status.textContent=completed ? "Не удалось обновить данные после команды." :
        task ? "Результат не подтверждён. Перед повтором перечитайте состояние." : "Техническая ошибка при обращении к 1С."
      result.innerHTML+=warning(e.message)
    } finally {busy=false;rows.inert=false}
  }
  panel.addEventListener("click",event=>{
    const control=event.target.closest("[data-admin-action]")
    if (control) void perform(control.dataset.adminAction,control.dataset.key)
  })
  panel.addEventListener("submit",event=>{
    event.preventDefault()
    const form=event.target
    void perform(form.dataset.job?"save":"list",form.dataset.job,form)
  })
  if (section!=="events") void perform("list")
}

document.addEventListener("click",event=>{
  const control=event.target.closest("[data-admin]")
  if (!control) return
  const base=idOf(state.bases,control.dataset.base)
  control.closest(":popover-open")?.hidePopover()
  if (base) adminPanel(base,control.dataset.admin)
})
