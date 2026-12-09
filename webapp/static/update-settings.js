/* Shared update-policy editor. Its controls are serialized only by read(). */
(() => {
  "use strict"

  const scopes = new Set(["global", "group", "base", "run"])
  const lists = new Set(["paths", "lines"])
  const textKinds = new Set(["text", "path", "url", "version", "datetime", "com_method"])
  const directories = new Set(["download_dir","test_source_dir","patch_dir","backup_dir","repo_path"])
  const validKey = /^[a-z][a-z0-9_]*$/
  const defaults = new WeakMap()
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
    if (secret) notes.push("Введите новый пароль, чтобы заменить сохранённый. Пустое поле оставляет его в силе.")
    if (lists.has(spec.kind) && !spec.help) notes.push("По одному значению на строку.")
    const helpId = notes.length ? id + "-help" : ""
    const picker = spec.kind==="paths" ? "folders" : spec.key==="extension_files" ? "extension" :
      directories.has(spec.key) ? "folder" : spec.kind==="path" ? "file" : ""
    const input = control(spec, value, scope, id, helpId, own)
    return '<div class="up-field" data-up-key="' + escape(spec.key) + '" data-up-kind="' + escape(spec.kind) +
      '" data-up-own="' + (own ? "1" : "0") + '">' +
      '<label class="up-label" for="' + id + '">' + escape(spec.label) + "</label>" +
      (picker ? window.pathControl(input,picker) : input) +
      (helpId ? '<small class="up-help" id="' + helpId + '">' + escape(notes.join(" ")) + "</small>" : "") +
      "</div>"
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
    const filter = '<label class="up-search" for="' + id + '-search">Найти параметр</label>' +
      '<input class="up-control up-search-input" type="search" data-up-search id="' + id +
      '-search" placeholder="Название или раздел" autocomplete="off">'
    const inheritance = scope === "global" ? "" :
      '<p class="up-note">Пустые поля наследуют настройки предыдущего уровня. Чтобы выключить настройку только здесь, выберите «Выключено».</p>'
    return '<section class="update-settings" data-update-settings="' + scope + '">' + inheritance + filter +
      tabs(id,[...groups].map(([group,rows])=>[group,rows.join("")]),"Группы настроек обновления")+
      '<p class="up-note" data-up-empty role="status" hidden>Подходящих параметров нет.</p></section>'
  }

  function tabs(id, groups, label) {
    return '<div class="settings-nav up-tabs" role="tablist" aria-label="'+escape(label)+'">'+
      groups.map(([group],index)=>
        '<button type="button" role="tab" id="'+id+'-tab-'+index+'" aria-controls="'+id+'-panel-'+index+
        '" aria-selected="'+(index===0)+'" tabindex="'+(index===0 ? "0" : "-1")+'">'+escape(group)+'</button>').join("")+
      '</div>'+groups.map(([group,content],index)=>
        '<section role="tabpanel" class="up-fields" id="'+id+'-panel-'+index+'" aria-labelledby="'+id+'-tab-'+index+
        '" data-up-group="'+escape(group)+'"'+(index===0 ? "" : " hidden")+'>'+content+'</section>').join("")
  }

  function normalize(value) {
    return value.toLocaleLowerCase("ru").replace(/ё/g, "е")
  }

  function activate(root, selected) {
    for (const tab of root.querySelectorAll('[role="tab"]')) {
      const active=tab===selected
      tab.tabIndex=active ? 0 : -1
      tab.setAttribute("aria-selected",String(active))
      document.getElementById(tab.getAttribute("aria-controls")).hidden=!active
    }
  }

  function filter(root, query) {
    const words = normalize(query.trim()).split(/\s+/).filter(Boolean)
    const selected=root.querySelector('[aria-selected="true"]')
    if (words.length && !root.dataset.previousTab) root.dataset.previousTab=selected?.id || ""
    for (const group of root.querySelectorAll("[data-up-group]")) {
      const fields = [...group.querySelectorAll("[data-up-key]")]
      let matches = 0
      for (const field of fields) {
        const label = field.querySelector(".up-label").textContent
        const help = field.querySelector(".up-help")?.textContent || ""
        const text = normalize(group.dataset.upGroup + " " + label + " " + help + " " + field.dataset.upKey)
        const match = words.every(word => text.includes(word))
        field.hidden = !match
        if (match) matches++
      }
      document.getElementById(group.getAttribute("aria-labelledby")).hidden=!matches
    }
    const first=root.querySelector('[role="tab"]:not([hidden])')
    const previous=!words.length && document.getElementById(root.dataset.previousTab)
    if (!words.length) delete root.dataset.previousTab
    activate(root,first && (previous || (selected && !selected.hidden ? selected : first)))
    root.querySelector("[data-up-empty]").hidden=!!first
  }

  function reveal(input) {
    const root = input.closest("[data-update-settings]")
    const search = root.querySelector("[data-up-search]")
    if (search?.value) {
      search.value = ""
      filter(root, "")
    }
    const panel=input.closest("[data-up-group]")
    if (panel) activate(root,document.getElementById(panel.getAttribute("aria-labelledby")))
    // The host can also place the entire editor in a collapsed details element.
    for (let node = input.parentElement; node; node = node.parentElement) {
      if (node.tagName === "DETAILS") node.open = true
    }
  }

  document.addEventListener("input", event => {
    const input = event.target
    if (input.matches("[data-up-search]")) filter(input.closest("[data-update-settings]"), input.value)
    if (input.matches("[data-up-control]")) input.setCustomValidity("")
  })

  document.addEventListener("change", event => {
    if (!event.target.matches("[data-up-clear]")) return
    const input = event.target.closest("[data-up-key]").querySelector("[data-up-control]")
    input.disabled = event.target.checked
    if (input.disabled) input.value = ""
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
    activate(tab.closest("[data-update-settings]"),target)
    target.focus()
  })

  document.addEventListener("click",event=>{
    const tab=event.target.closest(".up-tabs [role=tab]")
    if (tab) activate(tab.closest("[data-update-settings]"),tab)
  })

  document.addEventListener("invalid", event => {
    if (event.target.matches("[data-up-control]") || event.target.closest('[data-update-settings="basic"] [data-up-group]'))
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
      if (scope === "global" && value === initial(input).trim()) continue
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

  window.updateSettings = Object.freeze({render, read, tabs})
})()
