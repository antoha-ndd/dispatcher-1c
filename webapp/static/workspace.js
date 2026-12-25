"use strict"

// Only display preferences persist across sessions. Searches may contain paths.
function preference(key, fallback, session=false) {
  try {
    return JSON.parse((session ? sessionStorage : localStorage).getItem("dispatcher.ui."+nodePrefix+key)) ?? fallback
  } catch { return fallback }
}
function rememberView(key,value,session=false) {
  try { (session ? sessionStorage : localStorage).setItem("dispatcher.ui."+nodePrefix+key,JSON.stringify(value)) }
  catch { /* private windows can disable storage */ }
}
function setupAppearance() {
  const root=document.documentElement
  const theme=$("#toggle-theme"), collapse=$("#collapse-sidebar")
  function applyTheme(dark) {
    root.dataset.theme=dark ? "dark" : "light"
    theme.title=dark ? "Светлая тема" : "Тёмная тема"
    theme.setAttribute("aria-pressed",String(dark))
    theme.innerHTML=ico(dark ? "sun" : "moon")
    $('meta[name="theme-color"]').content=dark ? "#101a29" : "#f5f7fb"
  }
  function applySidebar(compact) {
    root.classList.toggle("rail",compact)
    collapse.setAttribute("aria-expanded",String(!compact))
    collapse.title=compact ? "Развернуть меню" : "Свернуть меню"
    collapse.innerHTML=ico("chevron")+"<span>"+collapse.title+"</span>"
  }
  applyTheme(preference("dark",false)===true)
  applySidebar(preference("rail",false)===true)
  theme.onclick=()=>{ applyTheme(root.dataset.theme!=="dark");rememberView("dark",root.dataset.theme==="dark") }
  collapse.onclick=()=>{ applySidebar(!root.classList.contains("rail"));rememberView("rail",root.classList.contains("rail")) }
}

const columnNames={base:"База",config:"Конфигурация",version:"Версия",steps:"Переходов до актуальной",
  backup:"Последняя копия",status:"Состояние",tools:"Действия"}
