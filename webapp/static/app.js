"use strict"

const icons = {
  bases:
    '<ellipse cx="12" cy="5.5" rx="8" ry="3"/><path d="M4 5.5v13c0 1.7 3.6 3 8 3s8-1.3 8-3v-13M4 12c0 1.7 3.6 3 8 3s8-1.3 8-3"/>',
  jobs: '<path d="M3 11a9 9 0 1 1 2.8 7M3 5v6h6m3-4v5l3 2"/>',
  schedules:
    '<rect x="3" y="4.5" width="18" height="16" rx="2"/><path d="M7.5 2.5v4m9-4v4M3 10h18m-13 4h3m2 3h3"/>',
  packages: '<path d="m3.5 7 8.5-4 8.5 4v10L12 21l-8.5-4zm0 0 8.5 4 8.5-4M12 11v10M8 5l8.5 4"/>',
  settings:
    '<path d="M3 6h7m5 0h6M3 12h2m5 0h11M3 18h10m5 0h3"/><circle cx="12.5" cy="6" r="2.5"/><circle cx="7.5" cy="12" r="2.5"/><circle cx="15.5" cy="18" r="2.5"/>',
  run: '<path d="m7 4 13 8-13 8z"/>',
  add: '<path d="M12 5v14M5 12h14"/>',
  close: '<path d="m6 6 12 12M18 6 6 18"/>',
  edit: '<path d="m4 15 11-11 5 5L9 20l-5 1zm9-9 5 5"/>',
  trash: '<path d="M3 6h18M9 6V3h6v3m-10 0 1.3 15h11.4L19 6M10 10v7m4-7v7"/>',
  more: '<circle cx="12" cy="5" r="1"/><circle cx="12" cy="12" r="1"/><circle cx="12" cy="19" r="1"/>',
  report: '<path d="M5 3h10l4 4v14H5zM14 3v5h5m-11 4h8m-8 4h6"/>',
  folder: '<path d="M3 6a2 2 0 0 1 2-2h5l2 3h7a2 2 0 0 1 2 2v10H3z"/>',
  download: '<path d="M12 3v12m-5-5 5 5 5-5M4 16v4h16v-4"/>',
  check: '<path d="m4 12 5 5L20 6"/>',
  time: '<circle cx="12" cy="12" r="9"/><path d="M12 6v6l4 2"/>',
  sort: '<path d="M4 6h10M4 12h8M4 18h6M15 15l3 3 3-3m-3 3V6"/>',
  up: '<path d="m6 11 6-6 6 6M12 5v14"/>',
  down: '<path d="m6 13 6 6 6-6M12 5v14"/>',
  chevron: '<path d="m9 6 6 6-6 6"/>',
  server:
    '<rect x="3" y="3" width="18" height="7" rx="1.5"/><rect x="3" y="14" width="18" height="7" rx="1.5"/><path d="M7 6.5h1m-1 11h1"/>',
  search: '<circle cx="10.5" cy="10.5" r="6.5"/><path d="m16 16 5 5"/>',
  refresh: '<path d="M20 5v6h-6M4 19v-6h6M5 9a7.5 7.5 0 0 1 13-4l2 3M4 16l2 3a7.5 7.5 0 0 0 13-4"/>',
}
const routes = {
  bases: "Базы",
  schedules: "Расписание",
  jobs: "Журнал операций",
  settings: "Настройки",
}
const statuses = {
  queued: ["В очереди", "wait"],
  pending: ["В очереди", "wait"],
  waiting: ["Ожидает", "wait"],
  running: ["Выполняется", "busy"],
  success: ["Готово", "ok"],
  succeeded: ["Готово", "ok"],
  done: ["Готово", "ok"],
  completed: ["Готово", "ok"],
  warning: ["С предупреждением", "wait"],
  delivered: ["Доставлено", "ok"],
  sending: ["Передаётся", "busy"],
  error: ["Ошибка", "fail"],
  failed: ["Ошибка", "fail"],
  interrupted: ["Прервано", "fail"],
  reviewed: ["Проверено", ""],
  cancelled: ["Отменено", ""],
  canceled: ["Отменено", ""],
}
const $ = (s, el = document) => el.querySelector(s)
const esc = (value) =>
  String(value ?? "").replace(
    /[&<>"']/g,
    (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" })[c],
  )
const ico = (name) =>
  '<svg class="ico" viewBox="0 0 24 24" aria-hidden="true">' + (icons[name] || "") + "</svg>"
const idOf = (items, id) => items.find((x) => String(x.id) === String(id))
const modal = $("#modal")
let reportStream = null
let state = null,
  page = "bases",
  connected = false,
  loading = false,
  searchText = "",
  registryOrdering = false,
  jobsFilter = "",
  jobsBaseId = "",
  baseJournal = null,
  selectedPolicyGroup = null,
  modalReport = null,
  reportJob = null,
  modalGeneration = 0,
  pending = false
let noticeTimer
let newestRefresh = 0
const olderJobPages = []
const selectedBaseIds = new Set()
function showNotice(message, error = false, reportId = "") {
  clearTimeout(noticeTimer)
  const box = $("#notice")
  box.textContent = message
  box.className = error ? "err" : ""
  box.hidden = !message
  if (reportId) {
    const reportButton = document.createElement("button")
    reportButton.type = "button"
    reportButton.className = "textbtn"
    reportButton.dataset.cmd = "report"
    reportButton.dataset.id = reportId
    reportButton.textContent = "Открыть отчёт"
    box.append(" ", reportButton)
  }
  if (message && !error && !reportId)
    noticeTimer = setTimeout(() => {
      box.hidden = true
    }, 6500)
}
function setConnection(on) {
  connected = on
  $("#connection-light").classList.toggle("on", on)
  $("#connection-label").textContent = on ? "Сервер подключён" : "Нет связи с сервером"
}
async function api(path, body) {
  const options = { cache: "no-store", credentials: "same-origin", headers: { Accept: "application/json" } }
  if (body !== undefined)
    Object.assign(options, {
      method: "POST",
      body: JSON.stringify(body),
      headers: { ...options.headers, "Content-Type": "application/json", "X-CSRF": state?.token || "" },
    })
  let response
  try {
    response = await fetch(path, options)
  } catch {
    throw new Error("Связь с диспетчером прервалась. Проверьте, что локальный сервер запущен.")
  }
  let data
  try {
    data = await response.json()
  } catch {
    throw new Error("Сервер вернул ответ в неизвестном формате.")
  }
  if (!response.ok)
    throw new Error(
      data.error || data.detail || data.message || "Не удалось выполнить запрос (" + response.status + ").",
    )
  return data
}
function date(value) {
  if (!value) return "—"
  const d = new Date(value)
  if (Number.isNaN(d.getTime())) return String(value)
  return new Intl.DateTimeFormat("ru-RU", {
    day: "2-digit",
    month: "2-digit",
    year: "2-digit",
    hour: "2-digit",
    minute: "2-digit",
  }).format(d)
}
function actionName(id) {
  if (id === "import_backup") return "Подключение внешней копии DT"
  if (id === "launch") return "Открытие базы в клиенте"
  return idOf(state.actions, id)?.label || String(id || "Операция")
}
function badge(status) {
  const [label, style] = statuses[status] || [String(status || "—"), ""]
  return '<span class="badge ' + style + '">' + esc(label) + "</span>"
}
function jobActive(job) {
  return ["queued", "pending", "waiting", "running"].includes(job.status)
}
function jobFailed(job) {
  return ["error", "failed", "interrupted"].includes(job.status)
}
function btn(text, command, icon, variant = "", id = "", disabled = false) {
  return (
    '<button type="button" class="btn ' +
    variant +
    '" data-cmd="' +
    esc(command) +
    '" data-id="' +
    esc(id) +
    '"' +
    (disabled ? " disabled" : "") +
    ">" +
    (icon ? ico(icon) : "") +
    esc(text) +
    "</button>"
  )
}
function iconBtn(label, command, icon, id, disabled = false) {
  return (
    '<button type="button" class="iconbtn" data-cmd="' +
    esc(command) +
    '" data-id="' +
    esc(id) +
    '" aria-label="' +
    esc(label) +
    '" title="' +
    esc(label) +
    '"' + (disabled ? " disabled" : "") + ">" +
    ico(icon) +
    "</button>"
  )
}
function empty(icon, title, subtitle = "", actions = "") {
  return (
    '<div class="empty"><span class="empty-icon">' +
    ico(icon) +
    "</span><strong>" +
    esc(title) +
    "</strong>" +
    (subtitle ? "<p>" + esc(subtitle) + "</p>" : "") +
    (actions ? '<div class="actions">' + actions + "</div>" : "") +
    "</div>"
  )
}
function panel(title, body, extra = "", count = null) {
  return (
    '<section class="panel"><div class="panelhead"><div class="inline"><h2>' +
    esc(title) +
    "</h2>" +
    (count === null ? "" : '<span class="count">' + esc(count) + "</span>") +
    "</div>" +
    extra +
    "</div>" +
    body +
    "</section>"
  )
}
function head(title, actions = "") {
  return '<div class="pagehead"><h1>' + esc(title) + '</h1><div class="actions">' + actions + "</div></div>"
}
function table(names, rows, firstHeader = "") {
  return (
    '<div class="tablewrap"><table role="table"' + (firstHeader ? ' class="registry-table"' : "") + '><thead role="rowgroup"><tr role="row">' +
    firstHeader +
    names.map((n) => '<th scope="col" role="columnheader">' + esc(n) + "</th>").join("") +
    '</tr></thead><tbody role="rowgroup">' +
    rows.map(({cells, attrs = "", full = false}) =>
      '<tr role="row"' + attrs + '>' +
      (full ? '<td role="cell" colspan="'+(names.length+(firstHeader ? 1 : 0))+'">'+cells[0]+'</td>' :
      cells.map((html, index) => {
        if (firstHeader && index === 0) return '<td role="cell" class="base-select">' + html + '</td>'
        const label = names[firstHeader ? index - 1 : index]
        return '<td role="cell"' + (label ? ' data-label="' + esc(label) + '"' : "") + '>' + html + '</td>'
      }).join("")) + '</tr>'
    ).join("") +
    "</tbody></table></div>"
  )
}
function titleForPlatform(path) {
  return (
    String(path || "")
      .replaceAll("\\", "/")
      .match(/(\d+\.\d+\.\d+\.\d+)/)?.[1] ||
    path ||
    "Не найдена"
  )
}
function jobsTable(jobs) {
  if (!jobs.length)
    return empty("jobs", "Операций пока нет", "Здесь появятся состояние, время и результат каждого запуска.")
  return table(
    ["Операция", "База", "Время запуска", "Состояние", "Отчёт"],
    jobs.map(j => ({
      attrs: ' class="report-row" data-report-id="' + esc(j.id) + '"',
      cells: [esc(actionName(j.action)), esc(j.base_name), esc(date(j.created)),
        badge(j.status), iconBtn("Открыть отчёт", "report", "report", j.id)],
    })),
  )
}
function searchField() {
  return (
    '<label class="search"><input id="base-search" type="search" aria-label="Найти базу" placeholder="Название базы, группы или путь" value="' +
    esc(searchText) +
    '"></label>'
  )
}
const supportsBatch = (base) => ["file", "server"].includes(base.kind)

function registryMoveButtons(kind, item, index, length) {
  const label=(kind==="base" ? "базу" : "группу")+" «"+item.name+"»"
  return iconBtn("Поднять "+label,"registry-"+kind+"-up","up",item.id,index===0)+
    iconBtn("Опустить "+label,"registry-"+kind+"-down","down",item.id,index===length-1)
}
function registryGroupRow(group,bases,expanded,filter,index,length) {
  const label=esc((expanded ? "Свернуть" : "Развернуть")+" группу «"+group.name+"»")
  const contents=ico("chevron")+'<strong>'+esc(group.name)+'</strong><span class="sub">'+bases.length+'</span>'
  const heading=group.id ?
    '<button type="button" class="registry-group-toggle" data-cmd="registry-collapse" data-id="'+esc(group.id)+
    '" aria-expanded="'+expanded+'" aria-label="'+label+'"'+(filter ? " disabled" : "")+'>'+contents+'</button>' :
    '<div class="registry-group-label"><strong>Без группы</strong><span class="sub">'+bases.length+'</span></div>'
  const edit=registryOrdering && group.id ? '<div class="rowtools">'+
    (filter ? "" : registryMoveButtons("group",group,index,length))+
    iconBtn("Переименовать группу «"+group.name+"»","registry-group-edit","edit",group.id)+
    iconBtn("Удалить группу «"+group.name+"»","registry-group-remove","trash",group.id)+'</div>' : ""
  return {attrs:' class="registry-group-row" data-registry-group="'+esc(group.id)+'"',full:true,
    cells:['<div class="registry-group-heading">'+heading+edit+'</div>']}
}
function registryBaseRow(b,index,length,ordering) {
  return {attrs:' data-registry-base="'+esc(b.id)+'"',cells:[
        '<input type="checkbox" id="select-base-' +
        esc(b.id) + '" data-select-base="' + esc(b.id) + '" aria-label="' +
        esc("Отметить базу «" + b.name + "»") + '"' +
        (selectedBaseIds.has(b.id) ? " checked" : "") +
        (supportsBatch(b) ? "" : ' disabled title="Групповые операции для этого типа базы недоступны"') +
        ">",
        "<strong>" +
        esc(b.name) +
        '</strong><span class="sub">' +
        esc(({server:"Серверная",file:"Файловая",legacy:"1С 7.7",web:"Веб-публикация"})[b.kind] || b.kind) +
        "</span>",
        esc(b.config_name || "—"),
        esc(b.config_version || "—"),
        '<div class="rowtools">' +
        (ordering ? registryMoveButtons("base",b,index,length) :
        (supportsBatch(b) ? btn("Обновить", "update-base", "refresh", "", b.id) : "") +
        (b.kind!=="web" ? iconBtn("Архивировать", "backup-base", "download", b.id) : "")) +
        baseActions(b) + "</div>",
      ]}
}
function baseRows() {
  const filter=searchText.toLocaleLowerCase("ru").trim()
  const groups=state.registry_groups || []
  const sections=new Map([...groups.map(group=>[group.id,[]]),["",[]]])
  for (const base of state.bases) (sections.get(base.registry_group) || sections.get("")).push(base)
  const rows=[]
  let canSelect=false
  for (const [index,group] of [...groups,{id:"",name:"Без группы"}].entries()) {
    const siblings=sections.get(group.id)
    if (!group.id && !siblings.length) continue
    const nameMatches=group.name.toLocaleLowerCase("ru").includes(filter)
    const bases=nameMatches ? siblings : siblings.filter(b=>
      (b.name+" "+b.connection).toLocaleLowerCase("ru").includes(filter))
    if (filter && !nameMatches && !bases.length) continue
    const expanded=!!filter || !group.collapsed
    if (groups.length) rows.push(registryGroupRow(group,bases,expanded,filter,index,groups.length))
    if (expanded) {
      canSelect ||= bases.some(supportsBatch)
      bases.forEach((base,i)=>rows.push(registryBaseRow(base,i,bases.length,registryOrdering && !filter)))
    }
  }
  if (!rows.length)
    return state.bases.length || groups.length
      ? empty("search","База или группа не найдена","Попробуйте другое название или часть пути.")
      : empty("bases","Реестр баз пуст","Добавьте базу вручную или импортируйте записи из списка запуска 1С.")
  return table(
    ["База","Конфигурация","Версия","Действия"],rows,
    '<th scope="col" role="columnheader" class="base-select"><input type="checkbox" id="select-visible-bases" ' +
      'aria-label="Отметить все доступные базы в текущем списке" title="Отметить все доступные базы в текущем списке"' +
      (canSelect ? "" : " disabled") + "></th>",
  )
}
function baseActions(base) {
  const popup="base-actions-"+esc(base.id)
  const label=esc("Действия базы «"+base.name+"»")
  return '<button type="button" class="iconbtn base-menu-toggle" popovertarget="'+popup+
    '" aria-label="'+label+'" title="'+label+'">'+ico("more")+'</button>'+
    '<div class="base-menu" id="'+popup+'" popover role="group" aria-label="'+label+'">'+
    (supportsBatch(base) ? btn("Копии","copies","folder","",base.id) : "")+
    '<a class="btn" href="#jobs?base='+encodeURIComponent(base.id)+'">'+ico("report")+'Отчёты</a>'+
    (state.registry_groups?.length ? btn("Переместить в группу","registry-assign","folder","",base.id) : "")+
    btn("Настройки","base-tools","settings","",base.id)+
    btn("Удалить из реестра","remove-base","trash","danger",base.id)+'</div>'
}
function registryGroupForm(group) {
  openModal(group ? "Переименовать группу" : "Новая группа",
    '<form class="form" data-form="'+(group ? "registry-group-edit" : "registry-group-add")+'" data-id="'+esc(group?.id)+'">'+
    '<label>Название группы<input name="name" required maxlength="128" value="'+esc(group?.name)+'"></label>'+
    actions(group ? "Сохранить" : "Создать")+'</form>')
}
function registryGroupField(field, selected) {
  return '<label>Группа реестра<select name="'+field+'" aria-label="Группа реестра">'+
    selectOptions([{id:"",name:"Без группы"},...state.registry_groups],selected || "",group=>group.name)+'</select></label>'
}
function registryAssignForm(baseId) {
  const bases=baseId ? state.bases.filter(base=>base.id===baseId) :
    state.bases.filter(base=>selectedBaseIds.has(base.id))
  if (!bases.length) return
  const group=bases.every(base=>base.registry_group===bases[0].registry_group) ? bases[0].registry_group : ""
  openModal(bases.length===1 ? "Переместить базу · "+bases[0].name : "Переместить выбранные базы",
    '<form class="form" data-form="registry-assign">'+
    bases.map(base=>'<input type="hidden" name="base_ids" value="'+esc(base.id)+'">').join("")+
    registryGroupField("group_id",group)+actions("Переместить")+'</form>')
}
function placeBaseMenu(menu) {
  const anchor=menu.previousElementSibling.getBoundingClientRect()
  const gap=6
  const edge=8
  const below=anchor.bottom+gap
  const top=below+menu.offsetHeight<=innerHeight-edge ? below : anchor.top-gap-menu.offsetHeight
  menu.style.left=Math.max(edge,Math.min(anchor.right-menu.offsetWidth,innerWidth-menu.offsetWidth-edge))+"px"
  menu.style.top=Math.max(edge,Math.min(top,innerHeight-menu.offsetHeight-edge))+"px"
  menu.dataset.positioned=""
}
document.addEventListener("toggle",(event)=>{
  const menu=event.target
  if (!menu.classList.contains("base-menu")) return
  if (event.newState==="open") placeBaseMenu(menu)
  else delete menu.dataset.positioned
},true)
function closeBaseMenu(event) {
  const menu=$(".base-menu:popover-open")
  if (menu && (event.type==="resize" || !menu.contains(event.target))) menu.hidePopover()
}
window.addEventListener("scroll",closeBaseMenu,true)
window.addEventListener("resize",closeBaseMenu)
function syncSelectVisibleBases() {
  const checkbox = $("#select-visible-bases")
  if (!checkbox) return
  const visible = [...document.querySelectorAll('#base-rows [data-select-base]:enabled')]
  const checked = visible.filter((input) => input.checked).length
  checkbox.checked = checked > 0 && checked === visible.length
  checkbox.indeterminate = checked > 0 && checked < visible.length
}
function basesPage() {
  const selected = selectedBaseIds.size
  return (
    head(
      "Базы",
      btn("Импорт из 1С", "import", "download") +
        btn("Новая группа","registry-group-add","folder")+
        btn("Добавить базу", "base", "add", "primary"),
    ) +
    panel(
      "Реестр баз",
      (registryOrdering ? '<div class="base-toolbar"><div class="actions">'+
        btn("По названию А–Я","registry-sort","sort","","asc")+
        btn("По названию Я–А","registry-sort","sort","","desc")+
        '</div></div>' : "")+
      (selected
        ? '<div class="base-toolbar"><div class="actions">' +
          btn("Обновить выбранные", "batch-update", "refresh", "primary") +
          btn("Архивировать выбранные", "batch-backup", "download") +
          (state.registry_groups?.length ? btn("Переместить в группу","registry-assign","folder") : "")+
          btn("Снять отметки", "clear-base-selection", "") +
          '</div><span class="sub" role="status">Отмечено баз: ' + selected + "</span></div>"
        : "") +
      '<div id="base-rows">' +
        baseRows() +
      '</div>',
      '<div class="actions registry-panel-tools">'+searchField()+
        '<button type="button" class="btn" data-cmd="registry-order" data-id="" aria-pressed="'+registryOrdering+'">'+
        ico("sort")+(registryOrdering ? "Готово" : "Порядок")+'</button></div>',
      state.bases.length,
    )
  )
}
function schedulePage() {
  const weekdays = ["Пн","Вт","Ср","Чт","Пт","Сб","Вс"]
  const groups = (state.group_schedules || []).map(s => ({...s,group:true}))
  const entries = [...groups,...state.schedules.map(s => ({...s,actions:[s.action],base_ids:[s.base_id],days:[0,1,2,3,4,5,6]}))]
  entries.sort((a,b) => a.time.localeCompare(b.time))
  const body = entries.length ? table(
    ["Операция","Базы","Дни и время","Состояние",""],
    entries.map(s => {
      const actions = s.actions.map(actionName).join(", ")
      const days = s.days.length===7 ? "Каждый день" : s.days.map(i=>weekdays[i]).join(", ")
      const names = s.base_ids.map(id=>idOf(state.bases,id)?.name).filter(Boolean).join(", ")
      const editable = s.group && s.actions.length===1 && ["backup","update_latest"].includes(s.actions[0])
      return { cells: [
        "<strong>"+esc(actions)+"</strong>", esc(names),
        esc(days+" · "+s.time)+(s.windows ? '<small class="sub">Планировщик Windows</small>' : ""),
        s.enabled ? "Включено" : "На паузе",
        '<div class="rowtools">'+
        (editable ? iconBtn("Изменить расписание","edit-group-schedule","edit",s.id) : "")+
        btn(s.enabled ? "Приостановить" : "Возобновить",s.group ? "toggle-group-schedule" : "toggle-schedule","", "",s.id)+
        iconBtn("Удалить расписание",s.group ? "remove-group-schedule" : "remove-schedule","trash",s.id)+"</div>",
      ] }
    }),
  ) : empty("schedules","Расписаний пока нет","Выберите базы, операцию, дни и время.")
  return head("Расписание",btn("Добавить расписание","schedule","add","primary","",!state.bases.some(supportsBatch)))+
    panel("Задания",body)
}
function packagesPage() {
  const body = state.packages.length
    ? table(
        ["Файл", "Конфигурация", "Версия", "Совместим с"],
        state.packages.map(p => ({ cells: [
          "<strong>"+esc(p.name)+'</strong><span class="sub">'+esc(p.path)+"</span>",
          esc(p.product || "—"), esc(p.version || "—"),
          esc(Array.isArray(p.from_versions) ? p.from_versions.join(", ") || "—" : p.from_versions || "—"),
        ] })),
      )
    : empty(
        "packages",
      "Пакетов пока нет",
      "Добавьте CF, CFU или исправление EF_*.cfe для ручного применения.",
      )
  return (
    head(
      "Локальные пакеты",
      btn("Добавить файл", "package", "add", "primary"),
    ) + panel("Доступные пакеты", body, "", state.packages.length)
  )
}
function jobsPage() {
  const current = olderJobPages.at(-1)
  const first = jobsBaseId ? baseJournal : {jobs:state.jobs,total:state.jobs_total ?? state.jobs.length}
  const rows = current?.jobs || first?.jobs || []
  const total = first?.total ?? rows.length
  const list = rows.filter(
    (j) => !jobsFilter || (jobsFilter === "active" ? jobActive(j) : jobFailed(j)),
  )
  const filter =
    '<label class="inline"><span class="sub">Состояние</span><select class="filter" id="job-filter"><option value="">Все</option><option value="active"' +
    (jobsFilter === "active" ? " selected" : "") +
    '>В работе и очереди</option><option value="failed"' +
    (jobsFilter === "failed" ? " selected" : "") +
    ">С ошибками</option></select></label>"
  const content = jobsBaseId && !first ? '<p class="loading" role="status">Загрузка операций базы…</p>' :
    first?.error ? empty("jobs","Не удалось загрузить журнал",first.error,btn("Повторить","refresh","refresh")) :
    list.length || !jobsFilter ? jobsTable(list) : empty("jobs", "Нет подходящих операций")
  const name = jobsBaseId ? idOf(state.bases,jobsBaseId)?.name || "Выбранная база" : ""
  return (
    head("Журнал операций",jobsBaseId ? '<a class="btn" href="#jobs">Все операции</a>' : "") +
    panel(
      name ? "История запусков · "+name : "История запусков",
      content,
      filter,
      first && !first.error ? total : null,
    ) +
    (current ? btn("Новее","history-newer","jobs") : "") +
    ((current?.more ?? first?.more ?? total > rows.length) ? btn("Раньше","history-older","jobs") : "")
  )
}
function historyPath(base, before="") {
  return "/api/history"+(before ? "/before/"+encodeURIComponent(before) : "")+
    (base ? "?base_id="+encodeURIComponent(base) : "")
}
const settingsSections = {
  settings: "Основные настройки",
  "settings/update": "Настройки обновления",
  "settings/group": "Групповые настройки",
  "settings/servers": "Серверы 1С",
  "settings/backup": "Резервирование",
  "settings/sql": "Подключения к СУБД",
}
function settingsHeader() {
  const links = Object.entries(settingsSections).filter(([route]) => route!=="settings/group" || groupNames().length).map(([route, label]) =>
    '<a href="#' + route + '"' + (page === route ? ' aria-current="page"' : "") + '>' + esc(label) + '</a>'
  )
  return head(page === "settings" ? routes.settings : settingsSections[page]) +
    '<nav class="settings-nav" aria-label="Разделы настроек">' + links.join("") + '</nav>'
}
function settingsPage() {
  const periods = [["retain_weeks","Недель"],["retain_months","Месяцев"],["retain_quarters","Кварталов"],["retain_years","Лет"]]
    .filter(([key]) => key==="retain_months" || state[key])
    .map(([key,title]) => '<label>'+title+'<input type="number" name="'+key+'" min="0" max="999" step="1" required value="'+esc(state[key] ?? 0)+'"></label>').join("")
  const copies =
    '<div class="form"><label>Папка для второй копии'+pathControl('<input name="delivery" value="' +
    esc(state.delivery) +
    '" placeholder="D:\\Архивы">')+'<small>Укажите папку на диске или rclone:remote:folder. Подключение к облаку настраивается через cloud-config.cmd из комплекта диспетчера. Пустое поле отключает доставку.</small></label>' +
    '<label>Количество обычных копий на базу<input type="number" inputmode="numeric" name="retain_count" min="0" max="999" step="1" required value="' +
    esc(state.retain_count ?? 0) +
    '"><small>0 — хранить все. При настроенной доставке очистка начинается после подтверждения передачи.</small></label><label class="risk-check neutral"><input type="checkbox" name="autostart"' +
    (state.autostart === true || state.autostart === 1 || state.autostart === "1" ? " checked" : "") +
    '><span>Запускать диспетчер при входе в Windows</span></label></div>'
  const storage='<div class="form"><label>Каталог шаблонов 1С'+pathControl(
    '<input name="release_source" value="'+esc(state.release_source)+'">')+'</label>'+
    '<fieldset><legend>Хранить также последнюю копию за период</legend><div class="formcols">'+periods+'</div></fieldset></div>'
  const platform='<strong>'+esc(titleForPlatform(state.platform))+'</strong><p class="sub path">'+
    esc(state.platform || "Путь к установленной платформе не определён.")+'</p><a href="#packages">Локальные пакеты</a>'
  const form='<form class="form form-area" data-form="settings" data-update-settings="basic">'+
    window.updateSettings.tabs("basic-settings",[["Копии и запуск",copies],["Источники и хранение",storage],["Платформа 1С",platform]],
      "Группы основных настроек")+
    '<div class="form-actions start"><button class="btn primary" type="submit">Сохранить настройки</button></div></form>'
  return settingsHeader()+panel("Настройки диспетчера",form)
}
function updateSettingsPage() {
  return settingsHeader() + panel("Общие параметры",
    '<form class="form form-area" data-form="update-policy" data-scope="global">' +
    policyFields("global") +
    '<div class="form-actions start"><button id="policy-global-save" class="btn primary" type="submit">Сохранить</button>' +
    '<a class="btn" href="#settings">Отмена</a></div></form>'
  )
}
function serversPage() {
  const servers = state.servers || []
  const body = servers.length ? table(["Сервер", "Агент 1С", "RAS", ""], servers.map(server => ({ cells: [
    "<strong>"+esc(server.name)+'</strong><span class="sub">'+esc(server.host+":"+server.cluster_port)+"</span>",
    esc((server.agent_host || server.host)+":"+server.agent_port),
    server.ras_port ? esc((server.ras_host || server.host)+":"+server.ras_port) : "Отключён",
    '<div class="rowtools">'+btn("Проверить подключение","check-server","check","",server.id)+
      btn("Изменить","edit-server","edit","",server.id)+
      iconBtn("Удалить сервер","remove-server","trash",server.id)+"</div>",
  ] }))) : empty("server","Серверов 1С пока нет","Добавьте сервер для управления сеансами его баз.")
  return settingsHeader()+panel("Список серверов",body,btn("Добавить сервер","add-server","add","primary"),servers.length)
}
function serverForm(server = null) {
  const input = (label,name,value,options="") => '<label>'+label+'<input name="'+name+'" value="'+esc(value)+'" '+options+'></label>'
  const port = 'type="number" min="1" max="65535" step="1" inputmode="numeric"'
  openModal(server ? "Изменить сервер 1С" : "Добавить сервер 1С",
    '<form class="form" data-form="'+(server ? "edit-server" : "add-server")+'" data-id="'+esc(server?.id)+'">'+
    input("Название","name",server?.name,'required maxlength="200"')+
    '<div class="formcols">'+input("Узел кластера","host",server?.host,'required maxlength="253" placeholder="server1c"')+
    input("Порт кластера","cluster_port",server?.cluster_port ?? 1541,port+" required")+'</div>'+
    '<div class="light-section"><h3>Агент 1С</h3><div class="formcols">'+
    input("Узел агента","agent_host",server?.agent_host,'maxlength="253" placeholder="Узел кластера"')+
    input("Порт агента","agent_port",server?.agent_port ?? 1540,port+" required")+'</div></div>'+
    '<div class="light-section"><h3>Служба администрирования RAS</h3><div class="formcols">'+
    input("Узел службы","ras_host",server?.ras_host,'maxlength="253" placeholder="Узел кластера"')+
    input("Порт службы","ras_port",server?.ras_port,port+' placeholder="Отключён"')+
    '</div><small>Укажите порт, чтобы включить резервное подключение. Стандартный порт — 1545.</small></div>'+
    '<div class="light-section"><h3>Доступ к кластеру</h3><div class="formcols">'+
    input("Имя администратора","cluster_user",server?.cluster_user,'maxlength="256" autocomplete="off"')+
    input("Пароль","cluster_password","",'type="password" maxlength="512" autocomplete="new-password"'+
      (server?.has_password ? ' placeholder="Оставить прежний"' : ""))+'</div>'+
    (server?.has_password ? '<label class="risk-check neutral"><input type="checkbox" name="clear_password"><span>Удалить сохранённый пароль</span></label>' : "")+
    '</div>'+connectionFormActions()+'</form>')
}
const databases = {postgres:"PostgreSQL",mssql:"Microsoft SQL Server"}
function backupMethodField(value,inherit=false) {
  const methods=[{id:"dt",name:"DT"},{id:"sql",name:"Средствами СУБД"}]
  if (inherit) methods.unshift({id:"",name:"Из глобальных настроек"})
  return '<label>Способ резервирования<select name="backup_method">'+selectOptions(methods,value,x=>x.name)+'</select></label>'
}
function backupFields(base) {
  return backupMethodField(base?.backup_method || "",true)+
    '<label>Подключение к СУБД<select name="sql_profile_id" aria-label="Подключение к СУБД">'+
    '<option value="">Не выбрано</option>'+
    selectOptions(state.sql_profiles || [],base?.sql_profile_id,p=>p.name+" · "+databases[p.kind])+
    '</select></label><label>Имя базы в СУБД<input name="sql_database" value="'+esc(base?.sql_database)+
    '" maxlength="256" placeholder="Из регистрации базы в кластере"></label>'
}
function backupSettingsPage() {
  return settingsHeader()+panel("Глобальные настройки резервирования",
    '<form class="form form-area" data-form="backup-policy">'+backupMethodField(state.backup_defaults?.backup_method || "dt")+
    '<small>Для резервирования средствами СУБД выберите подключение в карточке каждой серверной базы. Для файловых баз 1С 8 создаётся DT.</small>'+
    '<div class="form-actions start"><button type="submit" class="btn primary">Сохранить настройки</button></div></form>')
}
function sqlSettingsPage() {
  const profiles=state.sql_profiles || []
  const body=profiles.length ? table(["Подключение","СУБД","Сервер", ""],profiles.map(profile=>({cells:[
    "<strong>"+esc(profile.name)+"</strong>",esc(databases[profile.kind]),esc(profile.host),
    '<div class="rowtools">'+btn("Проверить подключение","check-sql","check","",profile.id)+
    btn("Изменить","edit-sql","edit","",profile.id)+
    iconBtn("Удалить подключение","remove-sql","trash",profile.id)+'</div>',
  ]}))) : empty("server","Подключений к СУБД пока нет","Добавьте подключение, чтобы создавать копии средствами PostgreSQL или SQL Server.")
  return settingsHeader()+panel("Список подключений",body,btn("Добавить подключение","add-sql","add","primary"),profiles.length)
}
function sqlProfileForm(profile=null) {
  openModal(profile ? "Изменить подключение к СУБД" : "Добавить подключение к СУБД",
    '<form class="form" data-form="'+(profile ? "edit-sql" : "add-sql")+'" data-id="'+esc(profile?.id)+'">'+
    '<label>Название<input name="name" required maxlength="200" value="'+esc(profile?.name)+'"></label>'+
    '<div class="formcols"><label>СУБД<select name="kind">'+
    selectOptions(Object.entries(databases).map(([id,name])=>({id,name})),profile?.kind || "postgres",x=>x.name)+
    '</select></label><label>Сервер СУБД<input name="host" required maxlength="255" value="'+esc(profile?.host)+
    '" placeholder="db-server"></label></div>'+
    '<div class="formcols"><label>Пользователь СУБД<input name="username" autocomplete="off" maxlength="256" value="'+esc(profile?.username)+
    '"></label><label>Пароль<input name="password" type="password" maxlength="512" autocomplete="new-password"'+
    (profile?.has_password ? ' placeholder="Оставить прежний"' : "")+'></label></div>'+
    (profile?.has_password ? '<label class="risk-check neutral"><input type="checkbox" name="clear_password"><span>Удалить сохранённый пароль</span></label>' : "")+
    '<label id="sql-profile-trust" class="risk-check neutral"><input type="checkbox" name="trust_server_certificate"'+
    (profile?.trust_server_certificate ? " checked" : "")+'><span>Доверять сертификату SQL Server'+
    '<small>Отключает проверку подлинности сертификата для этого подключения.</small></span></label>'+
    '<label id="sql-profile-share">Общая папка для резервной копии'+pathControl('<input name="share" value="'+esc(profile?.share)+
      '" placeholder="\\\\fileserver\\backup">')+'<small>UNC-путь, доступный SQL Server и диспетчеру.</small></label>'+
    connectionFormActions()+'</form>')
  updateSqlProfileFields($("form",modal))
}
function updateSqlProfileFields(form) {
  const show=form.elements.kind.value==="mssql"
  $("#sql-profile-share").hidden=!show
  $("#sql-profile-trust").hidden=!show
  form.elements.share.required=show
  form.elements.share.disabled=!show
  form.elements.trust_server_certificate.disabled=!show
}
function connectionFormActions() {
  return '<div class="form" data-connection-result role="status" hidden></div>'+
    actions("Сохранить",btn("Проверить подключение","check-connection-form","check"))
}
function readConnectionFields(name,body) {
  body.clear_password=Boolean(body.clear_password)
  if (name.endsWith("-server")) {
    body.cluster_port=Number(body.cluster_port)
    body.agent_port=Number(body.agent_port)
    body.ras_port=body.ras_port ? Number(body.ras_port) : null
    if (body.clear_password) body.cluster_password=""
  } else {
    body.trust_server_certificate=Boolean(body.trust_server_certificate)
    if (body.clear_password) body.password=""
  }
  return body
}
async function checkFormConnection(button) {
  const form=button.form
  const cluster=form.dataset.form.endsWith("-server")
  const fields=cluster ? ["host","cluster_port","agent_port","ras_port"] : ["host"]
  if (fields.some(name=>!form.elements[name].reportValidity())) return
  const payload={id:form.dataset.id || "",settings:readConnectionFields(form.dataset.form,Object.fromEntries(new FormData(form)))}
  button.disabled=true
  try {
    await renderConnectionCheck($("[data-connection-result]",form),cluster ? "/api/servers/check" : "/api/sql-profiles/check",payload)
  } finally {
    button.disabled=false
  }
}
async function checkConnection(profile, endpoint) {
  openModal("Проверка подключения · "+profile.name,
    '<div id="connection-check-result" class="form" role="status"></div>')
  await renderConnectionCheck($("#connection-check-result"),endpoint,{id:profile.id})
}
async function renderConnectionCheck(result,endpoint,payload) {
  result.hidden=false
  result.textContent="Проверяем подключение…"
  try {
    const response=await api(endpoint,payload)
    if (!result.isConnected || result.hidden) return
    result.innerHTML=response.checks.map(check=>'<div class="light-section"><div class="inline"><strong>'+
      esc(check.method)+'</strong>'+badge(check.ok ? "success" : "error")+
      '</div><span class="sub">'+esc(check.message)+'</span></div>').join("")
  } catch (error) {
    if (result.isConnected && !result.hidden) result.textContent=error.message
  }
}
function groupSettingsPage() {
  const names = groupNames()
  const owner = selectedPolicyGroup ?? names[0] ?? ""
  const existing = names.length ?
    '<form class="form" data-form="select-policy-group">' +
    '<label>Существующая группа<select id="policy-group-choice" name="owner" required>' +
    (names.includes(owner) ? "" : '<option value="" selected disabled>Выберите группу</option>') +
    names.map(name => '<option value="' + esc(name) + '"' +
      (name === owner ? ' selected' : '') + '>' + esc(name) + '</option>').join("") +
    '</select></label><div class="form-actions start"><button id="policy-group-open" class="btn" type="submit">Открыть группу</button></div></form>' :
    '<p class="sub">Сохранённых групп пока нет.</p>'
  const editor = owner ? panel("Параметры обновления · " + owner,
    '<form id="policy-group-editor" class="form form-area" tabindex="-1" data-form="update-policy" data-scope="group" aria-label="Параметры обновления группы ' + esc(owner) + '">' +
    '<input type="hidden" name="owner" value="' + esc(owner) + '">' +
    policyFields("group", owner) +
    '<div class="form-actions start"><button id="policy-group-save" class="btn primary" type="submit">Сохранить настройки</button></div></form>'
  ) : ""
  return settingsHeader() +
    panel("Сохранённые группы", '<div class="form-area policy-group-picker">'+existing+'</div>') + editor
}
const pages = {
  bases: basesPage,
  jobs: jobsPage,
  schedules: schedulePage,
  packages: packagesPage,
  settings: settingsPage,
  "settings/update": updateSettingsPage,
  "settings/group": groupSettingsPage,
  "settings/servers": serversPage,
  "settings/backup": backupSettingsPage,
  "settings/sql": sqlSettingsPage,
}
const rendered = new WeakMap()
function replaceContent(element, html) {
  const focused = document.activeElement
  const keepFocus = element.contains(focused)
  const selection =
    keepFocus &&
    (focused.id
      ? "#" + CSS.escape(focused.id)
      : focused.dataset.cmd
        ? '[data-cmd="' +
          CSS.escape(focused.dataset.cmd) +
          '"][data-id="' +
          CSS.escape(focused.dataset.id || "") +
          '"]'
        : focused.getAttribute("href")
          ? 'a[href="' + CSS.escape(focused.getAttribute("href")) + '"]'
          : "")
  if (rendered.get(element) === html) return
  element.innerHTML = html
  rendered.set(element, html)
  if (keepFocus) {
    const next = selection && element.querySelector(selection)
    if (next && !next.disabled) next.focus({ preventScroll: true })
    else (modal.open ? $("#modal-title") : $("#main")).focus({ preventScroll: true })
  }
}
function render() {
  if (!state) return
  const alert = state.cloud_problem
    ? '<div class="notice err">Для очереди передачи обнаружена задержка. Проверьте отчёты операций.</div>'
    : ""
  replaceContent($("#content"), alert + pages[page]())
  if (page === "bases") syncSelectVisibleBases()
}
function navigate() {
  const [hash, query] = location.hash.slice(1).split("?",2)
  page = Object.hasOwn(pages, hash) ? hash : "bases"
  const nextBase = page==="jobs" ? new URLSearchParams(query).get("base") || "" : ""
  if (nextBase!==jobsBaseId) {
    jobsBaseId=nextBase
    jobsFilter=""
    baseJournal=null
    olderJobPages.length=0
    if (state && nextBase) refresh(true)
  }
  const navPage = Object.hasOwn(settingsSections, page) || page==="packages" ? "settings" : page
  const title = routes[page] ?? settingsSections[page] ?? "Локальные пакеты"
  $("#nav").innerHTML = Object.entries(routes)
    .map(
      ([key, title]) =>
        (key === "settings" ? '<div class="nav-break"></div>' : "") +
        '<a href="#' +
        key +
        '" class="navlink' +
        (key === navPage ? " active" : "") +
        '"' +
        (key === navPage ? ' aria-current="page"' : "") +
        ">" +
        ico(key) +
        esc(title) +
        "</a>",
    )
    .join("")
  $("#crumb").textContent = title
  document.title = title + " · Диспетчер 1С"
  closeNav()
  render()
}
function closeNav(restoreFocus = false) {
  const wasOpen = $("#sidebar").classList.contains("open")
  $("#sidebar").classList.remove("open")
  $("#scrim").hidden = true
  $("#nav-toggle").setAttribute("aria-expanded", "false")
  $(".workarea").inert = false
  if (wasOpen && restoreFocus) $("#nav-toggle").focus()
}
window.addEventListener("hashchange", () => {
  navigate()
  $("#main").focus()
  window.scrollTo(0, 0)
})
$(".skip").addEventListener("click", (ev) => {
  ev.preventDefault()
  $("#main").focus()
})
$("#nav-toggle").addEventListener("click", () => {
  const open = $("#sidebar").classList.toggle("open")
  $("#scrim").hidden = !open
  $("#nav-toggle").setAttribute("aria-expanded", String(open))
  $(".workarea").inert = open
  if (open) $('#nav [aria-current="page"]').focus()
})
$("#scrim").addEventListener("click", () => closeNav(true))
$("#nav").addEventListener("click", () => closeNav())
document.addEventListener("keydown", (ev) => {
  if (ev.key === "Escape" && $("#sidebar").classList.contains("open")) closeNav(true)
})
window.matchMedia("(max-width: 810px)").addEventListener("change", () => closeNav())
$("#today").textContent = new Intl.DateTimeFormat("ru-RU", {
  weekday: "short",
  day: "numeric",
  month: "long",
  year: "numeric",
}).format(new Date())
async function refresh(force = false) {
  if (loading && !force) return
  const sequence = ++newestRefresh
  loading = true
  try {
    const data = await api("/api/state")
    if (sequence !== newestRefresh) return
    for (const k of ["bases", "jobs", "actions", "packages", "schedules"])
      if (!Array.isArray(data[k])) throw new Error("Сервер вернул неполное состояние.")
    if (page==="jobs" && jobsBaseId && !olderJobPages.length) {
      const base=jobsBaseId
      const journal=await api(historyPath(base)).catch(error=>({error:error.message}))
      if (sequence!==newestRefresh) return
      if (jobsBaseId===base && (!journal.error || !baseJournal?.jobs)) baseJournal=journal
    }
    const first = !state
    state = data
    const eligible = new Set(state.bases.filter(supportsBatch).map((b) => b.id))
    for (const id of selectedBaseIds) {
      if (!eligible.has(id)) selectedBaseIds.delete(id)
    }
    setConnection(true)
    if (
      first ||
      force ||
      (!modal.open &&
        !["INPUT", "SELECT", "TEXTAREA"].includes(document.activeElement.tagName) &&
        !Object.hasOwn(settingsSections, page))
    )
      render()
  } catch (e) {
    if (sequence !== newestRefresh) return
    setConnection(false)
    if (!state)
      $("#content").innerHTML = panel(
        "Рабочее пространство",
        empty("server", "Нет связи с сервером", e.message, btn("Повторить", "refresh", "refresh")),
      )
    else if (force) showNotice(e.message, true)
  } finally {
    if (sequence === newestRefresh) loading = false
  }
}
function openModal(title, content) {
  modalGeneration++
  closeReportStream()
  modalReport = null
  reportJob = null
  $("#modal-body").innerHTML =
    '<div class="dialog-title"><h2 id="modal-title" tabindex="-1">' +
    esc(title) +
    "</h2>" +
    iconBtn("Закрыть", "close", "close", "") +
    '</div><div class="dialog-content"><div id="form-error" class="form-error" role="alert" tabindex="-1" hidden></div>' +
    content +
    "</div>"
  if (!modal.open) modal.showModal()
  const first = $("input:not([type=hidden]):not(:disabled),select:not(:disabled)", modal)
  if (first) first.focus()
}
function closeModal() {
  if (!pending) modal.close()
}

function pathControl(input, kind = "folder") {
  const label = ["file","extension"].includes(kind) ? "Выбрать файл" : "Выбрать каталог"
  return '<span class="path-control">'+input+
    '<button type="button" class="path-pick" data-pick="'+kind+'" aria-label="'+label+'" title="'+label+'">'+
    ico("folder")+'</button></span>'
}

const picker = $("#path-picker")
function pickPath(button) {
  const target=button.parentElement.querySelector("input,textarea")
  const kind=button.dataset.pick
  const multiple=kind==="folders" || kind==="extension"
  const file=kind==="file" || kind==="extension"
  const destination=kind==="destination"
  let directory=null, request=0
  picker.innerHTML='<div class="dialog-title"><h2 id="path-picker-title">'+
    (file ? "Выбрать файл" : "Выбрать каталог")+'</h2>'+iconBtn("Закрыть","close-picker","close","")+'</div>'+
    '<div class="dialog-content form"><form id="browse-form" class="picker-location">'+
    '<input aria-label="Путь к каталогу" placeholder="Например, D:\\Базы">'+
    '<button class="btn" type="submit">Перейти</button></form>'+
    '<div class="actions"><button type="button" class="btn" data-picker-up>Выше</button>'+
    '<button type="button" class="btn" data-picker-drives>Диски</button></div>'+
    '<p class="form-error" data-picker-error hidden></p><div class="picker-list" data-picker-list></div>'+
    (destination ? '<label>Название новой папки<input data-picker-name required maxlength="200" pattern="[^\\x00-\\x1f<>:&quot;/\\\\|?*]+"></label>' : "")+
    (file ? "" : '<div class="form-actions"><button type="button" class="btn primary" data-picker-use>'+
      (destination ? "Выбрать расположение" : "Выбрать этот каталог")+'</button></div>')+
    '</div>'
  const location=$("input",picker), entries=$("[data-picker-list]",picker), error=$("[data-picker-error]",picker)
  const up=$("[data-picker-up]",picker), use=$("[data-picker-use]",picker), folderName=$("[data-picker-name]",picker)

  function choose(path) {
    const name=kind==="extension" ? path.split(/[\\/]/).at(-1).replace(/\.cfe$/i,"")+"=" : ""
    const value=name+path
    if (multiple) {
      const current=target.value.split(/\r?\n/).map(line=>line.trim()).filter(Boolean)
      if (!current.includes(value)) current.push(value)
      target.value=current.join("\n")
    } else target.value=value
    target.dispatchEvent(new Event("input",{bubbles:true}))
    target.dispatchEvent(new Event("change",{bubbles:true}))
    picker.close()
    target.focus()
  }
  async function load(path) {
    const id=++request
    location.value=path
    error.hidden=true
    entries.textContent="Читаем каталог…"
    up.disabled=true
    if (use) use.disabled=true
    try {
      const result=await api("/api/paths",{path,kind:file ? "file" : "folder"})
      if (id!==request || !picker.open) return
      directory=result
      if (location.value===path) location.value=result.path
      up.disabled=!result.path
      if (use) use.disabled=!result.path
      entries.innerHTML=result.entries.map((entry,index)=>
        '<button type="button" class="picker-entry" data-picker-entry="'+index+'">'+
        ico(entry.directory ? "folder" : "report")+'<span>'+esc(entry.name)+'</span></button>').join("") ||
        '<p class="sub">В каталоге нет подходящих элементов.</p>'
    } catch (e) {
      if (id!==request || !picker.open) return
      entries.replaceChildren()
      error.textContent=e.message
      error.hidden=false
    }
  }
  $("#browse-form").onsubmit=event=>{event.preventDefault();load(location.value.trim())}
  $("[data-cmd=close-picker]",picker).onclick=()=>picker.close()
  up.onclick=()=>load(directory.parent)
  $("[data-picker-drives]",picker).onclick=()=>load("")
  if (use) use.onclick=()=>{
    if (!destination) choose(directory.path)
    else if (folderName.reportValidity()) choose(directory.path.replace(/[\\/]$/,"")+"\\"+folderName.value.trim())
  }
  entries.onclick=event=>{
    const button=event.target.closest("[data-picker-entry]")
    if (!button) return
    const entry=directory.entries[Number(button.dataset.pickerEntry)]
    if (entry.directory) load(entry.path)
    else choose(entry.path)
  }
  picker.showModal()
  let initial=multiple ? "" : target.value.trim()
  if (!/^(?:[A-Za-z]:[\\/]|\\\\)/.test(initial)) initial=""
  if (destination && initial && !/[\\/]$/.test(initial)) {
    const slash=Math.max(initial.lastIndexOf("\\"),initial.lastIndexOf("/"))
    folderName.value=initial.slice(slash+1)
    initial=initial.slice(0,slash+1)
  }
  load(initial)
}

document.addEventListener("click",event=>{
  const button=event.target.closest("[data-pick]")
  if (button && !button.disabled) pickPath(button)
})
modal.addEventListener("cancel", (e) => {
  if (pending) e.preventDefault()
})
modal.addEventListener("close", () => {
  if (modal.open) return
  modalGeneration++
  closeReportStream()
  modalReport = null
  reportJob = null
  $("#modal-body").replaceChildren()
})
const actions = (submit, extra = "") =>
  '<div class="form-actions">' + extra +
  btn("Отмена", "close", "") +
  '<button class="btn primary" type="submit">' +
  esc(submit) +
  "</button></div>"
function selectOptions(items, selected, label) {
  return items
    .map(
      (x) =>
        '<option value="' +
        esc(x.id) +
        '"' +
        (String(x.id) === String(selected) ? " selected" : "") +
        ">" +
        esc(label(x)) +
        "</option>",
    )
    .join("")
}
function sqlFields(b) {
  return '<details id="sql-options"><summary>Резервирование</summary><div class="form auth-fields">'+
    backupFields(b)+'</div></details>'
}
function updateSqlFields(server) {
  $("#sql-options").hidden = !server
  for (const field of $("#sql-options").querySelectorAll("input,select")) field.disabled=!server
}
function baseForm(b = null) {
  const platforms = [...new Set([...(state.platforms || []), ...(b?.platform ? [b.platform] : [])])]
  const saved = state.update_policies?.["base:"+b?.id] || {}
  const pauseDate = saved.paused_to?.slice(0,10) || b?.pause_until || ""
  openModal(
    b ? "Изменить базу" : "Добавить базу",
    '<form class="form" data-form="' +
      (b ? "edit-base" : "base") +
      '" data-id="' +
      esc(b?.id || "") +
      '"><label>Название<input name="name" required maxlength="200" value="' +
      esc(b?.name) +
      '" placeholder="Бухгалтерия"></label><label><span id="connection-title">Подключение</span>'+pathControl('<input name="connection" required value="' +
      esc(b?.connection) +
      '">')+'</label>'+(state.registry_groups?.length ? registryGroupField("registry_group",b?.registry_group) : "")+
      '<details><summary>Подключение и платформа</summary><div class="form"><label>Тип подключения<select name="kind" id="base-kind">'+
      (!b ? '<option value="auto">Автоматически</option>' : '')+
      '<option value="file">Файловая база</option><option value="server"' +
      (b?.kind === "server" ? " selected" : "") +
      '>Серверная база</option>'+
      (b?.kind==="legacy" ? '<option value="legacy" selected>Файловая база 1С 7.7</option>' : '')+
      (b?.kind==="web" ? '<option value="web" selected>Веб-публикация 1С</option>' : '')+
      '</select></label><label>Версия платформы<select name="platform"><option value="">Автоматически</option>' +
      platforms
        .map(
          (p) =>
            '<option value="' +
            esc(p) +
            '"' +
            (b?.platform === p ? " selected" : "") +
            ">" +
            esc(p) +
            "</option>",
        )
        .join("") +
      '</select></label><label id="base-server">Сервер 1С<select name="server_id">'+
      '<option value="">По адресу подключения</option>'+
      selectOptions(state.servers || [],b?.server_id,s=>s.name+" · "+s.host+":"+s.cluster_port)+
      '</select><small>Записи создаются в настройках, в разделе «Серверы 1С».</small></label>'+
      '<div class="formcols"><label>Пользователь 1С<input name="user" autocomplete="off" value="' +
      esc(b?.user) +
      '" placeholder="По умолчанию"></label><label>Пароль<input type="password" name="password" autocomplete="new-password" placeholder="' +
      (b ? "Оставить прежний" : "Необязательно") +
      '"></label></div></div></details>' +
      (b?.update_group ? '<label>Сохранённая группа<select name="update_group"><option value="">Общие настройки</option>'+
        selectOptions(groupNames().map(name=>({id:name,name})),b.update_group,x=>x.name)+'</select></label>' : '')+
      sqlFields(b) +
      '<details id="base-update-options"><summary>Обновление базы</summary><div class="form auth-fields">' +
      '<div class="formcols"><label>Максимальная версия<input name="max_version" maxlength="32" pattern="[0-9]{1,5}([.][0-9]{1,5}){1,3}" title="Номер версии из 2–4 частей, например 3.0.192.10" value="' +
      esc(b?.max_version) + '" placeholder="Без ограничения"></label>' +
      '<label>Обновления<select name="pause_mode" id="pause-mode">'+
      selectOptions([{id:"active",name:"Разрешены"},{id:"until",name:"Приостановить до даты"},
        {id:"paused",name:"До возобновления"}],saved.paused ? "paused" : pauseDate ? "until" : "active",x=>x.name)+
      '</select></label></div><label id="pause-date">Пауза по указанную дату включительно<input type="date" name="pause_until" value="'+
      esc(pauseDate)+'"></label>'+
      (b?.after_update_backup ?
      '<label class="risk-check neutral"><input type="checkbox" name="after_update_backup"' +
      (b?.after_update_backup ? " checked" : "") +
      '><span>Сохранить прежнее правило — копия после каждого релиза</span></label>' : "")+
      '<label class="risk-check"><input type="checkbox" name="run_bsp" ' +
      (b?.run_bsp ? "checked" : "") +
      "><span>Запустить обработчики БСП и дождаться закрытия клиента 1С</span></label>"+
      policyFields("base",b?.id,b?.kind)+"</div></details>" +
      actions(b ? "Сохранить" : "Добавить") +
      "</form>",
  )
  updateConnectionHint()
}
function importBackupForm(baseId) {
  const base=idOf(state.bases,baseId)
  if (!base) return
  openModal(
    "Подключить копию DT · "+base.name,
    '<form class="form" data-form="import-backup"><input name="base_id" type="hidden" value="'+esc(baseId)+'">'+
      '<label>Полный путь к файлу DT'+pathControl('<input name="path" required placeholder="D:\\Архивы\\База.dt">',"file")+'</label>' +
      actions("Подключить копию") +
      "</form>",
  )
}
function copiesForm(baseId, artifactId="") {
  const base = idOf(state.bases,baseId)
  if (!base) return
  const available=state.backups.filter(copy=>copy.base_id===baseId)
  const copies=available.filter(copy=>copy.kind==="dt" || !copy.kind)
  const native=available.filter(copy=>["bak","pgdump"].includes(copy.kind))
  const external = btn("Подключить файл DT","import-backup","folder","",baseId)
  openModal("Копии · "+base.name,
    (native.length ? '<details><summary>Копии средствами СУБД</summary><ul>'+native.map(copy=>
      '<li><a href="/api/artifacts/'+esc(copy.id)+'">'+esc(copy.name)+'</a></li>').join("")+'</ul></details>' : "")+
    (copies.length ? '<form class="form" data-form="restore-copy"><input name="base_id" type="hidden" value="'+esc(baseId)+'">'+
    '<label>Копия<select name="artifact_id" required>'+selectOptions(copies,artifactId,x=>x.name)+'</select></label>'+
    '<label>Куда восстановить<select name="restore_mode" id="restore-mode"><option value="new">В новую файловую базу</option>'+
    '<option value="existing">В существующую базу</option></select></label>'+
    '<div id="restore-target" class="form"><label>Название новой базы<input name="name" value="'+esc(base.name+' · восстановленная')+'" required maxlength="200"></label>'+
    '<label>Новая папка'+pathControl('<input name="connection" placeholder="D:\\Базы\\Восстановленная" required>',"destination")+'</label></div>'+
    '<label class="risk-check"><input name="confirm" type="checkbox" required><span id="restore-approval">Подтверждаю создание новой базы из выбранной копии.</span></label>'+
    '<div>'+external+'</div>'+actions("Восстановить")+'</form>'
    : '<p>Здесь появятся выгрузки DT этой базы.</p><div class="form-actions">'+external+'</div>'))
}
function baseTools(baseId) {
  const base = idOf(state.bases,baseId)
  if (!base) return
  const policies = state.update_policies?.["base:"+baseId] || {}
  const tools = supportsBatch(base) ? [
    ["check","Проверить подключение"],["inspect","Версия и расширения"],["verify_db","Проверить целостность"],
    ["export_cf","Выгрузить конфигурацию"],
    ...(base.kind==="server" && base.sql_profile_id ? [["sql_backup","Копия средствами СУБД"]] : []),
    ...(base.pending_config ? [["commit_config","Применить подготовленную конфигурацию"]] : []),
    ...(policies.repo_path ? [["update_repository","Обновить из хранилища"]] : []),
    ...(policies.rib_exchange || policies.rib_com_method ? [["update_rib","Обновить узел РИБ"]] : []),
    ["apply_patch","Установить исправление EF"],["revoke_patch","Снять исправление EF"],
  ] : []
  openModal(base.name,'<div class="form"><p class="path">'+esc(base.connection)+'</p><div class="actions">'+
    btn("Изменить карточку","edit-base","edit","",baseId)+
    (supportsBatch(base) ? btn("Обновить из файла","manual-update","folder","",baseId) : "")+'</div>'+
    (tools.length ? '<details><summary>Обслуживание и диагностика</summary><div class="actions">'+tools.map(([action,label])=>
      '<button class="btn" type="button" data-cmd="base-operation" data-id="'+esc(baseId)+'" data-action="'+action+'">'+esc(label)+'</button>').join("")+
      '</div></details>' : "")+'</div>')
}
function manualUpdateForm(baseId,action="update") {
  const base = idOf(state.bases,baseId)
  if (!base) return
  const patch=action==="apply_patch"
  openModal((patch ? "Установить исправление · " : "Обновить из файла · ")+base.name,
    '<form class="form" data-form="update-file"><input type="hidden" name="base_id" value="'+esc(baseId)+'">'+
    '<input type="hidden" name="action" value="'+action+'"><label>Полный путь к '+(patch ? "файлу EF_*.cfe" : "файлу CFU или CF")+
    pathControl('<input name="path" required placeholder="'+(patch ? "D:\\Шаблоны\\EF_00_00000000.cfe" : "D:\\Шаблоны\\1Cv8.cfu")+'">',"file")+'</label>'+
    actions("Проверить файл")+'</form>')
}
async function prepareUpdates(baseIds) {
  if (pending || !baseIds.length) return
  const single = baseIds.length===1
  const manual = single ? btn("Обновить из файла","manual-update","folder","",baseIds[0]) : ""
  openModal(single ? "Обновление · "+idOf(state.bases,baseIds[0])?.name : "Обновление выбранных баз",
    '<p role="status" id="plan-progress">Проверяем версии баз и доступные пакеты…</p>'+
    '<div class="form-actions">'+manual+'</div>')
  const generation = modalGeneration
  try {
    const data = single ? await api("/api/jobs",{base_id:baseIds[0],action:"plan_update",prepare:true}) :
      await api("/api/jobs/batch",{base_ids:baseIds,action:"plan_update",prepare:true})
    const ids = single ? [data.id] : data.ids
    const results = new Map()
    while (modal.open && generation===modalGeneration && results.size<ids.length) {
      for (const id of ids) {
        if (results.has(id)) continue
        const result = await api("/api/jobs/"+id+"?view=status")
        if (!jobActive(result.job)) results.set(id,result)
      }
      if (!modal.open || generation!==modalGeneration) return
      $("#plan-progress").textContent="Готово планов: "+results.size+" из "+ids.length+"."
      if (results.size<ids.length) await new Promise(resolve=>setTimeout(resolve,900))
    }
    if (!modal.open || generation!==modalGeneration) return
    const ready = ids.map(id=>results.get(id)).filter(result=>result.facts?.update_preview?.route.length &&
      ["success","warning"].includes(result.job.status))
    const list = ids.map(id=>{
      const {job,facts} = results.get(id)
      const plan = facts?.update_preview
      return '<li><strong>'+esc(job.base_name)+'</strong><p>'+
        esc(plan ? [plan.current,...plan.route].join(" → ") : job.message)+'</p>'+
        (plan ? '<p class="sub">'+esc(plan.source)+(plan.target ? ' Цель ИТС '+esc(plan.target)+'.' : "")+'</p>'+
          (plan.route.length ? '<p class="sub">Платформа '+esc(plan.platform)+
            (plan.requirements.length ? " · Требования поставок "+esc(plan.requirements.join(", ")) : "")+
            " · БСП "+(plan.bsp ? "после обновления" : "вручную или не требуется")+".</p>" :
            '<p class="sub">'+esc(job.message)+'</p>') : "")+'</li>'
    }).join("")
    const form = ready.length ? '<form class="form" data-form="apply-plan">'+ready.map(({job})=>
      '<input type="hidden" name="base_id" value="'+esc(job.base_id)+'"><input type="hidden" name="preview_id" value="'+esc(job.id)+'">').join("")+
      '<label class="risk-check"><input name="confirm" type="checkbox" required><span>Подтверждаю показанные переходы. Перед каждым будет создана копия.</span></label>'+
      '<div>'+manual+'</div>'+actions("Обновить")+'</form>' : '<div class="form-actions">'+manual+'</div>'
    openModal("План обновления",'<ul class="report-list">'+list+'</ul>'+form)
  } catch (error) {
    if (modal.open && generation===modalGeneration) $("#plan-progress").textContent=error.message
  }
}
function serverConnection(value) {
  return /^(?:[\p{L}\d_.-]+|\[[0-9A-Fa-f:.]+\])(?::\d+)?\\[^\\]+$/u.test(value.trim())
}
function updateConnectionHint() {
  const kind=$("#base-kind").value, modern=["file","server","auto"].includes(kind)
  const connection=$('[name="connection"]',modal)
  const server=kind==="server" || (kind==="auto" && serverConnection(connection.value))
  $("#connection-title").textContent = kind==="web" ? "Адрес веб-публикации" : server ? "Сервер и имя базы" : kind==="auto" ? "Папка базы или сервер и имя базы" : "Каталог файловой базы"
  connection.placeholder = kind==="web" ? "https://server/accounting/" : server ? "server1c\\accounting" : "D:\\Базы\\Бухгалтерия"
  $("[data-pick]",connection.parentElement).hidden=server || kind==="web"
  $('[name="platform"]',modal).closest("label").hidden=!modern
  $("#base-server").hidden=!server || !state.servers?.length
  $("select",$("#base-server")).disabled=$("#base-server").hidden
  $('[name="user"]',modal).closest(".formcols").hidden=!modern
  $("#base-update-options").hidden=!modern
  updatePauseMode()
  updateSqlFields(server)
}
function updatePauseMode() {
  const field=$("#pause-date")
  field.hidden=$("#pause-mode").value!=="until"
  $("input",field).required=!field.hidden
}
function operationForm(baseId,actionId,packageId="",extension="") {
  const base=idOf(state.bases,baseId)
  const action=idOf(state.actions,actionId)
  if (!base || !action) return
  const byName=actionId==="revoke_patch"
  const patch=actionId==="apply_patch"
  const packages=action.package && !byName ? state.packages.filter(p=>
    patch ? /^EF_.+\.cfe$/i.test(p.name) :
      actionId==="load_cf" ? /\.cf$/i.test(p.name) : /\.cfu?$/i.test(p.name)) : []
  const packageField=action.package && !byName ?
    '<label>Пакет<select name="package_id" required>'+selectOptions(packages,packageId,p=>p.name+" · "+p.path)+'</select></label>' : ""
  const extensionField=byName ?
    '<label>Имя установленного исправления<input name="extension" value="'+esc(extension)+'" required placeholder="EF_00_00000000" pattern="[Ee][Ff]_[A-Za-z0-9_]+" maxlength="128"></label>' : ""
  const approval=action.mutation ?
    '<label class="risk-check"><input type="checkbox" name="confirm" required><span>'+
    esc((actionId==="load_cf" ? "Подтверждаю полную замену конфигурации" : "Подтверждаю операцию «"+action.label+"»")+
      " для базы «"+base.name+"».")+'</span></label>' : ""
  openModal(action.label+" · "+base.name,
    '<form class="form" data-form="run"><input name="base_id" type="hidden" value="'+esc(baseId)+'">'+
    '<input name="action" type="hidden" value="'+esc(actionId)+'">'+packageField+extensionField+approval+
    (packageField && !packages.length ? '<p>Подходящих файлов нет.</p>' : "")+actions("Поставить в очередь")+'</form>')
  if (packageField && !packages.length) $('[type="submit"]',modal).disabled=true
}
function batchBackupForm() {
  const bases = state.bases.filter((b) => selectedBaseIds.has(b.id))
  if (!bases.length) return
  const fields = bases.map((b) => '<input type="hidden" name="base_ids" value="' + esc(b.id) + '">').join("")
  const list = bases.map((b) => "<li>" + esc(b.name) + "<small>" + esc(b.connection) + "</small></li>").join("")
  openModal("Архивировать выбранные базы",
    '<form class="form" data-form="batch"><input type="hidden" name="action" value="backup">'+
    fields + '<fieldset><legend>Отмеченные базы (' + bases.length + ')</legend><ul class="batch-bases">' +
    list + '</ul></fieldset>'+actions("Поставить в очередь")+"</form>")
}
function groupNames() {
  return [...new Set([...(state.bases || []).map(b=>b.update_group), ...Object.keys(state.update_policies || {})
    .filter(key=>key.startsWith("group:")).map(key=>key.slice(6))].filter(Boolean))].sort()
}
function policyFields(scope,owner="",kind="") {
  if (!state.update_schema || !window.updateSettings) return ""
  const saved=state.update_policies?.[scope+":"+owner] || {}
  const values=scope==="global" ? state.update_defaults : saved
  const hidden=new Set(["paused","paused_to"])
  if (scope==="base" && kind==="file") {
    hidden.add("maxdop_enabled")
    hidden.add("maxdop")
  }
  const schema=state.update_schema.filter(field=>!hidden.has(field.key))
  return window.updateSettings.render(schema,values || {},scope)
}
function groupScheduleForm(schedule=null) {
  const check=(field,value,label,checked)=>'<label class="risk-check neutral"><input type="checkbox" name="'+field+
    '" value="'+esc(value)+'"'+(checked ? " checked" : "")+'><span>'+esc(label)+'</span></label>'
  const bases=state.bases.filter(supportsBatch)
  const action=schedule?.actions[0] || "backup"
  openModal(schedule ? "Изменить расписание" : "Добавить расписание",
    '<form class="form" data-form="'+(schedule ? "edit-group-schedule" : "group-schedule")+'" data-id="'+esc(schedule?.id)+'">'+
    '<div class="formcols"><label>Операция<select name="action">'+
    selectOptions([{id:"backup",name:"Резервная копия"},{id:"update_latest",name:"Обновление"}],action,x=>x.name)+
    '</select></label><label>Время<input name="time" type="time" value="'+esc(schedule?.time || "03:00")+'" required></label></div>'+
    '<fieldset><legend>Дни недели</legend>'+["Пн","Вт","Ср","Чт","Пт","Сб","Вс"].map((day,index)=>
      check("days",index,day,schedule?.days.includes(index) ?? true)).join("")+'</fieldset>'+
    '<fieldset><legend>Базы</legend>'+bases.map(b=>
      check("base_ids",b.id,b.name,schedule?.base_ids.includes(b.id) ?? (bases.length===1 || selectedBaseIds.has(b.id)))).join("")+'</fieldset>'+
    '<input type="hidden" name="name" value="'+esc(schedule?.name)+'">'+
    '<label class="risk-check neutral"><input name="confirm_windows" type="checkbox">'+
    '<span>Запускать через Планировщик Windows</span></label>'+
    '<small>Компьютер должен быть включён. Задача Windows запускает диспетчер в открытом сеансе пользователя.</small>'+
    '<label class="risk-check" id="group-confirm" hidden><input name="confirm" type="checkbox" disabled>'+
    '<span>Подтверждаю автоматическое изменение выбранных баз по расписанию.</span></label>'+
    actions("Сохранить расписание")+'</form>')
  $('[name="confirm_windows"]',modal).checked=!!schedule?.windows
  setMutationConfirmation($("#group-confirm"),action==="update_latest")
}
function packageForm() {
  openModal("Добавить пакет",'<form class="form" data-form="package">'+
    '<label>Полный путь к файлу CF, CFU или EF_*.cfe'+pathControl('<input name="path" required placeholder="D:\\Шаблоны\\1Cv8.cfu">',"file")+'</label>'+
    actions("Добавить")+'</form>')
}
function confirmRemove(record, entity) {
  const base = entity === "base"
  openModal(
    base ? "Удалить базу из реестра" : "Удалить расписание",
    '<form class="form" data-form="remove-' +
      entity +
      '" data-id="' +
      esc(record.id) +
      '"><p>' +
      esc(
        base
          ? "Удалить карточку «" + record.name + "» из реестра? Файлы базы сохранятся."
          : "Удалить ежедневный запуск «" +
              actionName(record.action) +
              "» для базы «" +
              record.base_name +
              "»?",
      ) +
      "</p>" +
      actions(base ? "Удалить карточку" : "Удалить расписание") +
      "</form>",
  )
}
function closeReportStream() {
  reportStream?.close()
  reportStream = null
}
function openReportStream(id) {
  const output = $("#report-log-output")
  const empty = $("#report-log-empty")
  const connection = $("#report-log-connection")
  const text = output.appendChild(document.createTextNode(""))
  const source = new EventSource("/api/jobs/" + encodeURIComponent(id) + "/log")
  reportStream = source
  source.onopen = () => {
    connection.hidden = true
    empty.hidden = text.length > 0
  }
  source.onerror = () => {
    connection.textContent = source.readyState === EventSource.CLOSED
      ? "Подключение к журналу завершилось."
      : "Переподключение к журналу…"
    connection.hidden = false
  }
  source.onmessage = ({ data }) => {
    const entry = JSON.parse(data)
    const atEnd = output.hidden || output.scrollHeight - output.scrollTop - output.clientHeight < 12
    if (entry.reset) text.data = ""
    text.appendData(entry.text)
    output.hidden = text.length === 0
    empty.hidden = !output.hidden
    if (atEnd || entry.reset) output.scrollTop = output.scrollHeight
  }
}
function reportContent(result) {
  const j = result.job
  const canRetry = result.deliveries.some((d) => d.status === "error")
  return (
    result.content +
    '<div class="report-block actions">'+
    (canRetry ? btn("Повторить доставку", "retry-delivery", "refresh", "", j.id) : "") +
    (j.status === "interrupted"
      ? btn("Проверить состояние", "review", "check", "", j.id)
      : (jobFailed(j) || j.status === "reviewed") && idOf(state.bases, j.base_id)
        ? btn("Повторить операцию", "retry", "refresh", "", j.id)
        : "") +
    '</div><details class="report-block" data-report-section="export"><summary>Экспорт отчёта</summary><div class="actions"><a class="btn" href="/api/jobs/' +
    encodeURIComponent(j.id) +
    '/report.html" target="_blank" rel="noopener">HTML-отчёт</a><a class="btn" href="/api/jobs/' +
    encodeURIComponent(j.id) +
    '/report.json" download>JSON-отчёт</a></div></details>'
  )
}
async function getReport(id, auto = false) {
  if (!auto) {
    openModal("Отчёт об операции",
      '<section class="live-report-log" aria-labelledby="report-log-title"><h3 id="report-log-title">Текстовый журнал</h3>' +
      '<p id="report-log-connection" class="sub" role="status">Подключение к журналу…</p>' +
      '<p id="report-log-empty" class="sub" hidden>Записей пока нет.</p>' +
      '<pre id="report-log-output" class="log" tabindex="0" aria-labelledby="report-log-title" hidden></pre></section>' +
      '<div id="report-content">Загрузка отчёта…</div>')
    modalReport = id
    openReportStream(id)
  }
  const gen = modalGeneration
  try {
    const response = await api("/api/jobs/" + encodeURIComponent(id) + "?view=journal")
    if (gen !== modalGeneration || !modal.open) return
    reportJob = response.job
    const target = $("#report-content")
    const sections = new Map(Array.from(target.querySelectorAll("details[data-report-section]"),
      (section) => [section.dataset.reportSection, section.open]))
    replaceContent(target, reportContent(response))
    for (const section of target.querySelectorAll("details[data-report-section]")) {
      if (sections.has(section.dataset.reportSection)) section.open = sections.get(section.dataset.reportSection)
    }
    if (
      !jobActive(response.job) &&
      !response.deliveries.some((d) => jobActive(d) || d.status === "sending" || d.retry_at)
    )
      modalReport = null
  } catch (e) {
    if (gen === modalGeneration && modal.open) {
      $("#report-content").innerHTML =
        '<p role="alert">' +
        esc(e.message) +
        '</p><div class="report-block">' +
        btn("Загрузить отчёт снова", "report", "refresh", "", id) +
        "</div>"
      modalReport = null
    }
  }
}
async function retryDelivery(id, button) {
  if (pending) return
  pending = true
  button.disabled = true
  try {
    await api("/api/delivery/retry", { id })
    await refresh(true)
    modalReport = id
    await getReport(id, true)
  } catch (e) {
    const error = $("#form-error")
    if (error) {
      error.textContent = e.message
      error.hidden = false
    }
  } finally {
    pending = false
    button.disabled = false
  }
}
async function immediate(path, message, body = {}) {
  if (pending) return
  pending = true
  try {
    const r = await api(path, body)
    await refresh(true)
    if (path === "/api/bases/import") showNotice("Импортировано баз: "+Number(r.count || 0))
    else if (r.message || message) showNotice(r.message || message)
  } catch (e) {
    showNotice(e.message, true)
  } finally {
    pending = false
  }
}
document.addEventListener("click", async (ev) => {
  const b = ev.target.closest("[data-cmd]")
  if (!b) {
    const row = ev.target.closest("[data-report-id]")
    if (row && getSelection()?.isCollapsed !== false) getReport(row.dataset.reportId)
    return
  }
  if (b.disabled) return
  b.closest(".base-menu:popover-open")?.hidePopover()
  const id = b.dataset.id
  switch (b.dataset.cmd) {
    case "refresh":
      refresh(true)
      break
    case "history-newer":
      olderJobPages.pop()
      render()
      break
    case "history-older": {
      const base=jobsBaseId
      const last = (olderJobPages.at(-1)?.jobs || (base ? baseJournal?.jobs : state.jobs))?.at(-1)
      if (!last) break
      b.disabled = true
      try {
        const older=await api(historyPath(base,last.id))
        if (page==="jobs" && jobsBaseId===base) {
          olderJobPages.push(older)
          render()
        }
      } catch (e) {
        b.disabled = false
        showNotice(e.message,true)
      }
      break
    }
    case "close":
      closeModal()
      break
    case "base":
      baseForm()
      break
    case "registry-order":
      registryOrdering=!registryOrdering
      render()
      break
    case "registry-group-add":
      registryGroupForm()
      break
    case "registry-group-edit": {
      const group=idOf(state.registry_groups,id)
      if (group) registryGroupForm(group)
      break
    }
    case "registry-group-remove": {
      const group=idOf(state.registry_groups,id)
      if (group) openModal("Удалить группу",'<form class="form" data-form="registry-group-remove" data-id="'+esc(id)+'">'+
        '<p>Удалить группу «'+esc(group.name)+'»? Её базы переместятся в раздел «Без группы».</p>'+actions("Удалить группу")+'</form>')
      break
    }
    case "registry-assign":
      registryAssignForm(id)
      break
    case "registry-collapse":
      await immediate("/api/registry/groups/collapse","",{id,collapsed:b.getAttribute("aria-expanded")==="true"})
      break
    case "registry-sort":
      await immediate("/api/registry/sort","Порядок сохранён.",{direction:id})
      break
    case "registry-group-up":
    case "registry-group-down":
    case "registry-base-up":
    case "registry-base-down": {
      const [,kind,direction]=b.dataset.cmd.split("-")
      await immediate("/api/registry/move","",{id,kind,direction})
      break
    }
    case "add-server":
      serverForm()
      break
    case "check-connection-form":
      await checkFormConnection(b)
      break
    case "check-server": {
      const server=idOf(state.servers,id)
      if (server) await checkConnection(server,"/api/servers/check")
      break
    }
    case "edit-server": {
      const server=idOf(state.servers,id)
      if (server) serverForm(server)
      break
    }
    case "remove-server": {
      const server=idOf(state.servers,id)
      if (server) openModal("Удалить сервер 1С", '<form class="form" data-form="remove-server" data-id="'+esc(id)+'">'+
        '<p>Удалить сервер «'+esc(server.name)+'» из настроек?</p>'+actions("Удалить")+'</form>')
      break
    }
    case "add-sql":
      sqlProfileForm()
      break
    case "check-sql": {
      const profile=idOf(state.sql_profiles,id)
      if (profile) await checkConnection(profile,"/api/sql-profiles/check")
      break
    }
    case "edit-sql": {
      const profile=idOf(state.sql_profiles,id)
      if (profile) sqlProfileForm(profile)
      break
    }
    case "remove-sql": {
      const profile=idOf(state.sql_profiles,id)
      if (profile) openModal("Удалить подключение к СУБД",
        '<form class="form" data-form="remove-sql" data-id="'+esc(id)+'"><p>Удалить подключение «'+
        esc(profile.name)+'» из настроек?</p>'+actions("Удалить")+'</form>')
      break
    }
    case "edit-base": {
      const base = idOf(state.bases, id)
      if (base) baseForm(base)
      break
    }
    case "remove-base": {
      const base = idOf(state.bases, id)
      if (base) confirmRemove(base, "base")
      break
    }
    case "base-tools":
      baseTools(id)
      break
    case "base-operation":
      if (b.dataset.action==="apply_patch") manualUpdateForm(id,"apply_patch")
      else operationForm(id,b.dataset.action)
      break
    case "update-base":
    case "backup-base": {
      const base = idOf(state.bases,id)
      if (!base || pending) break
      const updating = b.dataset.cmd==="update-base"
      const operation = {base_id:id,action:base.kind==="legacy" ? "legacy_zip" : "backup"}
      if (updating) Object.assign(operation,{action:"update_latest",confirm:true})
      pending=true
      b.disabled=true
      try {
        const result=await api("/api/jobs",operation)
        await refresh(true)
        showNotice(updating ? "Обновление поставлено в очередь." : "Операция поставлена в очередь.",false,result.id)
      } catch (error) {
        showNotice(error.message,true)
      } finally {
        pending=false
        b.disabled=false
      }
      break
    }
    case "batch-update":
      await prepareUpdates(state.bases.filter(base=>selectedBaseIds.has(base.id)).map(base=>base.id))
      break
    case "manual-update":
      manualUpdateForm(id)
      break
    case "copies":
      copiesForm(id)
      break
    case "batch-backup":
      batchBackupForm()
      break
    case "clear-base-selection":
      selectedBaseIds.clear()
      render()
      break
    case "schedule":
      groupScheduleForm()
      break
    case "edit-group-schedule": {
      const schedule=idOf(state.group_schedules,id)
      if (schedule) groupScheduleForm(schedule)
      break
    }
    case "toggle-schedule":
    case "toggle-group-schedule": {
      const group=b.dataset.cmd==="toggle-group-schedule"
      const schedule=idOf(group ? state.group_schedules : state.schedules,id)
      if (!schedule || pending) break
      pending=true
      b.disabled=true
      try {
        await api(group ? "/api/group-schedules/toggle" : "/api/schedules/toggle",{id,enabled:!schedule.enabled})
        await refresh(true)
      } catch (error) {
        showNotice(error.message,true)
      } finally {
        pending=false
        b.disabled=false
      }
      break
    }
    case "remove-group-schedule": {
      const schedule=idOf(state.group_schedules || [],id)
      if (schedule) openModal("Удалить групповое расписание",
        '<form class="form" data-form="remove-group-schedule" data-id="'+esc(id)+'"><p>Будущие запуски расписания «'+
        esc(schedule.name)+'» будут отменены.</p>'+actions("Удалить расписание")+'</form>')
      break
    }
    case "remove-schedule": {
      const s = idOf(state.schedules, id)
      if (s) confirmRemove(s, "schedule")
      break
    }
    case "package":
      packageForm()
      break
    case "import":
      immediate("/api/bases/import", "Импорт списка баз завершён.")
      break
    case "report":
      if (b.tagName === "A") {
        if (ev.ctrlKey || ev.metaKey || ev.shiftKey || ev.altKey) break
        ev.preventDefault()
      }
      getReport(id)
      break
    case "import-backup":
      importBackupForm(id)
      break
    case "retry-delivery":
      retryDelivery(id, b)
      break
    case "retry": {
      const j = reportJob || idOf(state.jobs, id)
      if (j?.action==="update_latest") await prepareUpdates([j.base_id])
      else if (j?.action==="restore") copiesForm(j.source_base_id || j.base_id,j.artifact_id)
      else if (j) operationForm(j.base_id,j.action,j.package_id,j.extension)
      break
    }
    case "review": {
      const j = reportJob?.id===id ? reportJob : idOf(state.jobs, id)
      if (j)
        openModal(
          "Проверка прерванной операции",
          '<form class="form" data-form="review" data-id="' +
            esc(j.id) +
            '"><p>Операция «' +
            esc(actionName(j.action)) +
            "» для базы «" +
            esc(j.base_name) +
            '» была прервана. Проверьте состояние базы и убедитесь, что прошлый процесс завершён.</p><label class="risk-check"><input type="checkbox" required><span>Состояние базы и процесса проверено</span></label>' +
            actions("Подтвердить проверку") +
            "</form>",
        )
      break
    }
  }
})
document.addEventListener("input", (ev) => {
  const connectionResult=ev.target.form && $("[data-connection-result]",ev.target.form)
  if (connectionResult) connectionResult.hidden=true
  if (ev.target.name==="host" && ev.target.form?.elements.trust_server_certificate)
    ev.target.form.elements.trust_server_certificate.checked=false
  if (ev.target.id === "base-search") {
    searchText = ev.target.value
    $("#base-rows").innerHTML = baseRows()
    rendered.delete($("#content"))
    syncSelectVisibleBases()
  }
})
document.addEventListener("change", (ev) => {
  const { target } = ev
  if (target.id === "select-visible-bases" || target.hasAttribute("data-select-base")) {
    const inputs = target.id === "select-visible-bases"
      ? document.querySelectorAll('#base-rows [data-select-base]:enabled')
      : [target]
    for (const input of inputs) {
      const id = input.dataset.selectBase
      if (target.checked) selectedBaseIds.add(id)
      else selectedBaseIds.delete(id)
    }
    render()
  }
  const groupRisk=$("#group-confirm")
  if (groupRisk && ["action","base_ids"].includes(target.name)) {
    setMutationConfirmation(groupRisk,groupRisk.closest("form").elements.action.value==="update_latest")
  }
  if (target.id==="restore-mode") {
    const newTarget=$("#restore-target")
    newTarget.hidden=target.value!=="new"
    for (const input of newTarget.querySelectorAll("input")) input.disabled=newTarget.hidden
    $('[name="confirm"]',modal).checked=false
    $("#restore-approval").textContent=newTarget.hidden ?
      "Подтверждаю замену данных существующей базы. Перед заменой будет создана копия." :
      "Подтверждаю создание новой базы из выбранной копии."
  }
  if (ev.target.id === "base-kind") updateConnectionHint()
  if (ev.target.id === "pause-mode") updatePauseMode()
  if (ev.target.name==="kind" && ["add-sql","edit-sql"].includes(ev.target.form?.dataset.form))
    updateSqlProfileFields(ev.target.form)
  if (ev.target.id === "job-filter") {
    jobsFilter = ev.target.value
    render()
  }
})
function setMutationConfirmation(field,active) {
  field.hidden=!active
  const check=$("input",field)
  check.checked=false
  check.required=active
  check.disabled=!active
}
document.addEventListener("submit", async (ev) => {
  const form = ev.target.closest("form[data-form]")
  if (!form) return
  ev.preventDefault()
  if (pending || !form.reportValidity()) return
  if (form.dataset.form === "select-policy-group") {
    const input = form.elements.owner
    const owner = input.value.trim()
    if (!owner) {
      input.value = ""
      input.reportValidity()
      return
    }
    const current = $('[data-form="update-policy"][data-scope="group"]')
    if (current?.elements.owner.value === owner) return
    selectedPolicyGroup = owner
    render()
    $("#policy-group-editor")?.focus()
    return
  }
  const name = form.dataset.form, values = new FormData(form),
    body = Object.fromEntries(values)
  const id = form.dataset.id
  if (id) body.id = id
  if (body.confirm) body.confirm = true
  if (["batch","group-schedule","edit-group-schedule","registry-assign"].includes(name)) body.base_ids=values.getAll("base_ids")
  if (name==="group-schedule" || name==="edit-group-schedule") {
    const old = idOf(state.group_schedules || [],id)
    body.actions=[body.action]
    body.name=body.name || (body.action==="backup" ? "Резервная копия" : "Обновление")
    body.days=values.getAll("days").map(Number)
    body.retries=old?.retries || 0
    body.windows=values.has("confirm_windows")
    body.confirm_windows=body.windows
  }
  if (name==="apply-plan") {
    body.action="update_latest"
    const bases=values.getAll("base_id"), plans=values.getAll("preview_id")
    if (bases.length>1) {
      body.base_ids=bases
      body.preview_ids=Object.fromEntries(bases.map((base,index)=>[base,plans[index]]))
      delete body.preview_id
    }
  }
  if (body.action === "revoke_patch" && body.package_id === "by-name") delete body.package_id
  if (name === "base" || name === "edit-base") {
    body.run_bsp = $('[name="run_bsp"]', form).checked
    if (form.elements.after_update_backup) body.after_update_backup=form.elements.after_update_backup.checked
    if (body.kind==="auto") body.kind=serverConnection(body.connection) ? "server" : "file"
  }
  if (["add-server","edit-server","add-sql","edit-sql"].includes(name)) readConnectionFields(name,body)
  if (name === "settings") {
    body.autostart = $('[name="autostart"]', form).checked
    for (const key of ["retain_count","retain_weeks","retain_months","retain_quarters","retain_years"])
      if (values.has(key)) body[key] = Number(body[key])
  }
  const paths = {
    base: "/api/bases",
    "edit-base": "/api/bases/edit",
    "remove-base": "/api/bases/remove",
    "registry-group-add": "/api/registry/groups",
    "registry-group-edit": "/api/registry/groups/edit",
    "registry-group-remove": "/api/registry/groups/remove",
    "registry-assign": "/api/registry/assign",
    "add-server": "/api/servers",
    "edit-server": "/api/servers/edit",
    "remove-server": "/api/servers/remove",
    "backup-policy": "/api/backup-policy",
    "add-sql": "/api/sql-profiles",
    "edit-sql": "/api/sql-profiles/edit",
    "remove-sql": "/api/sql-profiles/remove",
    "import-backup": "/api/backups/import",
    "restore-copy": body.restore_mode==="new" ? "/api/backups/restore-new" : "/api/jobs",
    "apply-plan": body.base_ids ? "/api/jobs/batch" : "/api/jobs",
    "update-file": "/api/packages",
    run: "/api/jobs",
    batch: "/api/jobs/batch",
    "group-schedule": "/api/group-schedules",
    "edit-group-schedule": "/api/group-schedules/edit",
    "remove-group-schedule": "/api/group-schedules/remove",
    "update-policy": "/api/update/policy",
    "remove-schedule": "/api/schedules/remove",
    review: "/api/jobs/review",
    settings: "/api/settings",
    package: "/api/packages",
  }
  const messages = {
    base: "База добавлена.",
    "edit-base": "Карточка базы сохранена.",
    "remove-base": "Карточка базы удалена.",
    "registry-group-add": "Группа создана.",
    "registry-group-edit": "Название группы сохранено.",
    "registry-group-remove": "Группа удалена.",
    "registry-assign": "Группа баз сохранена.",
    "import-backup": "Копия подключена.",
    "restore-copy": "Восстановление поставлено в очередь.",
    "apply-plan": "Обновление поставлено в очередь.",
    run: "Операция поставлена в очередь.",
    "group-schedule": "Расписание сохранено.",
    "edit-group-schedule": "Расписание сохранено.",
    "remove-group-schedule": "Групповое расписание удалено.",
    "update-policy": "Настройки обновления сохранены.",
    "remove-schedule": "Расписание удалено.",
    review: "Проверка подтверждена.",
    settings: "Настройки сохранены.",
    "add-server": "Сервер 1С добавлен.",
    "edit-server": "Настройки сервера сохранены.",
    "remove-server": "Сервер 1С удалён из списка.",
    "backup-policy": "Настройки резервирования сохранены.",
    "add-sql": "Подключение к СУБД добавлено.",
    "edit-sql": "Подключение к СУБД сохранено.",
    "remove-sql": "Подключение к СУБД удалено.",
    package: "Пакет добавлен.",
  }
  const submit = $('[type="submit"]', form),
    original = submit.textContent
  pending = true
  submit.disabled = true
  submit.textContent = "Сохранение…"
  try {
    if (name==="restore-copy") body.action="restore"
    if (window.updateSettings) {
      if (name==="base" || name==="edit-base") {
        body.update_policy=window.updateSettings.read(form,"base")
        const old=idOf(state.bases,id), saved=state.update_policies?.["base:"+id] || {}
        const oldDate=saved.paused_to?.slice(0,10) || old?.pause_until || ""
        const oldMode=saved.paused ? "paused" : oldDate ? "until" : "active"
        if (body.pause_mode!==oldMode || (body.pause_mode==="until" && body.pause_until!==oldDate)) {
          body.update_policy.paused=body.pause_mode==="paused" ? true : null
          body.update_policy.paused_to=null
          if (body.pause_mode!=="until") body.pause_until=""
        } else delete body.pause_until
      }
      if (name==="update-policy") {
        body.scope=form.dataset.scope
        body.values=window.updateSettings.read(form,body.scope)
        body.owner=body.owner?.trim() || ""
      }
    }
    const r = await api(paths[name], body)
    if (name==="update-file") {
      await refresh(true)
      operationForm(body.base_id,body.action,r.id)
      return
    }
    if (name === "import-backup" && r.id) {
      await refresh(true)
      copiesForm(body.base_id,r.id)
      return
    }
    await refresh(true)
    if (modal.open && modal.contains(form)) modal.close()
    showNotice(r.message || messages[name], false, ["run","apply-plan","restore-copy"].includes(name) ? r.id : "")
  } catch (e) {
    if (modal.open) {
      const error = $("#form-error")
      error.textContent = e.message
      error.hidden = false
      error.focus()
    } else showNotice(e.message, true)
  } finally {
    pending = false
    submit.disabled = false
    submit.textContent = original
  }
})
navigate()
refresh(true)
setInterval(() => {
  if (document.hidden || pending) return
  if (modal.open) {
    if (modalReport !== null) getReport(modalReport, true)
    return
  }
  if (!connected || ["bases", "jobs", "schedules"].includes(page)) refresh()
}, 4500)
