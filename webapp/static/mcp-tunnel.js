const mcpTunnelApi = "/api/mcp/tunnel"
const mcpTunnelStatuses = {
  disabled: ["Выключен", ""],
  connecting: ["Подключение", "busy"],
  active: ["Подключён", "ok"],
  retry: ["Ожидание повтора", "wait"],
}

function mcpTunnelPage() {
  return '<div id="mcp-tunnel-settings" class="form"><p class="panel form-area" role="status">Загрузка…</p></div>'
}

function paintMcpTunnel(root) {
  root.innerHTML = panel("Состояние", '<div class="form form-area">' +
    '<div class="inline" data-tunnel-status role="status"></div>' +
    '<div class="actions"><button type="button" class="btn" data-tunnel="disable">Отключить туннель</button></div>' +
    '<small class="sub">Удалённый порт доступен на самом SSH-сервере.</small></div>') +
    panel("Подключение", '<form class="form form-area" data-tunnel-form>' +
      '<div class="light-section"><h3>SSH-сервер</h3>' +
      '<label>Транспорт<select name="transport"><option value="ssh">Прямой SSH</option>' +
      '<option value="http">HTTP (WebSocket)</option></select></label>' +
      '<div class="formcols" data-tunnel-direct><label>Адрес сервера<input name="host" required placeholder="ssh.example.com" maxlength="255" spellcheck="false"></label>' +
      '<label>Порт SSH<input name="ssh_port" type="number" min="1" max="65535" required></label></div>' +
      '<div class="form" data-tunnel-http hidden>' +
      '<label>URL HTTP-шлюза<input name="relay_url" placeholder="wss://relay.example.com/ssh" maxlength="512" dir="ltr" spellcheck="false"></label>' +
      '<label>Токен HTTP-шлюза<input name="relay_token" type="password" maxlength="43" autocomplete="new-password"></label></div>' +
      '<div class="formcols"><label>Пользователь<input name="username" required maxlength="128" autocomplete="off"></label>' +
      '<label>Способ входа<select name="method"><option value="key">Закрытый SSH-ключ</option>' +
      '<option value="agent">Открытый ключ через SSH-агент</option>' +
      '<option value="password">Пароль</option></select></label></div>' +
      '<div class="form" data-tunnel-key>' +
      '<label>Закрытый SSH-ключ<textarea class="tunnel-key-input" name="private_key" rows="4" maxlength="16384" dir="ltr" spellcheck="false" autocomplete="off" placeholder="Вставьте свой закрытый ключ"></textarea></label>' +
      '<label>Пароль закрытого ключа<input name="key_passphrase" type="password" maxlength="512" autocomplete="new-password"></label>' +
      '<label data-tunnel-saved-public hidden>Открытый ключ для копирования<input name="public_key" readonly dir="ltr" spellcheck="false">' +
      '<small>Добавьте открытый ключ в authorized_keys пользователя на SSH-сервере.</small></label>' +
      '<div class="actions"><button type="button" class="btn" data-tunnel="key">Создать ключ</button>' +
      '<button type="button" class="btn" data-tunnel="copy-key" hidden>Скопировать ключ</button></div></div>' +
      '<label data-tunnel-agent hidden>Открытый SSH-ключ пользователя<textarea class="tunnel-key-input" name="agent_public_key" rows="4" maxlength="12000" dir="ltr" spellcheck="false" autocomplete="off"></textarea>' +
      '<small>Соответствующий закрытый ключ должен быть загружен в SSH-агент учётной записи Диспетчера.</small></label>' +
      '<label data-tunnel-password hidden>Пароль SSH<input name="password" type="password" maxlength="512" autocomplete="new-password"></label>' +
      '<label>Отпечаток ключа SSH-сервера<input name="fingerprint" required placeholder="SHA256:…" maxlength="64" dir="ltr" spellcheck="false"></label>' +
      '<div class="actions"><button type="button" class="btn" data-tunnel="fingerprint">Получить отпечаток</button></div>' +
      '<small class="sub">Сверьте отпечаток с администратором SSH-сервера перед сохранением.</small></div>' +
      '<div class="light-section"><h3>Порт MCP</h3>' +
      '<label>Порт на SSH-сервере<input name="remote_port" type="number" min="1" max="65535" required></label></div>' +
      '<div class="light-section"><h3>Веб-интерфейс</h3>' +
      '<label class="risk-check neutral"><input name="web_enabled" type="checkbox"><span>Пробрасывать веб-интерфейс</span></label>' +
      '<div class="form" data-tunnel-web hidden>' +
      '<label>Порт веб-интерфейса на SSH-сервере<input name="web_port" type="number" min="1" max="65535" value="8791"></label>' +
      '<label class="risk-check neutral"><input name="web_auth_required" type="checkbox" checked>' +
      '<span>Требовать пароль для входа в панель</span></label>' +
      '<small class="sub" data-tunnel-web-open hidden>Без пароля каждый, кто может подключиться к этому порту, сможет выполнять команды, управлять процессами и службами, скачивать, изменять и удалять файлы с правами Диспетчера.</small>' +
      '<div class="form" data-tunnel-web-access hidden>' +
      '<small class="sub" data-tunnel-web-address></small>' +
      '<div class="form" data-tunnel-web-credentials hidden>' +
      '<label>Пароль для входа под именем panel<input name="web_password" type="password" readonly autocomplete="off"></label>' +
      '<div class="actions"><button type="button" class="btn" data-tunnel="copy-web-password">Скопировать пароль</button></div>' +
      '</div></div></div></div>' +
      '<label class="risk-check neutral"><input name="enabled" type="checkbox">' +
      '<span>Включить туннель<small>Подключаться при запуске и восстанавливать соединение после обрыва.</small></span></label>' +
      '<div class="form-actions start"><button type="submit" class="btn primary">Сохранить</button>' +
      '<button type="button" class="btn" data-tunnel="check">Проверить подключение</button></div></form>' +
      '<div class="form-area" data-tunnel-message role="status" hidden></div>')
}

