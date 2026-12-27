"use strict"
const form=document.querySelector("#login")
const fields=form.elements
const submit=form.querySelector("button")
const errorBox=document.querySelector("#login-error")
let setup=false
function failure(message) {
  errorBox.hidden=false
  errorBox.textContent=message
}
async function initialize() {
  const res=await fetch("/api/auth",{cache:"no-store"})
  if (!res.ok) throw new Error()
  const data=await res.json()
  setup=data.setup
  if (setup) {
    document.title="Первый запуск · Диспетчер 1С"
    document.querySelector("#login-title").textContent="Создайте администратора"
    document.querySelector("#login-hint").textContent="Эта учётная запись получит полный доступ к локальному диспетчеру."
    document.querySelector("#repeat").hidden=false
    fields.repeat.required=true
    fields.password.autocomplete="new-password"
    fields.login.value="admin"
    fields.password.focus()
    submit.textContent="Создать и войти"
  } else {
    document.querySelector("#login-hint").textContent=data.sources.length ?
      "Выберите диспетчер, на котором создана ваша учётная запись." : "Используйте локальную учётную запись."
    for (const p of data.sources) fields.peer.add(new Option(p.name+" · "+p.id.slice(0,8),p.id))
    document.querySelector("#login-source").hidden=!data.sources.length
  }
  submit.disabled=false
}
form.addEventListener("submit",async e=>{
  e.preventDefault()
  if (submit.disabled) return
  if (setup && fields.password.value!==fields.repeat.value) return failure("Пароли не совпадают.")
  submit.disabled=true
  errorBox.hidden=true
  try {
    const res=await fetch("/api/auth/"+(setup?"setup":"login"),{method:"POST",headers:{"Content-Type":"application/json"},
      body:JSON.stringify({login:fields.login.value,password:fields.password.value,peer:fields.peer.value})})
    const data=await res.json()
    if (!res.ok) return failure(data.error)
    try { localStorage.setItem("dispatcher-session","login-"+Date.now()) } catch {}
    if (location.pathname==="/login.html") location.replace("/")
    else location.reload()
  } catch { failure("Нет связи с Диспетчером. Повторите вход.") }
  finally { submit.disabled=false }
})
window.addEventListener("storage",e=>{
  if (e.key==="dispatcher-session" && e.newValue?.startsWith("login-")) location.replace("/")
})
initialize().catch(()=>failure("Нет связи с сервером. Обновите страницу."))