const fixedColumns=["base","tools"]
const densities={compact:"Компактный",regular:"Обычный",roomy:"Просторный"}
function registryPreferences(saved={}) {
  const keys=Object.keys(columnNames).filter(k=>!fixedColumns.includes(k))
  const order=[...new Set([...(Array.isArray(saved.order) ? saved.order : []),...keys])].filter(k=>keys.includes(k))
  const widths={}
  for (const key of [...keys,"base"]) widths[key]=Math.min(480,Math.max(0,parseInt(saved.widths?.[key],10)||0))
  return {order, widths, hidden:keys.filter(k=>(Array.isArray(saved.hidden) ? saved.hidden : ["backup"]).includes(k)),
    density:Object.hasOwn(densities,saved.density) ? saved.density : "regular",
    short:!!saved.short, age:Math.max(0,Math.min(3650,parseInt(saved.age,10)||0))}
}
let registryView=registryPreferences(preference("registry",{}))
const registryFilter=preference("filter",{},true)
function saveRegistryFilter() {
  rememberView("filter",{scope:registryScope==="selected" ? "all" : registryScope,search:searchText},true)
}
function registryColumns() {
  return ["base",...registryView.order.filter(k=>!registryView.hidden.includes(k)),"tools"].map(key=>({
    key,label:columnNames[key],short:key==="steps" ? "Шагов" : columnNames[key],width:registryView.widths[key]
  }))
}
function columnEditor(view) {
  return ["base",...view.order].map(k=>'<div class="column-setting" data-column-key="'+k+'">'+
    '<label><input type="checkbox" '+(view.hidden.includes(k) ? "" : "checked ")+(k==="base" ? "disabled" : "")+'>'+columnNames[k]+'</label>'+
    '<input aria-label="Ширина · '+columnNames[k]+'" type="number" min="60" max="480" placeholder="Авто" value="'+(view.widths[k]||"")+'">'+
    (k==="base" ? "" : iconBtn("Левее · "+columnNames[k],"column-left","up",k)+iconBtn("Правее · "+columnNames[k],"column-right","down",k))+'</div>').join("")
}
function editRegistry(view=registryView) {
  openModal("Вид реестра",'<form class="form" id="registry-view">'+
    '<label>Плотность строк<select name="density">'+Object.entries(densities).map(([v,label])=>
      '<option value="'+v+'"'+(view.density===v ? " selected" : "")+'>'+label+'</option>').join("")+'</select></label>'+
    '<label class="risk-check neutral"><input type="checkbox" name="short"'+(view.short ? " checked" : "")+'>Краткие названия конфигураций</label>'+
    '<fieldset><legend>Колонки</legend><p class="sub">Ширина в пикселях для большого экрана. Пустое поле — автоматически. Стрелки меняют порядок.</p>'+
    '<div class="columns-editor">'+columnEditor(view)+'</div></fieldset>'+
    '<label>Выделять копии старше указанного числа дней<input type="number" min="0" max="3650" required name="age" value="'+view.age+'"></label>'+
    '<small>0 отключает предупреждения. Этот порог не меняет срок хранения копий.</small>'+
    actions("Применить",btn("По умолчанию","registry-defaults","","subtle"))+'</form>')
  const form=$("#registry-view")
  form.onsubmit=event=>{
    event.preventDefault()
    const result={density:form.elements.density.value,short:form.elements.short.checked,age:form.elements.age.value,
      order:[],widths:{},hidden:[]}
    for (const row of form.querySelectorAll("[data-column-key]")) {
      const key=row.dataset.columnKey
      result.order.push(key)
      if (!$('[type=checkbox]',row).checked) result.hidden.push(key)
      result.widths[key]=$('[type=number]',row).value
    }
    registryView=registryPreferences(result)
    rememberView("registry",registryView)
    modal.close()
    render()
  }
}
function moveColumn(button) {
  const row=button.closest("[data-column-key]")
  const left=button.dataset.cmd==="column-left"
  const neighbor=left ? row.previousElementSibling : row.nextElementSibling
  if (!neighbor || neighbor.dataset.columnKey==="base") return
  if (left) neighbor.before(row)
  else neighbor.after(row)
  button.focus()
}
const configCodes=[
  [/УправлениеХолдингом/i,"ERP УХ"],[/БухгалтерияПредприятия/i,"БП"],
  [/ЗарплатаИУправлениеПерсоналом/i,"ЗУП"],[/УправлениеТорговлей/i,"УТ"],
  [/ERPУправлениеПредприятием/i,"ERP"],[/КомплекснаяАвтоматизация/i,"КА"],
  [/УправлениеНашейФирмой/i,"УНФ"],[/Документооборот/i,"ДО"]
]
function configLabel(name) {
  const full=String(name||"—")
  const code=registryView.short && configCodes.find(([pattern])=>pattern.test(full.replaceAll(" ","")))?.[1]
  return code ? '<abbr title="'+esc(full)+'">'+code+'</abbr>' : esc(full).replace(/([а-яёa-z])([А-ЯЁA-Z])/g,"$1<wbr>$2")
}
function lastBackupLabel(base) {
  if (base.kind==="web") return "—"
  const age=Date.parse(state.server_now)-Date.parse(base.last_backup)
  const late=registryView.age && age>registryView.age*86400000
  return '<span class="'+(late ? "overdue" : "")+'">'+(base.last_backup ? esc(date(base.last_backup)) : "Нет сведений")+
    (late ? "<br>Просрочена" : "")+"</span>"
}
function updateAction(base) {
  if (!supportsBatch(base)) return ""
  if (base.active_job_status) return '<a class="btn update-action secondary-update" href="#jobs?base='+
    encodeURIComponent(base.id)+'&amp;status=active">'+ico("time")+'Очередь</a>'
  const current=!base.config_error && base.its_release_checked_at && base.its_release_steps===0
  return btn(current ? "Проверить" : "Обновить","update-base","refresh",
    "update-action"+(current ? " secondary-update" : ""),base.id)
}

// Mount just one row menu, next to its invoker for native popover focus return.
function mountBaseMenu(trigger) {
  const base=idOf(state.bases,trigger.dataset.menuBase)
  if (!base) return
  const existing=$("#row-menu")
  if (existing?.previousElementSibling===trigger) return
  if (existing?.matches(":popover-open")) existing.hidePopover()
  existing?.remove()
  trigger.insertAdjacentHTML("afterend",baseActionMenu(base))
}
document.addEventListener("click",event=>{
  const target=event.target.closest("[data-menu-base]")
  if (target) mountBaseMenu(target)
},true)
document.addEventListener("focusin",event=>{
  const target=event.target
  if (!target.closest("[data-registry-base]") || target.closest("[popover]")) return
  const bar=document.querySelector(".batch-toolbar") || document.querySelector(".registry-table thead")
  if (!bar || getComputedStyle(bar).position!=="sticky") return
  const overlap=bar.getBoundingClientRect().bottom-target.getBoundingClientRect().top
  if (overlap>=0) window.scrollBy(0,-overlap-8)
})

