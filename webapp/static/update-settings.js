/* Shared update-policy editor. Its controls are serialized only by read(). */
(() => {
  "use strict"

  const scopes = new Set(["global", "group", "base", "run"])
  const lists = new Set(["paths", "lines"])
  const textKinds = new Set(["text", "path", "url", "version", "datetime", "com_method"])
  const directories = new Set(["download_dir","test_source_dir","patch_dir","backup_dir","repo_path"])
  const validKey = /^[a-z][a-z0-9_]*$/
  const defaults = new WeakMap()
  const beforeSearch = new WeakMap()
  let nextId = 0

  function escape(value) {
    return String(value ?? "").replace(/[&<>"']/g, char => ({
      "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;",
    })[char])
  }

  function displayValue(value, kind) {
    if (value === undefined || value === null) return ""
    if (lists.has(kind)) return Array.isArray(value) ? value.join("\n") : ""
    return String(value)
  }

  function option(value, label, selected) {
    return '<option value="' + escape(value) + '"' + (selected ? " selected" : "") + ">" + escape(label) + "</option>"
  }

  function control(spec, raw, scope, id, description, hasValue) {
    const value = displayValue(raw, spec.kind)
    const inherit = scope !== "global"
    const common = ' id="' + id + '" class="up-control" data-up-control' +
      (description ? ' aria-describedby="' + description + '"' : "")

    if (spec.kind === "secret") {
      return '<input type="password"' + common + ' maxlength="2048" autocomplete="new-password" spellcheck="false">' +
        '<label class="up-clear"><input type="checkbox" data-up-clear aria-label="' +
        escape("Удалить сохранённое значение — " + spec.label) + '"><span>Удалить сохранённое значение на этом уровне</span></label>'
    }

    if (spec.kind === "bool" || spec.kind === "choice") {
      const options = spec.kind === "bool"
        ? [{value: true, label: "Включено"}, {value: false, label: "Выключено"}]
        : spec.choices || []
      return "<select" + common + ">" +
        (inherit ? option("", "Наследовать", !hasValue) : "") +
        options.map(item => option(item.value, item.label, value === String(item.value))).join("") +
        "</select>"
    }

    const placeholder = inherit ? ' placeholder="Наследовать"' : ""
    if (lists.has(spec.kind)) {
      return "<textarea" + common + placeholder + ' rows="3" spellcheck="false">' +
        escape(value) + "</textarea>"
    }
    if (spec.kind === "int") {
      const min = Number.isFinite(spec.min) ? ' min="' + spec.min + '"' : ""
      const max = Number.isFinite(spec.max) ? ' max="' + spec.max + '"' : ""
      return '<input type="number" step="1" inputmode="numeric"' + common + min + max + placeholder +
        (inherit ? "" : " required") + ' value="' + escape(value) + '">'
    }
    const type = spec.kind === "url" ? "url" : spec.kind === "datetime" ? "datetime-local" : "text"
    const rules = spec.kind === "version"
      ? ' pattern="[0-9]{1,5}([.][0-9]{1,5}){1,3}" title="Номер версии из 2–4 частей, например 8.3.27.2074"'
      : spec.kind === "datetime" ? ' step="60"' : ""
    return '<input type="' + type + '"' + common + rules + placeholder +
      ' maxlength="2048" spellcheck="false" value="' + escape(value) + '">'
  }

  function row(spec, values, scope, id) {
    // Passwords supplied by callers never enter the markup or initial-value metadata.
    const secret = spec.kind === "secret"
    const own = !secret && Object.hasOwn(values, spec.key) && values[spec.key] !== null && values[spec.key] !== undefined
    const value = secret ? undefined : own ? values[spec.key] : scope === "global" ? spec.default : undefined
    const notes = []
    if (spec.help) notes.push(spec.help)
    if (spec.kind === "datetime") notes.push("По времени сервера Диспетчера.")
    if (secret) notes.push("Введите новый пароль, чтобы заменить сохранённый. Пустое поле оставляет его в силе.")
    if (lists.has(spec.kind) && !spec.help) notes.push("По одному значению на строку.")
    const helpId = notes.length ? id + "-help" : ""
    const picker = spec.kind==="paths" ? "folders" : spec.key==="extension_files" ? "extension" :
      directories.has(spec.key) ? "folder" : spec.kind==="path" ? "file" : ""
    const sourceId = !secret && ["base","group"].includes(scope) ? id + "-source" : ""
    const input = control(spec, value, scope, id, [helpId,sourceId].filter(Boolean).join(" "), own)
    return '<div class="up-field" data-up-key="' + escape(spec.key) + '" data-up-kind="' + escape(spec.kind) +
      '" data-up-default="'+escape(secret ? "" : displayValue(spec.default,spec.kind))+'" data-up-own="' + (own ? "1" : "0") + '">' +
      '<div class="up-description"><label class="up-label" for="' + id + '">' + escape(spec.label) + "</label>" +
      (helpId ? (notes.join(" ").length>115 ? '<details class="policy-help"><summary>Подробнее</summary>' : "")+
        '<small class="up-help" id="' + helpId + '">' + escape(notes.join(" ")) + "</small>"+
        (notes.join(" ").length>115 ? "</details>" : "") : "") +
      '<small class="up-origin"></small>' +
      '</div><div class="up-value">' + (picker ? window.pathControl(input,picker) : input) +
      (sourceId ? '<small class="up-source" data-up-source id="' + sourceId + '"></small>' : "") + '</div></div>'
  }

  function render(schema, values = {}, scope = "global") {
    if (!Array.isArray(schema) || !scopes.has(scope)) throw new Error("Неизвестная схема или уровень настроек.")
    const selected = values && typeof values === "object" && !Array.isArray(values) ? values : {}
    const id = "update-policy-" + ++nextId
    const groups = new Map()
    let fields = 0
    for (const spec of schema) {
      if (!spec || !validKey.test(spec.key) || !spec.scopes?.includes(scope)) continue
      if (!textKinds.has(spec.kind) && !lists.has(spec.kind) && !["bool","choice","int","secret"].includes(spec.kind)) {
        throw new Error("Неизвестный тип настройки «" + spec.label + "».")
      }
      const group = String(spec.group || "Общие параметры")
      if (!groups.has(group)) groups.set(group, [])
      groups.get(group).push(row(spec, selected, scope, id + "-" + fields++))
    }
    if (!fields) return '<section class="update-settings" data-update-settings="' + scope + '"><p>Для этого уровня нет параметров.</p></section>'
    const search = '<div class="up-searchbar"><input class="up-control" type="search" data-up-search ' +
      'aria-label="Найти параметр" placeholder="Найти параметр или раздел" autocomplete="off">' +
      '<button type="button" data-up-reset aria-label="Сбросить поиск" title="Сбросить поиск" hidden>×</button></div>'
    const filters = '<div class="up-filters">' + search +
      '<label class="risk-check up-only"><input type="checkbox" data-up-only>Только изменённые</label></div>' +
      '<p class="up-note" data-up-result role="status"></p>'
    const sections = [...groups].map(([group, rows]) => [group, rows.join(""), rows.length])
    return '<section class="update-settings" data-update-settings="' + scope + '">' +
      tabs(id, sections, "Разделы настроек обновления", filters) + '</section>'
  }

  function updateOrigin(field) {
    const input=field.querySelector("[data-up-control]")
    const scope=field.closest("[data-update-settings]").dataset.updateSettings
    const dirty=input.value!==initial(input) || field.querySelector("[data-up-clear]")?.checked
    const own=field.dataset.upKind!=="secret" && (scope==="global" ? input.value!==field.dataset.upDefault : input.value!=="")
    field.dataset.modified=dirty || own ? "yes" : "no"
    const origin=field.querySelector(".up-origin")
    origin.textContent=(dirty ? "Изменено · " : "")+(scope==="global" ? "Общие настройки" :
      own ? (scope==="base" ? "Эта база" : "Эта группа") : field.dataset.upKind==="secret" ? "Пароль" : "Наследование")
    const inherited=field.querySelector("[data-up-source]")
    if (inherited) inherited.hidden=own
  }
  function showInheritance(root, schema, globalValues, groupValues, groupName) {
    if (!root) return
    const definitions = new Map(schema.map(spec => [spec.key, spec]))
    for (const sourceNote of root.querySelectorAll("[data-up-source]")) {
      const spec = definitions.get(sourceNote.closest("[data-up-key]").dataset.upKey)
      const fromGroup = Object.hasOwn(groupValues, spec.key)
      const source = fromGroup ? "Группа «" + groupName + "»" :
        spec.scopes.includes("global") ? "Общие настройки" : "По умолчанию"
      const value = fromGroup ? groupValues[spec.key] : globalValues[spec.key] ?? spec.default
      let label = displayValue(value, spec.kind)
      if (Array.isArray(value) && value.length > 1) label = value[0] + " (ещё " + (value.length - 1) + ")"
      if (spec.kind === "bool") label = value ? "Включено" : "Выключено"
      if (spec.kind === "choice") label = spec.choices.find(item=>item.value===value)?.label || label
      sourceNote.textContent = source + " · " + (label || "не задано")
    }
    for (const field of root.querySelectorAll("[data-up-key]")) updateOrigin(field)
  }

  function tabs(id, groups, label, toolbar = "") {
    return '<div class="settings-nav up-tabs" role="tablist" aria-label="'+escape(label)+'">'+
      groups.map(([group,,count],index)=>
        '<button type="button" role="tab" id="'+id+'-tab-'+index+'" aria-controls="'+id+'-panel-'+index+
        '" aria-selected="'+(index===0)+'" tabindex="'+(index===0 ? "0" : "-1")+'">'+escape(group)+
        (count == null ? "" : '<span class="up-count" aria-hidden="true">'+escape(count)+'</span>')+'</button>').join("")+
      '</div>'+toolbar+groups.map(([group,content],index)=>
        '<section role="tabpanel" class="up-fields" id="'+id+'-panel-'+index+'" aria-labelledby="'+id+'-tab-'+index+
        '" data-up-group="'+escape(group)+'"'+(index===0 ? "" : " hidden")+'>'+content+'</section>').join("")
  }

  function normalize(value) {
    return value.toLocaleLowerCase("ru").replace(/ё/g, "е")
  }

  function activate(list, selected) {
    for (const tab of list.querySelectorAll('[role="tab"]')) {
      const active=tab===selected
      tab.tabIndex=active ? 0 : -1
      tab.setAttribute("aria-selected",String(active))
      document.getElementById(tab.getAttribute("aria-controls")).hidden=!active
    }
    selected?.dispatchEvent(new Event("tabactivate", {bubbles:true}))
  }

  function filter(root) {
    const words = normalize(root.querySelector("[data-up-search]").value.trim()).split(/\s+/).filter(Boolean)
    const list = root.querySelector(".up-tabs")
    const active = list.querySelector('[aria-selected="true"]')
    const only=root.querySelector("[data-up-only]").checked
    const filtering=words.length || only
    if (filtering && !beforeSearch.has(root)) beforeSearch.set(root, active)
    let total = 0
    for (const tab of list.querySelectorAll('[role="tab"]')) {
      const group = document.getElementById(tab.getAttribute("aria-controls"))
      const name = group.dataset.upGroup
      let matches = 0
      for (const field of group.querySelectorAll("[data-up-key]")) {
        const label = field.querySelector(".up-label").textContent
        const help = field.querySelector(".up-help")?.textContent || ""
        const text = normalize(name + " " + label + " " + help + " " + field.dataset.upKey)
        updateOrigin(field)
        const match = (!only || field.dataset.modified==="yes") &&
          !field.hasAttribute("data-up-unavailable") && words.every(word => text.includes(word))
        field.hidden = !match
        if (match) matches++
      }
      tab.querySelector(".up-count").textContent = matches
      tab.hidden = !matches
      total += matches
    }
    list.hidden = !total
    const preferred = filtering ? active : beforeSearch.get(root) || active
    const next = preferred && !preferred.hidden ? preferred : list.querySelector('[role="tab"]:not([hidden])')
    if (next !== active) activate(list, next)
    if (!filtering) beforeSearch.delete(root)
    root.querySelector("[data-up-reset]").hidden = !words.length
    root.querySelector("[data-up-result]").textContent = !filtering ? "" :
      total ? "Найдено параметров: " + total : "Подходящих параметров нет."
  }

  function setServerFields(root, server) {
    if (!root?.querySelector("[data-up-search]") || root.dataset.server === String(server)) return
    root.dataset.server = String(server)
    for (const field of root.querySelectorAll('[data-up-key="maxdop"],[data-up-key="maxdop_enabled"]')) {
      field.toggleAttribute("data-up-unavailable",!server)
      field.querySelector("[data-up-control]").disabled = !server
    }
    filter(root)
  }

  function reveal(input) {
    const root = input.closest("[data-update-settings]")
    const search = root?.querySelector("[data-up-search]")
    if (search && (search.value || root.querySelector("[data-up-only]").checked)) {
      search.value = ""
      root.querySelector("[data-up-only]").checked=false
      filter(root)
    }
    // Reveal every enclosing tab and disclosure, including the host base card.
    for (let node = input.parentElement; node; node = node.parentElement) {
      if (node.tagName === "DETAILS") node.open = true
      if (node.matches("[data-up-group]")) {
        const tab=document.getElementById(node.getAttribute("aria-labelledby"))
        activate(tab.parentElement,tab)
      }
    }
  }

  document.addEventListener("input", event => {
    const input = event.target
    if (input.matches("[data-up-search]")) filter(input.closest("[data-update-settings]"))
    if (input.matches("[data-up-only]")) filter(input.closest("[data-update-settings]"))
    if (input.matches("[data-up-control]")) {
      input.setCustomValidity("")
      updateOrigin(input.closest("[data-up-key]"))
    }
  })

  document.addEventListener("change", event => {
    if (!event.target.matches("[data-up-clear]")) return
    const input = event.target.closest("[data-up-key]").querySelector("[data-up-control]")
    input.disabled = event.target.checked
    if (input.disabled) input.value = ""
    updateOrigin(input.closest("[data-up-key]"))
  })

  document.addEventListener("keydown", event => {
    if (event.key === "Enter" && event.target.matches("[data-up-search]")) event.preventDefault()
    const tab=event.target.closest(".up-tabs [role=tab]")
    if (!tab || !["ArrowLeft","ArrowRight","Home","End"].includes(event.key)) return
    event.preventDefault()
    const tabs=[...tab.parentElement.querySelectorAll('[role="tab"]:not([hidden])')]
    const index=tabs.indexOf(tab)
    const target=event.key==="Home" ? tabs[0] : event.key==="End" ? tabs.at(-1) :
      tabs[(index+(event.key==="ArrowRight" ? 1 : -1)+tabs.length)%tabs.length]
    activate(tab.parentElement,target)
    target.focus()
  })

  document.addEventListener("click",event=>{
    const reset=event.target.closest("[data-up-reset]")
    if (reset) {
      const root=reset.closest("[data-update-settings]")
      const input=root.querySelector("[data-up-search]")
      input.value=""
      filter(root)
      input.focus()
    }
    const tab=event.target.closest(".up-tabs [role=tab]")
    if (tab) activate(tab.parentElement,tab)
  })

  document.addEventListener("invalid", event => {
    if (event.target.closest('.base-editor, [data-form="update-policy"]')) {
      if (event.target===event.target.form.querySelector("input:invalid, select:invalid, textarea:invalid"))
        reveal(event.target)
      else if (event.target.closest('[role="tabpanel"][hidden]'))
        event.preventDefault() // The browser cannot focus a second error on another tab.
      return
    }
    if (event.target.matches("[data-up-control]") ||
      event.target.closest(':is([data-update-settings="basic"],[data-update-settings="archive-storage"]) [data-up-group]'))
      reveal(event.target)
  }, true)

  function initial(input) {
    if (defaults.has(input)) return defaults.get(input)
    const value = input.tagName === "SELECT"
      ? ([...input.options].find(option => option.defaultSelected) || input.options[0])?.value || ""
      : input.defaultValue
    defaults.set(input, value)
    return value
  }

  function fail(input, message) {
    reveal(input)
    input.setCustomValidity(message)
    input.reportValidity()
    throw new Error(message)
  }

  function locate(form, section) {
    if (!form?.querySelectorAll) throw new Error("Форма настроек недоступна.")
    const candidates = form.matches?.("[data-update-settings]") ? [form] : [...form.querySelectorAll("[data-update-settings]")]
    if (section?.nodeType === 1 && (section === form || form.contains(section))) {
      const root = section.closest("[data-update-settings]") || section.querySelector("[data-update-settings]")
      if (root) return {root, area: root.contains(section) ? section : root}
    }
    if (typeof section === "string") {
      const scoped = candidates.filter(root => root.dataset.updateSettings === section)
      if (scoped.length === 1) return {root: scoped[0], area: scoped[0]}
      const byId = form.ownerDocument.getElementById(section.replace(/^#/, ""))
      if (byId && form.contains(byId)) return locate(form, byId)
    } else if (candidates.length === 1) return {root:candidates[0], area:candidates[0]}
    throw new Error("Не удалось однозначно определить раздел настроек обновления.")
  }

  function read(form, section) {
    const {root, area} = locate(form, section)
    const scope = root.dataset.updateSettings
    const output = []
    for (const field of area.querySelectorAll("[data-up-key]")) {
      if (field.hasAttribute("data-up-unavailable")) continue
      const key = field.dataset.upKey
      const kind = field.dataset.upKind
      const input = field.querySelector("[data-up-control]")
      if (kind === "secret") {
        if (field.querySelector("[data-up-clear]").checked) output.push([key, null])
        else if (input.value) output.push([key, input.value])
        continue
      }
      const value = input.value.trim()
      if (!input.validity.valid) {
        reveal(input)
        input.reportValidity()
        throw new Error("Проверьте поле «" + field.querySelector(".up-label").textContent + "».")
      }
      if (scope !== "run" && value === initial(input).trim()) continue
      if (scope !== "global" && !value) {
        if (scope !== "run" && field.dataset.upOwn === "1") output.push([key, null])
        continue
      }
      let result = value
      if (kind === "int") result = Number(value)
      else if (kind === "bool") result = value === "true"
      else if (lists.has(kind)) {
        result = value.split(/\r?\n/).map(line => line.trim()).filter(Boolean)
        if (result.length > 100 || result.some(line => line.length > 2048)) {
          fail(input, "Введите до 100 строк длиной не более 2048 символов каждая.")
        }
      }
      output.push([key, result])
    }
    return Object.fromEntries(output)
  }

  window.updateSettings = Object.freeze({render, read, tabs, showInheritance, setServerFields})
})()