function initMcpTunnel(root) {
  if (!root || root.dataset.initialized) return
  root.dataset.initialized = "true"
  api(mcpTunnelApi).then(snapshot => {
    if (!root.isConnected) return
    paintMcpTunnel(root)
    bindMcpTunnel(root, snapshot)
  }).catch(error => {
    root.innerHTML = '<div class="panel form-area form"><div class="notice err" role="alert">' +
      esc(error.message) + '</div><div class="actions"><button type="button" class="btn">Повторить</button></div></div>'
    root.querySelector("button").onclick = () => {
      delete root.dataset.initialized
      initMcpTunnel(root)
    }
  })
}

function bindMcpTunnel(root, initial) {
  const form = root.querySelector("[data-tunnel-form]")
  const field = name => form.elements.namedItem(name)
  const status = root.querySelector("[data-tunnel-status]")
  const message = root.querySelector("[data-tunnel-message]")
  let latest = initial
  let busy = false
  let polling = false
  let revision = 0

  function sync() {
    const overHttp = field("transport").value === "http"
    root.querySelector("[data-tunnel-direct]").hidden = overHttp
    root.querySelector("[data-tunnel-http]").hidden = !overHttp
    field("host").disabled = field("ssh_port").disabled = overHttp
    field("relay_url").disabled = field("relay_token").disabled = !overHttp
    field("relay_url").required = overHttp
    const savedToken = latest.has_relay_token && field("relay_url").value.trim() === latest.settings.relay_url
    field("relay_token").required = overHttp && !savedToken
    field("relay_token").placeholder = savedToken ? "Токен сохранён" : ""
    const method = field("method").value
    const byKey = method === "key"
    const byAgent = method === "agent"
    const savedKey = Boolean(field("public_key").value)
    root.querySelector("[data-tunnel-key]").hidden = !byKey
    root.querySelector("[data-tunnel-agent]").hidden = !byAgent
    root.querySelector("[data-tunnel-password]").hidden = method !== "password"
    root.querySelector("[data-tunnel-saved-public]").hidden = !savedKey
    root.querySelector('[data-tunnel="copy-key"]').hidden = !savedKey
    field("private_key").placeholder = savedKey ? "Вставьте ключ для замены сохранённого" : "Вставьте свой закрытый ключ"
    for (const button of root.querySelectorAll("button")) button.disabled = busy
    root.querySelector('[data-tunnel="key"]').disabled = busy || Boolean(field("public_key").value || field("private_key").value.trim())
    root.querySelector('[data-tunnel="copy-key"]').disabled = busy || !field("public_key").value
    root.querySelector('[data-tunnel="disable"]').disabled = busy || !latest.settings.enabled
    field("password").disabled = method !== "password"
    field("private_key").disabled = !byKey
    field("key_passphrase").disabled = !byKey
    field("agent_public_key").disabled = !byAgent
    field("agent_public_key").required = byAgent
    const webEnabled = field("web_enabled").checked
    root.querySelector("[data-tunnel-web]").hidden = !webEnabled
    field("web_port").required = webEnabled
    field("web_port").disabled = !webEnabled
    field("web_auth_required").disabled = !webEnabled
    const requirePassword = field("web_auth_required").checked
    root.querySelector("[data-tunnel-web-open]").hidden = requirePassword
    root.querySelector("[data-tunnel-web-access]").hidden = !latest.settings.web_enabled
    root.querySelector("[data-tunnel-web-credentials]").hidden = !requirePassword || !latest.web_password
    field("web_password").value = latest.web_password || ""
    root.querySelector("[data-tunnel-web-address]").textContent =
      "На SSH-сервере · http://127.0.0.1:" + latest.settings.web_port + "/"
  }

  function show(snapshot) {
    latest = snapshot
    const [label, tone] = mcpTunnelStatuses[snapshot.status.state]
    const content = '<span class="badge ' + tone + '">' + label + '</span><span class="sub">' +
      esc(snapshot.status.message) + '</span>'
    if (status.innerHTML !== content) status.innerHTML = content
    sync()
  }

  function loadFields(snapshot) {
    for (const [name, value] of Object.entries(snapshot.settings)) {
      if (["enabled", "web_enabled", "web_auth_required"].includes(name)) field(name).checked = value
      else if (field(name)) field(name).value = value
    }
    field("password").value = ""
    field("relay_token").value = ""
    field("password").placeholder = snapshot.has_password ? "Пароль сохранён" : ""
    field("public_key").value = snapshot.public_key
    field("agent_public_key").value = snapshot.settings.agent_public_key || ""
    field("private_key").value = ""
    field("key_passphrase").value = ""
    show(snapshot)
  }

  function feedback(value, error = false) {
    message.hidden = !value
    message.innerHTML = value ? '<div class="notice' + (error ? ' err' : '') + '">' + esc(value) + '</div>' : ""
  }

  async function copy(input) {
    try {
      await navigator.clipboard.writeText(input.value)
      feedback("Скопировано.")
    } catch {
      input.focus()
      input.select()
      feedback("Нажмите Ctrl+C, чтобы скопировать выделенный текст.")
    }
  }

  function endpoint() {
    const transport = field("transport").value
    return {transport, host: field("host").value.trim(), ssh_port: field("ssh_port").valueAsNumber || 22,
      relay_url: transport === "http" ? field("relay_url").value.trim() : "",
      relay_token: transport === "http" ? field("relay_token").value.trim() : ""}
  }

  function endpointValid() {
    const names = field("transport").value === "http" ? ["relay_url", "relay_token"] : ["host", "ssh_port"]
    return names.every(name => field(name).reportValidity())
  }

  function settings() {
    return {...endpoint(), username: field("username").value.trim(), method: field("method").value,
      password: field("password").disabled ? "" : field("password").value,
      private_key: field("private_key").disabled ? "" : field("private_key").value.trim(),
      key_passphrase: field("key_passphrase").disabled ? "" : field("key_passphrase").value,
      agent_public_key: field("agent_public_key").disabled ? "" : field("agent_public_key").value.trim(),
      fingerprint: field("fingerprint").value.trim(), remote_port: field("remote_port").valueAsNumber,
      web_enabled: field("web_enabled").checked, web_port: field("web_port").valueAsNumber || 8791,
      web_auth_required: field("web_auth_required").checked,
      enabled: field("enabled").checked}
  }

  async function action(run) {
    if (busy) return
    revision++
    busy = true
    sync()
    feedback("")
    try {
      await run()
    } catch (error) {
      feedback(error.message, true)
    } finally {
      busy = false
      sync()
    }
  }

  form.addEventListener("submit", event => {
    event.preventDefault()
    const submitted = settings()
    action(async () => {
      const snapshot = await api(mcpTunnelApi, submitted)
      // Preserve any edits made while saving.
      if (JSON.stringify(settings()) === JSON.stringify(submitted)) loadFields(snapshot)
      else show(snapshot)
      feedback("Настройки сохранены.")
    })
  })

  form.addEventListener("input", event => {
    if (["host", "ssh_port", "transport", "relay_url"].includes(event.target.name)) field("fingerprint").value = ""
    if (["transport", "relay_url"].includes(event.target.name)) sync()
    if (event.target.name === "private_key") sync()
    if (event.target.name === "agent_public_key") {
      const pasted = event.target.value.trim()
      if (!/^\\*-----BEGIN (?:[A-Z0-9]+ )*PRIVATE KEY-----/.test(pasted)) return
      event.target.value = ""
      field("method").value = "key"
      const privateKey = field("private_key")
      privateKey.value = pasted
      sync()
      privateKey.focus()
      privateKey.setSelectionRange(pasted.length,pasted.length)
      feedback("Закрытый ключ перенесён в поле «Закрытый SSH-ключ». Сохраните настройки.")
    }
  })
  field("method").addEventListener("change",sync)
  field("web_enabled").addEventListener("change",sync)
  field("web_auth_required").addEventListener("change",sync)

  root.addEventListener("click", event => {
    const cmd = event.target.closest("button")?.dataset.tunnel
    if (cmd === "copy-key") copy(field("public_key"))
    if (cmd === "copy-web-password") copy(field("web_password"))
    if (cmd === "key") action(async () => {
      field("public_key").value = (await api(mcpTunnelApi + "/key", {})).public_key
    })
    if (cmd === "fingerprint" && endpointValid()) {
      const address = endpoint()
      action(async () => {
        const result = await api(mcpTunnelApi + "/fingerprint", address)
        if (JSON.stringify(endpoint()) !== JSON.stringify(address)) return
        field("fingerprint").value = result.fingerprint
      })
    }
    if (cmd === "check" && form.reportValidity()) action(async () => {
      feedback((await api(mcpTunnelApi + "/check", settings())).message)
    })
    if (cmd === "disable") action(async () => {
      const snapshot = await api(mcpTunnelApi + "/disable", {})
      field("enabled").checked = false
      show(snapshot)
      feedback("Туннель выключен.")
    })
  })

  loadFields(initial)
  const timer = setInterval(async () => {
    if (!root.isConnected) return clearInterval(timer)
    if (busy || polling) return
    polling = true
    const current = revision
    try {
      const snapshot = await api(mcpTunnelApi)
      if (!busy && current === revision) show(snapshot)
    } catch {
      if (!busy && current === revision) status.textContent = "Не удалось обновить состояние туннеля."
    } finally {
      polling = false
    }
  }, 3000)
}