const journalKeys=["action","search","since","until"]
let journalQuery=""
const foldedRuns=new Set()
const expandedReasons=new Set()
function journalQuickPeriods() {
  const current=new URLSearchParams(journalQuery)
  const today=state.server_now.slice(0,10)
  const end=Date.parse(today+"T00:00:00Z")
  const periods=[[0,"Весь период"],[1,"Сегодня"],[7,"7 дней"],[30,"30 дней"]]
  return '<div class="journal-quick" role="group" aria-label="Быстрый период"><span class="journal-quick-label">Период</span>'+
    periods.map(([days,label])=>{
      const query=new URLSearchParams(current)
      query.delete("since")
      query.delete("until")
      if (days) {
        query.set("since",new Date(end-(days-1)*86400000).toISOString().slice(0,10))
        query.set("until",today)
      }
      const active=days ? current.get("since")===query.get("since") && current.get("until")===today : !current.has("since") && !current.has("until")
      return '<a class="filter-chip'+(active ? " active" : "")+'" href="'+journalRoute(jobsBaseId,jobsFilter,query)+'"'+(active ? ' aria-current="true"' : "")+'>'+label+'</a>'
    }).join("")+'</div>'
}
function extraJournalFilters() {
  const criteria=new URLSearchParams(journalQuery)
  const field=(key,label,type)=>'<label>'+label+'<input class="filter" type="'+type+'" name="'+key+
    '" maxlength="200" value="'+esc(criteria.get(key))+'"></label>'
  const actions=new Set([...state.actions.map(a=>a.id),...state.jobs.map(j=>j.action),"import_backup","download_archive"])
  if (criteria.has("action")) actions.add(criteria.get("action"))
  const expanded=criteria.has("action") || criteria.has("since") || criteria.has("until")
  return '<form id="journal-query"><label class="journal-search-field">Поиск по журналу<input class="filter" type="search" name="search" maxlength="200" placeholder="Операция, база или сообщение…" value="'+esc(criteria.get("search"))+'"></label>'+
    '<button class="btn" type="submit">Найти</button><details class="journal-advanced"'+(expanded ? " open" : "")+'><summary>Дополнительные фильтры</summary><div class="journal-advanced-grid"><label>Операция<select class="filter" name="action"><option value="">Все операции</option>'+
    selectOptions([...actions].sort((a,b)=>actionName(a).localeCompare(actionName(b),"ru")).map(id=>({id})),
      criteria.get("action"),a=>actionName(a.id))+'</select></label>'+
    field("since","С даты","date")+field("until","По дату","date")+'</div></details></form>'
}
function journalCriteria() {
  const query=new URLSearchParams()
  for (const [k,v] of new FormData($("#journal-query"))) if (v.trim()) query.set(k,v.trim())
  return query.toString()
}
document.addEventListener("submit",event=>{
  if (event.target.id!=="journal-query") return
  event.preventDefault()
  location.hash=journalRoute(jobsBaseId,jobsFilter,journalCriteria())
})
function duration(job) {
  const end=job.finished || (job.status==="running" ? state.server_now : "")
  const seconds=Math.floor((Date.parse(end)-Date.parse(job.started))/1000)
  if (!Number.isFinite(seconds) || seconds<0) return "—"
  return [Math.floor(seconds/3600),Math.floor(seconds/60)%60,seconds%60].map(n=>String(n).padStart(2,"0")).join(":")
}
function runResult(rows) {
  const superseded=new Set(rows.map(j=>j.retry_of).filter(Boolean))
  const jobs=rows.filter(j=>!superseded.has(j.id))
  return jobs.find(jobFailed) || jobs.find(j=>j.status==="running") || jobs.find(jobActive) ||
    jobs.find(j=>["warning","cancelled","canceled"].includes(j.status)) || jobs[0]
}
function jobRows(jobs,makeRow) {
  const runs=new Map()
  for (const j of jobs) {
    const key=j.run_id || j.schedule_run || j.parent_id || j.id
    if (!runs.has(key)) runs.set(key,[])
    runs.get(key).push(j)
  }
  const rows=[]
  for (const [key,items] of runs) {
    if (items.length===1) { rows.push(makeRow(items[0]));continue }
    const root=items.find(j=>j.id===key) || items.at(-1)
    const expanded=!foldedRuns.has(key)
    const label=root.schedule_name || actionName(root.action)
    rows.push({full:true,attrs:' class="run-head"',cells:[
      '<button class="textbtn" data-cmd="fold-run" data-id="'+esc(key)+'" aria-expanded="'+expanded+'">'+
      ico(expanded ? "dropdown" : "chevron")+esc(label)+' · '+items.length+' в списке</button> '+
      badge(runResult(items).status)]})
    if (expanded) for (const item of items.reverse()) rows.push(makeRow(item))
  }
  return rows
}
function jobReason(job) {
  if (!job.message || !(jobFailed(job) || job.status==="warning" || job.cancelled_by)) return ""
  const brief=job.message.split("\n")[0].slice(0,48)
  if (brief===job.message) return '<div class="reason">'+esc(brief)+'</div>'
  const summary=brief.length<job.message.length ? brief+"…" : brief
  return '<details class="reason" data-reason="'+esc(job.id)+'"'+(expandedReasons.has(job.id) ? " open" : "")+
    '><summary>'+esc(summary)+'</summary><div>'+esc(job.message)+'</div></details>'
}
document.addEventListener("toggle",e=>{
  if (!e.target.dataset.reason || !e.target.isConnected) return
  if (e.target.open) expandedReasons.add(e.target.dataset.reason)
  else expandedReasons.delete(e.target.dataset.reason)
},true)
async function confirmCancellation(id) {
  const fromReport=modal.open
  const generation=modalGeneration
  try {
    const info=await api("/api/jobs/"+encodeURIComponent(id)+"/cancel-preview")
    if (generation!==modalGeneration || page!=="jobs" && !fromReport && page!=="bases") return
    openModal("Отменить задание в очереди?",'<form class="form" data-form="cancel-queued" data-id="'+esc(id)+'">'+
      '<p>База «'+esc(info.base_name)+'». Следующие операции не будут запущены:</p><ol>'+
      info.actions.map(a=>'<li>'+esc(actionName(a))+'</li>').join("")+'</ol><div class="form-actions">'+
      (fromReport ? btn("Вернуться к отчёту","report","","",id) : btn("Назад","close",""))+
      '<button class="btn danger" type="submit">Подтвердить отмену</button></div></form>')
  } catch (error) {
    if (modal.open) openModal("Не удалось проверить очередь",'<p role="alert">'+esc(error.message)+'</p>')
    else showNotice(error.message,true)
  }
}

