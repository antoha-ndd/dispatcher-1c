"use strict"
const panelAccounts=(()=>{
  let directory=null
  let identity, leaving=false
  function invalidate(notify=false) {
    if (leaving) return
    leaving=true
    directory=null
    // Keep the shell until navigation completes. Pending close handlers
    // still need their dialog containers, but not the previous user's data.
    document.body.hidden=true
    for (const dialog of document.querySelectorAll("dialog[open]")) dialog.close()
    for (const element of document.querySelectorAll(
      "#content,#notice,#nav,#mobile-nav,#session-exit,#modal-body,#path-picker,#node-switch"
    )) element.replaceChildren()
    // An expired session must never keep the old account's forms on screen.
    window.addEventListener("beforeunload",e=>e.stopImmediatePropagation(),{capture:true})
    if (notify) {
      try { localStorage.setItem("dispatcher-session","logout-"+Date.now()) } catch {}
    }
    if (nodeId || notify) location.replace("/")
    else location.reload()
  }
  function sameAccount(next) {
    if (leaving) return false
    if (!next) return true
    if (identity && identity.some((value,i)=>value!==next[i])) {
      invalidate()
      return false
    }
    identity=next
    return true
  }
  window.addEventListener("storage",e=>{
    if (e.key==="dispatcher-session") invalidate()
  })
  const command=(name,title,id="",kind="")=>'<button type="button" class="btn '+kind+'" data-account="'+name+'" data-key="'+esc(id)+'">'+title+'</button>'
  const actions=(...buttons)=>'<div class="actions">'+buttons.join("")+'</div>'
  const builtin=id=>["admin","operator","viewer"].includes(id)
  function show() {
    const box=$("#account-list")
    if (!box || !directory) return
    const {roles,users,imported,rights,events}=directory
    const roleName=id=>roles.find(r=>r.id===id)?.name || ""
    const userRows=users.map(u=>({cells:[
      '<strong>'+esc(u.login)+'</strong>'+(u.id===state.user.id?" · вы":""),
      esc(roleName(u.role)),u.enabled?"Активен":"Отключён",
      actions(command("user","Изменить",u.id),u.id===state.user.id?"":command("delete","Удалить",u.id,"danger"))
    ]}))
    const roleRows=roles.map(r=>({cells:[esc(r.name),esc(r.rights.map(k=>rights[k]).join(", ")),
      builtin(r.id)?'<span class="sub">Встроенная</span>':actions(command("role","Изменить",r.id),command("delete-role","Удалить",r.id,"danger"))]}))
    box.innerHTML=panel("Локальные пользователи",table(["Логин","Роль","Статус","Действия"],userRows),
      command("user","Добавить пользователя","","primary"))+
      panel("Роли",table(["Название","Права","Действия"],roleRows,"","role-table"),command("role","Создать роль"))+
      (imported.length ? panel("Пользователи управляющих серверов",table(["Логин","Источник","Роль","Права"],
        imported.map(u=>({cells:[esc(u.login),esc(u.source || u.peer.slice(0,8)),esc(u.role_name),esc(u.rights.map(k=>rights[k]).join(", "))]}))),
        command("refresh","Обновить")):"")+
      panel("Последние события",table(["Время","Пользователь","Действие","Объект"],
        events.map(e=>({cells:[new Date(e.created*1000).toLocaleString("ru-RU"),esc(e.actor),esc(e.action),esc(e.target)]}))))
  }
  async function load() {
    if (nodeId || !state?.user.admin || !$("#account-list")) return
    try {
      const users=await api("/api/users")
      if (leaving) return
      directory=users
      show()
    }
    catch(e){showNotice(e.message,true)}
  }
  function page() {
    const user=state.user
    return head(user.admin?"Пользователи":"Учётная запись",actions(
      user.peer?"":command("password","Сменить пароль"),command("logout","Выйти")))+
      '<p class="sub">'+esc(user.login)+' · '+esc(user.role_name)+(user.peer?" · Пароль меняется на управляющем сервере.":"")+"</p>"+
      (user.admin?'<div id="account-list">Загрузка пользователей…</div>':"")
  }
  function editor(action,id) {
    const u=directory?.users.find(r=>r.id===id)
    const role=directory?.roles.find(r=>r.id===id)
    const pass=(label,name="password",required=true)=>'<label>'+label+'<input autocomplete="'+(name==="current"?"current-password":"new-password")+
      '" type="password" name="'+name+'"'+(required?" required":"")+'></label>'
    let title,content
    if (action==="password") {
      title="Сменить пароль"
      content=pass("Текущий пароль","current")+pass("Новый пароль")+pass("Повторите пароль","repeat")
    } else if (action==="user") {
      title=u?"Изменить пользователя":"Добавить пользователя"
      content='<label>Логин<input required name="login" maxlength="60" autocomplete="off" value="'+esc(u?.login || "")+'"></label>'+
        pass(u?"Новый пароль · оставьте пустым, чтобы сохранить":"Пароль","password",!u)+
        '<label>Роль<select name="role">'+directory.roles.map(r=>'<option value="'+esc(r.id)+'"'+((u?.role || "viewer")===r.id?" selected":"")+'>'+esc(r.name)+'</option>').join("")+'</select></label>'+
        '<label class="risk-check neutral"><input type="checkbox" name="enabled"'+(!u || u.enabled?" checked":"")+'><span>Разрешить вход</span></label>'
    } else {
      title=role?"Изменить роль":"Создать роль"
      content='<label>Название роли<input required name="name" maxlength="60" value="'+esc(role?.name || "")+'"></label>'+
        '<p class="sub">Просмотр баз и журнала доступен всем. Доступ к Windows и выпуск токенов MCP предоставляйте только доверенным пользователям.</p>'+
        '<div class="account-rights">'+Object.entries(directory.rights).filter(([k])=>k!=="read").map(([k,label])=>
          '<label class="risk-check neutral"><input type="checkbox" name="rights" value="'+k+'"'+(role?.rights.includes(k)?" checked":"")+'><span>'+esc(label)+'</span></label>').join("")+'</div>'
    }
    openModal(title,'<form class="form" data-account-form="'+action+'" data-key="'+esc(id)+'">'+content+
      '<div role="alert" class="account-error"></div><div class="actions"><button type="submit" class="btn primary">Сохранить</button></div></form>')
  }
  async function logout() {
    const response=await fetch("/api/auth/logout",{method:"POST",headers:{"Content-Type":"application/json"},body:"{}"})
    if(response.ok) invalidate(true)
    else showNotice("Не удалось завершить сеанс.",true)
  }
  document.addEventListener("click",async e=>{
    const button=e.target.closest("[data-account]")
    if (!button) return
    const {account:action,key:id}=button.dataset
    if(action==="logout") return logout()
    if(nodeId) return
    if(action==="refresh") return load()
    if(action==="delete" || action==="delete-role") {
      const item=action==="delete"?directory.users.find(u=>u.id===id)?.login:directory.roles.find(r=>r.id===id)?.name
      if(!confirm("Удалить «"+item+"»?")) return
      try { await api("/api/users/"+action,{id});await load() } catch(err){showNotice(err.message,true)}
    } else editor(action,id)
  })
  document.addEventListener("submit",async e=>{
    const form=e.target.closest("[data-account-form]")
    if(!form) return
    e.preventDefault()
    e.stopImmediatePropagation()
    const {accountForm:action,key:id}=form.dataset
    const fields=new FormData(form)
    const data={...Object.fromEntries(fields),id}
    if(action==="role") data.rights=fields.getAll("rights")
    if(action==="user") data.enabled=fields.has("enabled")
    const submit=form.querySelector("[type=submit]")
    submit.disabled=true
    try {
      if(action==="password" && data.password!==data.repeat) throw new Error("Пароли не совпадают.")
      delete data.repeat
      await api(action==="password"?"/api/auth/password":"/api/users/"+action,data)
      dirtyModal=false
      modal.close()
      if(action==="password" || action==="user" && id===state.user.id) return invalidate(true)
      await load()
      showNotice("Изменения сохранены.")
    } catch (err) {form.querySelector('[role="alert"]').textContent=err.message}
    finally {submit.disabled=false}
  })
  function visible(key) {
    if (!state?.user) return true
    const rights=state.user.rights
    if (key==="users") return !nodeId
    if (key==="settings/appearance") return true
    if (key==="nodes") return nodeId || rights.includes("remote") || rights.includes("links")
    if (key==="settings" || key==="packages" || key.startsWith("settings/"))
      return rights.includes("settings") || (key==="settings/application" || key==="settings") && rights.includes("updates")
    const right={server:"windows",mcp:"mcp",schedules:"schedules",cluster:"cluster",monitor:"cluster",backups:"backups"}[key]
    return !right || rights.includes(right)
  }
  const controls={
    bases:["base","import","edit-base","remove-base","registry-group-add","registry-group-edit","registry-group-remove","registry-order","registry-archive","registry-assign"],
    jobs:["read-base","update-base","base-diagnostics","base-config","base-maintenance","stop-job","cancel-job","batch-update","batch-action"],
    backups:["backup-base","batch-backup","copies","send-archives","base-remote-archives"],
    schedules:["schedule","schedule-base"],
    settings:["refresh-its-releases","base-publication","batch-publications"]
  }
  function can(right) {return !state?.user || state.user.rights.includes(right)}
  function commandAllowed(command,id) {
    if (!state?.user || state.user.admin) return true
    if (command==="batch-action") {
      if (["backup","backup_zip","legacy_zip","sql_backup","vss_backup","send_archives",
           "import_backup","restore","restore_new","export_cf"].includes(id) && !can("backups")) return false
      if (publicationActions.includes(id) && !can("settings")) return false
    }
    return Object.entries(controls).every(([right,list])=>can(right) || !list.includes(command))
  }
  return {page,load,visible,can,commandAllowed,invalidate,sameAccount}
})()
