"use strict"

const icons = {
  monitor:'<rect x="2" y="4" width="20" height="14" rx="2"/><path d="M5 11h3l2-4 4 8 2-4h3M8 21h8"/>',
  backups:'<ellipse cx="12" cy="5" rx="9" ry="3"/><path d="M3 5v14a9 3 0 0 0 18 0V5M3 12a9 3 0 0 0 18 0"/>',
  cluster: '<rect x="8" y="3" width="8" height="6" rx="1"/><path d="M12 9v4m-7 3v-3h14v3"/><rect x="2" y="16" width="6" height="5" rx="1"/><rect x="16" y="16" width="6" height="5" rx="1"/>',
  moon:'<path d="M20 14A9 9 0 0 1 10 3a9 9 0 1 0 10 11Z"/>',
  sun:'<circle cx="12" cy="12" r="4"/><path d="M12 2v2m0 16v2M2 12h2m16 0h2M5 5l1 1m12 12 1 1M5 19l1-1M18 6l1-1"/>',
  stop:'<rect x="5" y="5" width="14" height="14" rx="2"/>',
  pause:'<path d="M8 5v14M16 5v14"/>',
  columns:'<rect x="3" y="4" width="18" height="16" rx="2"/><path d="M9 4v16m6-16v16"/>',
  bases:
    '<ellipse cx="12" cy="5.5" rx="8" ry="3"/><path d="M4 5.5v13c0 1.7 3.6 3 8 3s8-1.3 8-3v-13M4 12c0 1.7 3.6 3 8 3s8-1.3 8-3"/>',
  jobs: '<path d="M3 11a9 9 0 1 1 2.8 7M3 5v6h6m3-4v5l3 2"/>',
  mcp: '<circle cx="7" cy="12" r="4"/><path d="M11 12h10m-3 0v4m-3-4v3"/>',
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
  dropdown: '<path d="m6 9 6 6 6-6"/>',
  report: '<path d="M5 3h10l4 4v14H5zM14 3v5h5m-11 4h8m-8 4h6"/>',
  folder: '<path d="M3 6a2 2 0 0 1 2-2h5l2 3h7a2 2 0 0 1 2 2v10H3z"/>',
  download: '<path d="M12 3v12m-5-5 5 5 5-5M4 16v4h16v-4"/>',
  upload: '<path d="M12 16V4m-5 5 5-5 5 5M4 16v4h16v-4"/>',
  check: '<path d="m4 12 5 5L20 6"/>',
  time: '<circle cx="12" cy="12" r="9"/><path d="M12 6v6l4 2"/>',
  sort: '<path d="M4 6h10M4 12h8M4 18h6M15 15l3 3 3-3m-3 3V6"/>',
  up: '<path d="m6 11 6-6 6 6M12 5v14"/>',
  down: '<path d="m6 13 6 6 6-6M12 5v14"/>',
  chevron: '<path d="m9 6 6 6-6 6"/>',
  users: '<circle cx="10" cy="8" r="4"/><path d="M3 21v-2a7 5 0 0 1 14 0v2m1-17a4 4 0 0 1 0 8m1 3q3 1 3 6"/>',
  nodes: '<rect x="8" y="3" width="8" height="6" rx="1"/><path d="M12 9v4H5v3m7-3h7v3"/><rect x="2" y="16" width="6" height="5" rx="1"/><rect x="16" y="16" width="6" height="5" rx="1"/>',
  server:
    '<rect x="3" y="3" width="18" height="7" rx="1.5"/><rect x="3" y="14" width="18" height="7" rx="1.5"/><path d="M7 6.5h1m-1 11h1"/>',
  search: '<circle cx="10.5" cy="10.5" r="6.5"/><path d="m16 16 5 5"/>',
  attention: '<path d="m10.5 4-8 14a1.5 1.5 0 0 0 1.3 2.2h16.4a1.5 1.5 0 0 0 1.3-2.2l-8-14a1.7 1.7 0 0 0-3 0Z"/><path d="M12 9v4m0 3v.1"/>',
  refresh: '<path d="M20 5v6h-6M4 19v-6h6M5 9a7.5 7.5 0 0 1 13-4l2 3M4 16l2 3a7.5 7.5 0 0 0 13-4"/>',
}
const routes = {
  bases: "Базы",
  jobs: "Журнал операций",
  schedules: "Расписание",
  mcp: "MCP",
  backups: "Резервные копии",
  servers: "Серверы 1С",
  server: "Сервер",
  nodes: "Связи",
  users: "Пользователи",
  settings: "Настройки",
}
const mobileRoutes = {
  bases: "Базы",
  jobs: "Журнал",
  schedules: "Расписание",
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
  expired: ["Удалено по сроку хранения", ""],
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
  registryScope = "all",
  registryOrdering = false,
  scheduleBaseId = "",
  checkingIts = false,
  jobsFilter = "",
  jobsBaseId = "",
  baseJournal = null,
  selectedPolicyGroup = null,
  modalReport = null,
  reportJob = null,
  modalGeneration = 0,
  pending = false
let noticeTimer
const deliveryDismissKey = "dispatcher.delivery-dismissed"+nodePrefix
let dismissedDeliveries = readDismissedDeliveries()
let newestRefresh = 0
let mcpState = null
let mcpView = "activity"
let mcpBefore = ""
let thinClientState = null
let thinCatalog = null
let thinCatalogLoading = false
let thinCatalogChecked = 0
let thinDownloading = ""

async function loadThinCatalog() {
  if (thinCatalogLoading) return
  thinCatalogLoading=true
  try {
    thinCatalog=await api("/api/platform/thin-client/catalog")
  } catch (error) {
    thinCatalog={...thinCatalog,error:error.message}
  } finally {
    thinCatalogChecked=Date.now()
    thinCatalogLoading=false
    if (page==="settings/platform") render()
  }
}
const olderJobPages = []
const selectedBaseIds = new Set()
function showNotice(message, error = false, reportId = "", journal = "") {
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
  if (journal) {
    const link=document.createElement("a")
    link.href=journal
    link.className="textbtn"
    link.textContent="Перейти в журнал"
    box.append(" ",link)
  }
  if (message && (error || reportId || journal))
    box.insertAdjacentHTML("beforeend",iconBtn("Скрыть уведомление","dismiss-notice","close",""))
  else if (message)
    noticeTimer = setTimeout(() => {
      box.hidden = true
    }, 6500)
}
function setConnection(on) {
  connected = on
  $("#connection-light").classList.toggle("on", on)
  const label=on ? "Сервер подключён" : "Нет связи с сервером"
  if ($("#connection-label").textContent!==label) $("#connection-label").textContent=label
  const queue=$("#queue-link")
  const active=state?.bases.filter(registryScopes.active.match).length || 0
  queue.hidden=!on || !active
  queue.setAttribute("aria-label","Баз в работе · "+active)
  queue.innerHTML=ico("jobs")+'<span>Баз в работе · </span>'+active
}
let fullStateAt = 0
async function api(path, body, csrf = state?.token || "", signal) {
  const options = { cache: "no-store", credentials: "same-origin", signal,
    headers: { Accept: "application/json", "X-CSRF": csrf } }
  if (body !== undefined)
    Object.assign(options, {
      method: "POST",
      body: JSON.stringify(body),
      headers: { ...options.headers, "Content-Type": "application/json" },
    })
  let response
  try {
    response = await fetch(nodePrefix+path, options)
  } catch {
    throw new Error("Связь с диспетчером прервалась. Проверьте, что локальный сервер запущен.")
  }
  let data
  try {
    data = await response.json()
  } catch {
    throw new Error("Сервер вернул ответ в неизвестном формате.")
  }
  if (response.status===401 && !nodeId) panelAccounts.invalidate()
  if (!response.ok)
    throw new Error(
      data.error || data.detail || data.message || "Не удалось выполнить запрос (" + response.status + ").",
    )
  return data
}
function date(value, withSeconds = false) {
  if (!value) return "—"
  // The API already supplies server wall time. Date would convert it to the browser's zone.
  const parts = String(value).match(/^(\d{4})-(\d\d)-(\d\d)[T ](\d\d:\d\d)(:\d\d)?/)
  if (!parts) return String(value)
  const [,year,month,day,time,seconds] = parts
  return day+"."+month+"."+year+", "+time+(withSeconds && seconds ? seconds : "")
}
function serverZone() {
  const offset = state?.server_now?.match(/[+-]\d\d:\d\d$/)
  return offset ? "UTC"+offset[0] : ""
}
function serverTimeLabel() {
  return '<span class="sub">Время сервера · '+esc(serverZone())+'</span>'
}
function updateScheduleClock(form = $(".schedule-editor", modal)) {
  if (!form || !state?.server_now) return
  const today=state.server_now.slice(0,10)
  const time=state.server_now.slice(11,16)
  $("[data-schedule-clock]",form).textContent="На сервере "+date(state.server_now)+" · "+serverZone()
  const daySelected=form.querySelector('input[name="days"][value="'+state.server_weekday+'"]:checked')
  const scheduled=form.elements.time.value
  const saved=idOf(state.group_schedules,form.dataset.id)
  const legacy=idOf(state.schedules,form.dataset.id)
  const passed=scheduled<=time || saved?.dispatched_today || legacy?.last_day===today
  const paused=(saved || legacy) && !(saved || legacy).enabled
  $("[data-schedule-warning]",form).hidden=paused || !(daySelected && scheduled && passed)
  const days=new Set([...form.querySelectorAll("input[name=days]:checked")].map(e=>Number(e.value)))
  let preview=paused ? "Расписание на паузе" : "Укажите дни и время"
  if (!paused && days.size && scheduled) {
    for (let n=passed?1:0;n<=7;n++) {
      if (!days.has((state.server_weekday+n)%7)) continue
      const next=new Date(Date.parse(today+"T00:00:00Z")+n*86400000).toISOString().slice(0,10)
      preview="Первый запуск · "+date(next+"T"+scheduled)
      break
    }
  }
  $("[data-schedule-preview]",form).textContent=preview
}
function actionName(id) {
  if (id === "update_latest") return "Обновление"
  if (id === "import_backup") return "Подключение внешней копии DT"
  if (id === "launch") return "Открытие базы в клиенте"
  if (id === "verify_archive") return "Повторная проверка копии"
  if (id === "restore_database_new") return "Восстановление в новую БД"
  if (id === "download_archive") return "Скачивание из внешнего хранилища"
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
  if (!panelAccounts.commandAllowed(command,id)) return ""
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
  if (!panelAccounts.commandAllowed(command,id)) return ""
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
function skeleton(label = "Загрузка рабочего пространства…", rows = 5) {
  return '<div class="loading-skeleton" role="status"><span class="sr-only">'+esc(label)+'</span>'+
    '<div class="skeleton-layout" aria-hidden="true"><div class="skeleton-heading"><i></i><i></i></div>'+
    '<div class="skeleton-rows">'+Array.from({length:rows},()=>'<div class="skeleton-row"><i></i><i></i><i></i><i></i></div>').join("")+
    '</div></div></div>'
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
function table(names, rows, firstHeader = "", className = "") {
  return (
    '<div class="tablewrap"><table role="table" class="'+className+'"><thead role="rowgroup"><tr role="row">' +
    firstHeader +
    names.map(n=>'<th scope="col" role="columnheader"'+(n.key ? ' data-col="'+n.key+'"'+
      (n.width ? ' style="width:'+n.width+'px"' : "") : "")+'>'+
      (typeof n==="string" ? esc(n) : n.short===n.label ? esc(n.label) : '<span aria-hidden="true" title="'+esc(n.label)+'">'+esc(n.short)+'</span><span class="sr-only">'+esc(n.label)+'</span>')+
      "</th>").join("") +
    '</tr></thead><tbody role="rowgroup">' +
    rows.map(({cells, attrs = "", full = false}) =>
      '<tr role="row"' + attrs + '>' +
      (full ? '<td role="cell" colspan="'+(names.length+(firstHeader ? 1 : 0))+'">'+cells[0]+'</td>' :
      cells.map((html, index) => {
        if (firstHeader && index === 0) return '<td role="cell" class="base-select">' + html + '</td>'
        const name = names[firstHeader ? index - 1 : index]
        const label = name.label || name
        return '<td role="cell"' + (name.key ? ' data-col="'+name.key+'"' : '') + (label ? ' data-label="' + esc(label) + '"' : "") + '>' + html + '</td>'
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
function scheduleStepLabel(job) {
  if (!Number.isInteger(job.schedule_step)) return ""
  return "Шаг "+(job.schedule_step+1)+(job.schedule_steps ? " из "+job.schedule_steps : "")
}
function hasFollowingSteps(job) {
  return Number.isInteger(job.schedule_step) && (!job.schedule_steps || job.schedule_step+1<job.schedule_steps)
}
function cancelLabel(job) {
  return hasFollowingSteps(job) ? "Отменить операцию и следующие шаги для этой базы" : "Отменить операцию"
}
function archiveBytes(bytes) {
  const units=["Б","КБ","МБ","ГБ","ТБ"]
  let i=0
  while (bytes>=1024 && i<units.length-1) {bytes/=1024;i++}
  return bytes.toLocaleString("ru-RU",{maximumFractionDigits:i ? 2 : 0})+" "+units[i]
}
function archiveTime(seconds) {
  const h=Math.floor(seconds/3600),m=Math.floor(seconds/60)%60
  return h ? h+" ч "+m+" мин" : m ? m+" мин "+seconds%60+" с" : seconds+" с"
}
function archiveProgress(job,details=false) {
  const p=job?.transfer_progress
  if (!p || job.status!=="running" || job.stop_requested) return ""
  const label=({
    prepare:"Подготовка архива",hash_source:"Проверка исходного архива",
    upload:"Отправка архива",download:"Скачивание архива",
    hash_download:"Проверка скачанного архива",verify:"Проверка SHA-256 в хранилище",
    confirm:"Сверка версии файла"
  })[p.phase]
  if (!label) return ""
  const measured=Number.isInteger(p.percent) && p.percent>=0 && p.percent<=100 && !["prepare","confirm"].includes(p.phase)
  const waiting=measured && p.percent===100
  const title=waiting ? (p.phase==="verify" ? "Сверка SHA-256" :
    p.phase==="upload" ? "Ожидание подтверждения отправки" :
    p.phase==="download" ? "Завершение скачивания" : "Сверка контрольной суммы") :
    label+(measured ? " · "+p.percent+"%" : "")
  const meta=[]
  if (p.file_count>1) meta.push("Файл "+p.file_index+" из "+p.file_count)
  if (measured && p.total_bytes>0 && Number.isFinite(p.bytes))
    meta.push(archiveBytes(p.bytes)+" из "+archiveBytes(p.total_bytes))
  if (p.idle_seconds>=5) meta.push("Без движения "+archiveTime(p.idle_seconds))
  else if (!waiting && p.bytes_per_second>0) {
    meta.push(archiveBytes(p.bytes_per_second)+"/с")
    if (p.eta_seconds>0) meta.push("осталось ≈ "+archiveTime(p.eta_seconds))
  }
  const done=["verify","hash_download","confirm"].includes(p.phase)
  const summary=job.action==="send_archives" ? "Файл отправлен" : "Файл скачан"
  return (details && p.filename ? '<strong class="archive-file">'+esc(p.filename)+'</strong>' : "")+
    (done ? '<span class="archive-done">'+summary+(p.total_bytes ? " · "+archiveBytes(p.total_bytes) : "")+'</span>' : "")+
    '<span class="archive-progress-text">'+esc(title)+'</span>'+
    (measured && !waiting ? '<progress aria-label="'+esc(label)+'" max="100" value="'+p.percent+'"></progress>' : "")+
    (meta.length ? '<small class="archive-metrics">'+esc(meta.join(" · "))+'</small>' : "")
}
function jobsTable(jobs) {
  if (!jobs.length)
    return empty("jobs", "Операций пока нет", "Здесь появятся состояние, время и результат каждого запуска.")
  return table(
    ["Операция и база", "Создано", "Длительность", "Состояние", "Результат"],
    jobRows(jobs,j => ({
      attrs: ' class="report-row" data-report-id="' + esc(j.id) + '"',
      cells: ['<div class="job-operation"><strong>'+esc(actionName(j.action))+'</strong>'+
        '<span class="sub job-base">'+esc(j.base_name)+'</span>'+
        (scheduleStepLabel(j) ? '<small class="sub">'+esc(scheduleStepLabel(j))+'</small>' : "")+
        (j.status==="queued" && j.retry_at ? '<small class="sub">Повтор с '+esc(date(j.retry_at,true))+'</small>' : "")+
        (j.source_version && j.target_version ? '<small class="sub">'+esc(j.source_version+" → "+j.target_version)+'</small>' : "")+jobReason(j)+'</div>',
        '<span class="job-time">'+esc(date(j.created))+'</span>', '<span class="job-duration">'+duration(j)+'</span>',
        (j.status==="running" && j.stop_requested ? '<span class="badge wait">Остановка</span>' : badge(j.status))+
        (["send_archives","download_archive","restore"].includes(j.action) ?
          '<div class="archive-progress" data-transfer-progress>'+archiveProgress(j)+'</div>' : ""),
        '<div class="rowtools">'+
        (j.status==="queued" && panelAccounts.can("jobs") ? '<button class="btn subtle" aria-label="'+esc(cancelLabel(j))+'" data-cmd="cancel-job" data-id="'+esc(j.id)+'">Отменить</button>' : "")+
        (j.status==="running" && !j.stop_requested ? btn("Остановить","stop-job","stop","danger",j.id) : "")+
        '<button type="button" class="btn report-link" aria-label="Открыть отчёт" data-cmd="report" data-id="'+esc(j.id)+'">'+ico("report")+'<span>Отчёт</span></button></div>'],
    })),
    "", "journal-table",
  )
}
function searchField() {
  return (
    '<label class="search">'+ico("search")+'<input id="base-search" type="search" aria-label="Найти базу" aria-keyshortcuts="/" title="Поиск по базе, группе, конфигурации, версии или пути" placeholder="База, группа, версия, путь" value="' +
    esc(searchText) +
    '"><kbd aria-hidden="true">/</kbd></label>'
  )
}
const supportsBatch = (base) => ["file", "server"].includes(base.kind)
const selectableBase = (base) => supportsBatch(base) || base.kind==="legacy"
const baseKinds = {server:"Серверная",file:"Файловая",legacy:"1С 7.7",web:"Веб-публикация"}
const registryScopes = {
  all: {label:"Все базы", icon:"bases", match:()=>true},
  active: {label:"В работе", icon:"time", match:b=>Boolean(b.active_job_status)},
  attention: {label:"Требуют внимания", icon:"attention", match:b=>
    jobFailed({status:b.last_status}) || b.last_status==="warning" || b.last_backup_delivery==="error" || Boolean(b.pending_config || b.config_error)},
  updates: {label:"Есть обновления", icon:"refresh", match:b=>supportsBatch(b) && !b.config_error &&
    Boolean(b.its_release_version) && b.its_release_steps!==0},
  selected: {match:b=>selectedBaseIds.has(b.id)},
}
function nextMaintenance() {
  const upcoming=scheduleEntries().filter(item=>item.enabled && item.next_run)
    .sort((a,b)=>a.next_run.localeCompare(b.next_run))[0]
  if (!upcoming) return {value:"Не запланировано",meta:"Открыть расписание"}
  const count=upcoming.base_ids.length
  return {value:date(upcoming.next_run),meta:(upcoming.name || upcoming.actions.map(scheduleActionName).join(" → "))+" · баз: "+count}
}
function registryOverview() {
  const descriptions={all:"Весь реестр",active:"Активные операции",attention:"Ошибки и предупреждения",updates:"Доступны релизы ИТС"}
  const filters=Object.entries(registryScopes).filter(([,scope])=>scope.label).map(([key,scope])=>
    '<button type="button" class="scope-tile scope-'+key+'" data-cmd="registry-scope" data-id="'+key+
    '" aria-pressed="'+(registryScope===key)+'"><span class="scope-icon">'+ico(scope.icon)+'</span>'+
    '<span class="scope-copy"><span class="scope-label">'+scope.label+'</span><span class="scope-meta">'+descriptions[key]+'</span></span><span class="scope-value">'+
    state.bases.filter(scope.match).length+'</span></button>').join("")
  const upcoming=nextMaintenance()
  return filters+'<a class="scope-tile scope-maintenance" href="#schedules"><span class="scope-icon">'+ico("time")+'</span>'+
    '<span class="scope-copy"><span class="scope-label">Ближайшее окно обслуживания</span><strong class="scope-time">'+esc(upcoming.value)+'</strong>'+
    '<span class="scope-meta">'+esc(upcoming.meta)+'</span></span></a>'
}
function baseStatus(b) {
  const active = b.active_job_status
  const result = b.last_job ? '<button type="button" class="status-link" data-cmd="report" data-id="'+
    esc(b.last_job)+'" title="Открыть отчёт · '+esc(actionName(b.last_action))+'">'+badge(b.last_status)+'</button>' : ""
  const status = active ? '<a class="status-link" href="#jobs?base='+encodeURIComponent(b.id)+
    '&amp;status=active" title="Операции в работе">'+badge(active)+'</a>' : result
  const transfer=active && state.jobs.find(j=>j.base_id===b.id && j.status==="running" && j.transfer_progress)
  const notes = []
  if (state.duplicate_targets?.[b.id]) notes.push("Дубликат ИБ · общая очередь")
  if (state.creating_targets?.[b.id]) notes.push("Создание не завершено")
  if (active && (jobFailed({status:b.last_status}) || b.last_status==="warning")) notes.push(result)
  if (!active && b.last_job && (jobFailed({status:b.last_status}) || b.last_status==="warning")) {
    const reason=b.last_message ? " · "+String(b.last_message).split("\n")[0].slice(0,120) : ""
    notes.push(esc(actionName(b.last_action)+reason))
  }
  if (b.last_backup_delivery==="error") notes.push("Ошибка доставки копии")
  if (b.pending_config) notes.push("Конфигурация ожидает применения")
  const recovery=!active && b.last_job && jobFailed({status:b.last_status}) ?
    '<button type="button" class="textbtn base-report-link" data-cmd="report" data-id="'+esc(b.last_job)+'">'+ico("report")+'Открыть отчёт</button>' : ""
  return (status || '<span class="sub">Нет операций</span>')+
    (transfer ? '<div class="archive-progress" data-base-progress="'+esc(transfer.id)+'">'+archiveProgress(transfer)+'</div>' : "")+
    notes.map(note=>'<span class="sub status-note">'+note+'</span>').join("")+recovery
}
function baseOverview(b) {
  const field=(label,value)=>'<div><dt>'+label+'</dt><dd>'+value+'</dd></div>'
  const journal='<a class="btn" href="'+journalRoute(b.id)+'" data-cmd="close">'+ico("jobs")+'История операций</a>'
  const schedules=scheduleEntries().filter(s=>s.base_ids.includes(b.id))
  openModal(b.name,'<dl class="base-facts">'+field("Подключение",esc(b.connection))+
    field("Тип базы",esc(baseKinds[b.kind] || b.kind))+
    field("Конфигурация",esc([b.config_name,b.config_version].filter(Boolean).join(" · ") || "Нет сведений"))+
    (b.config_error ? field("Ошибка чтения",esc(b.config_error)) : "")+
    (b.its_release_checked_at && !b.config_error ? field("Проверка ИТС",esc(date(b.its_release_checked_at))+" · "+esc(b.its_release_version || "Нет новых релизов")) : "")+
    (b.active_job_status ? field("Сейчас",'<a class="status-link" href="'+esc(journalRoute(b.id,"active"))+'" data-cmd="close">'+badge(b.active_job_status)+'</a>') : "")+
    field("Последняя операция",b.last_job ? esc(actionName(b.last_action))+' <button type="button" class="status-link" data-cmd="report" data-id="'+esc(b.last_job)+'" title="Открыть отчёт">'+badge(b.last_status)+'</button>' : "Нет операций")+
    (b.kind==="web" ? "" : field("Последняя резервная копия",b.last_backup ? esc(date(b.last_backup)) : "Нет сведений")+
      (b.last_backup_delivery ? field("Доставка копии",badge(b.last_backup_delivery)) : ""))+
    (schedules.length ? field("Расписание",'<a class="textbtn" data-cmd="close" href="#schedules?base='+encodeURIComponent(b.id)+'">Заданий · '+schedules.length+'</a>') : "")+
    (state.duplicate_targets?.[b.id] ? field("Одна ИБ в нескольких карточках",esc(state.duplicate_targets[b.id].map(id=>idOf(state.bases,id)?.name).join(", "))+'. Операции выполняются последовательно. Проверьте расписания перед удалением лишней карточки.') : "")+
    (state.creating_targets?.[b.id] ? field("Создание не завершено",btn("Открыть отчёт","report","jobs","",state.creating_targets[b.id])) : "")+
    '</dl>'+adminLinks(b)+'<div class="actions">'+journal+(supportsBatch(b) ? btn("Копии и восстановление","copies","folder","",b.id) : "")+
    (selectableBase(b) ? btn("Добавить расписание","schedule-base","schedules","",b.id) : "")+
    webClientLinks(b)+
    btn("Настройки базы","edit-base","settings","",b.id)+'</div>')
}

function registryMoveButtons(kind, item, index, length) {
  const label=(kind==="base" ? "базу" : "группу")+" «"+item.name+"»"
  return iconBtn("Поднять "+label,"registry-"+kind+"-up","up",item.id,index===0)+
    iconBtn("Опустить "+label,"registry-"+kind+"-down","down",item.id,index===length-1)
}
function registryGroupRow(group,bases,expanded,filter,index,length) {
  const label=esc((expanded ? "Свернуть" : "Развернуть")+" группу «"+group.name+"»")
  const contents=ico("chevron")+'<strong>'+esc(group.name)+'</strong><span class="sub">'+bases.length+'</span>'
  const heading=group.id && !panelAccounts.can("bases") ? '<div class="registry-group-label">'+contents+'</div>' : group.id ?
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
function registryBaseRow(b,index,length,ordering,columns) {
  const updating=b.update_from_version && b.update_to_version
  const version=updating ? esc(b.update_from_version)+' → <wbr>'+esc(b.update_to_version) : esc(b.config_version || "—")
  const itsRelease=b.its_release_checked_at && !b.config_error ? '<span class="sub" title="'+
    esc("Проверено "+date(b.its_release_checked_at))+'">'+
    esc(b.its_release_version ? "→ ИТС "+b.its_release_version : "Актуально")+'</span>' : ""
  let routeHint="Прочитайте сведения о базе и актуальные релизы ИТС"
  if (!supportsBatch(b)) routeHint="Для этого типа базы маршрут ИТС не определяется"
  else if (b.its_release_checked_at) {
    if (b.its_release_steps==null) routeHint="Количество переходов неизвестно"
    else if (b.its_release_steps===0) routeHint="Более новый релиз ИТС не предложен"
    else routeHint="Переходы по маршруту ИТС до "+b.its_release_version
    routeHint+=" · проверено "+date(b.its_release_checked_at)
  }
  const check=
        '<input type="checkbox" id="select-base-' +
        esc(b.id) + '" data-select-base="' + esc(b.id) + '" aria-label="' +
        esc("Отметить базу «" + b.name + "»") + '"' +
        (selectedBaseIds.has(b.id) ? " checked" : "") +
        (selectableBase(b) ? "" : ' disabled title="Операции с веб-публикацией недоступны"') +
        ">"
  const cells={
        base:'<button type="button" class="base-name" data-cmd="base-overview" title="'+esc(b.name)+'" data-id="'+esc(b.id)+'">' +
        esc(b.name) +
        '</button><span class="sub">' +
        esc(baseKinds[b.kind] || b.kind) +
        "</span>",
        config:configLabel(b.config_name),
        backup:lastBackupLabel(b),
        version:'<span class="version"'+(updating ? ' title="Текущий переход обновления"' :
          b.config_error ? ' title="'+esc(b.config_error)+'"' : "")+'>'+version+'</span>'+
        (updating ? "" : b.config_error ? '<span class="sub status-note">Ошибка чтения</span>' : itsRelease),
        steps:'<span class="steps" title="'+esc(b.config_error || routeHint)+'">'+esc(b.config_error ? "—" : b.its_release_steps ?? "—")+'</span>',
        status:baseStatus(b),
        tools:'<div class="rowtools">' +
        (ordering ? registryMoveButtons("base",b,index,length) :
        updateAction(b) +
        (b.kind!=="web" ? iconBtn("Создать копию", "backup-base", "download", b.id) : "")) +
        baseActions(b) + "</div>",
  }
  return {attrs:' data-registry-base="'+esc(b.id)+'"',cells:[check,...columns.map(c=>cells[c.key])]}
}
function baseRows() {
  const columns=registryColumns()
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
    const bases=siblings.filter(b=>registryScopes[registryScope].match(b) && (nameMatches ||
      [b.name,b.connection,b.config_name,b.config_version,b.its_release_version].join(" ").toLocaleLowerCase("ru").includes(filter)))
    const filtered=Boolean(filter) || registryScope!=="all"
    if (!bases.length && (registryScope!=="all" || !nameMatches)) continue
    const expanded=filtered || !group.collapsed || !panelAccounts.can("bases")
    if (groups.length) rows.push(registryGroupRow(group,bases,expanded,filtered,index,groups.length))
    if (expanded) {
      canSelect ||= bases.some(selectableBase)
      bases.forEach((base,i)=>rows.push(registryBaseRow(base,i,bases.length,registryOrdering && !filtered,columns)))
    }
  }
  if (!rows.length)
    return state.bases.length || groups.length
      ? empty("search","По этим условиям баз нет","Измените запрос или вернитесь к полному реестру.",btn("Сбросить фильтры","registry-reset",""))
      : empty("bases","Реестр баз пуст","Добавьте базу вручную или импортируйте записи из списка запуска 1С.")
  return table(
    columns,rows,
    '<th scope="col" role="columnheader" class="base-select"><input type="checkbox" id="select-visible-bases" ' +
      'aria-label="Отметить все доступные базы в текущем списке" title="Отметить все доступные базы в текущем списке"' +
      (canSelect ? "" : " disabled") + "></th>", "registry-table",
  )
}
function baseActions(base) {
  const label=esc("Действия базы «"+base.name+"»")
  return '<button type="button" class="iconbtn base-menu-toggle" data-menu-base="'+esc(base.id)+
    '" id="toggle-base-actions-'+esc(base.id)+'" popovertarget="row-menu" aria-label="'+label+'" title="'+label+'">'+ico("more")+'</button>'
}
function webClientLinks(base) {
  if (!panelAccounts.can("jobs")) return ""
  const publication=publicationOf(base)
  const address=base.kind==="web" ? base.connection :
    publication?.clients!==false && publication?.status!=="disabled" && publication?.url
  if (!address || !/^https?:\/\//i.test(address)) return ""
  const link='class="btn" target="_blank" rel="noopener noreferrer"'
  return '<a '+link+' href="'+esc(address)+'">'+ico("server")+'Открыть 1С напрямую</a>'+
    (nodeId ? "" : '<a '+link+' href="/client/'+encodeURIComponent(base.id)+'/">'+ico("server")+'Открыть через Диспетчер</a>')
}
function baseActionMenu(base) {
  return '<div class="base-menu base-action-list" id="row-menu" popover role="group" aria-label="'+esc("Действия базы «"+base.name+"»")+'">'+
    '<div class="base-menu-heading">'+ico(base.kind==="server" ? "server" : "bases")+
    '<strong>'+esc(base.name)+'</strong></div><div class="menu-section"><strong>Управление</strong>'+
    webClientLinks(base)+
    btn("Настройки базы","edit-base","settings","",base.id)+
    (supportsBatch(base) && base.active_job_status ? btn("Обновить","update-base","refresh","",base.id) : "")+
    (selectableBase(base) ? btn("Отправить архивы","send-archives","upload","",base.id) : "")+
    '<a class="btn" href="#jobs?base='+encodeURIComponent(base.id)+'">'+ico("jobs")+'История операций</a>'+
    (supportsBatch(base) ? btn("Копии и восстановление","copies","folder","",base.id) : "")+'</div>'+
    (supportsBatch(base) && (panelAccounts.can("jobs") || panelAccounts.can("cluster") || panelAccounts.can("settings")) ? '<div class="menu-section"><strong>Диагностика без остановки</strong>'+btn("Считать сведения из 1С","read-base","refresh","",base.id)+
      btn("Диагностика","base-diagnostics","check","",base.id)+'</div><div class="menu-section"><strong>Администрирование</strong>'+adminLinks(base)+'</div><div class="menu-section">'+
      '<strong>Обслуживание · возможна остановка</strong>'+btn("Конфигурация","base-config","packages","",base.id)+
      btn("Обслуживание","base-maintenance","packages","",base.id)+
      btn("Веб-публикация","base-publication","server","",base.id)+'</div>' : "")+
    '<div class="menu-section">'+(state.registry_groups?.length ? btn("Переместить в группу","registry-assign","folder","",base.id) : "")+
    btn("Удалить из реестра","remove-base","trash","danger",base.id)+'</div></div>'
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
  if (menu.id==="row-menu" && innerWidth<=700) {
    menu.dataset.positioned=""
    return
  }
  const anchor=menu.previousElementSibling.getBoundingClientRect()
  const gap=6
  const edge=8
  const below=anchor.bottom+gap
  if (menu.id==="batch-more") {
    const available=Math.max(innerHeight-below-edge,anchor.top-gap-edge)
    menu.style.maxHeight=Math.max(160,available)+"px"
  }
  const top=below+menu.offsetHeight<=innerHeight-edge ? below : anchor.top-gap-menu.offsetHeight
  menu.style.left=Math.max(edge,Math.min(anchor.right-menu.offsetWidth,innerWidth-menu.offsetWidth-edge))+"px"
  menu.style.top=Math.max(edge,Math.min(top,innerHeight-menu.offsetHeight-edge))+"px"
  menu.dataset.positioned=""
}
document.addEventListener("keydown",event=>{
  const trigger=event.target.closest(".base-menu-toggle")
  if (trigger?.dataset.menuBase && ["ArrowDown","ArrowUp","Home","End"].includes(event.key)) mountBaseMenu(trigger)
  const menu=trigger?.popoverTargetElement || event.target.closest(".base-menu")
  if (!menu || !["ArrowDown","ArrowUp","Home","End"].includes(event.key)) return
  event.preventDefault()
  if (!menu.matches(":popover-open")) {
    menu.showPopover({source:trigger})
    placeBaseMenu(menu)
  }
  const items=[...menu.querySelectorAll("button:enabled,a[href]")].filter(item=>item.getClientRects().length)
  if (!items.length) return
  const index=items.indexOf(document.activeElement)
  const next=event.key==="Home" ? 0 : event.key==="End" ? items.length-1 :
    event.key==="ArrowDown" ? (index+1)%items.length : (index<=0 ? items.length-1 : index-1)
  items[next].focus()
})
document.addEventListener("toggle",(event)=>{
  const menu=event.target
  if (!menu.classList.contains("base-menu")) return
  if (event.newState==="open") {
    if (menu.id==="batch-more") menu.scrollTop=0
    placeBaseMenu(menu)
  }
  else {
    delete menu.dataset.positioned
    const maintenance=$(".maintenance-toggle",menu)
    if (maintenance) {
      maintenance.setAttribute("aria-expanded","false")
      $("#batch-maintenance",menu).hidden=true
    }
  }
},true)
function updateOpenBaseMenu(event) {
  const menu=$(".base-menu:popover-open")
  if (!menu || event.composedPath().includes(menu)) return
  const anchor=menu.previousElementSibling.getBoundingClientRect()
  if (event.type==="resize" || anchor.bottom<=0 || anchor.top>=innerHeight) menu.hidePopover()
  else placeBaseMenu(menu)
}
window.addEventListener("scroll",updateOpenBaseMenu,true)
window.addEventListener("resize",updateOpenBaseMenu)
function syncSelectVisibleBases() {
  const checkbox = $("#select-visible-bases")
  const visible = [...document.querySelectorAll('#base-rows [data-select-base]:enabled')]
  const checked = visible.filter((input) => input.checked).length
  if (checkbox) {
    checkbox.checked = checked > 0 && checked === visible.length
    checkbox.indeterminate = checked > 0 && checked < visible.length
  }
  const hidden = selectedBaseIds.size - checked
  const scope = $("#selection-scope")
  const outside=hidden ? "Вне списка: "+hidden : ""
  if (scope && scope.textContent!==outside) scope.textContent=outside
  const reset=$("#registry-clear")
  reset.hidden=!(searchText.trim() || registryScope!=="all")
  const count = document.querySelectorAll("#base-rows [data-registry-base]").length
  const message="Показано "+count+" из "+state.bases.length
  if ($("#registry-visible").textContent!==message) $("#registry-visible").textContent=message
}
function toolbarMenu(id,label,contents) {
  return '<button type="button" id="toggle-'+id+'" class="btn base-menu-toggle" popovertarget="'+id+'" aria-label="'+label+'" title="'+label+'">'+
    (id==="batch-more" ? '<span>'+label+'</span>'+ico("dropdown") : ico("settings")+'<span>'+label+'</span>')+'</button>'+
    '<div class="base-menu base-action-list toolbar-menu" popover id="'+id+'" role="group" aria-label="'+label+'">'+
    '<div class="menu-section">'+contents+'</div></div>'
}
function batchMenu(bases) {
  const kinds=new Set(bases.map(base=>base.kind))
  const available=state.actions.filter(action=>action.batch && action.kinds.some(kind=>kinds.has(kind)))
  const remaining=new Map(available.map(action=>[action.id,action]))
  function commands(ids) {
    return ids.map(id=>{
      const action=remaining.get(id)
      if (!action) return ""
      remaining.delete(id)
      return btn(action.label,"batch-action","","",id)
    }).join("")
  }
  function section(title,contents) {
    return contents ? '<div class="menu-section"><strong>'+title+'</strong>'+contents+'</div>' : ""
  }
  const maintenance=commands(["check_support","restore_support","verify_db","reindex_db","repair_db"])
  const registry=btn("Добавить расписание","schedule","schedules")+
    (state.registry_groups?.length ? btn("Переместить в группу","registry-assign","folder") : "")
  const publications=(bases.some(supportsBatch) ? btn("Настроить публикации","batch-publications","server") : "")+
    commands(publicationActions)
  return registry+
    (maintenance ? '<button type="button" class="btn maintenance-toggle" aria-expanded="false" aria-controls="batch-maintenance">'+
      ico("settings")+'Обслуживание'+ico("dropdown")+'</button><div id="batch-maintenance" hidden>'+maintenance+'</div>' : "")+
    section("Диагностика",commands(["check","inspect"]))+
    section("Резервные копии и восстановление",commands(["backup","backup_zip","legacy_zip","sql_backup","vss_backup",
      "send_archives","import_backup","restore","restore_new"]))+
    section("Обновление и конфигурация",commands(["update_latest","plan_update","find","download_updates","download_test",
      "auto_update","update_chain","update","export_cf","load_cf","commit_config","update_repository","update_rib"]))+
    section("Исправления и расширения",commands(["maintain_patches","apply_patch","revoke_patch","refresh_extensions"]))+
    section("Веб-публикации",publications)+section("Другие операции",commands([...remaining.keys()]))
}
function selectionToolbar() {
  const selected = selectedBaseIds.size
  const selectedBases=state.bases.filter(base=>selectedBaseIds.has(base.id))
  const modernSelected=selectedBases.some(supportsBatch)
  return (selected
        ? '<div class="base-toolbar batch-toolbar"><div class="selection-summary">'+
          '<button class="textbtn" data-cmd="show-selection" type="button" aria-pressed="'+(registryScope==="selected")+'" title="'+
          (registryScope==="selected" ? "Показать весь реестр" : "Показать только отмеченные базы")+'">'+
          (registryScope==="selected" ? "Показать весь реестр" : "Отмечено баз: "+selected)+
          '</button><small id="selection-scope" role="status"></small></div><div class="actions">' +
          (modernSelected ? btn("Обновить выбранные", "batch-update", "refresh") +
            btn("Создать копии", "batch-backup", "download") : "")+
          toolbarMenu("batch-more","Ещё действия",batchMenu(selectedBases))+btn("Снять отметки","clear-base-selection","","subtle")+
          '</div></div>'
        : "")
}
function basesPage() {
  if (!selectedBaseIds.size && registryScope==="selected") registryScope="all"
  saveRegistryFilter()
  const organize=btn("Вид реестра","registry-view","columns")+btn("Новая группа","registry-group-add","folder")+
    btn("Порядок","registry-order","sort")+
    btn("Архив карточек","registry-archive","folder")
  return (
    head(
      "Информационные базы",
      btn("Импорт из 1С", "import", "download") +
        btn("Добавить базу", "base", "add", "primary"),
    ) +
    '<section id="registry-overview" class="scope-grid operation-strip" aria-label="Сводка состояния баз">'+registryOverview()+'</section>'+
    '<section class="panel registry-panel" data-density="'+registryView.density+'" aria-label="Реестр баз">'+
    '<div class="registry-header">'+searchField()+
      '<div class="registry-result"><span id="registry-visible" class="sub" role="status"></span>'+
      '<button type="button" class="textbtn" id="registry-clear" data-cmd="registry-reset" hidden>Сбросить</button></div>'+
      '<div class="registry-tools">'+
      btn(checkingIts ? "Читаю релизы ИТС…" : "Читать релизы ИТС","refresh-its-releases","refresh",
        "","",checkingIts || !state.bases.some(supportsBatch))+
      toolbarMenu("registry-tools-menu","Управление реестром",organize)+'</div></div>'+
      (registryOrdering ? '<div class="base-toolbar"><strong>Порядок баз и групп</strong><div class="actions">'+
        btn("По названию А–Я","registry-sort","sort","","asc",Boolean(searchText.trim()) || registryScope!=="all")+
        btn("По названию Я–А","registry-sort","sort","","desc",Boolean(searchText.trim()) || registryScope!=="all")+
        btn("Готово","registry-order","check")+
        '</div></div>' : "")+
      '<div id="selection-tools">'+selectionToolbar()+'</div>'+
      '<div id="base-rows">' +
        baseRows() +
      '</div></section>'
  )
}
function scheduleEntries() {
  const groups = (state.group_schedules || []).map(s => ({...s,group:true}))
  return [...groups,...state.schedules.map(dailySchedule)].sort((a,b) => a.time.localeCompare(b.time))
}
function schedulePage() {
  const base=idOf(state.bases,scheduleBaseId)
  const all=scheduleEntries()
  const entries=all.filter(s=>!base || s.base_ids.includes(base.id))
  const body = entries.length && weeklyView ? calendarWeek(entries,all) : entries.length ? table(
    ["Операция","Базы","Дни и время","Состояние","Последний запуск",""],
    entries.map(s => {
      const actions = s.actions.map(scheduleActionName).join(" → ")
      const days = s.days.length===7 ? "Каждый день" : s.days.map(i=>scheduleDays[i]).join(", ")
      const bases=s.base_ids.map(id=>idOf(state.bases,id)).filter(Boolean)
      const links=bases.map(b=>btn(b.name,"base-overview","","base-ref",b.id)).join("")
      const names=bases.length>2 ? '<details><summary>Баз в задании · '+bases.length+'</summary>'+links+'</details>' : links
      const editable = s.group || Boolean(idOf(state.actions,s.action))
      const exceptions=(state.schedule_exceptions || []).filter(item=>item.schedule_id===s.id)
      const notice=exceptions.length ? '<details><summary>Пропуски и задержки</summary><ul>'+exceptions.map(item=>
        '<li>'+esc(item.day+' · '+item.base_name+' · '+"Пропущено из-за прерванного задания")+'</li>').join("")+'</ul></details>' : ""
      const destination=s.actions.includes("send_archives") ? idOf(state.archive_storages,s.storage_id)?.name || "Хранилище удалено" : ""
      return { cells: [
        "<strong>"+esc(s.name || actions)+"</strong>"+(s.name && s.name!==actions ? '<small class="sub">'+esc(actions)+'</small>' : "")+
        '<small class="sub">Повторов · '+Number(s.retries || 0)+'</small>'+(destination ? '<small class="sub">'+esc(destination)+'</small>' : ""), names,
        esc(days+" · "+s.time)+(s.next_run ? '<small class="sub">Далее · '+esc(date(s.next_run))+'</small>' : "")+(s.windows ? '<small class="sub">Планировщик Windows</small>' : "")+conflictText(s,all),
        (s.destination_changed ? '<span class="badge wait">Приостановлено</span><small class="sub">Подтвердите новое назначение в настройках расписания.</small>' : s.enabled ? '<span class="badge ok">Включено</span>' : '<span class="badge wait">На паузе</span>')+notice,
        lastScheduleRun(s),
        '<div class="rowtools">'+
        (editable ? iconBtn("Изменить расписание","edit-group-schedule","edit",s.id) : "")+
        (!s.enabled && s.destination_changed ? "" : btn(s.enabled ? "Приостановить" : "Возобновить",s.group ? "toggle-group-schedule" : "toggle-schedule","", "",s.id))+
        iconBtn("Удалить расписание",s.group ? "remove-group-schedule" : "remove-schedule","trash",s.id)+"</div>",
      ] }
    }), "", "schedule-table",
  ) : empty("schedules","Расписаний пока нет",state.bases.some(selectableBase) ?
    "Выберите операции, базы, дни недели и время запуска." : "Добавьте базу в реестр.",
    state.bases.some(selectableBase) ? "" : '<a class="btn" href="#bases">Перейти к базам</a>')
  return head("Расписание",(base ? '<a href="#schedules" class="btn">Все расписания</a>' : "")+
    btn(weeklyView ? "Список" : "Неделя","week-view","schedules")+
    btn("Добавить расписание",base ? "schedule-base" : "schedule","add","primary",base?.id,base ? !selectableBase(base) : !state.bases.some(selectableBase)))+
    panel(base ? "Задания · "+base.name : "Задания",body,serverTimeLabel(),entries.length)
}
const collapsedPackageGroups = new Set()
const packageOrder = new Intl.Collator("ru", {numeric:true})
// null shows all packages, an empty product selects files without a manifest name.
let packageProduct = null
let groupPackages = true

function packageRoute(product, grouped) {
  const query = new URLSearchParams()
  if (product !== null) query.set("product", product)
  if (!grouped) query.set("view", "flat")
  return "#packages" + (query.size ? "?" + query : "")
}
function packageRow(p) {
  return {cells: [
    "<strong>"+esc(p.name)+'</strong><span class="sub">'+esc(p.path)+"</span>",
    ...(groupPackages ? [] : [esc(p.product || "—")]),
    esc(p.version || "—"),
    esc(Array.isArray(p.from_versions) ? p.from_versions.join(", ") || "—" : p.from_versions || "—"),
  ]}
}
function packageGroupRows(group) {
  const expanded = !collapsedPackageGroups.has(group.id)
  const heading = '<button type="button" class="registry-group-toggle" data-cmd="package-collapse" data-id="'+
    esc(group.id)+'" aria-expanded="'+expanded+'">'+ico("chevron")+'<strong>'+esc(group.name)+
    '</strong><span class="count">'+group.items.length+'</span></button>'
  const header = {full:true, attrs:' class="registry-group-row"', cells:[heading]}
  if (!expanded) return [header]
  group.items.sort((a,b) => packageOrder.compare(b.version || "", a.version || ""))
  return [header, ...group.items.map(packageRow)]
}
function packagesPage() {
  const actions = '<div class="actions">' + btn("Проверить наличие", "check-packages", "check") +
    btn("Добавить файл", "package", "add", "primary") + "</div>"
  const groups = new Map()
  for (const p of state.packages) {
    const name = (p.product || "").trim()
    const id = name.toLowerCase()
    if (!groups.has(id)) groups.set(id, {id, name:name || "Без конфигурации", items:[]})
    groups.get(id).items.push(p)
  }
  const selected = groups.get(packageProduct)
  if (packageProduct !== null && !selected) {
    packageProduct = null
    history.replaceState(null, "", packageRoute(null, groupPackages))
  }
  const total = state.packages.length
  if (!total) return panel("Доступные пакеты", empty("packages", "Пакетов пока нет",
    "Добавьте CF, CFU или исправление EF_*.cfe для ручного применения."), actions, 0)

  const products = [...groups.values()].sort((a,b) =>
    Number(!a.id) - Number(!b.id) || packageOrder.compare(a.name, b.name))
  const filters = '<div class="base-toolbar package-filters">'+
    '<select class="filter" id="package-product" name="product" aria-label="Конфигурация">'+
    '<option value="*">Все конфигурации</option>'+selectOptions(products, packageProduct ?? "*", g => g.name)+
    '</select><label class="risk-check neutral"><input type="checkbox" id="package-grouped" name="grouped"'+
    (groupPackages ? " checked" : "")+'>Группировать по конфигурации</label></div>'
  const columns = groupPackages ? ["Файл", "Версия", "Совместим с"] : ["Файл", "Конфигурация", "Версия", "Совместим с"]
  const rows = groupPackages ? (selected ? [selected] : products).flatMap(packageGroupRows) :
    (selected ? selected.items : state.packages).map(packageRow)
  return panel("Доступные пакеты", filters + table(columns, rows, "", "package-table"), actions,
    selected ? selected.items.length+" из "+total : total)
}
const historyFilters = {"":"Все состояния",active:"В работе и очереди",failed:"С ошибками",warning:"С предупреждениями"}
function journalRoute(base, status, extra="") {
  const query = new URLSearchParams(extra)
  if (base) query.set("base",base)
  if (status) query.set("status",status)
  return "#jobs"+(query.size ? "?"+query : "")
}
function journalResults() {
  const current = olderJobPages.at(-1)
  const first = jobsBaseId || jobsFilter || journalQuery ? baseJournal : {jobs:state.jobs,total:state.jobs_total ?? state.jobs.length}
  const rows = current?.jobs || first?.jobs || []
  const total = first?.total ?? rows.length
  const content = !first ? skeleton("Загрузка операций…", 6) :
    first?.error ? empty("jobs","Не удалось загрузить журнал",first.error,btn("Повторить","refresh","refresh")) :
    rows.length || !(jobsFilter || journalQuery || jobsBaseId) ? jobsTable(rows) : empty("jobs","Нет подходящих операций","Выберите другое состояние.")
  const pagination = (current ? btn("Новее","history-newer","up") : "") +
    ((current?.more ?? first?.more ?? total > rows.length) ? btn("Раньше","history-older","down") : "")
  const shown=current || first
  const stale=shown?.refresh_error ? '<div class="form-error" role="alert">Обновить журнал не удалось. Показаны данные на '+
    esc(date(shown.received_at,true))+' · '+esc(shown.refresh_error)+' '+btn("Повторить","refresh","refresh")+'</div>' : ""
  return {html:stale+content+(pagination ? '<div class="panel-foot actions">'+pagination+'</div>' : ""),
    total:first && !first.error ? String(total) : ""}
}
function jobsPage() {
  const results=journalResults()
  const bases = [{id:"",name:"Все базы"},...state.bases]
  if (jobsBaseId && !idOf(bases,jobsBaseId)) bases.push({id:jobsBaseId,name:baseJournal?.jobs?.[0]?.base_name || "Удалённая база"})
  const filters='<form id="journal-query" class="journal-filters"><label><span id="job-base-label">База</span><select class="filter" id="job-base" aria-labelledby="job-base-label">'+
    selectOptions(bases,jobsBaseId,b=>b.name)+'</select></label><label><span id="job-filter-label">Состояние</span><select class="filter" id="job-filter" aria-labelledby="job-filter-label">'+
    selectOptions(Object.entries(historyFilters).map(([id,name])=>({id,name})),jobsFilter,f=>f.name)+'</select></label>'+extraJournalFilters()+'</form>'
  const name = jobsBaseId ? idOf(bases,jobsBaseId).name : ""
  return (
    head("Журнал операций",(idOf(state.bases,jobsBaseId) ? btn("Карточка базы","base-overview","bases","",jobsBaseId) : "")+
      (jobsBaseId || jobsFilter || journalQuery ? '<a class="btn" href="#jobs">Все операции</a>' : "")) +
    panel(
      name ? "История запусков · "+name : "История запусков",
      filters+journalQuickPeriods()+'<div id="journal-results">'+results.html+'</div>',
      '<div class="inline">'+serverTimeLabel()+'<span id="journal-total" class="count" aria-label="Число операций">'+results.total+'</span></div>',
    )
  )
}
function historyPath(base, before="", status=jobsFilter) {
  const query=new URLSearchParams(journalQuery)
  if (base) query.set("base_id",base)
  if (status) query.set("status",status)
  return "/api/history"+(before ? "/before/"+encodeURIComponent(before) : "")+(query.size ? "?"+query : "")
}
const settingsSections = {
  settings: "Основные настройки",
  "settings/appearance": "Цветовые схемы",
  "settings/platform": "Тонкие клиенты",
  "settings/update": "Настройки обновления",
  "settings/group": "Групповые настройки",
  "settings/servers": "Серверы 1С",
  "settings/publications": "Веб-публикации",
  "settings/backup": "Резервирование",
  "settings/sql": "Подключения к СУБД",
  "settings/archives": "Внешние хранилища",
  "settings/application": "Программа и служба",
  packages: "Локальные пакеты",
}
const settingsGroups = {
  "Диспетчер":["settings","settings/appearance","settings/application"],
  "Обновление":["settings/update","settings/group","packages","settings/platform"],
  "Инфраструктура":["settings/servers","settings/publications","settings/sql"],
  "Копии и хранение":["settings/backup","settings/archives"],
}
function settingsHeader() {
  return head(page==="settings" ? "Настройки" : settingsSections[page])
}
function settingsNavigation() {
  const groups=Object.entries(settingsGroups).map(([name,routes])=>[name,routes.filter(route=>
    panelAccounts.visible(route) && (route!=="settings/group" || groupNames().length || page===route)
  )]).filter(([,routes])=>routes.length)
  const links=groups.map(([name,routes])=>'<div class="settings-group"><h2>'+name+'</h2>'+
    routes.map(route=>'<a href="#'+route+'"'+(page===route ? ' aria-current="page"' : "")+'>'+
      settingsSections[route]+'</a>').join("")+'</div>').join("")
  const options=groups.map(([name,routes])=>'<optgroup label="'+name+'">'+
    selectOptions(routes.map(id=>({id})),page,r=>settingsSections[r.id])+'</optgroup>').join("")
  return '<nav class="settings-directory" aria-label="Разделы настроек"><div class="settings-links">'+links+
    '</div><label class="settings-jump"><span id="settings-jump-label">Раздел настроек</span>'+
    '<select class="filter" id="settings-jump" aria-labelledby="settings-jump-label">'+options+'</select></label></nav>'
}
function settingsHelp() {
  return '<aside class="settings-context" aria-labelledby="settings-context-title"><h2 id="settings-context-title">Как работает хранение</h2>'+
    '<p>Пустой основной каталог оставляет копии в папке данных Диспетчера. При настроенной доставке очистка начинается после подтверждения передачи.</p>'+
    '<div class="settings-context-note"><strong>Несохранённые изменения</strong><p>Панель сохранения появится рядом с формой. Перед переходом в другой раздел можно отменить выход и сохранить значения.</p></div>'+
    '<div class="settings-context-links"><a href="#settings/backup">Способ резервирования</a><a href="#settings/archives">Внешние хранилища</a></div></aside>'
}
function settingsPage() {
  const periods = [["retain_weeks","Недель"],["retain_months","Месяцев"],["retain_quarters","Кварталов"],["retain_years","Лет"]]
    .map(([key,title]) => '<label>'+title+'<input type="number" name="'+key+'" min="0" max="999" step="1" required value="'+esc(state[key] ?? 0)+'"></label>').join("")
  const autostart=state.service_mode ? "" :
    '<label class="risk-check neutral"><input type="checkbox" name="autostart"'+
    (state.autostart ? " checked" : "")+'><span>Запускать диспетчер при входе в Windows</span></label>'
  const copies =
    '<div class="form"><label>Основной каталог резервных копий'+
    pathControl('<input name="backup_root" value="'+esc(state.backup_root || "")+'" placeholder="D:\\Резервные копии">')+
    '<small>Пустое поле оставляет копии в папке данных Диспетчера.</small></label>'+
    '<label class="risk-check neutral"><input type="checkbox" name="dt_zip"'+
    (state.dt_zip ? " checked" : "")+' aria-describedby="dt-zip-help">'+
    '<span>Сжимать выгрузки DT в ZIP'+
    '<br><small id="dt-zip-help">Для обычных копий и копий перед изменениями Диспетчер сохраняет только ZIP. '+
    'При восстановлении он сам распакует DT.</small></span></label>'+
    '<label class="risk-check neutral"><input type="checkbox" name="mssql_compression"'+
    (state.mssql_compression ? " checked" : "")+' aria-describedby="mssql-compression-help">'+
    '<span>Сжимать копии Microsoft SQL Server'+
    '<br><small id="mssql-compression-help">Диспетчер запрашивает сжатие BAK, если сервер его поддерживает. '+
    'Если снять флажок, действует настройка SQL Server.</small></span></label>'+
    '<label>Папка для второй копии'+pathControl('<input name="delivery" value="' +
    esc(state.delivery) +
    '" placeholder="D:\\Архивы">')+'<small>Укажите папку на диске или rclone:remote:folder. Подключение к облаку настраивается через cloud-config.cmd из комплекта диспетчера. Пустое поле отключает доставку.</small></label>' +
    '<label>Количество обычных копий на базу<input type="number" inputmode="numeric" name="retain_count" min="0" max="999" step="1" required value="' +
    esc(state.retain_count ?? 0) +
    '"><small>0 — хранить все. При настроенной доставке очистка начинается после подтверждения передачи.</small></label>'+
    '<fieldset class="retention"><legend>Хранить также последнюю копию за период</legend><div class="formcols">'+periods+'</div></fieldset>'+
    '<div class="related"><a href="#settings/backup">Способ резервирования</a><a href="#settings/archives">Настроить доставку архивов</a></div></div>'
  const platform='<div class="form"><div><strong>'+esc(titleForPlatform(state.platform))+'</strong><p class="sub path">'+
    esc(state.platform || "Путь к установленной платформе не определён.")+'</p></div>'+
    '<label>Каталог шаблонов 1С'+pathControl('<input name="release_source" value="'+esc(state.release_source)+'">')+'</label>'+
    '<div class="related"><a href="#settings/platform">Тонкие клиенты</a><a href="#packages">Локальные пакеты</a></div></div>'
  const execution='<div class="form"><label>Рабочих потоков<input type="number" name="job_workers" min="1" max="16" step="1" required value="'+
    esc(state.job_workers ?? 1)+'"><small>Задания одной базы выполняются по очереди.</small></label>'+autostart+'</div>'
  const form='<form class="form form-area" data-form="settings" data-update-settings="basic">'+
    window.updateSettings.tabs("basic-settings",[["Хранение копий",copies],["Платформа 1С",platform],["Выполнение",execution]],
      "Группы основных настроек")+
    '<div class="form-actions start settings-savebar"><span class="save-state" role="status">'+ico("attention")+'<span>Есть несохранённые изменения</span></span>'+
    '<div class="actions">'+btn("Отменить изменения","settings-reset","","subtle")+'<button class="btn primary" type="submit">Сохранить настройки</button></div></div></form>'
  return panel("Основные настройки",form)
}
function thinClientsPage() {
  const rows=(thinClientState?.clients || []).map(client=>({cells:[
    '<strong>'+esc(client.version)+'</strong>',
    esc("Windows "+client.architecture),
    '<div class="path">'+esc(client.file)+'</div><div class="sub path">'+esc(client.path)+'</div>',
    esc((client.size / (1024*1024)).toLocaleString("ru-RU",{maximumFractionDigits:2})+" МБ"),
    esc(date(client.saved)),
    '<a class="btn" href="'+esc(nodePrefix+client.url)+'" download>Скачать файл</a>',
  ]}))
  let contents
  if (!thinClientState || thinClientState.error) {
    contents=skeleton(thinClientState?.error ? "Не удалось загрузить дистрибутивы" : "Загрузка дистрибутивов…",3)
    if (thinClientState?.error) contents=empty("packages","Не удалось загрузить дистрибутивы",thinClientState.error,btn("Повторить","refresh","refresh"))
  } else {
    contents='<div class="form-area"><div class="path sub">'+esc(thinClientState.directory)+'</div></div>'+
      (rows.length ? table(["Версия","Разрядность","Дистрибутив","Размер","Сохранён",""],rows) :
        empty("packages","Нет сохранённых дистрибутивов","Скачайте нужную версию или добавьте файл с диска."))
  }
  const available=(thinCatalog?.versions || []).map(({version,downloads})=>({cells:[
    "<strong>"+esc(version)+"</strong>", ...["x64","x86"].map(arch=>{
      const saved=thinClientState?.clients?.find(c=>c.version===version && c.architecture===arch)
      if (saved) return '<a class="btn" download href="'+esc(nodePrefix+saved.url)+'">Получить ZIP</a>'
      if (!downloads[arch]) return "—"
      const key=version+"/"+arch
      return thinDownloading===key ? "Скачивается…" : btn("Скачать "+arch,"thin-download","download","",key)
    })
  ]}))
  const status=thinCatalog?.error || ""
  const catalogLoading=!thinCatalog
  return panel("Последние версии тонкого клиента для Windows",
    (status ? '<p class="form-area" role="status">'+esc(status)+'</p>' : catalogLoading ? skeleton("Поиск доступных версий…",3) : "")+
    (available.length ? table(["Версия","Windows x64","Windows x86"],available) : ""))+
    panel("Сохранённые дистрибутивы",contents,btn("Добавить файл","thin-import","folder"))
}
function thinClientForm() {
  const catalog='<a href="https://releases.1c.ru/" target="_blank" rel="noopener noreferrer">Каталог 1С:ИТС</a>'
    openModal("Добавить тонкий клиент с диска", '<form class="form" data-form="thin-import">'+
      '<label>Файл дистрибутива'+pathControl('<input name="path" required placeholder="D:\\Загрузки\\setuptc64_8_3_27_2074.rar">',"file")+
      '<small>Сохраните исходное имя файла. Диспетчер определит версию и разрядность и подготовит ZIP.</small></label>'+
      catalog+actions("Сохранить")+'</form>')
}
const archiveProtocols={sftp:"SSH / SFTP",ftp:"FTP / FTPS",webdav:"WebDAV"}
const archiveRetention={recent:"Последних копий",days:"Дней",weeks:"Недель",months:"Месяцев",quarters:"Кварталов",years:"Лет"}
function archiveStoragesPage() {
  const profiles=state.archive_storages || []
  const rows=profiles.map(profile=>{
    const limits=Object.entries(archiveRetention).filter(([key])=>profile.retention[key]).map(([key,title])=>
      title+" "+profile.retention[key]).join(" · ")
    const address=profile.url || (profile.host.includes(":") ? "["+profile.host+"]" : profile.host)+":"+profile.port
    return {cells:[
      "<strong>"+esc(profile.name)+'</strong><span class="sub">'+esc(archiveProtocols[profile.kind]+" · "+address)+"</span>",
      esc(limits || "Все копии"),'<div class="rowtools">'+
      btn("Копии","remote-archives","folder","",profile.id)+
      btn("Проверить подключение","check-archive","check","",profile.id)+
      btn("Изменить","edit-archive","edit","",profile.id)+
      iconBtn("Удалить хранилище","remove-archive","trash",profile.id)+"</div>",
    ]}
  })
  return panel("Хранилища архивов",rows.length ? table(["Хранилище","Хранение","Действия"],rows) :
    empty("server","Внешних хранилищ пока нет","Добавьте хранилище SSH / SFTP, FTP или WebDAV."),
    btn("Добавить хранилище","add-archive","add","primary"),rows.length)
}
function archiveDependencies(profile) {
  const plans=profile ? scheduleEntries().filter(p=>p.storage_id===profile.id) : []
  return plans.length ? '<div class="notice-inline"><strong>Связанные расписания</strong><ul>'+
    plans.map(p=>'<li>'+esc(p.name)+' · '+esc(p.time)+'</li>').join("")+
    '</ul>При смене адреса, пользователя, папки или протокола выполнение остановится до подтверждения каждого расписания.</div>' : ""
}
function archiveStorageForm(profile=null) {
  const kinds=Object.entries(archiveProtocols).map(([id,name])=>({id,name}))
  const check=(name,value,label,checked)=>'<label class="risk-check neutral"><input type="checkbox" name="'+
    name+'" value="'+esc(value)+'"'+(checked ? " checked" : "")+'><span>'+esc(label)+'</span></label>'
  const connection='<div class="form"><label>Название<input name="name" required maxlength="200" value="'+esc(profile?.name)+'"></label>'+
    '<label>Протокол<select name="kind">'+selectOptions(kinds,profile?.kind || "sftp",item=>item.name)+'</select></label>'+
    '<div class="formcols" data-archive-peer><label>Сервер<input name="host" maxlength="260" value="'+esc(profile?.host)+'"></label>'+
    '<label>Порт<input type="number" name="port" min="1" max="65535" value="'+esc(profile?.port)+'"></label></div>'+
    '<label data-archive-url>Адрес WebDAV<input type="url" name="url" maxlength="1500" value="'+esc(profile?.url)+
    '" placeholder="https://server.example/dav/"></label>'+
    '<label data-archive-tls>Шифрование FTP<select name="security">'+
    selectOptions([{id:"plain",name:"FTP без TLS"},{id:"explicit",name:"Явный FTPS"},{id:"implicit",name:"Неявный FTPS"}],
      profile?.security || "plain",item=>item.name)+'</select></label>'+
    '<div class="form" data-archive-ssh><label>Отпечаток ключа SSH-сервера'+
    '<input name="fingerprint" placeholder="SHA256:…" maxlength="64" dir="ltr" spellcheck="false" value="'+
    esc(profile?.fingerprint)+'"><small>Сверьте отпечаток с администратором SSH-сервера перед сохранением.</small></label>'+
    '<div class="actions">'+btn("Получить отпечаток","archive-fingerprint","refresh")+'</div>'+
    '<div class="sub" data-archive-fingerprint-result role="status" hidden></div>'+
    '<label>Способ входа<select name="auth">'+
    selectOptions([{id:"password",name:"Пароль"},{id:"private",name:"Закрытый SSH-ключ"},
      {id:"key",name:"Открытый ключ через SSH-агент"}],profile?.auth || "password",item=>item.name)+
    '</select></label><label data-archive-auth-key>Открытый SSH-ключ пользователя'+
    '<textarea name="client_public_key" rows="4" maxlength="12000" dir="ltr" spellcheck="false" autocomplete="off">'+
    esc(profile?.client_public_key)+'</textarea><small>Соответствующий закрытый ключ должен быть загружен в SSH-агент учётной записи Диспетчера.</small></label>'+
    '<div class="form" data-archive-auth-private><label>Закрытый SSH-ключ пользователя'+
    '<textarea class="ssh-key-input" name="private_key" rows="4" maxlength="16384" dir="ltr" spellcheck="false" autocomplete="off"'+
    (profile?.has_private_key ? ' placeholder="Ключ сохранён. Вставьте новый для замены"' : "")+'></textarea></label>'+
    '<label>Пароль закрытого ключа<input name="key_passphrase" type="password" maxlength="512" autocomplete="new-password"></label></div></div>'+
    '<label>Каталог на хранилище<input name="folder" maxlength="1000" value="'+esc(profile?.folder)+'" placeholder="archives"></label>'+
    '<div class="formcols"><label>Пользователь<input name="username" maxlength="260" autocomplete="off" value="'+esc(profile?.username)+
    '"></label><label data-archive-password>Пароль<input type="password" name="password" maxlength="512" autocomplete="new-password"'+
    (profile?.has_password ? ' placeholder="Оставить прежний"' : "")+'></label></div>'+
    (profile?.has_password ? '<div data-archive-clear>'+check("clear_password","true","Удалить сохранённый пароль",false)+'</div>' : "")+"</div>"
  const retention='<div class="form"><div class="formcols">'+Object.entries(archiveRetention).map(([key,title])=>
    '<label>'+title+'<input type="number" name="archive_retain_'+key+'" min="0" max="999" step="1" required value="'+
    esc(profile?.retention?.[key] ?? 0)+'"></label>').join("")+
    '</div><p class="sub">Помимо последних копий сохраняется по одной актуальной копии за каждый выбранный период. Все нули сохраняют все архивы.</p></div>'
  openModal(profile ? "Изменить хранилище" : "Добавить хранилище",
    '<form class="form" data-form="'+(profile ? "edit-archive" : "add-archive")+
    '" data-update-settings="archive-storage" data-id="'+esc(profile?.id)+'">'+
    archiveDependencies(profile)+
    window.updateSettings.tabs("archive-storage",[["Подключение",connection],["Хранение",retention]],
      "Настройки внешнего хранилища")+
    '<div class="form" data-connection-result role="status" hidden></div>'+
    actions("Сохранить",btn("Проверить подключение","check-archive-form","check"))+'</form>')
  updateArchiveFields($("form",modal))
}
function updateArchiveFields(form) {
  const {kind,auth}=form.elements
  const ssh=kind.value==="sftp"
  const key=ssh && auth.value==="key"
  const privateKey=ssh && auth.value==="private"
  for (const [section,shown] of [
    ["peer",kind.value!=="webdav"],["url",kind.value==="webdav"],["ssh",kind.value==="sftp"],
    ["tls",kind.value==="ftp"],["auth-key",key],["auth-private",privateKey],
    ["password",!key && !privateKey],["clear",!key && !privateKey],
  ]) {
    const area=$("[data-archive-"+section+"]",form)
    if (!area) continue
    area.hidden=!shown
    for (const control of area.querySelectorAll("input,select,button,textarea")) control.disabled=!shown
  }
  form.elements.client_public_key.required=key
  form.elements.url.required=kind.value==="webdav"
  form.elements.host.required=kind.value!=="webdav"
  form.elements.username.required=kind.value==="sftp"
  form.elements.port.placeholder=kind.value==="sftp" ? "22" : form.elements.security.value==="implicit" ? "990" : "21"
}
function archiveConnection(values) {
  const connection=Object.fromEntries(["kind","host","url","folder","security","username","password","auth","client_public_key",
    "private_key","key_passphrase","fingerprint"]
    .map(key=>[key,values.get(key) || ""]))
  connection.port=Number(values.get("port")) || null
  connection.clear_password=values.has("clear_password")
  return connection
}
function archiveStorageValues(values) {
  return {...archiveConnection(values),name:values.get("name"),
    retention:Object.fromEntries(Object.keys(archiveRetention).map(key=>[key,Number(values.get("archive_retain_"+key))]))}
}
async function inspectArchiveHost(button) {
  const form=button.form
  const {kind,host,port,fingerprint}=form.elements
  if (kind.value!=="sftp" || !host.reportValidity() || !port.reportValidity()) return
  const address={host:host.value,port:Number(port.value) || null}
  const previous=fingerprint.value
  const result=$("[data-archive-fingerprint-result]",form)
  const current=()=>form.isConnected && kind.value==="sftp" && host.value===address.host &&
    (Number(port.value) || null)===address.port && fingerprint.value===previous && !result.hidden
  result.hidden=false
  result.textContent="Получаем отпечаток SSH-сервера…"
  button.disabled=true
  try {
    const observed=await api("/api/archive-storages/fingerprint",address)
    if (!current()) return
    fingerprint.value=observed.fingerprint
    result.textContent=previous && previous!==observed.fingerprint ?
      "Сервер предъявил другой отпечаток. Сверьте его перед сохранением." : "Отпечаток получен."
  } catch (error) {
    if (current()) result.textContent=error.message
  } finally {
    button.disabled=kind.value!=="sftp"
  }
}
function scheduleReport(schedule) {
  return schedule?.checked ? schedule.checked+" · "+schedule.message : "Проверок по расписанию ещё не было."
}
function applicationSchedule() {
  const schedule=state.application_schedule || {time:"03:00",days:[0,1,2,3,4,5,6]}
  const days=["Пн","Вт","Ср","Чт","Пт","Сб","Вс"].map((day,i)=>
    `<label class="risk-check neutral"><input type="checkbox" name="days" value="${i}" ${schedule.days.includes(i)?"checked":""}><span>${day}</span></label>`
  ).join("")
  return panel("Автообновление из GitHub",`
    <form class="form form-area" data-form="application-schedule" data-update-settings="application">
      <label class="risk-check neutral"><input type="checkbox" name="enabled" ${schedule.enabled?"checked":""}>
        <span>Устанавливать стабильные выпуски по расписанию</span></label>
      <fieldset class="retention"><legend>Дни недели</legend><div class="app-weekdays">${days}</div></fieldset>
      <label>Время на сервере<input name="time" type="time" required value="${esc(schedule.time)}"></label>
      <small>Диспетчер проверит SHA-256 и перезапустится для установки. Если сервер занят, Диспетчер подождёт до часа. Затем отложит установку до следующего выбранного дня.</small>
      <div class="form-actions start"><button class="btn primary" type="submit">Сохранить расписание</button></div>
      <p class="sub path" id="app-schedule-status" role="status">${esc(scheduleReport(schedule))}</p>
    </form>`)
}
function applicationSettingsPage() {
  return panel("Обновление диспетчера",
    '<div class="form form-area"><p>Установлена версия <strong>'+esc(state.version)+'</strong>.</p>'+
    (state.build ? '<div class="build-info">Сборка <code title="'+esc(state.build.id)+'">'+esc(state.build.id.slice(0,16))+'</code> · полный каталог MCP · '+state.build.catalog_count+
      ' команд<small class="sub">SHA-256 · '+esc(state.build.catalog_sha256)+'</small><small class="sub">Доступные команды зависят от прав токена.</small></div>' : "")+
    '<div class="actions">'+btn("Проверить обновления в GitHub","check-app-update","refresh")+'</div>'+
    '<div id="app-update-result" class="form" role="status" hidden></div></div>')+
    applicationSchedule()+
    panel("Служба Windows",'<div class="form form-area"><div class="actions">'+
    btn("Показать состояние службы","check-windows-service","server")+'</div>'+
    '<div id="windows-service-result" class="form" role="status" hidden></div></div>')
}
async function showApplicationStatus(button,isService) {
  button.disabled=true
  const result=$(isService ? "#windows-service-result" : "#app-update-result")
  result.hidden=false
  result.textContent=isService ? "Читаем состояние службы…" : "Проверяем GitHub…"
  try {
    const data=await api(isService ? "/api/application/service" : "/api/application/check-updates",{})
    if (!result.isConnected) return
    if (isService) {
      result.innerHTML='<p>'+ (data.installed ? (data.running ? "Служба установлена и работает." : "Служба установлена.") :
        "Служба пока отсутствует.")+'</p>'+
        (data.running && !nodeId ? '<a href="http://127.0.0.1:'+Number(data.port)+'/" target="_blank" rel="noopener">Открыть интерфейс службы</a>' : "")+
        (data.can_manage ? '<div class="actions">'+(data.installed ?
          btn("Удалить службу","manage-windows-service","trash","","remove") :
          btn("Установить службу","manage-windows-service","add","primary","install"))+'</div>' :
          '<p class="sub">Управление службой доступно из обычной переносимой версии.</p>')
    } else {
      result.innerHTML=data.available ?
        '<p>Доступна версия <strong>'+esc(data.version)+'</strong>. <a href="'+esc(data.link)+
        '" target="_blank" rel="noopener">Описание релиза</a></p>'+
        (data.installable ? '<p class="sub">'+(data.service ? "Служба" : "Диспетчер")+
          ' перезапустится автоматически. На время установки панель будет недоступна.</p>'+
          '<div class="actions">'+btn("Установить обновление","install-app-update","download","primary",data.version)+'</div>' :
          '<p class="sub">Для установки нужна сборка Windows x64 и подходящий пакет в выпуске GitHub.</p>') :
        '<p>Установлена актуальная версия.</p>'
    }
  } catch (error) {
    result.textContent=error.message
  } finally {
    button.disabled=false
  }
}
async function installApplicationUpdate(version) {
  openModal("Обновление диспетчера",'<p id="install-status" role="status">Загружаем версию '+esc(version)+' и проверяем SHA-256…</p>')
  const progress=$("#install-status")
  const staged=await api("/api/application/stage-update",{version,confirm:true})
  progress.textContent="Запускаем установку…"
  const installed=await api("/api/application/install-update",{id:staged.id,confirm:true})
  progress.textContent="Устанавливаем версию "+staged.version+". Панель откроется после перезапуска."
  for (let attempt=0;attempt<240;attempt++) {
    await new Promise(resolve=>setTimeout(resolve,1000))
    const health=await api("/api/health?update="+encodeURIComponent(staged.id)).catch(()=>null)
    if (health?.update?.ok===false) {
      modal.close()
      await refresh(true)
      showNotice("Ошибка установки. "+health.update.error,true)
      return
    }
    if (health?.version===staged.version && !health.installer_pid && (!installed.msi || health.update?.ok)) {
      location.reload()
      return
    }
  }
  modal.close()
  showNotice("Установка не подтверждена. Проверьте состояние программы.",true)
}
function updateSettingsPage() {
  return panel("Общие параметры",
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
    server.ras_port || server.temporary ? (server.temporary ? "Временный RAS" : esc((server.ras_host || server.host)+":"+server.ras_port))+
      (panelAccounts.can("cluster")?'<a class="sub rac-link" href="#servers?tab=overview&server='+esc(server.id)+'">Открыть кластер</a>':"") : "Отключён",
    '<div class="rowtools">'+btn("Проверить подключение","check-server","check","",server.id)+
      btn("Изменить","edit-server","edit","",server.id)+
      iconBtn("Удалить сервер","remove-server","trash",server.id)+"</div>",
  ] }))) : empty("server","Серверов 1С пока нет","Добавьте сервер для управления сеансами его баз.")
  return panel("Список серверов",body,btn("Добавить сервер","add-server","add","primary"),servers.length)
}
const publicationServerKinds={iis:"IIS",apache24:"Apache 2.4",apache22:"Apache 2.2"}
const publicationActions=["publication_check","publication_publish","publication_disable"]
const publicationServers=()=>state.publications?.servers || []
const publicationOf=base=>state.publications?.bases[base.id]
const defaultPublicationAlias=base=>state.publications?.aliases?.[base.id] || ""
const publicationFlags={clients:"Клиентские приложения",odata:"Стандартный OData",soap:"Веб-сервисы по умолчанию",
  http:"HTTP-сервисы по умолчанию"}
const publicationLookups=new WeakMap()
let publicationInventory=null
const publicationProfileKey=()=>JSON.stringify(publicationServers().map(({id,kind,conf,root,url,name})=>[id,kind,conf,root,url,name]))
async function loadPublicationInventory() {
  const key=publicationProfileKey()
  if (!publicationServers().length || publicationInventory?.key===key && publicationInventory.loading) return
  const scan={key,loading:true,publications:[],errors:[]}
  publicationInventory=scan
  if (page==="settings/publications") render()
  try {
    Object.assign(scan,await api("/api/publications/inventory",{}))
  } catch (error) {
    scan.errors=[error.message]
  } finally {
    scan.loading=false
    if (page==="settings/publications" && publicationInventory===scan) render()
  }
}
function publicationInventoryPanel() {
  const scan=publicationInventory?.key===publicationProfileKey() ? publicationInventory : null
  const rows=(scan?.publications || []).map(item=>{
    const location=item.urls.length ? item.urls.map(url=>'<a class="path" href="'+esc(url)+
      '" target="_blank" rel="noopener noreferrer">'+esc(url)+'</a>').join("<br>") : esc(item.virtual)
    const flags=[["clients","Клиент"],["odata","OData"],["soap","SOAP"],["http","HTTP"],
      ["soap_extensions","SOAP расширений"],["http_extensions","HTTP расширений"]]
      .filter(([key])=>item[key]).map(([,label])=>label)
    return {cells:[
      '<strong>'+esc(item.server+" · "+item.site)+'</strong><div>'+location+'</div>'+
        '<div class="sub path">'+esc(item.directory)+'</div>',
      item.bases.length ? item.bases.map(base=>btn(base.name,"base-publication","","",base.id)).join(" ") :
        '<span class="path">'+esc(item.base)+'</span><div class="sub">Вне реестра</div>',
      esc(flags.join(", ") || "Флажки доступа выключены")+
        (item.manageable ? "" : '<div class="sub">Просмотр</div>'),
    ]}
  })
  const errors=(scan?.errors || []).map(error=>'<p class="notice err">'+esc(error)+'</p>').join("")
  const body=!scan || scan.loading ? '<div class="sub" role="status">Читаю конфигурацию веб-серверов…</div>' :
    errors+(rows.length ? table(["Публикация","База","Доступ"],rows) :
      empty("server","Публикации 1С не найдены","Проверьте конфигурацию и доступ к папкам с default.vrd."))
  return panel("Найденные публикации",body,
    btn("Считать публикации","scan-publications","refresh","","",!scan || scan.loading),
    scan && !scan.loading ? rows.length : null)
}
function publicationSettingsPage() {
  const profiles=publicationServers()
  const rows=profiles.map(profile=>({cells:[
    '<strong>'+esc(profile.name)+'</strong><div class="sub">'+esc(publicationServerKinds[profile.kind])+'</div>',
    esc(titleForPlatform(profile.platform)),
    '<span class="path">'+esc(profile.root)+'</span>',
    '<div class="rowtools">'+btn("Изменить","edit-publication-server","edit","",profile.id)+
      iconBtn("Удалить профиль веб-сервера","remove-publication-server","trash",profile.id)+'</div>',
  ]}))
  return panel("Веб-серверы",
    profiles.length ? table(["Профиль","Платформа","Папка публикаций",""],rows) :
      empty("server","Веб-серверы не настроены","Добавьте локальный IIS или Apache, чтобы публиковать базы."),
    btn("Добавить веб-сервер","add-publication-server","add","primary"))+
    (profiles.length ? publicationInventoryPanel() : "")
}
function publicationRestartScript(kind) {
  if (kind==="iis") return "$ErrorActionPreference = 'Stop'\nRestart-Service -Name 'W3SVC' -ErrorAction Stop"
  return [
    "$ErrorActionPreference = 'Stop'",
    "$context = Get-Content -LiteralPath $env:DISPATCHER_CONTEXT -Raw -Encoding UTF8 | ConvertFrom-Json",
    "$conf = $context.publication.conf",
    "$httpd = Join-Path (Split-Path (Split-Path $conf)) 'bin\\httpd.exe'",
    "& $httpd -t -f $conf",
    "if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }",
    "& $httpd -k restart -f $conf",
    "exit $LASTEXITCODE"
  ].join("\n")
}
function publicationServerForm(profile) {
  const kinds=Object.entries(publicationServerKinds).map(([id,name])=>({id,name}))
  const platforms=state.platforms.map(path=>({id:path,name:titleForPlatform(path)+" · "+path}))
  const pathField=(name,value,kind,required=false)=>pathControl(
    '<input name="'+name+'" value="'+esc(value)+'"'+(required ? ' required' : '')+'>',kind)
  openModal(profile ? "Изменить веб-сервер" : "Добавить веб-сервер",
    '<form class="form" data-form="'+(profile ? "edit-publication-server" : "add-publication-server")+
    '" data-id="'+esc(profile?.id)+'"><label>Название<input name="name" required maxlength="200" value="'+esc(profile?.name)+'"></label>'+
    '<label>Веб-сервер<select name="kind" aria-label="Веб-сервер">'+selectOptions(kinds,profile?.kind || "iis",item=>item.name)+
    '</select></label>'+
    '<label>Платформа для публикации<select name="platform" required><option value="">Выберите установленную платформу</option>'+
    selectOptions(platforms,profile?.platform || state.platform,item=>item.name)+'</select>'+
    '<small>На компьютере веб-сервера должен быть установлен модуль веб-расширения 1С.</small></label>'+
    '<label>Корневая папка публикаций'+pathField("root",profile?.root,"folder",true)+'</label>'+
    '<label data-apache-conf>Файл конфигурации Apache'+pathField("conf",profile?.conf,"file")+'</label>'+
    '<label>Сценарий перезапуска PowerShell<textarea name="restart_script" rows="8" maxlength="32768" spellcheck="false"></textarea>'+
    '<small>Запускается после изменения публикации. Очистите поле, чтобы отключить перезапуск.</small></label>'+
    btn("Сгенерировать сценарий","generate-publication-restart","refresh")+actions("Сохранить")+'</form>')
  const form=$("form",modal)
  const editor=form.elements.restart_script
  const generated=publicationRestartScript(form.elements.kind.value)
  editor.value=profile?.restart ? "& '"+profile.restart.replaceAll("'","''")+"'\nexit $LASTEXITCODE" :
    (profile?.restart_script ?? generated)
  editor.dataset.template=generated
  syncPublicationServer(form)
}
function syncPublicationServer(form) {
  const editor=form.elements.restart_script
  const generated=publicationRestartScript(form.elements.kind.value)
  if (editor.value===editor.dataset.template) editor.value=generated
  editor.dataset.template=generated
  const apache=form.elements.kind.value!=="iis"
  $("[data-apache-conf]",form).hidden=!apache
  form.elements.conf.disabled=!apache
  form.elements.conf.required=apache
}
function publicationSummary(entry) {
  if (!entry) return '<p>Публикация не настроена.</p>'
  const labels={unknown:"Нет подтверждённого состояния",published:"Зарегистрирована",disabled:"Отключена"}
  return (entry.url ? '<p><a href="'+esc(entry.url)+'" target="_blank" rel="noopener noreferrer">'+esc(entry.url)+'</a></p>' :
    '<p>'+esc(entry.virtual || "/"+entry.alias+"/")+'</p>')+
    (entry.site ? '<p class="sub">'+esc(entry.server+" · "+entry.site)+'</p>' : "")+
    '<p class="sub path">'+esc(entry.directory)+'</p><p>'+esc(labels[entry.status] || labels.unknown)+
    (entry.checked ? ' · '+esc(date(entry.checked,true)) : "")+'</p>'
}
function publicationTools(base) {
  const entry=publicationOf(base)
  return '<div class="form"><div data-publication-observed>'+publicationSummary(entry)+'</div><div class="actions">'+
    (publicationServers().length ? btn("Настроить публикацию","edit-publication","settings","",base.id) :
      '<a class="btn" href="#settings/publications" data-cmd="close">Настроить веб-сервер</a>')+
    (entry ? publicationActions.map(id=>
      '<button class="btn" type="button" data-cmd="base-operation" data-id="'+esc(base.id)+
      '" data-action="'+id+'">'+esc(actionName(id))+'</button>').join("") : "")+
    '</div></div>'
}
function choosePublication(base, matches, alias="") {
  const saved=publicationOf(base)
  const sameName=name=>matches.filter(item=>item.alias.toLowerCase()===name.toLowerCase())
  if (alias) {
    const named=sameName(alias)
    return named.length===1 ? named[0] : null
  }
  const bound=saved && sameName(saved.alias).find(item=>item.server_id===saved.server_id)
  if (bound) return bound
  const preferred=sameName(defaultPublicationAlias(base))
  return preferred.length===1 ? preferred[0] : matches.length===1 ? matches[0] : null
}
async function observePublication(base) {
  const summary=$("[data-publication-observed]",modal)
  if (!publicationServers().length) return
  try {
    const result=await api("/api/publications/discover",{base_ids:[base.id]})
    if (!summary.isConnected || !modal.open) return
    const matches=result.bases[base.id]
    const published=choosePublication(base,matches)
    if (published) summary.innerHTML=publicationSummary(published)
    else if (matches.length) summary.innerHTML=matches.map(publicationSummary).join("")
    else if (result.errors.length) summary.textContent=result.errors.join(" · ")
  } catch (error) {
    if (summary.isConnected && modal.open) summary.textContent=error.message
  }
}
function publicationForm(bases, batch=false) {
  const single=batch ? null : bases[0]
  const entry=single && publicationOf(single)
  const profiles=publicationServers()
  const aliasInput=(base,name)=>'<input name="'+name+'" data-publication-alias="'+esc(base.id)+
    '" value="'+esc(publicationOf(base)?.alias || defaultPublicationAlias(base))+
    '" required maxlength="63" pattern="[A-Za-z0-9][A-Za-z0-9_\\-]{0,62}">'
  openModal(batch ? "Настроить публикации выбранных баз" : "Настроить публикацию · "+single.name,
    '<form class="form" data-form="'+(batch ? "publication-batch-settings" : "publication-settings")+'">'+
    '<label>Веб-сервер<select name="server_id" required><option value="">Выберите профиль</option>'+
    selectOptions(profiles,entry?.server_id || (profiles.length===1 ? profiles[0].id : ""),profile=>profile.name)+
    '</select></label>'+
    (batch ? '<fieldset><legend>Имена публикаций</legend><div class="form">'+bases.map(base=>
      '<label>'+esc(base.name)+'<input type="hidden" name="base_ids" value="'+esc(base.id)+'">'+
      aliasInput(base,"alias:"+base.id)+'</label>').join("")+'</div></fieldset>' :
      '<input type="hidden" name="base_id" value="'+esc(single.id)+'"><label>Имя публикации'+aliasInput(single,"alias")+'</label>')+
    '<div class="sub" data-publication-discovery role="status" hidden></div>'+
    '<label>Шаблон VRD'+pathControl('<input name="template" value="'+esc(entry?.template)+'">',"file")+
    '<small>Используйте шаблон для изменения параметров существующей публикации или выбора отдельных сервисов.</small></label>'+
    '<fieldset><legend data-publication-flags>Для новой публикации без шаблона</legend>'+Object.entries(publicationFlags).map(([name,label])=>
      '<label class="risk-check neutral"><input type="checkbox" name="'+name+'"'+((entry?.[name] ?? name==="clients") ? " checked" : "")+
      '><span>'+label+'</span></label>').join("")+'</fieldset>'+
    actions("Сохранить",entry ? btn("Отвязать настройки","remove-publication","","",single.id) : "")+'</form>')
  readPublicationForm($("form",modal))
}
async function readPublicationForm(form) {
  const server=form.elements.server_id
  const submit=$('[type="submit"]',form)
  const note=$("[data-publication-discovery]",form)
  const base_ids=[...form.querySelectorAll("[data-publication-alias]")].map(field=>field.dataset.publicationAlias)
  const request=String(Number(form.dataset.publicationRequest || 0)+1)
  form.dataset.publicationRequest=request
  const current=()=>form.isConnected && modal.open && form.dataset.publicationRequest===request
  publicationLookups.delete(form)
  submit.disabled=true
  try {
    const result=await api("/api/publications/discover",{base_ids,server_id:server.value})
    if (!current()) return
    if (!server.value) {
      const profiles=new Set(Object.values(result.bases).flat().filter(item=>item.manageable).map(item=>item.server_id))
      if (profiles.size===1) server.value=[...profiles][0]
    }
    publicationLookups.set(form,result)
    renderPublicationLookup(form,result)
  } catch (error) {
    if (!current()) return
    note.textContent=error.message
    note.hidden=false
  } finally {
    if (current()) submit.disabled=false
  }
}
function renderPublicationLookup(form,result) {
  const server=form.elements.server_id.value
  const fields=[...form.querySelectorAll("[data-publication-alias]")]
  const single=form.dataset.form==="publication-settings"
  const notices=[...result.errors]
  for (const field of fields) {
    const base=idOf(state.bases,field.dataset.publicationAlias)
    const saved=publicationOf(base)
    const entries=result.bases[base.id].filter(item=>!server || item.server_id===server)
    const matches=entries.filter(item=>item.manageable)
    const published=choosePublication(base,matches,field.dataset.manual ? field.value : "")
    const bound=saved?.server_id===server ? saved : null
    if (!field.dataset.manual)
      field.value=published?.alias || bound?.alias || defaultPublicationAlias(base)
    if (published) {
      notices.push(base.name+" · /"+published.alias+"/ · параметры считаны из default.vrd")
      if (single) {
        notices.push("Веб-сервисы расширений — "+(published.soap_extensions ? "включены" : "выключены")+
          " · HTTP-сервисы расширений — "+(published.http_extensions ? "включены" : "выключены"))
      }
    } else if (matches.length>1) {
      notices.push(base.name+" · выберите веб-сервер или укажите одно из имён: "+matches.map(item=>item.alias).join(", "))
    } else if (entries.length) {
      notices.push(base.name+" · найдены публикации для просмотра: "+entries.map(item=>item.site+" "+item.virtual).join(", "))
    }
    if (single) {
      $("[data-publication-flags]",form).textContent=published ? "Параметры существующей публикации" : "Для новой публикации без шаблона"
      for (const name of Object.keys(publicationFlags)) {
        const checkbox=form.elements[name]
        if (published || !checkbox.dataset.manual) checkbox.checked=published?.[name] ?? bound?.[name] ?? name==="clients"
        checkbox.disabled=Boolean(published)
      }
    }
  }
  const note=$("[data-publication-discovery]",form)
  note.textContent=notices.join(" · ")
  note.hidden=!notices.length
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
    '</div><small>Укажите порт RAS для раздела «Серверы 1С» и резервного подключения. Стандартный порт — 1545.</small>'+
    '<label class="risk-check neutral"><input type="checkbox" name="temporary" '+(server?.temporary ? "checked" : "")+'><span>Запускать временный RAS вместо постоянного. Порт откроется на компьютере Диспетчера и может быть доступен по сети. Ограничьте входящие подключения брандмауэром. Остановка через 2 минуты без запросов.</span></label></div>'+
    '<div class="light-section"><h3>Доступ к кластеру</h3><div class="formcols">'+
    input("Имя администратора","cluster_user",server?.cluster_user,'maxlength="256" autocomplete="off"')+
    input("Пароль","cluster_password","",'type="password" maxlength="512" autocomplete="new-password"'+
      (server?.has_password ? ' placeholder="Оставить прежний"' : ""))+'</div>'+
    (server?.has_password ? '<label class="risk-check neutral"><input type="checkbox" name="clear_password"><span>Удалить сохранённый пароль</span></label>' : "")+
    '</div>'+connectionFormActions()+'</form>')
  const fields=modal.querySelector("form").elements
  function selectRasMode(){
    fields.ras_port.disabled=fields.ras_host.disabled=fields.temporary.checked
  }
  fields.temporary.addEventListener("change",selectRasMode)
  selectRasMode()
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
  return panel("Глобальные настройки резервирования",
    '<form class="form form-area" data-form="backup-policy">'+backupMethodField(state.backup_defaults?.backup_method || "dt")+
    '<small>Для резервирования средствами СУБД выберите подключение в карточке каждой серверной базы. Для файловых баз 1С 8 создаётся DT.</small>'+
    '<div class="related"><a href="#settings">Хранение копий</a><a href="#settings/sql">Настроить подключение к СУБД</a></div>'+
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
  return panel("Список подключений",body,btn("Добавить подключение","add-sql","add","primary"),profiles.length)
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
    body.temporary=Boolean(body.temporary)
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
  return panel("Сохранённые группы", '<div class="form-area policy-group-picker">'+existing+'</div>') + editor
}
const mcpRights = {
  data_read: "Чтение данных",
  data_write: "Запись данных",
  config_read: "Чтение конфигурации",
  config_write: "Изменение конфигурации",
  job_read: "Просмотр операций",
  job_run: "Запуск и управление операциями",
  schedule_read: "Просмотр расписания",
  schedule_write: "Изменение расписания",
  settings_read: "Чтение настроек базы",
  settings_write: "Изменение настроек базы",
}
const mcpActions = {
  token_issued: "Выпуск токена",
  token_revoked: "Отзыв токена",
  base_grant_removed: "Отзыв прав на базу",
  unknown_tool: "Неизвестный инструмент",
}
function mcpPermissionSummary(permissions) {
  const titles=new Map(mcpState.permission_groups.map(g=>[g.key,g.title]))
  function section(label,keys) {
    if (!keys.length) return ""
    return '<div class="mcp-permissions"><strong>'+esc(label)+'</strong>'+
      [["read","Чтение"],["write","Запись"]].map(([mode,title])=>{
        const items=keys.filter(k=>k.endsWith("."+mode)).map(k=>titles.get(k.split(".")[0]) || k)
        return items.length ? '<div>'+title+' · '+esc(items.join(", "))+'</div>' : ""
      }).join("")+'</div>'
  }
  return Object.entries(permissions.bases).map(([id,keys])=>section(idOf(state.bases,id)?.name || "Удалённая база",keys)).join("")+
    section("Диспетчер",permissions.common)+section("Windows",permissions.windows)
}
function mcpTokenRights(token,grants) {
  if (!token.permissions) return (grants ? '<ul class="mcp-grants">'+grants+'</ul>' : "")+
    (token.tools ? '<details class="mcp-review"><summary>Отдельные инструменты · '+token.tools.length+'</summary>'+
      '<code>'+esc(token.tools.join(", "))+'</code></details>' : "")
  const p=token.permissions
  return '<details class="mcp-review"><summary>Баз · '+Object.keys(p.bases).length+' / Общих прав · '+p.common.length+
    ' / Windows · '+p.windows.length+'</summary>'+mcpPermissionSummary(p)+'</details>'
}
const mcpStatuses = {
  denied: ["Отказано в доступе", "fail"],
  uncertain: ["Результат не подтверждён", "wait"],
}
function mcpPage() {
  const create = btn("Выдать токен", "mcp-issue", "add", "primary", "", !mcpState || Boolean(mcpState.error))
  const heading=head("MCP",create)+'<nav class="view-switch mcp-views" aria-label="Разделы MCP">'+
    [["activity","#mcp","Активность"],["journal","#mcp?view=journal","Журнал MCP"],["tokens","#mcp?view=tokens","Токены доступа"],
     ["nodes",nodeId ? "/#nodes" : "#nodes","Связи диспетчеров"]].map(([key,url,label])=>
      '<a href="'+url+'"'+(key===mcpView ? ' aria-current="page"' : "")+'>'+label+'</a>').join("")+'</nav>'
  if (mcpView==="activity") return heading+'<div id="mcp-activity"></div>'
  if (!mcpState || mcpState.error)
    return heading + '<p class="panel form-area" role="status">'+esc(mcpState?.error || "Загрузка…")+'</p>'
  const catalog = new Map(mcpState.tool_catalog.map(item => [item.name, item]))
  const tokenRows = mcpState.tokens.map(token => {
    const grants = Object.entries(token.grants).map(([id, rights]) => {
      const base = idOf(state.bases, id)
      return "<li>"+esc(base?.name || "Удалённая база")+" · "+esc(rights.map(right=>mcpRights[right]).join(", "))+"</li>"
    }).join("")
    const legacy = token.legacy==="admin" ? " · CLI, полный доступ к агенту" : ""
    const profile = token.os_profile ? '<div>'+esc("Профиль ОС · "+token.os_profile.split(":")[0])+'</div>' : ""
    return {cells: [
      '<strong>'+esc(token.owner)+'</strong><div class="sub">'+esc(token.id.slice(0,8)+legacy)+'</div>'+
        (token.clients?.length ? '<div class="mcp-known"><strong>Последние клиенты</strong>'+
          token.clients.map(c=>'<div>'+esc(c.name)+' '+esc(c.version)+'</div>').join("")+'</div>' : ""),
      esc(date(token.created)),
      token.super_access ? '<strong>Супер-токен · полный доступ</strong>' :
        profile+mcpTokenRights(token,grants),
      '<div class="actions">'+btn("Проверить права","mcp-access","check","",token.id)+
        (token.permissions && !token.super_access ? btn("Выдать по образцу","mcp-template","add","",token.id) : "")+
        btn("Отозвать", "mcp-revoke", "", "danger", token.id)+'</div>',
    ]}
  })
  const eventRows = mcpState.events.map(event => {
    const [label, tone] = mcpStatuses[event.status] || statuses[event.status] || [event.status, ""]
    return {cells: [
      esc(date(event.started, true)),
      esc(event.owner)+'<div class="sub">'+esc(event.token_id.slice(0,8))+'</div>'+
        (event.client_name ? '<div class="mcp-known">'+esc(event.client_name)+' '+esc(event.client_version)+'</div>' : ""),
      esc(mcpActions[event.action] || catalog.get(event.action)?.description || event.action)+
        (catalog.has(event.action) ? '<code class="sub">'+esc(event.action)+'</code>' : ""),
      esc(event.base_name || event.base_id || "")+(event.target ? '<div class="event-target">'+esc(event.target)+'</div>' : event.base_id ? "" : "—"),
      '<span class="badge '+tone+'">'+esc(label)+'</span>',
    ]}
  })
  const paging = (mcpBefore ? btn("К последним", "mcp-journal", "", "", "latest") : "") +
    (mcpState.next_before ? btn("Более ранние", "mcp-journal", "", "", mcpState.next_before) : "")
  if (mcpView==="tokens") return heading+
    panel("Действующие токены", tokenRows.length ? table(["Владелец","Выдан","Права","Действия"], tokenRows) :
      empty("mcp","Нет действующих токенов","Выдайте именной токен и выберите права доступа."),"",tokenRows.length)
  return heading+panel("События доступа", eventRows.length ? table(["Время","Владелец и клиент","Действие","Объект","Результат"], eventRows) +
      (paging ? '<div class="form-area actions">'+paging+'</div>' : "") :
      empty("jobs","Журнал пуст","Здесь появятся вызовы инструментов, выпуск и отзыв токенов."))
}
const mcpGroupActions = {
  cards: "Просматривать и менять карточки баз",
  data: "Запрашивать и изменять данные 1С, проводить документы",
  metadata: "Изучать и изменять метаданные и код модулей 1С",
  rag: "Искать по коду 1С и обновлять поисковый индекс",
  roles: "Сравнивать права и изменять роли 1С",
  users: "Управлять учётными записями и паролями 1С",
  extensions: "Проверять, включать и удалять расширения",
  repository: "Подключать хранилище, захватывать объекты и сохранять версии",
  config: "Выгружать и загружать конфигурацию, обновлять базу данных",
  dt: "Выгружать базу в DT, восстанавливать её и создавать файловую базу",
  jobs: "Проверять фоновые задания и настраивать регламентные задания 1С",
  events: "Читать события журнала регистрации 1С",
  sessions: "Завершать сеансы, блокировать вход и регламентные задания",
  operations: "Запускать, отслеживать и отменять операции Диспетчера",
  schedules: "Просматривать и менять расписания операций Диспетчера",
  settings: "Настраивать базу, её обновление и веб-публикацию",
  bindings: "Проверять назначенные сценарии обслуживания и читать их журналы",
  designer: "Запускать и останавливать агент Конфигуратора, подключать его к базе",
  command: "Выполнять произвольные команды агента Конфигуратора",
  registry: "Просматривать весь реестр, добавлять базы и управлять группами",
  storage: "Настраивать, проверять и удалять хранилища архивов",
  publication: "Читать и менять сценарий перезапуска веб-сервера",
  dispatcher: "Менять общие настройки, профили, правила копирования и обновления",
  techlog: "Включать, анализировать и очищать технологический журнал 1С",
  cluster: "Просматривать базы и процессы кластера, выключать рабочие процессы",
  agent: "Проверять, запускать и останавливать службы агента 1С",
  program: "Запускать любые программы с правами Диспетчера",
}
function mcpGroupAction(group,read,write) {
  switch (group.key) {
    case "diagnostics": return read.includes("os_status") ? "Проверять права профиля, нагрузку и события Windows" : "Проверять права профиля Windows"
    case "files": return write.length ? "Работать с файлами в каталогах профиля" : "Просматривать файлы в каталогах профиля"
    case "v8unpack": return write.length ? "Разбирать и собирать файлы 1С без платформы (v8unpack)" : "Просматривать блоки файлов 1С (v8unpack)"
    case "services": return write.length ? "Управлять службами Windows в рамках профиля" : "Проверять состояние служб Windows"
    case "scripts": return write.length ? "Управлять сценариями PowerShell в рамках профиля" : "Проверять сценарии PowerShell"
    case "processes": return write.length ? "Управлять выполнением команд и процессов" : "Просматривать процессы Windows"
    default: return mcpGroupActions[group.key] || group.title
  }
}
const mcpServiceActions = {
  manage_1c_agent_service: {
    scope:"common", key:"agent",
    read:"Показать службы агента 1С и их состояние.",
    write:"Запустить, остановить или перезапустить службу агента 1С.",
  },
  os_service: {
    scope:"windows", key:"services",
    read:"Проверить состояние службы Windows.",
    write:"Изменить состояние службы Windows в пределах прав профиля.",
  },
}
function mcpToolList(names,catalog,{mode,permissions}={}) {
  return '<ul class="mcp-tools">'+names.map(name=>{
    let description=catalog.get(name)?.description
    const service=mcpServiceActions[name]
    if (service && mode) description=service[mode]
    else if (service && permissions) {
      const modes=["read","write"].filter(m=>permissions[service.scope].includes(service.key+"."+m))
      description=modes.map(m=>service[m]).join(" ") || description
    }
    return '<li>'+esc(description)+'<code>'+esc(name)+'</code></li>'
  }).join("")+'</ul>'
}
function accessBreakdown(entries,common,unavailable=[],permissions) {
  const catalog=new Map(mcpState.tool_catalog.map(item=>[item.name,item]))
  const section=(title,names)=>'<details><summary>'+esc(title)+' · '+names.length+'</summary>'+
    mcpToolList(names,catalog,{permissions})+'</details>'
  return Object.entries(entries).map(([id,names])=>section(idOf(state.bases,id)?.name || "Удалённая база",names)).join("")+
    section("Глобальные и ОС",common)+(unavailable.length ? section("Недоступны",unavailable) : "")
}
async function inspectMcpToken(id) {
  const token=idOf(mcpState.tokens,id)
  if (!token) return
  openModal("Действующие права · "+token.owner,'<div class="form" id="effective-rights" role="status">Проверяем права…</div>')
  const box=$("#effective-rights")
  try {
    const data=await api("/api/mcp/access",{id})
    box.innerHTML='<p>Доступ по правам токена. Подключение к 1С проверяется при вызове.</p>'+
      (token.permissions ? mcpPermissionSummary(token.permissions) : "")+accessBreakdown(data.bases,data.common,data.unavailable,token.permissions)
  } catch (e) { box.textContent=e.message }
}
function mcpIssueForm(template=null) {
  const {permission_groups:groups, tool_catalog, os_profiles:profiles}=mcpState
  const bases=state.bases
  const catalog=new Map(tool_catalog.map(item=>[item.name,item]))
  const permissions=structuredClone(template?.permissions || {bases:{},common:[],windows:[]})
  permissions.windows=[]
  const tabs={bases:"Базы 1С",common:"Диспетчер",windows:"Windows"}
  let scope="bases", base=idOf(bases,Object.keys(permissions.bases)[0]) || bases[0]
  openModal("Выдать токен MCP", '<form class="form" data-form="mcp-issue">'+
    (nodeId ? '<p class="impact-warning">Токен будет работать только через эту связь до завершения управления.</p>' : '')+
    '<div class="mcp-owner"><label>Владелец<input name="owner" maxlength="120" required></label>'+
    '<label>Режим доступа<select name="mode"><option value="scoped">По группам</option>'+
    '<option value="super">Супер-токен · полный доступ</option></select></label></div>'+
    '<p class="risk-check" id="mcp-super-summary" hidden>Все инструменты для текущих и будущих баз, управление Windows и запуск любых программ с правами Диспетчера.</p>'+
    '<div class="mcp-scope" id="mcp-scoped-access">'+
    (template ? '<p class="notice-inline">Образец · '+esc(template.owner)+'. Старый токен продолжает действовать. Права Windows выберите заново.</p>' : "")+
    '<div class="mcp-tabs" role="group" aria-label="Область доступа">'+Object.entries(tabs).map(([key,title])=>
      '<button type="button" data-scope="'+key+'">'+title+'</button>').join("")+'</div>'+
    '<div class="mcp-workspace"><div class="mcp-bases"><input type="search" aria-label="Найти базу" placeholder="Найти базу" autocomplete="off">'+
    '<div data-base-list role="group" aria-label="Базы 1С"></div></div>'+
    '<div class="mcp-functions"><strong data-current-base></strong>'+
    '<p data-global-notice hidden>Общие права действуют на весь Диспетчер, независимо от выбора баз.</p>'+
    '<div data-windows hidden><label>Профиль ОС<select name="os_profile"><option value="">Без профиля</option>'+
    profiles.map(p=>'<option value="'+esc(p.name)+'">'+esc(p.name)+'</option>').join("")+'</select></label>'+
    '<p class="sub">'+(profiles.length ? 'Профиль ограничивает доступные действия. При смене профиля права Windows сбросятся.' :
      'Добавьте профиль в файл mcp-os.json на сервере Диспетчера.')+'</p></div>'+
    '<div class="mcp-matrix"></div></div></div>'+
    '<p class="risk-check" data-program-warning hidden>Запущенная программа получит права учётной записи Диспетчера без ограничений токена по каталогам и базам.</p>'+
    '<p class="risk-check" data-command-warning hidden>Произвольные команды агента могут изменять конфигурацию и данные выбранных баз.</p>'+
    '<details class="mcp-review"><summary data-access-totals></summary><div data-access-preview></div></details>'+
    '</div>'+actions("Выдать токен")+'</form>')
  const form=$('[data-form="mcp-issue"]',modal)
  form.elements.owner.value=template?.owner || ""
  form.permissions=permissions
  const find=selector=>$(selector,form)
  const search=find('[type="search"]'), list=find("[data-base-list]"), matrix=find(".mcp-matrix")
  const visibleBases=()=>bases.filter(b=>b.name.toLowerCase().includes(search.value.trim().toLowerCase()))
  const selected=()=>scope==="bases" ? permissions.bases[base?.id] || [] : permissions[scope]
  function baseList() {
    list.innerHTML=visibleBases().map(b=>'<button type="button" data-base-choice="'+esc(b.id)+'" aria-pressed="'+(b===base)+
      '"><span>'+esc(b.name)+'</span><small aria-hidden="true"></small></button>').join("") ||
      '<p class="sub">'+(bases.length ? "Базы не найдены" : "Нет зарегистрированных баз")+'</p>'
  }
  function summary() {
    const {bases,common,windows}=permissions
    for (const button of list.children) {
      if (!button.dataset.baseChoice) continue
      button.setAttribute("aria-pressed",String(button.dataset.baseChoice===base?.id))
      $("small",button).textContent=bases[button.dataset.baseChoice]?.length || ""
    }
    const keys=Object.values(bases).flat()
    const count=keys.length+common.length+windows.length
    find("[data-access-totals]").textContent=count ?
      "Проверить выбор · баз "+Object.keys(bases).length+" · общих прав "+common.length+" · Windows "+windows.length :
      "Выберите права для токена"
    find("[data-access-preview]").innerHTML=count ? mcpPermissionSummary(permissions) :
      "Чтение и запись выдаются независимо. Раскройте строку, чтобы увидеть инструменты и их назначение."
    find("[data-program-warning]").hidden=!windows.includes("program.write")
    find("[data-command-warning]").hidden=!keys.includes("command.write")
    const full=form.elements.mode.value==="super"
    find("#mcp-scoped-access").hidden=full
    find("#mcp-super-summary").hidden=!full
    find('[type="submit"]').disabled=!full && !count
  }
  function render() {
    for (const tab of form.querySelectorAll("[data-scope]"))
      tab.setAttribute("aria-pressed",String(scope===tab.dataset.scope))
    find(".mcp-bases").hidden=find("[data-current-base]").hidden=scope!=="bases"
    find("[data-current-base]").textContent=base?.name || "Выберите базу"
    find("[data-global-notice]").hidden=scope!=="common"
    find("[data-windows]").hidden=scope!=="windows"
    const profile=profiles.find(p=>p.name===form.elements.os_profile.value)
    const osGroups=permissions.windows.includes("program.write") ? profile?.groups : profile?.restricted
    const rows=groups.filter(g=>g.scope===scope).map(g=>{
      const cells=[], descriptions=[], tools={}
      for (const [mode,title] of [["read","Чтение"],["write","Запись"]]) {
        const key=g.key+"."+mode
        const names=scope==="windows" ? (g.key==="program" ? profile?.groups : osGroups)?.[key] || [] :
          g[mode].filter(n=>scope!=="bases" || base && (!catalog.get(n).kinds.length || catalog.get(n).kinds.includes(base.kind)))
        tools[mode]=names
        if (names.length) descriptions.push('<div><strong>'+title+'</strong>'+mcpToolList(names,catalog,{mode})+'</div>')
        cells.push(names.length ? '<td><label><input type="checkbox" aria-label="'+esc(title+" · "+g.title)+
          '" data-permission="'+key+'"'+(selected().includes(key) ? " checked" : "")+'></label></td>' :
          '<td title="Недоступно">—</td>')
      }
      return descriptions.length ? '<tr><th scope="row"><details><summary>'+esc(mcpGroupAction(g,tools.read,tools.write))+'</summary>'+
        descriptions.join("")+'</details></th>'+cells.join("")+'</tr>' : ""
    }).join("")
    matrix.innerHTML=rows ? '<table aria-label="Права по группам"><thead><tr><th>Что разрешить</th><th>Чтение</th><th>Запись</th></tr></thead>'+
      '<tbody>'+rows+'</tbody></table>' : ""
    matrix.hidden=!rows
    matrix.scrollTop=0
    summary()
  }
  search.addEventListener("input",()=>{
    if (!visibleBases().includes(base)) base=visibleBases()[0]
    baseList()
    render()
  })
  form.addEventListener("click",event=>{
    const button=event.target.closest("[data-base-choice],[data-scope]")
    if (!button) return
    if (button.dataset.scope) scope=button.dataset.scope
    else base=idOf(bases,button.dataset.baseChoice)
    render()
  })
  form.addEventListener("change",({target})=>{
    if (target.name==="os_profile") {
      permissions.windows=[]
      render()
    } else if (target.dataset.permission) {
      const key=target.dataset.permission
      const next=target.checked ? [...selected(),key] : selected().filter(k=>k!==key)
      if (key==="program.write") {
        const profile=profiles.find(p=>p.name===form.elements.os_profile.value)
        permissions.windows=target.checked ? next : next.filter(k=>profile.restricted[k])
        render()
        find('[data-permission="program.write"]')?.focus()
      } else if (scope!=="bases") permissions[scope]=next
      else if (next.length) permissions.bases[base.id]=next
      else delete permissions.bases[base.id]
    }
    summary()
  })
  baseList()
  render()
}
function mcpIssued(token) {
  openModal("Токен MCP выдан", '<div class="form"><p>Скопируйте токен. Он показан один раз.</p>'+
    '<label>URL MCP<input readonly value="'+esc(nodeMcpUrl)+'"></label><label>Токен<input id="mcp-secret" readonly value="'+esc(token)+'"></label>'+
    '<div class="form-actions">'+btn("Скопировать токен", "mcp-copy", "", "primary")+btn("Закрыть","close","")+'</div></div>')
  $("#mcp-secret").select()
}
const pages = {
  bases: basesPage,
  jobs: jobsPage,
  schedules: schedulePage,
  mcp: mcpPage,
  servers: () => '<div id="servers-tools"></div>',
  backups: () => '<div id="backup-tools"></div>',
  server: () => '<div id="server-tools"></div>',
  packages: packagesPage,
  settings: settingsPage,
  "settings/appearance": () => window.dispatcherThemes.page(),
  "settings/update": updateSettingsPage,
  "settings/platform": thinClientsPage,
  "settings/group": groupSettingsPage,
  "settings/servers": serversPage,
  "settings/publications": publicationSettingsPage,
  "settings/backup": backupSettingsPage,
  "settings/sql": sqlSettingsPage,
  nodes: nodeDirectory.page,
  users: panelAccounts.page,
  "settings/archives": archiveStoragesPage,
  "settings/application": applicationSettingsPage,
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
function readDismissedDeliveries() {
  try {
    const ids=JSON.parse(localStorage.getItem(deliveryDismissKey) || "[]")
    return new Set(Array.isArray(ids) ? ids : [])
  } catch {
    return new Set()
  }
}

function renderDeliveryNotice() {
  const visible=(state?.delivery_problems || []).some(id=>!dismissedDeliveries.has(id))
  let banner=$("#delivery-notice")
  if (visible && !banner) {
    $("#content").insertAdjacentHTML("beforebegin",
      '<div id="delivery-notice" class="notice err" role="region" aria-label="Передача копий">'+
      '<div role="status">Есть задержки или ошибки передачи копий. '+
      '<a href="#jobs">Проверить журнал операций</a></div>'+
      iconBtn("Скрыть предупреждение о передаче копий","dismiss-delivery","close","")+'</div>')
    banner=$("#delivery-notice")
  }
  if (banner) banner.hidden=!visible
}

window.addEventListener("storage", event => {
  if (event.key!==deliveryDismissKey) return
  dismissedDeliveries=readDismissedDeliveries()
  renderDeliveryNotice()
})

function render() {
  if (!state) return
  const content=pages[page]()
  const inSettings=Object.hasOwn(settingsSections,page)
  const help=page==="settings" ? settingsHelp() : ""
  const body=inSettings && panelAccounts.visible("settings") ?
    '<div class="settings-layout'+(help ? " with-help" : "")+'">'+settingsNavigation()+'<div class="settings-body">'+content+'</div>'+help+'</div>' : content
  replaceContent($("#content"),(inSettings ? settingsHeader() : "")+body)
  if (page==="mcp" && mcpView==="activity") mcpActivity.mount($("#mcp-activity"))
  if (page === "servers") oneCServers.mount($("#servers-tools"))
  if (page === "backups") overviewTools.mount($("#backup-tools"),page)
  if (page === "server") serverTools.mount($("#server-tools"))
  if (page === "bases") syncSelectVisibleBases()
  if (page === "nodes") nodeDirectory.render()
  if (page === "users") panelAccounts.load()
  if (page === "settings/group") syncPolicyInheritance($('[data-update-settings="group"]'))
  if (page === "settings/update") syncPolicyInheritance($('[data-update-settings="global"]'))
  if (page === "settings/publications" && publicationServers().length && publicationInventory?.key!==publicationProfileKey())
    queueMicrotask(()=>{ if (page==="settings/publications" && publicationInventory?.key!==publicationProfileKey()) loadPublicationInventory() })
}
function renderBaseRows() {
  saveRegistryFilter()
  if ($(".base-menu:popover-open")) return
  replaceContent($("#base-rows"),baseRows())
  replaceContent($("#registry-overview"),registryOverview())
  for (const button of document.querySelectorAll('[data-cmd="registry-sort"]'))
    button.disabled=Boolean(searchText.trim()) || registryScope!=="all"
  rendered.delete($("#content"))
  syncSelectVisibleBases()
}
function navigate() {
  const previousPage=page
  if (previousPage==="mcp") mcpActivity.leave()
  if (previousPage==="servers") oneCServers.leave()
  if (previousPage==="backups") overviewTools.leave()
  let [hash, query] = location.hash.slice(1).split("?",2)
  if (hash==="monitor" || hash==="cluster") {
    const old=new URLSearchParams(query)
    if (hash==="cluster") old.set("tab",old.has("session")?"session":"overview")
    hash="servers"
    query=old.toString()
    history.replaceState(null,"","#servers"+(query?"?"+query:""))
  }
  if (hash==="settings/nodes" || nodeId && hash==="nodes") return location.replace("/#nodes")
  page = Object.hasOwn(pages, hash) ? hash : "bases"
  if (!panelAccounts.visible(page)) { page="bases";location.replace("#bases");return }
  if (page==="settings" && !panelAccounts.can("settings")) {
    page="settings/application"
    location.replace("#"+page)
    return
  }
  if (page==="settings/publications" && previousPage!==page) publicationInventory=null
  const params=new URLSearchParams(query)
  if (page==="packages") {
    packageProduct=params.get("product")?.trim().toLowerCase() ?? null
    groupPackages=params.get("view")!=="flat"
    collapsedPackageGroups.delete(packageProduct)
  }
  scheduleBaseId=page==="schedules" ? params.get("base") || "" : ""
  mcpView=["tokens","journal"].includes(params.get("view")) ? params.get("view") : "activity"
  if (mcpView!=="journal") mcpBefore=""
  const nextBase = page==="jobs" ? params.get("base") || "" : ""
  const status=params.get("status")
  const nextFilter=page==="jobs" && Object.hasOwn(historyFilters,status) ? status : ""
  const criteria=new URLSearchParams()
  if (page==="jobs") for (const k of journalKeys) if (params.get(k)) criteria.set(k,params.get(k))
  if (criteria.toString()!==journalQuery || nextBase!==jobsBaseId || nextFilter!==jobsFilter || page!=="jobs") {
    journalQuery=criteria.toString()
    jobsBaseId=nextBase
    jobsFilter=nextFilter
    baseJournal=null
    olderJobPages.length=0
    if (state && (nextBase || nextFilter || journalQuery)) refresh(true)
  }
  const navPage = Object.hasOwn(settingsSections, page) || page==="packages" ? "settings" : page
  const title = routes[page] ?? settingsSections[page] ?? "Локальные пакеты"
  $("#nav").innerHTML = Object.entries(routes).filter(([key])=>panelAccounts.visible(key))
    .map(
      ([key, title]) =>
        (key === "settings" ? '<div class="nav-break"></div>' : "") +
        '<a href="' + (key==="nodes" && nodeId ? "/" : "") + "#" +
        key +
        '" class="navlink' +
        (key === navPage ? " active" : "") +
        '"' +
        (key === navPage ? ' aria-current="page"' : "") +
        ' title="'+esc(title)+'" aria-label="'+esc(title)+'">' +
        ico(key==="servers"?"cluster":key) + "<span>"+esc(title)+"</span>" +
        "</a>",
    )
    .join("")
  $("#mobile-nav").innerHTML = Object.entries(mobileRoutes).filter(([key])=>panelAccounts.visible(key)).map(([key,label])=>
    '<a href="#'+key+'" class="mobile-navlink"'+(key===navPage ? ' aria-current="page"' : "")+'>'+
    ico(key)+'<span>'+esc(label)+'</span></a>').join("")
  nodeDirectory.badge()
  $("#crumb").textContent = title
  $("#settings-parent").hidden=navPage!=="settings" || page==="settings" || !panelAccounts.can("settings")
  document.title = title + " · "+(nodeDirectory.title() || "Диспетчер 1С")
  closeNav()
  render()
  if (state && ["mcp","settings/platform"].includes(page)) refresh(true)
}
function closeNav(restoreFocus = false) {
  const wasOpen = $("#sidebar").classList.contains("open")
  $("#sidebar").classList.remove("open")
  $("#scrim").hidden = true
  $("#nav-toggle").setAttribute("aria-expanded", "false")
  $(".workarea").inert = false
  if (wasOpen && restoreFocus) $("#nav-toggle").focus()
}
const dirtySettings=new Set()
let dirtyModal=false
function allowDiscardModal() {
  return !dirtyModal || confirm("Закрыть окно и потерять несохранённые изменения?")
}
function markSettings(event) {
  const form=event.target.closest("#content form[data-form]")
  const edit=event.target.matches("input:not([type=search]):not([data-up-only]),textarea,select")
  if (edit && form && (page==="nodes" || Object.hasOwn(settingsSections,page)) && form.dataset.form!=="select-policy-group") {
    dirtySettings.add(form)
    form.classList.add("is-dirty")
  }
  if (edit && modal.contains(event.target) && event.target.closest("form:not(#theme-editor)") &&
      !event.target.matches('[name="confirm"]')) dirtyModal=true
  if (event.type==="input" && event.target.form?.dataset.form==="remote-restore" && event.target.name!=="confirm")
    syncRemoteRestoreTarget()
}
document.addEventListener("input",markSettings)
document.addEventListener("change",markSettings)
function discardSettings() {
  if (!dirtySettings.size) return true
  if (!confirm("В настройках есть несохранённые изменения. Покинуть раздел и отменить изменения?")) return false
  dirtySettings.clear()
  rendered.delete($("#content"))
  return true
}
window.addEventListener("beforeunload",event=>{
  if (dirtySettings.size || (modal.open && dirtyModal)) {event.preventDefault();event.returnValue=""}
})
window.addEventListener("hashchange", event => {
  if (!discardSettings() || !serverTools.leave()) {history.replaceState(null,"",event.oldURL);return}
  if(page==="servers" && modal.open){
    if(!allowDiscardModal()){history.replaceState(null,"",event.oldURL);return}
    modal.close()
  }
  const focus = ["job-filter","job-base","package-product","package-grouped"].includes(document.activeElement.id) ? document.activeElement.id : ""
  navigate()
  const control=focus && document.getElementById(focus)
  if (control) control.focus()
  else $("#main").focus()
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
  if (open) ($('#nav [aria-current="page"]') || $("#nav a"))?.focus()
})
$("#scrim").addEventListener("click", () => closeNav(true))
$("#nav").addEventListener("click", () => closeNav())
document.addEventListener("keydown", (ev) => {
  if (ev.key === "Escape" && $("#sidebar").classList.contains("open")) closeNav(true)
  if (ev.key==="/" && page==="bases" && !ev.ctrlKey && !ev.altKey && !ev.metaKey &&
      !ev.target.closest("input,textarea,select,[contenteditable]") &&
      !$("dialog[open],:popover-open,.sidebar.open") && $("#base-search")) {
    ev.preventDefault()
    $("#base-search").focus()
    $("#base-search").select()
  }
})
window.matchMedia("(max-width: 1100px)").addEventListener("change", () => closeNav())
async function refresh(force = false) {
  if (loading && !force) return
  const sequence = ++newestRefresh
  loading = true
  try {
    const full = force || !state || !connected || Date.now()-fullStateAt > 60000
    const response = await api("/api/state"+(full ? "" : "?view=live"))
    if (sequence !== newestRefresh) return
    const data = full ? response : {...state,...response}
    if (data.user && !nodeId && !panelAccounts.sameAccount([data.user.peer,data.user.id,data.user.revision])) return
    if (full) fullStateAt=Date.now()
    for (const k of ["bases", "jobs", "actions", "packages", "schedules"])
      if (!Array.isArray(data[k])) throw new Error("Сервер вернул неполное состояние.")
    const older=olderJobPages.at(-1)
    if (page==="jobs" && older && older.jobs.some(jobActive)) {
      const updated=await api(historyPath(jobsBaseId,older.before)).catch(e=>({error:e.message}))
      if (sequence!==newestRefresh) return
      if (olderJobPages.at(-1)===older) {
        if (updated.error) older.refresh_error=updated.error
        else Object.assign(older,updated,{received_at:data.server_now,refresh_error:""})
      }
    }
    if (page==="jobs" && (jobsBaseId || jobsFilter || journalQuery) && !older) {
      const base=jobsBaseId
      const filter=jobsFilter
      const journal=await api(historyPath(base)).catch(error=>({error:error.message}))
      if (sequence!==newestRefresh) return
      if (page==="jobs" && jobsBaseId===base && jobsFilter===filter) {
        baseJournal=journal.error && baseJournal?.jobs ? {...baseJournal,refresh_error:journal.error} :
          {...journal,received_at:data.server_now}
      }
    }
    if (page==="mcp" && (mcpView!=="activity" || force || !mcpState || mcpState.error)) {
      const before=mcpBefore
      const result=await api("/api/mcp"+(before ? "?before="+encodeURIComponent(before) : ""),undefined,data.token)
        .catch(error=>({error:error.message}))
      if (sequence!==newestRefresh) return
      if (before===mcpBefore) mcpState=result
    }
    if (page==="settings/platform") {
      if (Date.now()-thinCatalogChecked > (thinCatalog?.error ? 30000 : 900000)) void loadThinCatalog()
      const result=await api("/api/platform/thin-client").catch(error=>({error:error.message}))
      if (sequence!==newestRefresh) return
      thinClientState=result
    }
    const first = !state
    if (page==="settings/application" && state && data.version!==state.version && !dirtySettings.size) {
      location.reload()
      return
    }
    state = data
    if (first && state.user) {
      $("#session-exit").textContent=state.user.login+" · Выйти"
      if (!state.user.admin) routes.users="Учётная запись"
      navigate()
    }
    const status=$("#app-schedule-status")
    if (status && status.textContent!==scheduleReport(data.application_schedule))
      status.textContent=scheduleReport(data.application_schedule)
    renderDeliveryNotice()
    const today = $("#today")
    today.dateTime = data.server_now
    today.textContent = date(data.server_now)+" · "+serverZone()
    today.title = "Время сервера"
    updateScheduleClock()
    $("#app-version").textContent = data.version ? "Диспетчер 1С · "+data.version : ""
    const eligible = new Set(state.bases.filter(selectableBase).map((b) => b.id))
    for (const id of selectedBaseIds) {
      if (!eligible.has(id)) selectedBaseIds.delete(id)
    }
    setConnection(true)
    if (
      first ||
      (force && !dirtySettings.size) ||
      (!modal.open && !$(".base-menu:popover-open") &&
        !document.activeElement.closest('#journal-query') && !["INPUT", "SELECT", "TEXTAREA"].includes(document.activeElement.tagName) &&
        page!=="nodes" && page!=="users" && !Object.hasOwn(settingsSections, page))
    )
      render()
    else if (page==="bases" && !modal.open) renderBaseRows()
    else if (page==="jobs" && !modal.open) {
      const results=journalResults()
      replaceContent($("#journal-results"),results.html)
      $("#journal-total").textContent=results.total
      rendered.delete($("#content"))
    }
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
function openModal(title, content, toolbar = "") {
  dirtyModal=false
  modalGeneration++
  closeReportStream()
  modalReport = null
  reportJob = null
  $("#modal-body").innerHTML =
    '<div class="dialog-title"><h2 id="modal-title" tabindex="-1">' +
    esc(title)+(nodeId ? ' <span class="sub">· '+esc(nodeDirectory.title())+'</span>' : "") +
    "</h2>" +
    iconBtn("Закрыть", "close", "close", "") +
    '</div>' + toolbar +
    '<div class="dialog-content"><div id="form-error" class="form-error" role="alert" tabindex="-1" hidden></div>' +
    content +
    "</div>"
  if (!modal.open) modal.showModal()
  const first = $("input:not([type=hidden]):not(:disabled),select:not(:disabled)", modal)
  if (first && !$(".update-plan",modal)) first.focus()
  else $("#modal-title").focus()
}
function closeModal() {
  if (!pending && allowDiscardModal()) modal.close()
}

function pathControl(input, kind = "folder") {
  if (kind==="dt" && panelAccounts.can("settings")) kind="file"
  if (kind!=="dt" && !panelAccounts.can("settings")) return input
  const label = ["file","extension","dt"].includes(kind) ? "Выбрать файл" : "Выбрать каталог"
  return '<span class="path-control">'+input+
    '<button type="button" class="path-pick" data-pick="'+kind+'" aria-label="'+label+'" title="'+label+'">'+
    ico("folder")+'</button></span>'
}

const picker = $("#path-picker")
function pickPath(button) {
  const target=button.parentElement.querySelector("input,textarea")
  const kind=button.dataset.pick
  const multiple=kind==="folders" || kind==="extension"
  const scoped=kind==="dt"
  const file=kind==="file" || kind==="extension" || scoped
  const destination=kind==="destination"
  let directory=null, request=0
  picker.innerHTML='<div class="dialog-title"><h2 id="path-picker-title">'+
    (file ? "Выбрать файл" : "Выбрать каталог")+'</h2>'+iconBtn("Закрыть","close-picker","close","")+'</div>'+
    '<div class="dialog-content form"><form id="browse-form" class="picker-location">'+
    '<input aria-label="Путь к каталогу" placeholder="Например, D:\\Базы">'+
    '<button class="btn" type="submit">Перейти</button></form>'+
    '<div class="actions"><button type="button" class="btn" data-picker-up>Выше</button>'+
    '<button type="button" class="btn" data-picker-drives>'+(scoped ? 'Каталог копий' : 'Диски')+'</button></div>'+
    (scoped ? '<p class="sub">Здесь видны файлы DT из основного каталога копий. Другой путь можно ввести вручную в форме подключения.</p>' : '')+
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
      const result=await api(scoped ? "/api/backups/paths" : "/api/paths",{path,kind:file ? "file" : "folder"})
      if (id!==request || !picker.open) return
      directory=result
      if (location.value===path) location.value=result.path
      up.disabled=scoped ? !result.parent : !result.path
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
for (const dialog of [modal,picker]) {
  const onBackdrop = (event) => {
    if (event.target!==dialog) return false
    const {left,right,top,bottom}=dialog.getBoundingClientRect()
    return event.clientX<left || event.clientX>=right || event.clientY<top || event.clientY>=bottom
  }
  let pressedBackdrop=false
  dialog.addEventListener("pointerdown",event=>{
    pressedBackdrop=event.isPrimary && event.button===0 && onBackdrop(event)
  })
  dialog.addEventListener("click",event=>{
    const dismiss=pressedBackdrop && event.detail>0 && onBackdrop(event)
    pressedBackdrop=false
    if (!dismiss) return
    if (dialog===modal) closeModal()
    else dialog.close()
  })
}
// A native time input can issue two close requests on Escape, the second
// non-cancellable. Intercept the keystroke before the dialog handles it.
modal.addEventListener("keydown",event=>{
  if (event.key!=="Escape" || event.defaultPrevented || event.isComposing ||
      (!dirtyModal && !pending) || modal.querySelector(":popover-open")) return
  event.preventDefault()
  if (!event.repeat && !pending && allowDiscardModal()) modal.close()
})
modal.addEventListener("cancel", (e) => {
  if (pending || !allowDiscardModal()) e.preventDefault()
})
modal.addEventListener("close", () => {
  if (modal.open) return
  dirtyModal=false
  modalGeneration++
  closeReportStream()
  modalReport = null
  reportJob = null
  const wasReport=!!$("#report-content")
  $("#modal-body").replaceChildren()
  if (wasReport && ["jobs","bases"].includes(page)) void refresh()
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
function repositoryCard(profile, main, savedBase) {
  const field=(key,value,placeholder="")=>'<input data-repo="'+key+'" maxlength="2048" autocomplete="off" spellcheck="false" value="'+
    esc(value)+'" placeholder="'+esc(placeholder)+'">'
  const button=(key,title,icon)=>'<button type="button" class="btn" data-repo-action="'+key+'">'+ico(icon)+title+'</button>'
  const remote=/^https?:\/\/|^tcp:\/\//i.test(profile.path)
  return '<details class="repo-card" data-repo-type="'+(main ? "main" : "extension")+'"'+
    (main || !profile.extension ? " open" : "")+'><summary><span>'+
    esc(main ? "Основная конфигурация" : profile.extension || "Новое расширение")+'</span></summary><div class="repo-body">'+
    (main ? "" : '<label>Имя расширения'+field("extension",profile.extension,"Имя из Конфигуратора без .cfe")+'</label>')+
    '<label>Путь к хранилищу'+pathControl(field("path",profile.path,"tcp://server:1542/repo или папка хранилища"))+'</label>'+
    '<div class="formcols"><label>Логин хранилища'+field("user",profile.user)+'</label>'+
    '<label>Пароль хранилища<input type="password" maxlength="2048" data-repo="password" autocomplete="new-password" placeholder="'+
    (profile.path ? "Оставить прежний" : "Необязательно")+'"></label></div>'+
    (profile.path ? '<label class="repo-clear"><input type="checkbox" data-repo="clear">Удалить сохранённый пароль</label>' : "")+
    '<label data-repo-folder'+(remote ? "" : " hidden")+'>Папка хранилища для чтения захватов'+
    pathControl(field("directory",profile.directory,"\\\\server\\share\\repo"))+
    '<small>Укажите папку этого хранилища с 1cv8ddb.1CD. Для проверки доступа она не нужна.</small></label>'+
    '<div class="actions">'+(savedBase ? button("check","Проверить доступ","run")+button("locks","Захваченные объекты","report") : "")+
    button("remove",main ? "Очистить" : "Удалить","trash")+'</div>'+
    '<div class="repo-result" role="status" hidden></div></div></details>'
}

function repositoryFields(base, saved) {
  const main={path:saved.repo_path,user:saved.repo_user,directory:saved.repo_directory}
  return '<fieldset class="card-fields" id="base-repositories"><small>'+
    (base ? "Проверка использует сохранённое подключение к базе и введённые параметры хранилища. Захваты читаются из файла с правами Диспетчера." :
      "Проверка доступа и просмотр захватов станут доступны после добавления базы.")+
    ' При смене пути, логина или имени расширения введите пароль заново.</small>'+
    repositoryCard(main,true,base)+
    '<div class="repo-heading"><strong>Расширения</strong><button type="button" class="btn" data-repo-action="add">'+
    ico("add")+'Добавить расширение</button></div><div class="repo-extensions">'+
    (state.extension_repositories?.[base?.id] || []).map(item=>repositoryCard(item,false,base)).join("")+'</div></fieldset>'
}

function repositoryValues(card) {
  const field=key=>$('[data-repo="'+key+'"]',card)
  const extension=field("extension")?.value.trim()
  if (extension==="") throw new Error("Укажите имя расширения.")
  return {extension:extension || "",path:field("path").value.trim(),user:field("user").value.trim(),
    password:field("password").value, clear_password:!!field("clear")?.checked,
    directory: $("[data-repo-folder]",card).hidden ? "" : field("directory").value.trim()}
}

function repositoryChanges(form) {
  const editor=$("#base-repositories",form), changes={}
  if (editor.dataset.main) {
    const row=repositoryValues($(".repo-card",editor))
    changes.main=row.path || row.user || row.password ? row : null
  }
  if (editor.dataset.extension)
    changes.extensions=[...editor.querySelectorAll(".repo-extensions .repo-card")].map(repositoryValues)
  return Object.keys(changes).length ? changes : undefined
}

function showLocks(result, response) {
  const objects=response.objects
  result.innerHTML='<strong>'+esc(response.user)+' · '+(objects.length ? 'Захвачено объектов — '+objects.length :
    'Нет захваченных объектов')+'</strong><small>'+esc(response.folder)+'</small>'
  if (!objects.length) return
  const list=document.createElement("div")
  list.className="repo-objects"
  for (const item of objects) {
    const row=document.createElement("div")
    const [day,time]=item.captured_at.split("T")
    row.innerHTML='<span title="'+esc(item.id)+'">'+esc(item.name)+'</span><small>'+
      (day ? esc(day.split("-").reverse().join(".")+" "+time) : "Дата неизвестна")+'</small>'
    list.append(row)
  }
  result.append(list)
}

function bindRepositories(base) {
  const editor=$("#base-repositories",modal)
  editor.oninput=event=>{
    const card=event.target.closest(".repo-card")
    if (!card) return
    editor.dataset[card.dataset.repoType]="1"
    const key=event.target.dataset.repo
    if (key==="extension") $("summary span",card).textContent=event.target.value.trim() || "Новое расширение"
    if (key==="path") {
      const remote=/^(https?|tcp):\/\//i.test(event.target.value.trim())
      $("[data-repo-folder]",card).hidden=!remote
      if (event.target.value!==event.target.defaultValue) $('[data-repo="directory"]',card).value=""
    }
    if (key==="clear") {
      const input=$('[data-repo="password"]',card)
      input.disabled=event.target.checked
      if (input.disabled) input.value=""
    }
    $(".repo-result",card).hidden=true
  }
  editor.onclick=async event=>{
    const action=event.target.closest("[data-repo-action]")?.dataset.repoAction
    if (!action) return
    if (action==="add") {
      const list=$(".repo-extensions",editor)
      list.insertAdjacentHTML("afterbegin",repositoryCard({},false,base))
      editor.dataset.extension="1"
      $("input",list).focus()
      return
    }
    const card=event.target.closest(".repo-card")
    if (action==="remove") {
      editor.dataset[card.dataset.repoType]="1"
      if (card.dataset.repoType==="main") card.outerHTML=repositoryCard({},true,base)
      else card.remove()
      return
    }
    const result=$(".repo-result",card)
    result.hidden=false
    result.classList.remove("repo-error")
    result.textContent=action==="check" ? "Проверяем вход через Конфигуратор…" : "Читаем захваты…"
    const controls=[...card.querySelectorAll("button,input:not(:disabled)")]
    controls.forEach(control=>control.disabled=true)
    try {
      const repository=repositoryValues(card)
      if (action==="locks") delete repository.password
      const response=await api("/api/repositories/"+action,{base_id:base.id,repository})
      if (action==="check") result.textContent="Доступ подтверждён. Получен отчёт по последней версии."
      else showLocks(result,response)
    } catch (error) {
      result.classList.add("repo-error")
      result.textContent=error.message
    } finally {
      controls.forEach(control=>control.disabled=false)
      result.scrollIntoView({block:"nearest"})
    }
  }
}

function ragFields(rag = {}) {
  const states={queued:"Ожидает свободной базы", indexing:"Идёт индексация", ready:"Индекс готов", error:"Ошибка индексации"}
  const status=rag.enabled ? '<div role="status"><strong>'+esc(states[rag.state])+'</strong>'+
    (rag.error ? '<p>'+esc(rag.error)+'</p>' : '')+
    (rag.indexed_at ? '<div>Обновлён '+esc(date(rag.indexed_at))+' · Модулей '+esc(rag.modules)+' · Фрагментов '+esc(rag.chunks)+'</div>' : '')+
    (rag.next_at && ["ready","error"].includes(rag.state) ? '<small>Следующий запуск '+esc(date(rag.next_at))+'</small>' : '')+
    '</div>' : ''
  return '<fieldset class="card-fields" id="base-rag">'+
    '<label class="risk-check neutral"><input type="checkbox" name="rag_enabled"'+(rag.enabled ? ' checked' : '')+
    '><span>Индексировать код 1С для поиска через MCP (RAG)<br><small>Диспетчер хранит фрагменты BSL на этом сервере. После отключения индекс удаляется.</small></span></label>'+
    '<fieldset class="card-fields" id="rag-options"'+(rag.enabled ? '' : ' disabled hidden')+'>'+
    '<label>Ежедневное обновление '+serverTimeLabel()+'<input type="time" required name="rag_time" value="'+esc(rag.time || "03:00")+'"></label>'+
    '<label class="risk-check neutral"><input type="checkbox" name="rag_extensions"'+(rag.extensions ? ' checked' : '')+
    '><span>Включить код всех расширений</span></label>'+
    '<small>При первом включении и после изменения кода через Диспетчер индекс обновится, как только база освободится.</small>'+
    status+'</fieldset></fieldset>'
}
function baseForm(b = null) {
  const platforms = [...new Set([...(state.platforms || []), ...(b?.platform ? [b.platform] : [])])]
  const saved = state.update_policies?.["base:"+b?.id] || {}
  const pauseDate = saved.paused_to?.slice(0,10) || b?.pause_until || ""
  const kinds=[{id:"file",name:"Файловая база"},{id:"server",name:"Серверная база"}]
  if (!b) kinds.unshift({id:"auto",name:"Определять по адресу"})
  if (b?.kind==="web" || b?.kind==="legacy") kinds.push({id:b.kind,name:baseKinds[b.kind]})
  const basic='<div class="form"><label>Название<input name="name" required maxlength="200" value="'+esc(b?.name)+
    '" placeholder="Бухгалтерия"></label><div class="formcols"><label>Тип подключения<select name="kind" id="base-kind">'+
    selectOptions(kinds,b?.kind || "auto",k=>k.name)+'</select></label>'+
    (state.registry_groups?.length ? registryGroupField("registry_group",b?.registry_group) : "")+'</div>'+
    '<label><span id="connection-title">Подключение</span>'+pathControl('<input name="connection" aria-labelledby="connection-title" required value="'+
    esc(b?.connection)+'">')+'</label></div>'
  const access='<fieldset class="card-fields" id="base-access"><label>Версия платформы<select name="platform">'+
      '<option value="">Автоматически</option>'+selectOptions(platforms.map(id=>({id})),b?.platform,p=>p.id)+
      '</select></label><label id="base-server">Сервер 1С<select name="server_id">'+
      '<option value="">По адресу подключения</option>'+
      selectOptions(state.servers || [],b?.server_id,s=>s.name+" · "+s.host+":"+s.cluster_port)+
      '</select><small>Записи создаются в настройках, в разделе «Серверы 1С».</small></label>'+
      '<div class="formcols"><label>Пользователь 1С<input name="user" autocomplete="off" value="' +
      esc(b?.user) +
      '" placeholder="По умолчанию"></label><label>Пароль<input type="password" name="password" autocomplete="new-password" placeholder="' +
      (b ? "Оставить прежний" : "Необязательно") +
      '"></label></div></fieldset>'
  const groups=groupNames()
  const updates='<fieldset class="card-fields" id="base-update-options">'+
      (groups.length ? '<label>Группа настроек обновления<select name="update_group"><option value="">Общие настройки</option>'+
        selectOptions(groups.map(id=>({id})),b?.update_group,x=>x.id)+'</select></label>' : '')+
      '<div class="formcols"><label>Максимальная версия<input name="max_version" maxlength="32" pattern="[0-9]{1,5}([.][0-9]{1,5}){1,3}" title="Номер версии из 2–4 частей, например 3.0.192.10" value="' +
      esc(b?.max_version) + '" placeholder="Без ограничения"></label>' +
      '<label>Обновления<select name="pause_mode" id="pause-mode">'+
      selectOptions([{id:"active",name:"Разрешены"},{id:"until",name:"Приостановить до даты"},
        {id:"paused",name:"До возобновления"}],saved.paused ? "paused" : pauseDate ? "until" : "active",x=>x.name)+
      '</select></label></div><label id="pause-date">Пауза по указанную дату включительно (по серверу)<input type="date" name="pause_until" value="'+
      esc(pauseDate)+'"></label>'+
      '<label class="risk-check" id="base-force-sessions"><input type="checkbox" name="force_terminate_sessions"' +
      (!b || !supportsBatch(b) || b.force_terminate_sessions ? " checked" : "") +
      '><span>Освобождать базу перед работами<br><small>В режиме завершения сеансов диспетчер отключает пользователей серверной базы. Для файловой базы он блокирует вход и ожидает выхода клиентов.</small></span></label>' +
      '<label class="risk-check"><input type="checkbox" name="run_bsp" ' +
      (!b || !supportsBatch(b) || b.run_bsp ? "checked" : "") +
      "><span>Выполнять обработчики БСП после последнего релиза<br><small>По умолчанию диспетчер запускает БСП через COM. Способ запуска задаётся на вкладке «Дополнительно».</small></span></label></fieldset>"
  const tabs=[["Основное",basic],["Доступ и платформа",access],["Обновление",updates],
    ["Дополнительно",'<fieldset class="card-fields" id="base-advanced">'+policyFields("base",b?.id)+'</fieldset>'],
    ["Хранилища",repositoryFields(b,saved)],
    ["Поиск по коду",ragFields(b?.rag)],
    ["Резервирование",'<fieldset class="card-fields" id="sql-options">'+backupFields(b)+'</fieldset>']]
  openModal(b ? "Настройки базы · "+b.name : "Добавить базу",
    '<form class="form base-editor" data-form="'+(b ? "edit-base" : "base")+'" data-id="'+esc(b?.id)+'">'+
    window.updateSettings.tabs("base-card",tabs,"Параметры базы")+actions(b ? "Сохранить" : "Добавить")+'</form>')
  bindRepositories(b)
  const enabled=$('[name="rag_enabled"]',modal), options=$("#rag-options",modal)
  enabled.addEventListener("change",()=>{ options.disabled=options.hidden=!enabled.checked })
  updateConnectionHint()
  syncPolicyInheritance($('[data-update-settings="base"]',modal),b?.update_group)
}
function importBackupForm(baseId) {
  const base=idOf(state.bases,baseId)
  if (!base) return
  openModal(
    "Подключить копию DT · "+base.name,
    '<form class="form" data-form="import-backup"><input name="base_id" type="hidden" value="'+esc(baseId)+'">'+
      '<label>Полный путь к файлу DT'+pathControl('<input name="path" required placeholder="D:\\Архивы\\База.dt">',"dt")+'</label>' +
      actions("Подключить копию") +
      "</form>",
  )
}
async function loadBackupPages(baseId) {
  const available=[]
  let before=null
  do {
    const page=await api("/api/backups?base_id="+encodeURIComponent(baseId)+(before ? "&before="+before : ""))
    available.push(...page.items)
    before=page.next_before
  } while (before)
  return available
}
const backupLabel = (copy) => copy.created ? date(copy.created,true)+" · "+copy.file_name : copy.name
const isDtCopy = copy => copy.kind==="dt" || copy.kind==="dt_zip"
const backupOptions = (copy) => backupLabel(copy)+(copy.current_target ? "" : " · прежнее подключение")+
  (copy.verified ? "" : " · без исходной SHA-256")
async function copiesForm(baseId, artifactId="") {
  const base = idOf(state.bases,baseId)
  if (!base) return
  const available=await loadBackupPages(baseId)
  const canReplace=available.some(copy=>isDtCopy(copy) && copy.current_target)
  const copies=available.filter(copy=>isDtCopy(copy) || !copy.kind)
  const native=available.filter(copy=>["bak","pgdump"].includes(copy.kind))
  const external = btn("Подключить файл DT","import-backup","folder","",baseId)
  const remote = state.archive_storages?.length ?
    btn("Внешние копии","base-remote-archives","download","",baseId) : ""
  openModal("Копии · "+base.name,
    (remote ? '<div class="actions remote-copy-entry">'+remote+'</div>' : "")+
    (native.length ? '<details><summary>Копии средствами СУБД</summary><ul>'+native.map(copy=>
      '<li><a href="'+nodePrefix+'/api/artifacts/'+esc(copy.id)+'">'+esc(backupLabel(copy))+'</a></li>').join("")+'</ul></details>' : "")+
    (copies.length ? '<form class="form" data-form="restore-copy"><input name="base_id" type="hidden" value="'+esc(baseId)+'">'+
    '<label>Копия<select name="artifact_id" required>'+selectOptions(copies,artifactId,backupOptions)+'</select></label>'+
    '<label>Куда восстановить<select name="restore_mode" id="restore-mode"><option value="new">В новую файловую базу</option>'+
    (canReplace ? '<option value="existing">В существующую базу</option>' : "")+'</select></label>'+
    '<div id="restore-target" class="form"><label>Название новой базы<input name="name" value="'+esc(base.name+' · восстановленная')+'" required maxlength="200"></label>'+
    '<label>Новая папка'+pathControl('<input name="connection" placeholder="D:\\Базы\\Восстановленная" required>',"destination")+'</label></div>'+
    '<label class="risk-check"><input name="confirm" type="checkbox" required><span id="restore-approval">Подтверждаю создание новой базы из выбранной копии.</span></label>'+
    '<div>'+external+'</div>'+actions("Восстановить")+'</form>'
    : '<p>Здесь появятся выгрузки DT этой базы.</p><div class="form-actions">'+external+'</div>'))
}

let remoteArchiveView

function openRemoteArchives(storageId="",baseId="") {
  const profiles=state.archive_storages || []
  if (!profiles.length) return
  remoteArchiveView={storageId:idOf(profiles,storageId)?.id || profiles[0].id,baseId,source:baseId.slice(0,8),offset:0}
  return showRemoteArchives()
}

async function showRemoteArchives() {
  const view=remoteArchiveView
  openModal("Внешние копии",
    '<div class="form"><div class="formcols"><label>Хранилище<select id="remote-storage">'+
    selectOptions(state.archive_storages,view.storageId,profile=>profile.name)+'</select></label>'+
    '<label>База-источник<select id="remote-source" disabled><option>Все базы</option></select></label></div>'+
    '<div class="actions">'+btn("Обновить список","refresh-remote-archives","refresh")+
    (view.baseId ? btn("Локальные копии","copies","folder","",view.baseId) : "")+'</div>'+
    '<div id="remote-catalog" aria-live="polite"><p class="sub">Читаем список файлов из хранилища…</p></div></div>')
  const generation=modalGeneration
  try {
    const result=await api("/api/remote-archives/catalog",{storage_id:view.storageId,source:view.source,offset:view.offset})
    if (!modal.open || generation!==modalGeneration) return
    view.items=result.items
    view.source=result.source
    const source=$("#remote-source")
    source.innerHTML='<option value="">Все базы</option>'+result.sources.map(group=>
      '<option value="'+esc(group.id)+'">'+esc(group.name+' ['+group.id+'] · '+group.count)+'</option>').join("")
    if (view.source && !result.sources.some(s=>s.id===view.source))
      source.add(new Option("Нет копий · "+view.source,view.source))
    source.value=view.source
    source.disabled=!result.sources.length
    const rows=result.items.map((copy,index)=>({cells:[
      '<strong>'+esc(copy.source)+'</strong><span class="sub">'+esc(copy.filename)+'</span>',
      esc(date(copy.created)),esc(remoteArchiveFormat(copy)+" · "+copy.size.toLocaleString("ru-RU")+" байт"),
      esc(copy.verified ? "Исходная SHA-256" : "Сверка с хранилищем"),
      btn("Выбрать","select-remote-archive","","",index),
    ]}))
    const paging='<div class="actions"><span class="sub">'+(view.offset+1)+'–'+(view.offset+rows.length)+
      ' из '+result.total+'</span>'+
      (view.offset ? btn("Назад","page-remote-archives","","",Math.max(0,view.offset-100)) : "")+
      (result.next_offset!==null ? btn("Далее","page-remote-archives","","",result.next_offset) : "")+'</div>'
    $("#remote-catalog").innerHTML=rows.length ?
      table(["Источник и файл","Дата","Формат и размер","Проверка","Действия"],rows)+paging :
      view.offset ? '<p>Список копий изменился.</p>'+btn("К началу списка","page-remote-archives","","","0") :
      view.source && result.sources.length ? empty("folder","Копий этой базы нет","Выберите другой источник вручную.",
        btn("Показать копии других баз","all-remote-archives","folder")) :
      empty("folder","Копий в хранилище нет","Здесь появятся архивы, отправленные в этот каталог.")
  } catch (error) {
    if (modal.open && generation===modalGeneration)
      $("#remote-catalog").innerHTML='<p class="form-error" role="alert">'+esc(error.message)+'</p>'
  }
}

function remoteArchiveFormat(copy) {
  if (copy.purpose==="vss") return "Снимок VSS"
  if (copy.purpose==="legacy") return "ZIP · 1С 7.7"
  return copy.kind.toUpperCase()
}

function remoteArchiveForm(index) {
  const view=remoteArchiveView
  const copy=view?.items?.[index]
  if (!copy) return
  const profile=idOf(state.archive_storages,view.storageId)
  const bases=state.bases.filter(supportsBatch)
  const selection='<input type="hidden" name="selection" value="'+esc(copy.selection)+'">'
  const restore=copy.modes.length ? '<form class="form light-section" data-form="remote-restore">'+selection+
    '<label>Куда восстановить<select name="mode" id="remote-restore-mode"><option value="new">В новую файловую базу</option>'+
    (copy.modes.includes("existing") && bases.length ? '<option value="existing">В существующую базу</option>' : "")+
    '</select></label><div class="form" id="remote-new-target">'+
    '<label>Название новой базы<input name="name" maxlength="200" required value="'+esc(copy.source.slice(0,175)+" · восстановленная")+'"></label>'+
    '<label>Папка на сервере Диспетчера'+pathControl('<input name="connection" placeholder="D:\\Базы\\Восстановленная" required>',"destination")+
    '</label><label>Платформа<select name="platform"><option value="">По умолчанию</option>'+
    (state.platforms || []).map(platform=>'<option value="'+esc(platform)+'">'+esc(titleForPlatform(platform))+'</option>').join("")+
    '</select></label></div>'+
    '<label id="remote-existing-target" hidden>Целевая база<select name="base_id" disabled required><option value="">Выберите базу</option>'+
    selectOptions(bases,copy.source_id && copy.source_id===view.baseId?.slice(0,8) ? view.baseId : "",base=>base.name+" · "+base.connection)+'</select></label>'+
    '<label class="risk-check"><input name="confirm" type="checkbox" required><span id="remote-restore-approval"></span></label>'+
    '<div class="form-actions"><button class="btn primary" type="submit">Восстановить</button></div></form>' :
    '<p class="sub">Формат '+esc(remoteArchiveFormat(copy))+' доступен для скачивания и восстановления штатными средствами.</p>'
  openModal("Внешняя копия",'<div class="form"><div class="actions">'+
    btn("К списку копий","refresh-remote-archives","folder")+'</div>'+
    '<section class="light-section"><strong>'+esc(copy.source)+'</strong><span class="sub">'+
    esc([profile?.name,date(copy.created),remoteArchiveFormat(copy)].filter(Boolean).join(" · "))+'</span>'+
    '<span class="sub">'+esc(copy.filename)+'</span><span class="sub">'+esc(copy.verified ?
      "Будет проверена исходная SHA-256." : "Будет сверена SHA-256 текущего файла в хранилище.")+'</span></section>'+
    '<form class="form-actions" data-form="remote-download">'+selection+
    '<input type="hidden" name="mode" value="download"><button class="btn" type="submit">'+ico("download")+'Скачать копию</button></form>'+
    restore+'</div>')
  syncRemoteRestoreTarget()
}

function syncRemoteRestoreTarget() {
  const mode=$("#remote-restore-mode")
  if (!mode) return
  const existing=mode.value==="existing"
  const newTarget=$("#remote-new-target"), target=$("#remote-existing-target")
  newTarget.hidden=existing
  for (const control of newTarget.querySelectorAll("input,select,button")) control.disabled=existing
  target.hidden=!existing
  const select=$("select",target)
  select.disabled=!existing
  mode.form.elements.confirm.checked=false
  const base=idOf(state.bases,select.value)
  const copy=remoteArchiveView.items.find(item=>item.selection===mode.form.elements.selection.value)
  const source=copy.source+" ["+copy.source_id+"] · "+date(copy.created)+" · "+(copy.verified?"исходная SHA-256":"сверка с хранилищем")
  const destination=existing ? (base ? base.name+" · "+base.connection : "выберите базу") :
    [mode.form.elements.namedItem("name").value,mode.form.elements.connection.value].join(" · ")
  $("#remote-restore-approval").textContent=source+" → "+destination+". "+(existing ?
    "Подтверждаю замену данных. Перед заменой Диспетчер создаст резервную копию." :
    "Подтверждаю создание новой файловой базы.")
}
function configurationForm(base) {
  const operation=(action,label)=>'<button class="btn" type="button" data-cmd="base-operation" data-id="'+
    esc(base.id)+'" data-action="'+action+'">'+esc(label)+'</button>'
  const name=[base.config_name,base.config_version].filter(Boolean).join(" · ")
  const policies=state.update_policies || {}
  const policy={...state.update_defaults,...policies["group:"+base.update_group],...policies["base:"+base.id]}
  const pending=base.pending_config
  openModal("Конфигурация · "+base.name,
    '<div class="form"><section class="light-section"><h3>'+esc(name || "Версия не определена")+'</h3>'+
    '<p class="sub path">'+esc(base.connection)+'</p><div class="actions">'+
    operation("inspect","Проверить версию")+operation("export_cf","Выгрузить CF")+'</div></section>'+
    '<section class="light-section"><h3>Изменения основной конфигурации</h3>'+
    (pending ? '<p>Есть подготовленные изменения. Проверьте отчёт перед применением.</p>' :
      '<p class="sub">Сравните основную конфигурацию с конфигурацией базы данных. Можно применить и изменения, сохранённые в Конфигураторе.</p>')+
    '<div class="actions">'+(pending ? btn("Отчёт подготовки","report","jobs","",pending) : "")+
    operation("compare_config","Сравнить с БД")+operation("commit_config","Применить к базе данных")+'</div></section>'+
    '<section class="light-section"><h3>Обновление</h3><div class="actions">'+
    btn("Обновить до доступной версии","update-base","refresh","",base.id)+
    btn("Обновить из CFU или CF","manual-update","folder","",base.id)+
    (policy.repo_path ? operation("update_repository","Обновить из хранилища") : "")+
    '</div></section><section class="light-section"><h3>Полная замена</h3>'+
    '<p class="sub">Загрузка полного CF заменит основную конфигурацию вместе с локальными доработками.</p>'+
    '<div class="actions">'+operation("load_cf","Загрузить полный CF")+'</div></section></div>')
}
function baseTools(base,section) {
  const policies = state.update_policies?.["base:"+base.id] || {}
  const maintenance = [
    ["export_cf","Выгрузить конфигурацию"],
    ...(base.kind==="server" && base.sql_profile_id ? [["sql_backup","Копия средствами СУБД"]] : []),
    ...(base.pending_config ? [["commit_config","Применить подготовленную конфигурацию"]] : []),
    ...(policies.repo_path ? [["update_repository","Обновить из хранилища"]] : []),
    ...(policies.rib_exchange || policies.rib_com_method ? [["update_rib","Обновить узел РИБ"]] : []),
    ["apply_patch","Установить исправление EF"],["revoke_patch","Снять исправление EF"],
  ]
  const diagnostics=[
    ["check","Проверить подключение"],["inspect","Версия и расширения"],
    ["verify_db","Тестирование ИБ"],["reindex_db","Реиндексация ИБ"],["repair_db","Тестирование и исправление ИБ"],
  ]
  const buttons=tools=>'<div class="actions">'+tools.map(([action,label])=>
    '<button class="btn" type="button" data-cmd="base-operation" data-id="'+esc(base.id)+
    '" data-action="'+action+'">'+esc(label)+'</button>').join("")+'</div>'
  openModal(section+" · "+base.name,section==="Диагностика" ? '<div class="form"><h3>Чтение без завершения сеансов</h3>'+buttons(diagnostics.slice(0,2))+adminLinks(base)+
    '<h3>Обслуживание базы</h3><p>Потребуется монопольный доступ. Реиндексация и исправление изменяют базу. Перед началом проверьте резервную копию.</p>'+buttons(diagnostics.slice(2))+'</div>' :
    '<div class="form"><section class="light-section"><h3>Обновить из файла</h3>'+updateFileForm(base.id,"update")+
    '</section><section class="light-section"><h3>Поддержка конфигурации</h3>'+
    buttons([["check_support","Проверить поддержку конфигурации"],["restore_support","Восстановить полную поддержку"]])+
    '</section><section class="light-section"><h3>Операции с конфигурацией</h3>'+buttons(maintenance)+'</section></div>')
}
function manualUpdateForm(baseId,action="update") {
  const base = idOf(state.bases,baseId)
  if (!base) return
  const title=action==="apply_patch" ? "Установить исправление" :
    action==="restore_support" ? "Восстановить полную поддержку" : action==="load_cf" ? "Загрузить полный CF" : "Обновить из файла"
  openModal(title+" · "+base.name,
    updateFileForm(baseId,action))
}
function updateFileForm(baseId,action) {
  const patch=action==="apply_patch"
  const support=action==="restore_support"
  const full=support || action==="load_cf"
  const fileLabel=patch ? "файлу EF_*.cfe" : support ? "полному CF поставщика текущего релиза" : full ? "полному файлу CF" : "файлу CFU или CF"
  const placeholder=patch ? "EF_00_00000000.cfe" : full ? "1Cv8.cf" : "1Cv8.cfu"
  const filePattern=full ? ' pattern=".+[.][cC][fF]" title="Укажите путь к полному файлу CF"' : ""
  return '<form class="form" data-form="update-file"><input type="hidden" name="base_id" value="'+esc(baseId)+'">'+
    '<input type="hidden" name="action" value="'+action+'"><label>Полный путь к '+fileLabel+
    pathControl('<input name="path" required'+filePattern+' placeholder="D:\\Шаблоны\\'+placeholder+'">',"file")+'</label>'+
    actions("Проверить файл")+'</form>'
}
const updateResetNotice = '<p class="sub">Если основная конфигурация отличается от конфигурации БД, Диспетчер сохранит её в CF и начнёт обновление с конфигурации БД.</p>'
function resolvedBackupMethod(base) {
  return base.kind==="server" ? base.backup_method || state.backup_defaults?.backup_method || "dt" : "dt"
}

function preUpdateCopy(base, policy, planned) {
  const before=planned?.before ?? policy.backup_before
  const rollback=planned?.rollback ?? policy.rollback
  const sql=before && !rollback && (planned?.method || resolvedBackupMethod(base))==="sql"
  const profile=idOf(state.sql_profiles || [],base.sql_profile_id)
  const kind=planned?.sql_kind || profile?.kind
  const type=kind==="mssql" ? "BAK" : kind==="postgres" ? "PGDUMP" : ""
  if (sql) {
    const text=type ? "Копия средствами СУБД ("+type+") перед обновлением" :
      "Копия средствами СУБД перед обновлением"
    return {text,
            warning:!base.sql_profile_id,missing:!base.sql_profile_id ? "в карточке не выбрано подключение к СУБД" : ""}
  }
  return {text:before ? "Одна копия DT перед цепочкой" : rollback ? "Копия DT для автоотката" : "Без копии перед обновлением",
          warning:!before && !rollback,missing:""}
}

// Read the same scope order as update_policy.effective. The server rechecks the settings at execution.
function updateSummary(base,plan=null) {
  const policies=state.update_policies || {}
  const policy={...state.update_defaults,...policies["group:"+base.update_group],...policies["base:"+base.id]}
  const terminate=base.kind==="server" && base.force_terminate_sessions && policy.session_mode==="terminate"
  const copy=preUpdateCopy(base,policy,plan?.backup)
  const row=(label,value,warn=false)=>'<div><dt>'+label+'</dt><dd'+(warn ? ' class="impact-warning"' : "")+'>'+esc(value)+'</dd></div>'
  const current=plan?.current || (!base.config_error && base.config_version) || "Не подтверждена"
  const destination=plan ? plan.route?.at(-1) || plan.target : base.its_release_version
  const steps=plan?.route?.length ?? base.its_release_steps
  return '<dl class="impact-list">'+row("Версия",current)+
    (destination ? row(plan ? "Цель плана" : "Доступно на ИТС",destination) : "")+
    (base.max_version ? row("Предел",base.max_version) : "")+
    row(plan ? "Переходов" : "По данным ИТС",steps==null ? "Маршрут не проверен" : "Переходов · "+steps)+
    row("Резервирование",[copy.text,copy.missing].filter(Boolean).join(" · "),copy.warning)+
    row("Сеансы",terminate ? "Возможно принудительное завершение сеансов" : "Возможна временная блокировка работы",terminate)+
    row("БСП",(plan?.bsp ?? (base.run_bsp && policy.bsp_mode!=="none")) ? "После последнего релиза" : "Вручную или не требуется")+
    row("Автооткат",(plan?.backup?.rollback ?? policy.rollback) ? "Включён" : "Отключён")+'</dl>'
}
function updateChoices() {
  return '<p class="sub">Подготовьте план для проверки переходов. При постановке в очередь без плана Диспетчер выберет маршрут автоматически.</p>'+updateResetNotice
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
      const result=results.get(id)
      const {job,facts} = result
      const plan = facts?.update_preview
      const base=idOf(state.bases,job.base_id)
      const included=ready.includes(result)
      return '<li><strong>'+esc(job.base_name)+'</strong> '+
        (included ? '<span class="badge ok">К обновлению</span>' : '<span class="badge wait">Пропущено</span>')+'<p>'+
        esc(plan ? [plan.current,...plan.route].join(" → ") : job.message)+'</p>'+
        (plan ? '<p class="sub">'+esc(plan.source)+(plan.target ? ' Цель ИТС '+esc(plan.target)+'.' : "")+'</p>'+
          (plan.route.length ? '<p class="sub">Платформа '+esc(plan.platform)+
            (plan.requirements.length ? " · Требования поставок "+esc(plan.requirements.join(", ")) : "")+
            ".</p>" :
            '<p class="sub">'+esc(job.message)+'</p>') : "")+(base && included ? updateSummary(base,plan) : "")+'</li>'
    }).join("")
    const form = ready.length ? '<form class="form" data-form="apply-plan">'+ready.map(({job})=>
      '<input type="hidden" name="base_id" value="'+esc(job.base_id)+'"><input type="hidden" name="preview_id" value="'+esc(job.id)+'">').join("")+
      updateResetNotice+
      '<label class="risk-check"><input name="confirm" type="checkbox" required><span>Подтверждаю переходы для баз с пометкой «К обновлению» ('+ready.length+' из '+ids.length+').</span></label>'+
      '<div>'+manual+btn("Пересчитать план","replan","refresh","",baseIds.join(","))+'</div>'+actions("Обновить")+'</form>' : '<div class="form-actions">'+manual+'</div>'
    openModal("План обновления",'<ul class="report-list update-plan">'+list+'</ul>'+form)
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
  $(".base-editor > .up-tabs",modal).hidden=!modern
  $("#connection-title").textContent = kind==="web" ? "Адрес веб-публикации" : server ? "Сервер и имя базы" : kind==="auto" ? "Папка базы или сервер и имя базы" : "Каталог файловой базы"
  connection.placeholder = kind==="web" ? "https://server/accounting/" : server ? "server1c\\accounting" : "D:\\Базы\\Бухгалтерия"
  $("[data-pick]",connection.parentElement).hidden=server || kind==="web"
  for (const [id,available] of [["base-access",modern],["base-update-options",modern],["base-advanced",modern],["base-repositories",modern],["base-rag",modern],["sql-options",server]]) {
    const fields=document.getElementById(id)
    const panel=fields.closest('[role="tabpanel"]')
    document.getElementById(panel.getAttribute("aria-labelledby")).hidden=!available
    fields.disabled=!available
  }
  $("#base-server").hidden=!server || !state.servers?.length
  $("select",$("#base-server")).disabled=$("#base-server").hidden
  window.updateSettings.setServerFields($('[data-update-settings="base"]',modal),server)
  updatePauseMode()
}
function updatePauseMode() {
  const field=$("#pause-date")
  field.hidden=$("#pause-mode").value!=="until"
  $("input",field).required=!field.hidden
}
function archiveSendFields(suffix="",saved={}) {
  const profiles=state.archive_storages || []
  return '<label>Внешнее хранилище<select required name="storage_id'+suffix+'">'+
    '<option value="">Выберите хранилище</option>'+selectOptions(profiles,saved.storage_id || (profiles.length===1 ? profiles[0].id : ""),p=>p.name)+
    '</select></label><label>Какие архивы отправить<select name="archive_mode'+suffix+'">'+
    selectOptions([{id:"all",name:"Все недоставленные архивы"},{id:"latest",name:"Последний архив"}],saved.archive_mode || "all",x=>x.name)+
    '</select></label>'+(profiles.length ? "" : '<p class="sub">Сначала добавьте подключение в настройках внешних хранилищ.</p>')
}
function operationImpact(base,action) {
  if (!action || !supportsBatch(base)) return ""
  const sql=action.session_policy==="backup_method" && resolvedBackupMethod(base)==="sql"
  if (sql || action.session_policy==="none") return '<small class="sub">Без блокировки и завершения сеансов Диспетчером</small>'
  const p=state.update_policies || {}
  const policy={...state.update_defaults,...p["group:"+base.update_group],...p["base:"+base.id]}
  const terminate=base.kind==="server" && base.force_terminate_sessions && policy.session_mode==="terminate"
  const copy=action.advanced ? preUpdateCopy(base,policy) : null
  const backup=action.id==="restore_support" ? " · Резервная копия DT перед заменой" :
    copy ? " · "+copy.text+(copy.missing ? " · "+copy.missing : "") : ""
  return '<small class="notice-inline">'+(terminate ? "Возможно принудительное завершение сеансов" : "Возможна временная блокировка работы")+esc(backup)+'</small>'
}
function operationForm(baseId,actionId,packageId="",extension="") {
  const base=idOf(state.bases,baseId)
  const action=idOf(state.actions,actionId)
  if (!base || !action) return
  const byName=actionId==="revoke_patch"
  const patch=actionId==="apply_patch"
  const support=actionId==="restore_support"
  const packages=action.package && !byName ? state.packages.filter(p=>
    patch ? /^EF_.+\.cfe$/i.test(p.name) :
      ["load_cf","restore_support"].includes(actionId) ? /\.cf$/i.test(p.name) : /\.cfu?$/i.test(p.name)) : []
  const packageField=action.package && !byName ?
    '<label>Пакет<select name="package_id" required>'+(support && !idOf(packages,packageId) ?
      '<option value="">Выберите полный CF поставщика</option>' : "")+
    selectOptions(packages,packageId,p=>p.name+" · "+p.path)+'</select></label>' : ""
  const extensionField=byName ?
    '<label>Имя установленного исправления<input name="extension" value="'+esc(extension)+'" required placeholder="EF_00_00000000" pattern="[Ee][Ff]_[A-Za-z0-9_]+" maxlength="128"></label>' : ""
  const checkInfo=actionId==="check" ? '<p>Диспетчер проверит доступ к базе и прочитает название и версию конфигурации.</p>' :
    actionId==="check_support" ? '<p>Диспетчер проверит режим поддержки основной конфигурации и конфигурации БД на временных копиях.</p>' : ""
  const publication=publicationActions.includes(actionId) ? publicationOf(base) : null
  const fileUpdate=actionId==="update" || actionId==="load_cf"
  if (fileUpdate && packageId && !idOf(packages,packageId)) {
    manualUpdateForm(baseId,actionId)
    $("#form-error").textContent=actionId==="load_cf" ? "Для полной замены нужен файл CF." : "Выберите файл CFU или CF."
    $("#form-error").hidden=false
    return
  }
  const policies=state.update_policies || {}
  const review=({...state.update_defaults,...policies["group:"+base.update_group],...policies["base:"+base.id]}).modified==="review"
  const applyMode=fileUpdate ? '<label>Применение изменений<select name="apply_mode">'+
    '<option value="standard">Сразу обновить конфигурацию БД</option>'+
    '<option value="review"'+(review ? " selected" : "")+'>Подготовить и показать различия до применения</option>'+
    '</select><small>Во втором режиме для завершения откройте «Конфигурация → Применить к базе данных».</small></label>' : ""
  const approval=actionId==="update_latest" ? '<input type="hidden" name="confirm" value="true">' : action.mutation ?
    '<label class="risk-check"><input type="checkbox" name="confirm" required><span>'+
    esc((["load_cf","restore_support"].includes(actionId) ? "Подтверждаю полную замену конфигурации" : "Подтверждаю операцию «"+action.label+"»")+
      " для базы «"+base.name+"».")+'</span></label>' : ""
  openModal(action.label+" · "+base.name,
    '<form class="form" data-form="run"><input name="base_id" type="hidden" value="'+esc(baseId)+'">'+
    '<input name="action" type="hidden" value="'+esc(actionId)+'">'+checkInfo+(actionId==='update_latest' ? updateRisks([base]) : operationImpact(base,action))+
    (support ? '<p>Диспетчер сначала проверит режим поддержки. Если потребуется восстановление, основная конфигурация будет заменена поставкой того же релиза. Доработки основной конфигурации будут отменены.</p>' : "")+
    (publication ? publicationSummary(publication) : "")+packageField+extensionField+applyMode+
    (actionId==="commit_config" ? '<p>В базу данных будут внесены все сохранённые изменения основной конфигурации. Может потребоваться реструктуризация данных.</p>' : "")+
    (actionId==="send_archives" ? archiveSendFields() : "")+
    (actionId==="update_latest" ? '<div class="update-target"><strong>'+esc(base.connection)+'</strong>'+updateSummary(base)+'</div>'+updateChoices() :
      ["update","load_cf","auto_update","update_chain","update_repository"].includes(actionId) ? updateResetNotice : "")+approval+
    (packageField && !packages.length ? '<p>Подходящих файлов нет.</p>' : "")+(actionId==="update_latest" ? quickUpdateActions() : actions("Поставить в очередь"))+'</form>')
  if (packageField && !packages.length) $('[type="submit"]',modal).disabled=true
}
function batchOperationForm(action,baseIds) {
  const selected=new Set(baseIds)
  const bases = state.bases.filter(b=>selected.has(b.id) && supportsBatch(b))
  if (!bases.length) return
  const updating=action==="update_latest"
  const fields = bases.map((b) => '<input type="hidden" name="base_ids" value="' + esc(b.id) + '">').join("")
  const list = bases.map(b=>"<li><strong>"+esc(b.name)+"</strong><small>"+esc(b.connection)+"</small>"+
    (updating ? updateSummary(b) : operationImpact(b,idOf(state.actions,action)))+"</li>").join("")
  openModal(updating ? "Обновить выбранные базы" : "Создать резервные копии",
    '<form class="form" data-form="batch"><input type="hidden" name="action" value="'+esc(action)+'">'+
    fields + (updating ? updateRisks(bases) : '') + '<fieldset><legend>Отмеченные базы (' + bases.length + ')</legend><ul class="batch-bases">' +
    list + '</ul></fieldset>'+
    (selected.size>bases.length ? '<p class="sub">В эту операцию входят только отмеченные базы 1С 8.</p>' : "")+
    (updating ? updateChoices()+
      '<input type="hidden" name="confirm" value="true">' : "")+
    (updating ? quickUpdateActions() : actions("Поставить в очередь"))+"</form>")
}

const batchBackups=new Map()
const batchDtCopies = (base,action) => (batchBackups.get(base.id)||[]).filter(copy=>
  isDtCopy(copy) && (action==="restore_new" || copy.current_target))
async function loadBatchBackups(form) {
  const tasks=new Set(new FormData(form).getAll("selected_base"))
  await Promise.all(Array.from({length:Math.min(tasks.size,6)},async () => {
    for (const id of tasks) {
      tasks.delete(id)
      batchBackups.set(id,await loadBackupPages(id))
    }
  }))
}
function batchUnavailable(action,base) {
  if (action.id==="send_archives" && !state.archive_storages.length) return "Добавьте внешнее хранилище в настройках."
  if (!action.kinds.includes(base.kind)) return "Операция недоступна для этого типа базы."
  if (action.id==="sql_backup" && !base.sql_profile_id) return "В карточке базы требуется подключение к СУБД."
  if (["restore","restore_new"].includes(action.id) && !batchDtCopies(base,action.id).length) return "Для базы нет копии DT."
  if (publicationActions.includes(action.id) && !publicationOf(base)) return "Публикация не настроена."
  return ""
}
async function batchOperationsForm(actionId) {
  const bases=state.bases.filter(base=>selectedBaseIds.has(base.id))
  const action=idOf(state.actions,actionId)
  if (!action?.batch || !bases.some(base=>action.kinds.includes(base.kind))) return
  openModal(action.label+" · Выбранные базы",
    '<form class="form" data-form="batch-operation">'+
    bases.map(base=>'<input type="hidden" name="selected_base" value="'+esc(base.id)+'">').join("")+
    '<input type="hidden" name="action" value="'+esc(action.id)+'">'+
    '<div class="form" data-batch-fields></div>'+actions("Поставить в очередь")+'</form>')
  const form=$('[data-form="batch-operation"]',modal)
  if (["restore","restore_new"].includes(actionId)) {
    $('[type="submit"]',form).disabled=true
    $("[data-batch-fields]",form).textContent="Загружаются копии баз…"
    try {
      await loadBatchBackups(form)
    } catch (error) {
      $("[data-batch-fields]",form).textContent=error.message
      return
    }
    if (!form.isConnected) return
  }
  renderBatchFields(form)
}
function batchPackageField(action,suffix) {
  const packages=state.packages.filter(p=>action==="apply_patch" ? /^EF_.+\.cfe$/i.test(p.name) :
    ["load_cf","restore_support"].includes(action) ? p.kind==="CF" : ["CF","CFU"].includes(p.kind))
  return '<label>Пакет<select name="package_id'+suffix+'" required data-batch-package><option value="">Выберите пакет</option>'+
    selectOptions(packages,"",p=>[p.product,p.version,p.path].filter(Boolean).join(" · "))+
    '<option value="file">Выбрать файл на диске…</option></select></label>'+
    '<label hidden data-batch-package-file>Путь к файлу'+pathControl('<input name="package_path'+suffix+'" disabled>',"file")+'</label>'
}
function batchOperationFields(action,suffix,base) {
  if (action==="send_archives") return archiveSendFields(suffix)
  if (["update","load_cf","apply_patch","restore_support"].includes(action)) return batchPackageField(action,suffix)
  if (action==="revoke_patch")
    return '<label>Имя исправления<input name="extension'+suffix+'" required placeholder="EF_00_00000000" pattern="[Ee][Ff]_[A-Za-z0-9_]+" maxlength="128"></label>'
  if (action==="import_backup")
    return '<label>Путь к файлу DT'+pathControl('<input name="path'+suffix+'" required placeholder="D:\\Архивы\\База.dt">',"dt")+'</label>'
  if (!["restore","restore_new"].includes(action)) return ""
  return '<label>Копия DT<select name="artifact_id'+suffix+'" required><option value="">Выберите копию</option>'+
    selectOptions(batchDtCopies(base,action),"",backupOptions)+'</select></label>'+
    (action==="restore_new" ? '<div class="formcols"><label>Название новой базы<input name="name'+suffix+
      '" required maxlength="200" value="'+esc(base.name+" · восстановленная")+'"></label><label>Новая папка'+
      pathControl('<input name="connection'+suffix+'" required placeholder="D:\\Базы\\Восстановленная">',"destination")+'</label></div>' : "")
}
function renderBatchFields(form,individual=false) {
  const action=idOf(state.actions,form.elements.action.value)
  const target=$("[data-batch-fields]",form)
  const button=$('[type="submit"]',form)
  button.disabled=true
  if (!action) { target.innerHTML=""; return }
  const bases=new FormData(form).getAll("selected_base").map(id=>idOf(state.bases,id)).filter(Boolean)
  const eligible=bases.filter(base=>!batchUnavailable(action,base))
  const shared=["update","load_cf","apply_patch","revoke_patch","restore_support","send_archives"].includes(action.id)
  target.innerHTML=(shared && eligible.length ?
    '<label>Параметры<select name="batch_parameter_mode"><option value="common">Общие для выбранных баз</option>'+
    '<option value="individual"'+(individual ? ' selected' : '')+'>Отдельно для каждой базы</option></select></label>'+
    (individual ? "" : batchOperationFields(action.id,"",null)) : "")+
    '<fieldset><legend>Базы · '+eligible.length+' из '+bases.length+'</legend><ul class="batch-bases">'+
    bases.map(base=>{
      const reason=batchUnavailable(action,base)
      const publication=publicationActions.includes(action.id) && publicationOf(base)
      return '<li><strong>'+esc(base.name)+'</strong>'+
        (publication ? '<small>'+esc(publication.url || "/"+publication.alias+"/")+'</small>' : "")+
        (!reason ? operationImpact(base,action) : "")+
        (reason ? '<small>'+esc(reason)+'</small>' : '<input type="hidden" name="base_ids" value="'+esc(base.id)+'">'+
          (!shared || individual ? '<div class="form">'+batchOperationFields(action.id,":"+base.id,base)+'</div>' : ""))+'</li>'
    }).join("")+'</ul></fieldset>'+
    (eligible.length ? '<p class="sub">Лимит очереди · '+Number(state.job_workers || 1)+
      ' потоков. Задания одной базы выполняются последовательно.</p>' : "")+
    (eligible.length && action.mutation && action.id!=="update_latest" ?
      '<label class="risk-check"><input type="checkbox" name="confirm" required><span>'+
      (action.id==="restore" ? "Подтверждаю замену данных выбранных баз из копий DT." :
        action.id==="restore_support" ? "Подтверждаю замену конфигураций выбранных баз поставками того же релиза с отменой доработок основной конфигурации." :
        action.id==="load_cf" ? "Подтверждаю полную замену конфигураций выбранных баз." :
        esc("Подтверждаю операцию «"+action.label+"» для указанных баз."))+'</span></label>' : "")
  button.disabled=!eligible.length
  button.textContent=action.id==="update_latest" ? "Подготовить план" : "Поставить в очередь"
}
async function batchRequest(values) {
  const action=values.get("action"), baseIds=values.getAll("base_ids")
  const body={action,base_ids:baseIds,confirm:values.get("confirm")!==null}
  const options={}
  const registered=new Map()
  for (const suffix of ["",...baseIds.map(id=>":"+id)]) {
    const params={}
    for (const name of ["package_id","extension","artifact_id","path","name","connection","storage_id","archive_mode"]) {
      const value=values.get(name+suffix)
      if (value) params[name]=value
    }
    if (params.package_id==="file") {
      const path=values.get("package_path"+suffix)
      if (!registered.has(path)) registered.set(path,(await api("/api/packages",{path})).id)
      params.package_id=registered.get(path)
    }
    if (suffix && Object.keys(params).length) options[suffix.slice(1)]=params
    else if (!suffix) Object.assign(body,params)
  }
  return {...body,base_options:options}
}
function groupNames() {
  return [...new Set([...(state.bases || []).map(b=>b.update_group), ...Object.keys(state.update_policies || {})
    .filter(key=>key.startsWith("group:")).map(key=>key.slice(6))].filter(Boolean))].sort()
}
function syncPolicyInheritance(root,group="") {
  window.updateSettings.showInheritance(root,state.update_schema,state.update_defaults || {},
    state.update_policies?.["group:"+group] || {},group)
}
function policyFields(scope,owner="") {
  if (!state.update_schema || !window.updateSettings) return ""
  const saved=state.update_policies?.[scope+":"+owner] || {}
  const values=scope==="global" ? state.update_defaults : saved
  const hidden=new Set(["paused","paused_to","repo_path","repo_user","repo_password","repo_directory"])
  const schema=state.update_schema.filter(field=>!hidden.has(field.key))
  return window.updateSettings.render(schema,values || {},scope)
}
const scheduleDays=["Пн","Вт","Ср","Чт","Пт","Сб","Вс"]
function scheduleActionName(id) {
  return idOf(state.actions,id)?.schedule_label || actionName(id)
}
function dailySchedule(schedule) {
  return {...schedule,actions:[schedule.action],base_ids:[schedule.base_id],days:[0,1,2,3,4,5,6],
    packages:schedule.package_id ? [{package_id:schedule.package_id}] : []}
}
function groupScheduleForm(schedule=null,preselected=selectedBaseIds) {
  const bases=state.bases.filter(selectableBase)
  const actionsForSchedule=state.actions.filter(action=>action.group_schedulable)
    .sort((a,b)=>Number(a.id==="update_latest")-Number(b.id==="update_latest"))
  const sequence=(schedule?.actions || ["backup"]).map((action,i)=>
    ({action,packageId:schedule?.packages?.[i]?.package_id || ""}))
  const updatePackages=state.packages.filter(item=>["CF","CFU"].includes(item.kind))
  const checked=value=>value ? " checked" : ""
  const days=scheduleDays.map((name,i)=>`<label class="schedule-day"><input type="checkbox" name="days" value="${i}"${checked(schedule?.days.includes(i) ?? true)}><span>${name}</span></label>`).join("")
  const rows=bases.map(base=>`<label class="schedule-base">
    <input type="checkbox" name="base_ids" value="${esc(base.id)}"${checked(schedule ? schedule.base_ids.includes(base.id) : bases.length===1 || preselected.has(base.id))}>
    <span>${esc(base.name)}</span></label>`).join("")
  openModal(schedule ? "Изменить расписание" : "Добавить расписание",`
    <form class="form schedule-editor" data-form="${schedule ? "edit-group-schedule" : "group-schedule"}" data-id="${esc(schedule?.id)}">
      <div class="schedule-body">
        <div class="formcols"><label>Название расписания<input name="name" maxlength="150" value="${esc(schedule?.name)}" placeholder="По названиям операций"></label>
          <label>Повторов после ошибки<input name="retries" type="number" min="0" max="3" required value="${schedule?.retries || 0}"></label></div>
        <small data-retry-info></small>
        <fieldset><legend>Базы</legend>
          <input type="search" data-schedule-search aria-label="Найти базу для расписания" placeholder="Найти базу" autocomplete="off">
          <div class="schedule-list"><label class="schedule-all"><input type="checkbox" data-schedule-all>Выбрать все показанные</label>
          ${rows}<p class="sub" data-schedule-empty hidden>Подходящих баз нет.</p></div></fieldset>
        <div role="group" aria-labelledby="schedule-operations-heading">
          <div class="schedule-operations-header">
            <h3 id="schedule-operations-heading">Операции по порядку</h3>
            <button type="button" class="btn subtle schedule-add" data-schedule-add>${ico("add")}Добавить операцию</button>
          </div>
          <div class="form" data-schedule-operations></div>
          <p class="sub" data-schedule-order hidden>Для каждой базы шаги выполняются по порядку. После отмены или ошибки без оставшихся повторов следующие шаги для этой базы отменяются. Остальные базы продолжают работу.</p>
        </div>
        <fieldset data-send-settings><legend>Отправка архивов</legend><div class="form">${archiveSendFields("",schedule || {})}
          <div data-schedule-target></div>
          ${schedule?.destination_changed ? '<label class="risk-check"><input name="confirm_destination" type="checkbox" required>Подтверждаю новое назначение для этого расписания</label>' : ""}</div></fieldset>
        <div class="schedule-timing"><fieldset><legend>Дни недели</legend><div class="schedule-days">${days}</div>
          <div class="schedule-presets"><button type="button" data-days="0123456">Каждый день</button>
          <button type="button" data-days="01234">Будни</button><button type="button" data-days="56">Выходные</button></div></fieldset>
          <label><span id="schedule-time-label">Время по серверу</span>
            <input name="time" type="time" required aria-labelledby="schedule-time-label" aria-describedby="schedule-server-clock"
              value="${esc(schedule?.time || "03:00")}">
          </label></div>

        ${state.service_mode ? "" : `<label class="schedule-windows"><input name="confirm_windows" type="checkbox"${checked(schedule?.windows)}>
          <span>Запускать через Планировщик Windows<small>Требуется включённый компьютер с открытым сеансом пользователя.</small></span></label>`}
        <label class="risk-check" id="group-confirm" hidden><input name="confirm" type="checkbox" disabled>
          <span>Подтверждаю автоматическое изменение выбранных баз по расписанию.</span></label>
      </div>
      <div class="schedule-footer"><div class="schedule-preview" aria-live="polite">
        <strong data-schedule-preview></strong><small id="schedule-server-clock" data-schedule-clock></small>
        <span data-schedule-warning hidden>Сегодня нового запуска по этому расписанию не будет.</span></div>
        <p data-schedule-summary role="status"></p><div data-schedule-conflicts></div>${actions("Сохранить расписание")}</div>
    </form>`)
  const form=$(".schedule-editor",modal)
  const search=$("[data-schedule-search]",form)
  const dayInputs=[...form.querySelectorAll('[name="days"]')]
  const baseInputs=[...form.querySelectorAll('[name="base_ids"]')]
  const all=$("[data-schedule-all]",form)
  const operations=$("[data-schedule-operations]",form)
  const add=$("[data-schedule-add]",form)
  function stepButton(index,label,icon,attributes,disabled) {
    const title=label+" операцию "+(index+1)
    return '<button class="iconbtn" type="button" '+attributes+' data-step="'+index+'" aria-label="'+
      title+'" title="'+title+'"'+(disabled ? " disabled" : "")+'>'+ico(icon)+'</button>'
  }
  function renderOperations() {
    operations.innerHTML=sequence.map(({action,packageId},i)=>'<div class="schedule-step">'+
      '<div class="form"><label>Операция '+(i+1)+'<select name="schedule_action" data-step="'+i+'" required>'+
      '<option value="">Выберите операцию</option>'+
      (action && !idOf(actionsForSchedule,action) ? '<option value="'+esc(action)+'" selected>'+
        esc(actionName(action))+'</option>' : "")+
      selectOptions(actionsForSchedule,action,item=>item.schedule_label)+'</select></label>'+
      (action==="update" ? '<label>Пакет операции '+(i+1)+'<select name="schedule_package" data-step="'+i+'" required>'+
        '<option value="">Выберите CFU или CF</option>'+
        selectOptions(updatePackages,packageId,item=>[item.name,item.version,item.path].filter(Boolean).join(" · "))+
        '</select></label>' : "")+'</div>'+
      '<div class="schedule-step-controls">'+
      stepButton(i,"Поднять","up",'data-step-move="-1"',i===0)+
      stepButton(i,"Опустить","down",'data-step-move="1"',i===sequence.length-1)+
      stepButton(i,"Удалить","trash","data-step-remove",sequence.length===1)+
      '</div></div>').join("")
    add.disabled=sequence.length===20
    $("[data-schedule-order]",form).hidden=sequence.length<2
  }
  function sync(resetConfirmation=false) {
    const selected=sequence.map(step=>idOf(state.actions,step.action)).filter(Boolean)
    const sending=sequence.some(step=>step.action==="send_archives")
    if (resetConfirmation) setMutationConfirmation($("#group-confirm",form),selected.some(action=>action.mutation))
    const sendSettings=$("[data-send-settings]",form)
    const safe=selected.filter(action=>action.retryable).map(action=>action.schedule_label || action.label)
    $("[data-retry-info]",form).textContent=safe.length ?
      "От 0 до 3 повторов с интервалом 5 минут. Только для операций «"+safe.join("», «")+"». Изменения базы автоматически не повторяются." :
      "Выбранные операции автоматически не повторяются. Число повторов сохраняется для безопасных шагов."
    const destination=idOf(state.archive_storages || [],form.elements.storage_id.value)
    const display=$("[data-schedule-target]",form)
    const next=destination ? [destination.url || destination.host,destination.port,destination.username,destination.folder].filter(Boolean).join(" · ") : ""
    if (display.textContent!==next && form.elements.confirm_destination) form.elements.confirm_destination.checked=false
    display.textContent=next
    display.dataset.revision=destination?.revision || ""
    sendSettings.hidden=!sending
    sendSettings.disabled=!sending
    const query=search.value.trim().toLocaleLowerCase("ru")
    for (const input of baseInputs) {
      const base=idOf(state.bases,input.value)
      input.disabled=selected.some(action=>!(action.kinds.includes(base.kind) || action.id==="backup" && base.kind==="legacy") ||
        action.id==="sql_backup" && !base.sql_profile_id)
      input.parentElement.hidden=input.disabled || !input.parentElement.textContent.toLocaleLowerCase("ru").includes(query)
    }
    const visible=baseInputs.filter(input=>!input.parentElement.hidden)
    const chosen=baseInputs.filter(input=>input.checked && !input.disabled)
    all.disabled=!visible.length
    all.checked=!!visible.length && visible.every(input=>input.checked)
    all.indeterminate=!all.checked && visible.some(input=>input.checked)
    $("[data-schedule-empty]",form).hidden=!!visible.length
    const days=dayInputs.filter(input=>input.checked)
    updateScheduleClock(form)
    dayInputs[0].setCustomValidity(days.length ? "" : "Выберите хотя бы один день.")
    search.setCustomValidity(chosen.length ? "" : "Выберите хотя бы одну базу.")
    const dayLabel=days.length===7 ? "Каждый день" : days.map(input=>scheduleDays[Number(input.value)]).join(", ") || "Дни не выбраны"
    const names=chosen.slice(0,2).map(input=>input.parentElement.textContent.trim()).join(", ")
    const baseLabel=chosen.length ? names+(chosen.length>2 ? " и ещё "+(chosen.length-2) : "") : "Базы не выбраны"
    $("[data-schedule-summary]",form).textContent=[sequence.map(step=>step.action ? scheduleActionName(step.action) : "Выберите операцию").join(" → "),
      dayLabel+(form.elements.time.value ? " в "+form.elements.time.value : ""),baseLabel].join(" · ")
    $("[data-schedule-conflicts]",form).innerHTML=conflictText({id:schedule?.id,enabled:true,
      time:form.elements.time.value,days:days.map(d=>Number(d.value)),base_ids:chosen.map(i=>i.value)},scheduleEntries())
  }
  form.addEventListener("input",event=>{
    if (event.target===all) {
      for (const input of baseInputs) if (!input.parentElement.hidden) input.checked=all.checked
    }
    sync(event.target===all || baseInputs.includes(event.target))
  })
  operations.addEventListener("change",event=>{
    const field=event.target
    const index=Number(field.dataset.step)
    const step=sequence[index]
    if (field.name==="schedule_action") {
      const wasPackage=step.action==="update"
      const wasSavedAction=step.action && !idOf(actionsForSchedule,step.action)
      step.action=field.value
      if (step.action!=="update") step.packageId=""
      if (wasSavedAction || wasPackage!==(step.action==="update")) {
        renderOperations()
        operations.querySelector('[name="schedule_action"][data-step="'+index+'"]').focus()
      }
    } else if (field.name==="schedule_package") {
      step.packageId=field.value
    }
    sync(true)
  })
  form.addEventListener("keydown",event=>{if (event.target===search && event.key==="Enter") event.preventDefault()})
  form.addEventListener("click",event=>{
    const button=event.target.closest("button")
    if (!button) return
    if (button.matches("[data-days],[data-schedule-add],[data-step-move],[data-step-remove]")) dirtyModal=true
    if (button.hasAttribute("data-days")) {
      for (const input of dayInputs) input.checked=button.dataset.days.includes(input.value)
      sync()
      return
    }
    let focusIndex
    if (button===add) {
      focusIndex=sequence.length
      sequence.push({action:"",packageId:""})
    } else if (button.hasAttribute("data-step-remove")) {
      const index=Number(button.dataset.step)
      sequence.splice(index,1)
      focusIndex=Math.min(index,sequence.length-1)
    }
    else if (button.hasAttribute("data-step-move")) {
      const index=Number(button.dataset.step)
      const other=index+Number(button.dataset.stepMove)
      const moved=sequence[index]
      sequence[index]=sequence[other]
      sequence[other]=moved
      focusIndex=other
    } else return
    renderOperations()
    sync(true)
    operations.querySelector('[name="schedule_action"][data-step="'+focusIndex+'"]').focus()
  })
  renderOperations()
  sync(true)
}
function packageForm() {
  openModal("Добавить пакет",'<form class="form" data-form="package">'+
    '<label>Полный путь к файлу CF, CFU или EF_*.cfe'+pathControl('<input name="path" required placeholder="D:\\Шаблоны\\1Cv8.cfu">',"file")+'</label>'+
    actions("Добавить")+'</form>')
}
function confirmRemove(record, entity) {
  if (entity === "base") return previewBaseRemoval(record)
  openModal("Удалить расписание",
    '<form class="form" data-form="remove-schedule" data-id="'+esc(record.id)+'"><p>'+
    esc("Удалить ежедневный запуск «"+actionName(record.action)+"» для базы «"+record.base_name+"»?")+
    '</p>'+actions("Удалить расписание")+'</form>')
}
async function previewBaseRemoval(base) {
  openModal("Удалить карточку из реестра",'<p role="status">Проверяем операции и настройки базы…</p>')
  const generation=modalGeneration
  try {
    const preview=await api("/api/bases/remove-preview",{id:base.id})
    if (generation!==modalGeneration || !modal.open) return
    const target='<p><strong>'+esc(preview.name)+'</strong><br>'+esc(preview.connection)+'</p>'
    if (!preview.allowed) {
      const jobs=preview.jobs.map(job=>'<li>'+esc(actionName(job.action))+' · '+
        esc(statuses[job.status]?.[0] || job.status)+'<br>'+esc(job.message)+'<div class="actions">'+
        btn("Открыть отчёт","report","jobs","",job.id)+'</div></li>').join("")
      openModal("Карточку пока нельзя удалить",target+'<p>'+esc(preview.blocker)+'</p>'+
        (jobs ? '<ul>'+jobs+'</ul>' : "")+
        '<div class="actions">'+btn("Проверить снова","remove-base","refresh","",base.id)+'</div>')
      return
    }
    openModal("Удалить карточку из реестра",
      '<form class="form" data-form="remove-base" data-id="'+esc(preview.id)+'">'+target+
      '<input type="hidden" name="connection" value="'+esc(preview.connection)+'">'+
      '<p>Карточка и её настройки перейдут в архив. Права токенов на эту карточку будут отозваны.</p>'+
      (preview.has_publication ? '<p>Веб-публикация сохранит адрес и текущее состояние.</p>' : "")+
      (preview.jobs.length ? '<p>История и уже запущенные или поставленные в очередь задания сохранятся.</p>' : "")+
      '<label class="risk-check"><input type="checkbox" name="confirm" required><span>Переместить карточку в архив реестра</span></label>'+
      actions("Удалить карточку")+'</form>')
  } catch(error) {
    if (generation===modalGeneration && modal.open)
      openModal("Удаление карточки",'<p role="alert">'+esc(error.message)+'</p>')
  }
}

function registryArchive() {
  const entries=(state.archived_bases || []).map(base=>'<li><strong>'+esc(base.name)+'</strong><br>'+
    esc(base.connection)+' · '+esc(date(base.archived_at))+'<div class="actions">'+
    btn("Восстановить карточку","restore-card","refresh","",base.id)+'</div></li>').join("")
  openModal("Архив карточек",entries ? '<ul>'+entries+'</ul>' : '<p>Архив пуст.</p>')
}

function closeReportStream() {
  reportStream?.close()
  reportStream = null
}
function openReportStream(id) {
  const output = $("#report-log-output")
  const panel = output.closest('[role="tabpanel"]')
  const empty = $("#report-log-empty")
  const connection = $("#report-log-connection")
  const text = output.appendChild(document.createTextNode(""))
  // Hidden panels have no scroll metrics. Remember whether the reader was following the log.
  let follow = true
  output.addEventListener("scroll", () => {
    if (!panel.hidden) follow = output.scrollHeight - output.scrollTop - output.clientHeight < 12
  })
  $("#report-content").addEventListener("tabactivate", event => {
    event.target.scrollIntoView({block:"nearest",inline:"nearest"})
    if (!panel.hidden && follow) output.scrollTop = output.scrollHeight
  })
  const source = new EventSource(nodePrefix+"/api/jobs/" + encodeURIComponent(id) + "/log")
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
    if (entry.reset) {
      text.data = ""
      follow = true
    }
    text.appendData(entry.text)
    output.hidden = text.length === 0
    empty.hidden = !output.hidden
    if (!panel.hidden && follow) output.scrollTop = output.scrollHeight
  }
}
function reportJobActions(job) {
  const base=idOf(state.bases,job.base_id)
  const links=base ? btn("Карточка базы","base-overview","bases","",base.id)+
    '<a class="btn" href="'+journalRoute(base.id)+'" data-cmd="close">'+ico("jobs")+'История операций</a>' : ""
  if (job.status === "queued") return links+btn(cancelLabel(job), "cancel-job", "close", "", job.id)
  if (job.status !== "running") return links
  if (job.stop_requested) return links+'<span class="sub" role="status">Принудительная отмена выполняется…</span>'
  return links+btn("Принудительно отменить операцию", "stop-job", "close", "danger", job.id)
}
function reportTabs(id) {
  const url = nodePrefix+"/api/jobs/"+encodeURIComponent(id)
  const section = '<div data-report-block></div>'
  const log = '<p id="report-log-connection" class="sub" role="status">Подключение к журналу…</p>'+
    '<p id="report-log-empty" class="sub" hidden>Записей пока нет.</p>'+
    '<pre id="report-log-output" class="log" tabindex="0" aria-label="Текстовый журнал" hidden></pre>'
  const links = '<div class="actions"><a class="btn" href="'+url+'/report.html" target="_blank" rel="noopener">HTML-отчёт</a>'+
    '<a class="btn" href="'+url+'/report.json" download>JSON-отчёт</a></div>'
  return '<div id="report-content">'+window.updateSettings.tabs("report",[
    ["Сводка",'<div id="report-summary"><p role="status">Загрузка отчёта…</p></div>'],
    ["Этапы выполнения",section],
    ["Текстовый журнал",log],
    ["Параметры и результаты",section],
    ["Связанные задания",section],
    ["Файлы операции",section],
    ["Доставка второй копии",section],
    ["Ранее выполненная проверка",'<div data-report-block="interruption"></div>'],
    ["Экспорт отчёта",links],
  ],"Разделы отчёта")+'</div>'
}
function updateReportBlock(slot, html) {
  if (rendered.get(slot) === html) return
  const panel = slot.parentElement
  const tab = document.getElementById(panel.getAttribute("aria-labelledby"))
  tab.hidden = !html
  if (!html && !panel.hidden) {
    const summary = $('#report-content [role="tab"]')
    summary.click()
    summary.focus()
  }
  const expanded = new Set(Array.from(slot.querySelectorAll("details[open][data-report-section]"),
    item => item.dataset.reportSection))
  replaceContent(slot,html)
  for (const item of slot.querySelectorAll("details[data-report-section]")) {
    if (expanded.has(item.dataset.reportSection)) item.open = true
  }
}
function renderReport(result) {
  const j = result.job
  const canRetry = result.deliveries.some((d) => d.status === "error" && d.can_retry!==0)
  const assessment=j.interruption?.assessment
  const interruption=assessment ? '<p>'+esc(j.interruption.original_message)+'</p>'+
    '<p class="sub">'+esc(date(assessment.checked_at,true))+
      ' · '+(assessment.source==="web" ? "Веб-интерфейс" : "Автоматическая проверка")+'</p>'+
      (assessment.version ? '<p>Версия конфигурации '+esc(assessment.version)+'</p>' : "")+
      (assessment.checks.sessions_available ? '<p>Запрет сеансов и регламентных заданий не обнаружен.</p>' : "")+
      (assessment.issues.length ? '<ul>'+assessment.issues.map(issue=>'<li>'+esc(issue)+'</li>').join("")+'</ul>' :
        '<p>Проверка завершена.</p>') : ""
  const actions =
    (idOf(state.bases,j.base_id)?.pending_config===j.id ?
      btn("К применению конфигурации","base-config","packages","",j.base_id) : "")+
    (canRetry ? btn("Повторить доставку", "retry-delivery", "refresh", "", j.id) : "") +
    (j.maintenance_recovery ? btn("Восстановить параметры обслуживания","restore-maintenance","refresh","",j.id) : "") +
    (j.empty_target ? btn("Повторить создание базы","retry-target","refresh","",j.id) :
      (jobFailed(j) || j.status === "reviewed") && (j.remote_archive || idOf(state.bases, j.base_id))
        ? btn("Повторить операцию", "retry", "refresh", "", j.id)
        : "")
  // Keep the printable HTML contract, including reports returned by older nodes.
  const body = document.createElement("template")
  body.innerHTML = reportMarkup(result.content)
  const headings = new Map(Array.from(body.content.querySelectorAll("section.report-block > h3"),
    heading => [heading.textContent,heading]))
  for (const slot of $("#report-content").querySelectorAll("[data-report-block]")) {
    const heading = headings.get(slot.parentElement.dataset.upGroup)
    if (!heading) {
      updateReportBlock(slot,slot.dataset.reportBlock === "interruption" ? interruption : "")
      continue
    }
    const block = heading.parentElement
    block.remove()
    heading.remove()
    updateReportBlock(slot,block.innerHTML)
  }
  const progress = archiveProgress(j,true)
  replaceContent($("#report-summary"),
    (progress ? '<div class="report-block archive-progress">'+progress+'</div>' : "")+
    body.innerHTML+(actions ? '<div class="report-block actions">'+actions+'</div>' : ""))
}
let reportRequest=0
let reportLoading=false
async function getReport(id, auto = false) {
  const request=++reportRequest
  reportLoading=true
  if (!auto) {
    openModal("Отчёт об операции",reportTabs(id),'<div id="report-job-actions" hidden></div>')
    for (const panel of $("#report-content").querySelectorAll('[role="tabpanel"]')) {
      panel.tabIndex = 0
      const slot = $("[data-report-block]",panel)
      if (slot) updateReportBlock(slot,"")
    }
    modalReport = id
    openReportStream(id)
  }
  const gen = modalGeneration
  try {
    const response = await api("/api/jobs/" + encodeURIComponent(id) + "?view=journal")
    if (gen !== modalGeneration || request!==reportRequest || !modal.open) return
    reportJob = response.job
    for (const jobs of [state.jobs,baseJournal?.jobs,...olderJobPages.map(p=>p.jobs)]) {
      const cached=jobs && idOf(jobs,id)
      if (cached) Object.assign(cached,{status:reportJob.status,transfer_progress:reportJob.transfer_progress,
        stop_requested:reportJob.stop_requested,message:reportJob.message})
    }
    const rowProgress=$('[data-report-id="'+CSS.escape(id)+'"] [data-transfer-progress]')
    if (rowProgress) replaceContent(rowProgress,archiveProgress(reportJob))
    const baseProgress=$('[data-base-progress="'+CSS.escape(id)+'"]')
    if (baseProgress) replaceContent(baseProgress,archiveProgress(reportJob))
    const toolbar = $("#report-job-actions")
    const actions = reportJobActions(reportJob)
    replaceContent(toolbar, actions)
    toolbar.hidden = !actions
    renderReport(response)
    if ($('#form-error [data-cmd="report"]')) $("#form-error").hidden = true
    if (
      !jobActive(response.job) &&
      !response.bsp_monitoring &&
      !response.deliveries.some((d) => jobActive(d) || d.status === "sending" || d.retry_at)
    )
      modalReport = null
  } catch (e) {
    if (gen === modalGeneration && request===reportRequest && modal.open) {
      $("#report-job-actions").hidden = true
      replaceContent($("#form-error"),
        esc(e.message) +
        '<div class="report-block">' +
        btn("Загрузить отчёт снова", "report", "refresh", "", id) +
        "</div>")
      $("#form-error").hidden = false
      if (!auto) {
        $("#report-summary").textContent = ""
        modalReport = null
      }
    }
  } finally {
    if (request===reportRequest) reportLoading=false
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
  const maintenance=ev.target.closest(".maintenance-toggle")
  if (maintenance) {
    const panel=$("#batch-maintenance")
    panel.hidden=!panel.hidden
    maintenance.setAttribute("aria-expanded",String(!panel.hidden))
    placeBaseMenu(maintenance.closest(".base-menu"))
    return
  }
  const b = ev.target.closest("[data-cmd]")
  if (!b) {
    const row = ev.target.closest("[data-report-id]")
    if (row && !ev.target.closest('details') && getSelection()?.isCollapsed !== false) getReport(row.dataset.reportId)
    return
  }
  if (b.disabled) return
  const popover=b.closest(".base-menu:popover-open")
  if (popover) {
    popover.hidePopover()
    popover.previousElementSibling.focus({preventScroll:true})
  }
  const id = b.dataset.id
  switch (b.dataset.cmd) {
    case "dismiss-notice":
      showNotice("")
      break
    case "dismiss-delivery":
      for (const id of state?.delivery_problems || []) dismissedDeliveries.add(id)
      try {
        localStorage.setItem(deliveryDismissKey,JSON.stringify([...dismissedDeliveries]))
      } catch {
        // Keep the dismissal for this tab if storage is unavailable.
      }
      renderDeliveryNotice()
      $("#main").focus({preventScroll:true})
      break
    case "refresh":
      refresh(true)
      break
    case "settings-reset":
      if (confirm("Отменить несохранённые изменения в настройках?")) {
        dirtySettings.clear()
        rendered.delete($("#content"))
        render()
        showNotice("Несохранённые изменения отменены.")
      }
      break
    case "theme-activate": {
      const theme=dispatcherThemes.activate(id)
      rememberView("dark",dispatcherThemes.isDark(theme))
      render()
      dispatcherThemes.notify('Применена схема «'+theme.name+'».')
      break
    }
    case "theme-create":
      dispatcherThemes.openEditor()
      break
    case "theme-edit":
      dispatcherThemes.openEditor(id)
      break
    case "theme-delete":
      if (confirm("Удалить пользовательскую цветовую схему?")) {
        const removed=dispatcherThemes.remove(id)
        if (removed) {
          rememberView("dark",dispatcherThemes.isDark(dispatcherThemes.active()))
          render()
          dispatcherThemes.notify('Схема «'+removed.name+'» удалена.')
        }
      }
      break
    case "theme-reset":
      dispatcherThemes.reset()
      rememberView("dark",false)
      render()
      dispatcherThemes.notify("Восстановлена исходная схема «Петроль».")
      break
    case "package-collapse":
      if (collapsedPackageGroups.has(id)) collapsedPackageGroups.delete(id)
      else collapsedPackageGroups.add(id)
      render()
      break
    case "check-packages":
      b.disabled = true
      try {
        await immediate("/api/packages/check")
      } finally {
        b.disabled = false
      }
      break
    case "history-newer":
      olderJobPages.pop()
      render()
      void refresh()
      break
    case "fold-run":
      if (foldedRuns.has(id)) foldedRuns.delete(id)
      else foldedRuns.add(id)
      render()
      break
    case "history-older": {
      const query=journalQuery
      const base=jobsBaseId
      const filter=jobsFilter
      const previous=olderJobPages.at(-1)
      const last = (previous?.jobs || (base || filter || journalQuery ? baseJournal?.jobs : state.jobs))?.at(-1)
      if (!last) break
      b.disabled = true
      try {
        const older=await api(historyPath(base,last.id))
        if (page==="jobs" && jobsBaseId===base && jobsFilter===filter && query===journalQuery && olderJobPages.at(-1)===previous) {
          olderJobPages.push({...older,before:last.id,received_at:state.server_now})
          render()
        }
      } catch (e) {
        b.disabled = false
        showNotice(e.message,true)
      }
      break
    }
    case "mcp-access":
      await inspectMcpToken(id)
      break
    case "mcp-template":
      mcpIssueForm(idOf(mcpState.tokens,id))
      break
    case "mcp-issue":
      mcpIssueForm()
      break
    case "base-publication": {
      const base=idOf(state.bases,id)
      if (base) {
        openModal("Публикация · "+base.name,publicationTools(base))
        observePublication(base)
      }
      break
    }
    case "base-config": {
      const base=idOf(state.bases,id)
      if (base && supportsBatch(base)) configurationForm(base)
      break
    }
    case "base-maintenance":
    case "base-diagnostics": {
      const base=idOf(state.bases,id)
      if (base && supportsBatch(base)) baseTools(base,b.dataset.cmd==="base-maintenance" ? "Обслуживание" : "Диагностика")
      break
    }
    case "edit-publication": {
      const base=idOf(state.bases,id)
      if (base) publicationForm([base])
      break
    }
    case "batch-publications":
      if (!publicationServers().length) location.hash="settings/publications"
      else publicationForm(state.bases.filter(base=>selectedBaseIds.has(base.id) && supportsBatch(base)),true)
      break
    case "remove-publication": {
      const base=idOf(state.bases,id)
      if (base) openModal("Отвязать настройки публикации", '<form class="form" data-form="remove-publication">'+
        '<input type="hidden" name="base_id" value="'+esc(id)+'"><p>Отвязать настройки базы «'+esc(base.name)+
        '»? Действие доступно для отключённой публикации.</p>'+actions("Отвязать")+'</form>')
      break
    }
    case "add-publication-server":
      publicationServerForm()
      break
    case "scan-publications":
      await loadPublicationInventory()
      break
    case "edit-publication-server": {
      const profile=idOf(publicationServers(),id)
      if (profile) publicationServerForm(profile)
      break
    }
    case "remove-publication-server": {
      const profile=idOf(publicationServers(),id)
      if (profile) openModal("Удалить профиль веб-сервера", '<form class="form" data-form="remove-publication-server" '+
        'data-id="'+esc(id)+'"><p>Удалить профиль «'+esc(profile.name)+'» из Диспетчера?</p>'+actions("Удалить")+'</form>')
      break
    }
    case "thin-download": {
      if (thinDownloading || pending) break
      const [version,architecture]=id.split("/")
      const url=thinCatalog?.versions?.find(item=>item.version===version)?.downloads[architecture]
      if (!url) break
      thinDownloading=id
      render()
      try {
        await immediate("/api/platform/thin-client/download","",{version,architecture,url})
      } finally {
        thinDownloading=""
        render()
      }
      break
    }
    case "generate-publication-restart": {
      const form=b.closest("form")
      form.elements.restart_script.value=publicationRestartScript(form.elements.kind.value)
      form.elements.restart_script.focus()
      break
    }
    case "thin-import":
      thinClientForm()
      break
    case "mcp-copy": {
      const input=$("#mcp-secret")
      input.select()
      try {
        await navigator.clipboard.writeText(input.value)
        b.textContent="Скопировано"
      } catch {
        b.textContent="Токен выделен. Нажмите Ctrl+C"
      }
      break
    }
    case "mcp-revoke": {
      const token=idOf(mcpState.tokens,id)
      if (token) openModal("Отозвать токен MCP", '<form class="form" data-form="mcp-revoke" data-id="'+esc(id)+'">'+
        '<p>Закрыть доступ по токену '+esc(id.slice(0,8))+' владельца «'+esc(token.owner)+'»?</p>'+
        actions("Отозвать")+'</form>')
      break
    }
    case "mcp-journal":
      mcpBefore=id==="latest" ? "" : id
      await refresh(true)
      break
    case "close":
      if (dirtyModal && !allowDiscardModal()) { ev.preventDefault(); break }
      dirtyModal=false
      closeModal()
      break
    case "base":
      baseForm()
      break
    case "refresh-its-releases":
      if (checkingIts) break
      checkingIts = true
      render()
      try {
        const result = await api("/api/releases/refresh-registry", {})
        const summary = [
          `Релизы ИТС найдены для баз: ${result.found}.`,
          result.no_offer && `ИТС не предложил релиз для баз: ${result.no_offer}.`,
          result.missing && `Нужны сведения о конфигурации и платформе для баз: ${result.missing}.`,
          result.failed && `Не удалось проверить баз: ${result.failed}. ${result.error}`,
        ].filter(Boolean).join(" ")
        await refresh(true)
        showNotice(summary, result.failed > 0)
      } catch (e) {
        showNotice(e.message, true)
      } finally {
        checkingIts = false
        if (page === "bases") render()
      }
      break
    case "base-overview": {
      const base=idOf(state.bases,id)
      if (base) baseOverview(base)
      break
    }
    case "registry-view": editRegistry(); break
    case "column-left":
    case "column-right": moveColumn(b); dirtyModal=true; break
    case "registry-defaults": editRegistry(registryPreferences()); dirtyModal=true; break
    case "registry-scope":
      registryScope=id
      render()
      break
    case "show-selection":
      registryScope=registryScope==="selected" ? "all" : "selected"
      searchText=""
      render()
      $(".registry-panel").scrollIntoView({block:"start"})
      break
    case "registry-reset":
      registryScope="all"
      searchText=""
      render()
      $("#base-search").focus()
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
    case "add-archive":
      archiveStorageForm()
      break
    case "check-app-update":
    case "check-windows-service":
      await showApplicationStatus(b,b.dataset.cmd==="check-windows-service")
      break
    case "install-app-update":
      if (pending) return
      pending=true
      try {
        await installApplicationUpdate(id)
      } catch (error) {
        modal.close()
        showNotice(error.message,true)
      } finally { pending=false }
      break
    case "manage-windows-service": {
      const installing=id==="install"
      const title=installing ? "Установить службу Windows" : "Удалить службу Windows"
      openModal(title,'<form class="form" data-form="'+(installing ? "install-service" : "remove-service")+
        '"><p>'+ (installing ? "Служба будет запускаться вместе с Windows с собственным профилем и портом 8792." :
          "Служба будет остановлена и удалена. Её базы, настройки и архивы сохранятся.")+'</p>'+
        actions(installing ? "Установить" : "Удалить")+'</form>')
      break
    }
    case "edit-archive": {
      const profile=idOf(state.archive_storages,id)
      if (profile) archiveStorageForm(profile)
      break
    }
    case "remove-archive": {
      const profile=idOf(state.archive_storages,id)
      if (profile) openModal("Удалить хранилище",
        '<form class="form" data-form="remove-archive" data-id="'+esc(id)+'"><p>Удалить хранилище «'+
        esc(profile.name)+'» из списка? Уже отправленные архивы сохранятся.</p>'+actions("Удалить")+'</form>')
      break
    }
    case "check-archive":
      await checkConnection(idOf(state.archive_storages,id),"/api/archive-storages/check")
      break
    case "retry-target": {
      if (!reportJob?.empty_target || reportJob.id!==id || pending) break
      if (!confirm("Повторить создание из "+reportJob.remote_archive.filename+" в папке "+reportJob.empty_target+"?")) break
      pending=true
      try {
        const queued=await api("/api/remote-archives/retry",{id,confirm:true})
        await getReport(queued.id)
        await refresh(true)
      } catch (e) { $("#form-error").textContent=e.message;$("#form-error").hidden=false }
      finally { pending=false }
      break
    }
    case "remote-archives":
      await openRemoteArchives(id)
      break
    case "base-remote-archives":
      await openRemoteArchives("",id)
      break
    case "all-remote-archives":
      remoteArchiveView.source=""
      remoteArchiveView.offset=0
      await showRemoteArchives()
      break
    case "refresh-remote-archives":
      if (remoteArchiveView) await showRemoteArchives()
      break
    case "page-remote-archives":
      remoteArchiveView.offset=Number(id)
      await showRemoteArchives()
      break
    case "select-remote-archive":
      remoteArchiveForm(Number(id))
      break
    case "archive-fingerprint":
      await inspectArchiveHost(b)
      break
    case "check-archive-form": {
      const form=b.form
      if (["host","port","url","username"].some(key=>!form.elements[key].reportValidity())) break
      b.disabled=true
      try {
        await renderConnectionCheck($("[data-connection-result]",form),"/api/archive-storages/check",
          {id:form.dataset.id || "",settings:archiveConnection(new FormData(form))})
      } finally {
        b.disabled=false
      }
      break
    }
    case "registry-archive":
      registryArchive()
      break
    case "restore-card": {
      const base=idOf(state.archived_bases || [],id)
      if (base) openModal("Восстановить карточку",
        '<form class="form" data-form="restore-card" data-id="'+esc(id)+'"><p>'+esc(base.name)+'</p>'+
        '<input type="hidden" name="connection" value="'+esc(base.connection)+'">'+
        '<label class="risk-check"><input type="checkbox" name="confirm" required><span>Вернуть карточку и настройки в реестр</span></label>'+
        actions("Восстановить карточку")+'</form>')
      break
    }
    case "remove-base": {
      const base = idOf(state.bases, id)
      if (base) confirmRemove(base, "base")
      break
    }
    case "send-archives":
      operationForm(id,"send_archives")
      break
    case "base-operation":
      if (["apply_patch","restore_support","load_cf"].includes(b.dataset.action)) manualUpdateForm(id,b.dataset.action)
      else operationForm(id,b.dataset.action)
      break
    case "read-base":
      operationForm(id,"check")
      break
    case "update-base":
      operationForm(id,"update_latest")
      break
    case "replan": await prepareUpdates(id.split(","));break
    case "preview-update": {
      const values=new FormData(b.form)
      await prepareUpdates(values.getAll("base_id").concat(values.getAll("base_ids")))
      break
    }
    case "backup-base": {
      const base = idOf(state.bases,id)
      if (base) operationForm(id,base.kind==="legacy" ? "legacy_zip" : "backup")
      break
    }
    case "batch-update":
      batchOperationForm("update_latest",selectedBaseIds)
      break
    case "batch-action":
      await batchOperationsForm(id)
      break
    case "manual-update":
      manualUpdateForm(id)
      break
    case "copies":
      await copiesForm(id)
      break
    case "batch-backup":
      batchOperationForm("backup",selectedBaseIds)
      break
    case "clear-base-selection":
      selectedBaseIds.clear()
      render()
      break
    case "week-view": weeklyView=!weeklyView;render();break
    case "schedule":
      groupScheduleForm()
      break
    case "schedule-base":
      groupScheduleForm(null,new Set([id]))
      break
    case "edit-group-schedule": {
      const group=idOf(state.group_schedules,id)
      const daily=idOf(state.schedules,id)
      if (group || daily) groupScheduleForm(group || dailySchedule(daily))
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
      if (j?.remote_archive) await openRemoteArchives(j.remote_archive.storage_id,j.base_id)
      else if (j?.action==="restore") await copiesForm(j.source_base_id || j.base_id,j.artifact_id)
      else if (j) operationForm(j.base_id,j.action,j.package_id,j.extension)
      break
    }
    case "cancel-job":
      await confirmCancellation(id)
      break
    case "stop-job": {
      const j=reportJob?.id===id ? reportJob : idOf(state.jobs,id) || idOf(baseJournal?.jobs || [],id) ||
        olderJobPages.map(page=>idOf(page.jobs || [],id)).find(Boolean)
      if (j?.status!=="running" || j.stop_requested) break
      openModal("Принудительная отмена",
        '<form class="form" data-form="stop-job" data-id="'+esc(j.id)+'"><p>Принудительно отменить операцию «'+
        esc(actionName(j.action))+'» '+(j.action==="download_archive" ? 'для копии базы' : 'для базы')+' «'+
        esc(j.base_name)+'»?'+(j.action==="download_archive" ? "" : " Уже применённые изменения могут сохраниться.")+'</p>'+
        (hasFollowingSteps(j) ? '<p>Следующие шаги этого запуска для этой базы будут отменены.</p>' : "")+
        '<div class="form-actions">'+btn("Вернуться к отчёту","report","","",j.id)+
        '<button class="btn danger" type="submit">Принудительно отменить</button></div></form>')
      break
    }
    case "restore-maintenance":
      b.disabled=true
      try {
        await api("/api/jobs/restore-maintenance",{id})
        await getReport(id)
      } catch(error) {
        if (b.isConnected) b.disabled=false
        showNotice(error.message,true)
      }
      break
  }
})
document.addEventListener("input", (ev) => {
  if (["publication-settings","publication-batch-settings"].includes(ev.target.form?.dataset.form) &&
      (ev.target.hasAttribute("data-publication-alias") || ev.target.type==="checkbox"))
    ev.target.dataset.manual="true"
  const connectionResult=ev.target.form && $("[data-connection-result]",ev.target.form)
  if (connectionResult) connectionResult.hidden=true
  if (ev.target.form?.dataset.updateSettings==="archive-storage" &&
      ["host","port","kind","fingerprint"].includes(ev.target.name)) {
    const form=ev.target.form
    $("[data-archive-fingerprint-result]",form).hidden=true
    if (["host","port"].includes(ev.target.name)) form.elements.fingerprint.value=""
  }
  if (ev.target.name==="host" && ev.target.form?.elements.trust_server_certificate)
    ev.target.form.elements.trust_server_certificate.checked=false
  if (ev.target.name==="connection" && ev.target.form?.elements.kind?.value==="auto" &&
      ["base","edit-base"].includes(ev.target.form.dataset.form)) updateConnectionHint()
  if (ev.target.id === "base-search") {
    searchText = ev.target.value
    renderBaseRows()
  }
})
document.addEventListener("change", (ev) => {
  const { target } = ev
  if (["publication-settings","publication-batch-settings"].includes(target.form?.dataset.form)) {
    if (target.name==="server_id") readPublicationForm(target.form)
    else if (target.hasAttribute("data-publication-alias")) {
      const result=publicationLookups.get(target.form)
      if (result) renderPublicationLookup(target.form,result)
    }
  }
  if (target.name==="kind" && ["add-publication-server","edit-publication-server"].includes(target.form?.dataset.form))
    syncPublicationServer(target.form)
  if (target.form?.dataset.form==="batch-operation") {
    if (target.name==="batch_parameter_mode") {
      renderBatchFields(target.form,target.value==="individual")
    }
    else if (target.hasAttribute("data-batch-package")) {
      const field=target.closest("label").nextElementSibling
      field.hidden=target.value!=="file"
      const input=$("input",field)
      input.disabled=field.hidden
      input.required=!field.hidden
    }
  }
  if (target.form?.dataset.updateSettings==="archive-storage" && ["kind","security","auth"].includes(target.name))
    updateArchiveFields(target.form)
  if (target.id === "select-visible-bases" || target.hasAttribute("data-select-base")) {
    const inputs = target.id === "select-visible-bases"
      ? document.querySelectorAll('#base-rows [data-select-base]:enabled')
      : [target]
    for (const input of inputs) {
      const id = input.dataset.selectBase
      input.checked=target.checked
      if (target.checked) selectedBaseIds.add(id)
      else selectedBaseIds.delete(id)
    }
    if (registryScope==="selected") render()
    else {
      replaceContent($("#selection-tools"),selectionToolbar())
      rendered.delete($("#content"))
      rendered.delete($("#base-rows"))
      syncSelectVisibleBases()
    }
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
  if (target.id==="remote-storage" || target.id==="remote-source") {
    const view=remoteArchiveView
    view.offset=0
    if (target.id==="remote-storage") {
      view.storageId=target.value
      view.source=view.baseId.slice(0,8)
    } else view.source=target.value
    void showRemoteArchives()
  }
  if (target.form?.dataset.form==="remote-restore" && target.name!=="confirm") syncRemoteRestoreTarget()
  if (ev.target.id === "base-kind") updateConnectionHint()
  if (ev.target.name === "update_group" && ev.target.closest(".base-editor"))
    syncPolicyInheritance($('[data-update-settings="base"]',modal),ev.target.value)
  if (ev.target.id === "pause-mode") updatePauseMode()
  if (ev.target.name==="kind" && ["add-sql","edit-sql"].includes(ev.target.form?.dataset.form))
    updateSqlProfileFields(ev.target.form)
  if (target.id==="job-filter" || target.id==="job-base")
    location.hash=journalRoute($("#job-base").value,$("#job-filter").value,journalCriteria())
  if (target.id==="package-product" || target.id==="package-grouped") {
    const product=$("#package-product")
    location.hash=packageRoute(product.selectedIndex===0 ? null : product.value, $("#package-grouped").checked)
  }
  if (target.id==="settings-jump") location.hash=target.value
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
    if (!discardSettings()) return
    selectedPolicyGroup = owner
    render()
    $("#policy-group-editor")?.focus()
    return
  }
  const name = form.dataset.form, values = new FormData(form),
    body = Object.fromEntries(values)
  if (name==="batch-operation" && body.action==="update_latest") {
    await prepareUpdates(values.getAll("base_ids"))
    return
  }
  const id = form.dataset.id
  if (id) body.id = id
  if (body.confirm) body.confirm = true
  if (["batch","group-schedule","edit-group-schedule","registry-assign"].includes(name)) body.base_ids=values.getAll("base_ids")
  if (name==="group-schedule" || name==="edit-group-schedule") {
    body.actions=values.getAll("schedule_action")
    body.package_ids=Object.fromEntries([...form.querySelectorAll('[name="schedule_package"]')].map(field=>
      [field.dataset.step,field.value]))
    delete body.schedule_action
    delete body.schedule_package
    body.name=body.name || body.actions.map(scheduleActionName).join(" → ").slice(0,150)
    body.days=values.getAll("days").map(Number)
    body.retries=Number(values.get("retries"))
    body.confirm_destination=values.has("confirm_destination")
    if (body.actions.includes("send_archives")) body.storage_revision=Number($("[data-schedule-target]",form).dataset.revision)
    body.windows=values.has("confirm_windows")
    body.confirm_windows=body.windows
  }
  if (name==="apply-plan") {
    body.action="update_latest"
    const bases=values.getAll("base_id"), plans=values.getAll("preview_id")
    if (bases.length>1) {
      body.base_ids=bases
      body.preview_ids=Object.fromEntries(bases.map((base,index)=>[base,plans[index]]))
      delete body.base_id
      delete body.preview_id
    }
  }
  if (body.action === "revoke_patch" && body.package_id === "by-name") delete body.package_id
  if (name === "base" || name === "edit-base") {
    if (body.kind==="auto") body.kind=serverConnection(body.connection) ? "server" : "file"
    if (supportsBatch(body)) {
      body.run_bsp=form.elements.run_bsp.checked
      body.rag={enabled:form.elements.rag_enabled.checked}
      if (body.rag.enabled) {
        body.rag.time=form.elements.rag_time.value
        body.rag.extensions=form.elements.rag_extensions.checked
      }
      delete body.rag_enabled
      delete body.rag_time
      delete body.rag_extensions
    }
    else {
      const old=idOf(state.bases,id)
      body.user=old?.user || ""
      body.platform=old?.platform || ""
    }
    body.force_terminate_sessions = supportsBatch(body) && form.elements.force_terminate_sessions.checked
  }
  if (["add-server","edit-server","add-sql","edit-sql"].includes(name)) readConnectionFields(name,body)
  if (["publication-settings","publication-batch-settings"].includes(name)) {
    for (const flag of Object.keys(publicationFlags)) body[flag]=form.elements[flag].checked
    if (name==="publication-batch-settings")
      body.bases=values.getAll("base_ids").map(base_id=>({base_id,alias:values.get("alias:"+base_id)}))
  }
  if (name==="run" && body.apply_mode) {
    body.override={modified:body.apply_mode}
    delete body.apply_mode
  }
  if (name==="application-schedule") {
    body.days=values.getAll("days").map(Number)
    body.enabled=form.elements.enabled.checked
  }
  if (name === "settings") {
    if (form.elements.autostart) body.autostart=form.elements.autostart.checked
    if (form.elements.mssql_compression) body.mssql_compression=form.elements.mssql_compression.checked
    if (form.elements.dt_zip) body.dt_zip=form.elements.dt_zip.checked
    for (const key of ["job_workers","retain_count","retain_weeks","retain_months","retain_quarters","retain_years"])
      if (values.has(key)) body[key] = Number(body[key])
  }
  const paths = {
    "publication-settings": "/api/publications",
    "publication-batch-settings": "/api/publications/batch",
    "remove-publication": "/api/publications/remove",
    "add-publication-server": "/api/publication-servers",
    "edit-publication-server": "/api/publication-servers/edit",
    "remove-publication-server": "/api/publication-servers/remove",
    "thin-download": "/api/platform/thin-client/download",
    "thin-import": "/api/platform/thin-client/import",
    "mcp-issue": "/api/mcp/tokens",
    "mcp-revoke": "/api/mcp/tokens/revoke",
    base: "/api/bases",
    "edit-base": "/api/bases/edit",
    "remove-base": "/api/bases/remove",
    "restore-card": "/api/bases/restore-card",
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
    "add-archive": "/api/archive-storages",
    "edit-archive": "/api/archive-storages/edit",
    "remove-archive": "/api/archive-storages/remove",
    "application-schedule": "/api/application/schedule",
    "install-service": "/api/application/service/install",
    "remove-service": "/api/application/service/remove",
    "import-backup": "/api/backups/import",
    "restore-copy": body.restore_mode==="new" ? "/api/backups/restore-new" : "/api/jobs",
    "remote-restore": "/api/remote-archives/jobs",
    "remote-download": "/api/remote-archives/jobs",
    "apply-plan": body.base_ids ? "/api/jobs/batch" : "/api/jobs",
    "batch-operation": "/api/jobs/batch",
    "update-file": "/api/packages",
    run: "/api/jobs",
    batch: "/api/jobs/batch",
    "group-schedule": "/api/group-schedules",
    "edit-group-schedule": "/api/group-schedules/edit",
    "remove-group-schedule": "/api/group-schedules/remove",
    "update-policy": "/api/update/policy",
    "remove-schedule": "/api/schedules/remove",
    settings: "/api/settings",
    package: "/api/packages",
    "stop-job": "/api/jobs/stop",
    "cancel-queued": "/api/jobs/cancel",
  }
  const messages = {
    "cancel-queued": "Операция отменена.",
    "publication-settings": "Настройки публикации сохранены.",
    "remove-publication": "Настройки публикации отвязаны.",
    "add-publication-server": "Профиль веб-сервера добавлен.",
    "edit-publication-server": "Профиль веб-сервера сохранён.",
    "remove-publication-server": "Профиль веб-сервера удалён.",
    "mcp-revoke": "Токен отозван.",
    base: "База добавлена.",
    "edit-base": "Карточка базы сохранена.",
    "remove-base": "Карточка базы удалена.",
    "registry-group-add": "Группа создана.",
    "registry-group-edit": "Название группы сохранено.",
    "registry-group-remove": "Группа удалена.",
    "registry-assign": "Группа баз сохранена.",
    "import-backup": "Копия подключена.",
    "restore-copy": "Восстановление поставлено в очередь.",
    "remote-restore": "Восстановление внешней копии поставлено в очередь.",
    "remote-download": "Копия поставлена в очередь скачивания. Готовый файл появится в отчёте.",
    "apply-plan": "Обновление поставлено в очередь.",
    run: "Операция поставлена в очередь.",
    "group-schedule": "Расписание сохранено.",
    "edit-group-schedule": "Расписание сохранено.",
    "remove-group-schedule": "Групповое расписание удалено.",
    "update-policy": "Настройки обновления сохранены.",
    "remove-schedule": "Расписание удалено.",
    settings: "Настройки сохранены.",
    "add-archive": "Хранилище добавлено.",
    "edit-archive": "Настройки хранилища сохранены.",
    "remove-archive": "Хранилище удалено из списка.",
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
  submit.textContent = name==="thin-download" ? "Скачиваем дистрибутив…" : "Сохранение…"
  try {
    if (name==="restore-copy") body.action="restore"
    if (window.updateSettings) {
      if ((name==="base" || name==="edit-base") && supportsBatch(body)) {
        body.update_policy=window.updateSettings.read(form,"base")
        body.repositories=repositoryChanges(form)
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
    if (name==="install-service" || name==="remove-service") body.confirm=true
    if (name==="stop-job") body.confirm=true
    if (name==="add-archive" || name==="edit-archive") Object.assign(body,archiveStorageValues(values))
    if (name==="mcp-issue") {
      const request=body.mode==="super" ? {super_access:true} :
        {permissions:form.permissions, os_profile:form.permissions.windows.length ? body.os_profile : ""}
      const issued = await api(paths[name], {owner:body.owner,...request})
      mcpBefore=""
      mcpIssued(issued.token)
      void refresh(true)
      return
    }
    const r = await api(paths[name], name==="batch-operation" ? await batchRequest(values) : body)
    if (dirtySettings.delete(form)) rendered.delete($("#content"))
    if (name==="stop-job") {
      await refresh(true)
      await getReport(id)
      return
    }
    if (name==="update-file") {
      await refresh(true)
      operationForm(body.base_id,body.action,r.id)
      return
    }
    if (name === "import-backup" && r.id) {
      await refresh(true)
      await copiesForm(body.base_id,r.id)
      return
    }
    await refresh(true)
    if (modal.open && modal.contains(form)) modal.close()
    showNotice(r.message || messages[name], false, ["run","apply-plan","restore-copy","remote-restore","remote-download"].includes(name) ? r.id : "",
      paths[name]==="/api/jobs/batch" ? "#jobs" : "")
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
setupAppearance()
nodeDirectory.start()
if (typeof registryFilter.search==="string") searchText=registryFilter.search
if (["all","active","attention","updates"].includes(registryFilter.scope)) registryScope=registryFilter.scope
window.addEventListener("dispatcher-themes-changed",()=>{
  if (page==="settings/appearance") render()
})
navigate()
refresh(true)
function pollView() {
  if (document.hidden || pending) return
  if (modal.open) {
    if ($(".schedule-editor",modal)) void refresh()
    if (modalReport !== null && !reportLoading) void getReport(modalReport,true)
    return
  }
  if (connected && page==="mcp" && mcpView==="activity" && Date.now()-fullStateAt<60000 && !mcpState?.error) return
  if (!connected || ["bases", "jobs", "schedules", "mcp", "settings/application"].includes(page)) void refresh()
}
document.addEventListener("visibilitychange",pollView)
let pollTick=0
setInterval(()=>{
  pollTick=(pollTick+1)%3
  const transferring=job=>job && jobActive(job) &&
    (job.transfer_progress || ["send_archives","download_archive","restore"].includes(job.action))
  const active=modal.open ? modalReport && transferring(reportJob) :
    ["bases","jobs"].includes(page) && (state?.jobs.some(transferring) ||
      (olderJobPages.at(-1) || baseJournal)?.jobs?.some(transferring))
  if (active || !pollTick) pollView()
},1500)
