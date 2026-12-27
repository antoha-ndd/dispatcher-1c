(() => {
  "use strict"

  const ACTIVE_KEY = "dispatcher-active-theme"
  const CUSTOM_KEY = "dispatcher-custom-themes"
  const LIMIT = 50
  const modeKey = dark => "dispatcher-last-"+(dark ? "dark" : "light")+"-theme"
  const builtInThemes = [
    { id: "petrol", name: "Петроль", description: "Спокойная светлая схема для ежедневной работы", base: "petrol", accent: "amber" },
    { id: "sapphire", name: "Сапфир", description: "Холодная светлая схема с более чёткими границами", base: "sapphire", accent: "sky" },
    { id: "graphite", name: "Графит", description: "Нейтральная тёмная схема для слабого освещения", base: "graphite", accent: "amber" },
    { id: "night", name: "Ночная смена", description: "Тёмная синяя схема с приглушёнными поверхностями", base: "night", accent: "sky" },
  ]
  const accentOptions = [
    { id: "amber", name: "Янтарь", color: "#f6c330", hover: "#e6b22d" },
    { id: "sky", name: "Небесный", color: "#59c5f5", hover: "#43b2e1" },
    { id: "mint", name: "Мята", color: "#79dd9f", hover: "#65c98c" },
    { id: "coral", name: "Коралл", color: "#ff9479", hover: "#ee8266" },
  ]
  const baseOptions = [
    { id: "petrol", name: "Петроль · светлая" },
    { id: "sapphire", name: "Сапфир · светлая" },
    { id: "graphite", name: "Графит · тёмная" },
    { id: "night", name: "Ночная смена · тёмная" },
  ]
  const iconPaths = {
    add: '<path d="M12 5v14M5 12h14"/>',
    check: '<path d="m4 12 5 5L20 6"/>',
    chevron: '<path d="m9 6 6 6-6 6"/>',
    edit: '<path d="m4 15 11-11 5 5L9 20l-5 1zm9-9 5 5"/>',
    trash: '<path d="M3 6h18M9 6V3h6v3m-10 0 1.3 15h11.4L19 6M10 10v7m4-7v7"/>',
    reset: '<path d="M20 5v6h-6M4 19v-6h6M5 9a7.5 7.5 0 0 1 13-4l2 3M4 16l2 3a7.5 7.5 0 0 0 13-4"/>',
    palette: '<path d="M12 3a9 9 0 0 0 0 18h1.5a2 2 0 0 0 1.4-3.4 2 2 0 0 1 1.4-3.4H18a3 3 0 0 0 3-3A8.5 8.5 0 0 0 12 3Z"/><circle cx="7.5" cy="11" r=".8"/><circle cx="9" cy="7" r=".8"/><circle cx="14" cy="7" r=".8"/>',
    shield: '<path d="M12 3 4.5 6v5.5c0 4.5 3 7.8 7.5 9.5 4.5-1.7 7.5-5 7.5-9.5V6L12 3Z"/><path d="m8.5 12 2.2 2.2 4.8-5"/>',
    tokens: '<path d="M4 6h16M4 12h16M4 18h16"/><circle cx="8" cy="6" r="2"/><circle cx="15" cy="12" r="2"/><circle cx="10" cy="18" r="2"/>',
    storage: '<path d="M3 6a2 2 0 0 1 2-2h5l2 3h7a2 2 0 0 1 2 2v10H3z"/>',
    moon: '<path d="M20 14A9 9 0 0 1 10 3a9 9 0 1 0 10 11Z"/>',
    sun: '<circle cx="12" cy="12" r="4"/><path d="M12 2v2m0 16v2M2 12h2m16 0h2M5 5l1 1m12 12 1 1M5 19l1-1M18 6l1-1"/>',
  }
  const esc = value => String(value ?? "").replace(/[&<>"']/g, char => ({
    "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;",
  })[char])
  const icon = name => '<svg class="ico" viewBox="0 0 24 24" aria-hidden="true">'+(iconPaths[name] || "")+"</svg>"
  const isDark = theme => ["graphite", "night"].includes(theme?.base)
  const accentOf = theme => accentOptions.find(item => item.id === theme?.accent) || accentOptions[0]

  function normalizeCustom(value) {
    if (!value || typeof value !== "object") return null
    const id = String(value.id || "")
    const name = String(value.name || "").trim().slice(0, 60)
    if (!/^custom-[A-Za-z0-9_-]+$/.test(id) || !name || builtInThemes.some(theme => theme.id === id)) return null
    if (!baseOptions.some(item => item.id === value.base) || !accentOptions.some(item => item.id === value.accent)) return null
    return {
      id, name,
      description: String(value.description || "Пользовательская схема").trim().slice(0, 120) || "Пользовательская схема",
      base: value.base, accent: value.accent, custom: true,
    }
  }
  function readCustom(fallback = []) {
    try {
      const values = JSON.parse(localStorage.getItem(CUSTOM_KEY) || "[]")
      if (!Array.isArray(values)) return fallback
      const seen = new Set()
      return values.map(normalizeCustom).filter(theme => {
        if (!theme || seen.has(theme.id)) return false
        seen.add(theme.id)
        return true
      })
    } catch { return fallback }
  }
  function readActive() {
    try { return localStorage.getItem(ACTIVE_KEY) || "petrol" } catch { return "petrol" }
  }
  function store(key, value) {
    try { localStorage.setItem(key, value); return true } catch { return false }
  }

  let customThemes = readCustom()
  let activeThemeId = readActive()
  let selectionSaved = true
  const recent = new Map()
  function readRecent() {
    try {
      for (const dark of [true,false]) recent.set(dark, localStorage.getItem(modeKey(dark)))
    } catch { /* Use the last selection in this tab. */ }
  }
  function notify(message = "") {
    if (!selectionSaved) showNotice("Выбор схемы действует только в этой вкладке. Проверьте доступ к хранилищу браузера.", true)
    else if (message) showNotice(message)
  }
  const allThemes = () => [...builtInThemes, ...customThemes]
  const active = () => allThemes().find(theme => theme.id === activeThemeId) || builtInThemes[0]

  function syncToggle() {
    const button = document.querySelector("#toggle-theme")
    if (!button) return
    const dark = isDark(active())
    button.title = dark ? "Светлая тема" : "Тёмная тема"
    button.setAttribute("aria-label", button.title)
    button.setAttribute("aria-pressed", String(dark))
    button.innerHTML = icon(dark ? "sun" : "moon")
  }
  function syncBrowserColor() {
    const meta = document.querySelector('meta[name="theme-color"]')
    const canvas = getComputedStyle(document.documentElement).getPropertyValue("--canvas").trim()
    if (meta && canvas) meta.content = canvas
  }
  function apply(id = activeThemeId) {
    const theme = allThemes().find(item => item.id === id) || builtInThemes[0]
    const accent = accentOf(theme)
    activeThemeId = theme.id
    const root = document.documentElement
    root.dataset.theme = theme.base
    root.dataset.themeAccent = theme.accent
    root.dataset.themeId = theme.id
    root.style.setProperty("--amber", accent.color)
    root.style.setProperty("--amber-hover", accent.hover)
    root.style.setProperty("--action-primary", accent.color)
    recent.set(isDark(theme), theme.id)
    syncBrowserColor()
    syncToggle()
    return theme
  }
  function activate(id) {
    const theme = apply(id)
    selectionSaved = store(ACTIVE_KEY, theme.id)
    if (selectionSaved) store(modeKey(isDark(theme)), theme.id)
    return theme
  }
  function toggle() {
    const dark = !isDark(active())
    const previous = allThemes().find(theme => theme.id === recent.get(dark) && isDark(theme) === dark)
    return activate(previous?.id || (dark ? "graphite" : "petrol"))
  }
  function themePreview(theme) {
    return '<div class="theme-preview preview-'+theme.base+" accent-"+theme.accent+'" aria-hidden="true">'+
      '<div class="preview-sidebar"><i></i><i></i><i></i><i></i></div>'+
      '<div class="preview-workspace"><div class="preview-topbar"><i></i><i></i></div>'+
      '<div class="preview-heading"><i></i><b></b></div><div class="preview-health"><i></i><span></span><span></span></div>'+
      '<div class="preview-columns"><div><i></i><i></i><i></i></div><div><i></i><i></i></div></div></div></div>'
  }
  function card(theme, current) {
    const selected = theme.id === current.id
    const accent = accentOf(theme)
    return '<article class="theme-card'+(selected ? " active" : "")+'" data-theme-card="'+esc(theme.id)+'">'+
      '<button type="button" class="theme-card-main" data-cmd="theme-activate" data-id="'+esc(theme.id)+'" aria-pressed="'+String(selected)+'" aria-label="Применить схему «'+esc(theme.name)+'»">'+
      themePreview(theme)+'<div class="theme-card-copy"><div><h2>'+esc(theme.name)+'</h2><p>'+esc(theme.description)+'</p></div>'+
      '<span class="theme-select-mark">'+icon(selected ? "check" : "chevron")+'</span></div>'+
      '<div class="theme-card-meta"><span>'+(isDark(theme) ? "Тёмная" : "Светлая")+'</span><span><i class="accent-swatch accent-'+theme.accent+'"></i>'+esc(accent.name)+'</span>'+
      (theme.custom ? "<span>Пользовательская</span>" : "")+'</div></button>'+
      (theme.custom ? '<div class="theme-card-actions"><button type="button" class="btn" data-cmd="theme-edit" data-id="'+esc(theme.id)+'">'+icon("edit")+'Изменить</button>'+
        '<button type="button" class="btn delete-theme" data-cmd="theme-delete" data-id="'+esc(theme.id)+'">'+icon("trash")+'Удалить</button></div>' : "")+'</article>'
  }
  function page() {
    const current = active()
    const accent = accentOf(current)
    const cards = allThemes().map(theme => card(theme, current)).join("")
    const palette = ["950", "700", "200", "paper", "accent"].map(color =>
      '<i class="palette-'+color+" preview-"+current.base+" accent-"+current.accent+'"></i>').join("")
    return '<div class="themes-view"><div class="theme-toolbar"><p>Настройте рабочее место под освещение и свои привычки. Выбор сохраняется только в этом браузере.</p>'+
      '<div class="actions"><button type="button" class="btn" data-cmd="theme-reset">'+icon("reset")+'Сбросить</button>'+
      '<button type="button" class="btn primary" data-cmd="theme-create">'+icon("add")+'Новая схема</button></div></div>'+
      '<div class="theme-manager-layout"><section class="panel theme-gallery-panel" aria-labelledby="theme-gallery-title">'+
      '<div class="panelhead"><div class="inline"><h2 id="theme-gallery-title">Доступные схемы</h2><span class="count">'+allThemes().length+'</span></div></div>'+
      '<div class="theme-gallery">'+cards+'</div></section>'+
      '<aside class="panel active-theme-panel" aria-labelledby="active-theme-title"><div class="active-theme-label"><span class="lamp"></span>Применена сейчас</div>'+
      themePreview(current)+'<h2 id="active-theme-title">'+esc(current.name)+'</h2><p>'+esc(current.description)+'</p>'+
      '<dl class="theme-properties"><div><dt>Режим</dt><dd>'+(isDark(current) ? "Тёмный" : "Светлый")+'</dd></div>'+
      '<div><dt>Акцент</dt><dd><i class="accent-swatch accent-'+current.accent+'"></i>'+esc(accent.name)+'</dd></div>'+
      '<div><dt>Тип</dt><dd>'+(current.custom ? "Пользовательская" : "Встроенная")+'</dd></div></dl>'+
      '<div class="theme-palette"><span>Основная палитра</span><div>'+palette+'</div></div>'+
      '<button type="button" class="btn primary" data-cmd="theme-create">'+icon("add")+'Создать на основе активной</button>'+
      (current.custom ? '<button type="button" class="btn" data-cmd="theme-edit" data-id="'+esc(current.id)+'">'+icon("edit")+'Изменить активную схему</button>' : "")+'</aside></div>'+
      '<section class="theme-notes" aria-label="Особенности оформления"><div>'+icon("shield")+'<p><strong>Статусы остаются узнаваемыми</strong><small>Успех, предупреждение и ошибка не зависят от акцента.</small></p></div>'+
      '<div>'+icon("tokens")+'<p><strong>Единые токены оформления</strong><small>Схема действует на панели, таблицы, поля и диалоги.</small></p></div>'+
      '<div>'+icon("storage")+'<p><strong>Локальное сохранение</strong><small>Выбор и пользовательские схемы хранятся в браузере.</small></p></div></section></div>'
  }

  function openEditor(id = "") {
    const existing = customThemes.find(theme => theme.id === id)
    const current = active()
    const draft = existing ? { ...existing } : {
      id: "", name: "", description: "Пользовательская схема", base: current.base, accent: current.accent, custom: true,
    }
    const original = { ...draft }
    const bases = baseOptions.map(base => '<button type="button" data-editor-base="'+base.id+'"><i class="base-dot base-'+base.id+'"></i><span>'+esc(base.name)+'</span>'+icon("check")+'</button>').join("")
    const accents = accentOptions.map(accent => '<button type="button" data-editor-accent="'+accent.id+'"><i class="accent-swatch accent-'+accent.id+'"></i><span>'+esc(accent.name)+'</span></button>').join("")
    openModal(existing ? "Изменить цветовую схему" : "Новая цветовая схема",
      '<form class="form theme-editor-form" id="theme-editor" novalidate><div class="editor-error" data-editor-error role="alert" hidden></div>'+
      '<label><span>Название схемы</span><input name="name" maxlength="60" autocomplete="off" value="'+esc(draft.name)+'" placeholder="Например, Вечерняя работа"></label>'+
      '<label><span>Краткое описание</span><input name="description" maxlength="120" autocomplete="off" value="'+esc(draft.description)+'"></label>'+
      '<fieldset><legend>Основа</legend><div class="base-picker">'+bases+'</div></fieldset>'+
      '<fieldset><legend>Акцентный цвет</legend><div class="accent-picker">'+accents+'</div></fieldset>'+
      '<div class="editor-preview"><span>Предпросмотр</span><div data-editor-preview>'+themePreview(draft)+'</div></div>'+
      '<div class="editor-actions"><button type="button" class="btn" data-cmd="close">Отмена</button><button type="submit" class="btn primary">'+icon("check")+'Сохранить и применить</button></div></form>')
    const form = document.querySelector("#theme-editor")
    const error = form.querySelector("[data-editor-error]")
    function showError(message) {
      error.textContent = message
      error.hidden = !message
      if (message) error.scrollIntoView({block:"nearest"})
    }
    function updateDirty() {
      dirtyModal = original.base !== draft.base || original.accent !== draft.accent ||
        original.name !== form.elements.name.value || original.description !== form.elements.description.value
    }
    function sync() {
      updateDirty()
      for (const button of form.querySelectorAll("[data-editor-base]")) {
        const selected = button.dataset.editorBase === draft.base
        button.classList.toggle("active", selected)
        button.setAttribute("aria-pressed", String(selected))
      }
      for (const button of form.querySelectorAll("[data-editor-accent]")) {
        const selected = button.dataset.editorAccent === draft.accent
        button.classList.toggle("active", selected)
        button.setAttribute("aria-pressed", String(selected))
      }
      form.querySelector("[data-editor-preview]").innerHTML = themePreview(draft)
    }
    form.addEventListener("click", event => {
      const base = event.target.closest("[data-editor-base]")
      const accent = event.target.closest("[data-editor-accent]")
      if (base) draft.base = base.dataset.editorBase
      else if (accent) draft.accent = accent.dataset.editorAccent
      else return
      sync()
    })
    form.addEventListener("input", () => { updateDirty(); showError("") })
    form.addEventListener("submit", event => {
      event.preventDefault()
      const currentThemes = readCustom(null)
      if (!currentThemes) return showError("Не удалось прочитать сохранённые схемы. Проверьте хранилище браузера.")
      const previous = currentThemes.find(theme => theme.id === id)
      if (id && (!existing || JSON.stringify(previous) !== JSON.stringify(existing))) {
        return showError("Схему уже изменили или удалили в другой вкладке. Скопируйте нужные данные и откройте редактор заново.")
      }
      if (!id && currentThemes.length >= LIMIT) {
        return showError("Можно сохранить до "+LIMIT+" своих схем. Удалите одну из них или измените существующую.")
      }
      const name = form.elements.name.value.trim()
      if (!name) {
        showError("Введите название схемы.")
        form.elements.name.focus()
        return
      }
      if ([...builtInThemes,...currentThemes].some(theme => theme.id !== draft.id && theme.name.toLocaleLowerCase("ru") === name.toLocaleLowerCase("ru"))) {
        showError("Схема с таким названием уже существует.")
        form.elements.name.focus()
        return
      }
      const saved = {
        ...draft, id: draft.id || "custom-"+Date.now(), name,
        description: form.elements.description.value.trim() || "Пользовательская схема", custom: true,
      }
      const next = id ? currentThemes.map(theme => theme.id === id ? saved : theme) : [...currentThemes,saved]
      if (!store(CUSTOM_KEY, JSON.stringify(next))) {
        return showError("Не удалось сохранить схему. Проверьте доступ к хранилищу браузера и свободное место.")
      }
      customThemes = next
      activate(saved.id)
      dirtyModal = false
      modal.close()
      render()
      notify('Схема «'+saved.name+'» сохранена и применена.')
    })
    sync()
  }
  function remove(id) {
    const currentThemes = readCustom(null)
    if (!currentThemes) {
      showNotice("Не удалось прочитать сохранённые схемы. Проверьте хранилище браузера.", true)
      return null
    }
    const removed = currentThemes.find(theme => theme.id === id)
    if (!removed) return null
    const next = currentThemes.filter(theme => theme.id !== id)
    if (!store(CUSTOM_KEY, JSON.stringify(next))) {
      showNotice("Не удалось удалить схему. Проверьте доступ к хранилищу браузера.", true)
      return null
    }
    customThemes = next
    if (activeThemeId === id) activate("petrol")
    return removed
  }
  function hasSavedActive() {
    try { return localStorage.getItem(ACTIVE_KEY) !== null } catch { return false }
  }

  window.dispatcherThemes = {
    page, openEditor, activate, remove, toggle, active, allThemes, isDark, syncToggle, hasSavedActive, notify,
    reset: () => activate("petrol"),
  }
  readRecent()
  apply()
  document.addEventListener("DOMContentLoaded", syncBrowserColor)

  window.addEventListener("storage", event => {
    if (event.key !== null && event.key !== CUSTOM_KEY && event.key !== ACTIVE_KEY) return
    customThemes = readCustom()
    readRecent()
    selectionSaved = true
    apply(readActive())
    window.dispatchEvent(new Event("dispatcher-themes-changed"))
  })
})()