let weeklyView=false
function conflictText(item,entries,day=null) {
  if (!item.enabled || item.destination_changed) return ""
  const days=day===null ? item.days : [day]
  const targets=new Set(item.base_ids)
  const concurrent=entries.filter(other=>other.id!==item.id && other.enabled && !other.destination_changed &&
    other.time===item.time && days.some(d=>other.days.includes(d)))
  if (!concurrent.length) return ""
  const overlaps=concurrent.filter(other=>other.base_ids.some(id=>targets.has(id)))
  return '<small class="'+(overlaps.length ? "overdue" : "sub")+'">'+
    (overlaps.length ? "Одновременно для тех же баз" : "В то же время")+" · "+
    (overlaps.length ? overlaps : concurrent).map(s=>esc(s.name || s.actions.map(scheduleActionName).join(" → "))).join(", ")+"</small>"
}
function lastScheduleRun(item) {
  if (!item.last_jobs?.length) return '<span class="sub">Нет данных</span>'
  const result=runResult(item.last_jobs)
  return '<button type="button" class="status-link" data-cmd="report" data-id="'+esc(result.id)+
    '" title="Открыть отчёт">'+badge(result.status)+'</button><small class="sub">'+esc(date(result.created))+'</small>'
}
function calendarWeek(entries,all) {
  return '<div class="week">'+scheduleDays.map((name,day)=>{
    const items=entries.filter(item=>item.days.includes(day))
    return '<section'+(day===state.server_weekday ? ' aria-current="date"' : "")+'><h3>'+name+'</h3>'+
      (items.map(item=>'<div class="week-item"><button type="button" class="textbtn" data-cmd="edit-group-schedule" data-id="'+
        esc(item.id)+'"><time>'+esc(item.time)+'</time>'+esc(item.name || item.actions.map(scheduleActionName).join(" → "))+
        '</button><small class="sub">'+(item.enabled && !item.destination_changed ? "Баз · "+item.base_ids.length : "На паузе")+
        '</small>'+conflictText(item,all,day)+'</div>').join("") || '<small class="sub">Нет заданий</small>')+'</section>'
  }).join("")+'</div>'
}

function updateRisks(bases) {
  const busy=bases.filter(b=>b.active_job_status)
  return busy.length ? '<div class="impact-alert" role="status"><strong>Уже есть задания · '+busy.length+
    '</strong><div>'+busy.map(b=>esc(b.name)).join(", ")+'</div>Проверьте очередь перед запуском.</div>' : ""
}
function quickUpdateActions() {
  return '<div class="form-actions">'+btn("Отмена","close","")+
    '<button class="btn" type="submit" title="Быстрый запуск без просмотра плана">Поставить в очередь</button>'+
    btn("Подготовить план","preview-update","report","primary")+'</div>'
}
