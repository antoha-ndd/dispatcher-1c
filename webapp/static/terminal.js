import "./xterm.js"
import "./addon-fit.js"

const keys={
  Esc:"\x1b",Tab:"\t",F1:"\x1bOP",F2:"\x1bOQ",F3:"\x1bOR",F4:"\x1bOS",
  F5:"\x1b[15~",F6:"\x1b[17~",F7:"\x1b[18~",F8:"\x1b[19~",
  F9:"\x1b[20~",F10:"\x1b[21~",F11:"\x1b[23~",F12:"\x1b[24~","Ctrl+C":"\x03"
}
const encoder=new TextEncoder()

export class ServerTerminal {
  constructor(request,button) {
    this.request=request
    this.panel=document.createElement("section")
    this.panel.className="panel srv-terminal"
    this.panel.innerHTML=`
      <div class="srv-bar">
        <select id="srv-shell" aria-label="Оболочка" class="filter">
          <option value="cmd">CMD</option><option value="powershell">PowerShell</option>
        </select>
        ${button("Запустить","term-start","run","primary")}
        ${button("Остановить","term-stop","stop","danger")}
        <span class="sub srv-term-path"></span>
        ${button("Очистить","term-clear","","subtle")}
        ${button("Развернуть","term-expand","","subtle")}
      </div>
      <div class="srv-term-status" role="status" hidden></div>
      <div class="srv-screen">
        <div class="srv-term-empty">Запустите оболочку, чтобы вводить команды прямо в консоли. Чтобы перейти к кнопкам панели, нажмите Shift + Esc.</div>
        <div id="srv-console" aria-label="Интерактивная консоль"></div>
      </div>
      <div class="srv-term-keys" aria-label="Клавиши терминала" role="group">
        ${Object.keys(keys).map(key=>`<button class="btn subtle" type="button" data-key="${key}">${key}</button>`).join("")}
      </div>`
    this.shell=this.panel.querySelector("select")
    this.clearButton=this.panel.querySelector('[data-server="term-clear"]')
    this.screen=this.panel.querySelector("#srv-console")
    this.status=this.panel.querySelector(".srv-term-status")
    this.panel.querySelector(".srv-term-keys").onclick=e=>{
      const key=e.target.dataset.key
      if (this.id && keys[key]) {
        this.write(encoder.encode(keys[key]))
        this.term.focus()
      }
    }
    this.observer=new ResizeObserver(()=>this.fit())
    this.observer.observe(this.screen)
  }

  mount(container,path) {
    container.replaceChildren(this.panel)
    this.path=path
    this.controls()
    this.fit()
    if (this.id) this.term.focus()
  }

  controls() {
    const active=!!this.id
    this.shell.disabled=active
    this.panel.querySelector('[data-server="term-start"]').hidden=active
    this.panel.querySelector('[data-server="term-stop"]').hidden=!active
    this.clearButton.disabled=!this.term || (active && this.term.modes.mouseTrackingMode!=="none")
    this.panel.querySelector(".srv-term-empty").hidden=!!this.term
    this.panel.querySelector(".srv-term-keys").hidden=!active
    const path=this.panel.querySelector(".srv-term-path")
    path.textContent=(active?"Начальная папка · ":"Рабочая папка · ")+
      ((active?this.startPath:this.path) || "Профиль Диспетчера")
    path.title=path.textContent
  }

  notice(text="",error=false) {
    this.status.textContent=text
    this.status.hidden=!text
    this.status.classList.toggle("err",error)
  }

  expand() {
    const expanded=this.panel.classList.toggle("expanded")
    this.panel.querySelector('[data-server="term-expand"]').textContent=expanded?"Свернуть":"Развернуть"
    this.fit()
    this.term?.focus()
  }

  clear() {
    this.term.clear()
    this.term.focus()
  }

  fit() {
    if (!this.term || !this.screen.isConnected || !this.screen.clientWidth) return
    const size=this.addon.proposeDimensions()
    if (!size) return
    this.term.resize(Math.max(20,Math.min(500,size.cols)),Math.max(5,Math.min(200,size.rows)))
  }

  async start() {
    this.term?.dispose()
    const term=this.term=new Terminal({
      fontFamily:"Consolas, 'Courier New', monospace",fontSize:15,
      scrollback:5000,cursorBlink:true,drawBoldTextInBrightColors:false,
      theme:{background:"#101a29",foreground:"#e4edf9",cursor:"#e4edf9"},
      linkHandler:{activate(){}}
    })
    this.addon=new FitAddon.FitAddon()
    term.loadAddon(this.addon)
    term.open(this.screen)
    term.textarea.setAttribute("aria-label","Ввод терминала")
    term.attachCustomKeyEventHandler(e=>{
      if (e.ctrlKey && !e.altKey && (e.code==="KeyV" || (e.code==="KeyC" && term.hasSelection()))) return false
      if (e.ctrlKey && e.code==="Tab") return false
      if (e.type==="keydown" && e.shiftKey && e.key==="Escape") {
        e.preventDefault()
        this.panel.querySelector('[data-server="term-expand"]').focus()
        return false
      }
      return true
    })
    this.notice("Запуск оболочки…")
    this.controls()
    this.fit()
    this.startPath=this.path
    try {
      const {id,build}=await this.request("terminal-start",{
        shell:this.shell.value,path:this.path,cols:term.cols,rows:term.rows
      })
      if (this.term!==term) return
      this.id=id
      term.options.windowsPty={backend:"conpty",buildNumber:build}
      this.queue=[]
      this.notice()
      this.controls()
      term.onData(data=>this.write(encoder.encode(data)))
      term.onBinary(data=>this.write(Uint8Array.from(data,c=>c.charCodeAt(0))))
      term.onResize(({cols,rows})=>this.enqueue("terminal-resize",{cols,rows}))
      this.fit()
      term.focus()
      this.poll(id,term)
    } catch (e) {
      if (this.term!==term) return
      term.dispose()
      this.term=null
      this.notice(e.message,true)
      this.controls()
    }
  }

  write(bytes) {
    for (let i=0;i<bytes.length;i+=16384) {
      this.enqueue("terminal-send",String.fromCharCode(...bytes.subarray(i,i+16384)))
    }
  }

  async enqueue(action,body) {
    const id=this.id, queue=this.queue
    if (!id) return
    // Keep only the latest unsent resize. Never reorder keystrokes or retry
    // a write after an ambiguous response.
    const last=queue.at(-1)
    if (queue.length>1 && last.action===action) {
      if (action==="terminal-resize") {
        last.body=body
        return
      }
      if (last.body.length+body.length<=32768) {
        last.body+=body
        return
      }
    }
    queue.push({action,body})
    if (queue.length>1) return
    try {
      while (queue.length && id===this.id) {
        const next=queue[0]
        const payload=next.action==="terminal-send"?{data:btoa(next.body)}:next.body
        await this.request(next.action,{id,...payload})
        queue.shift()
      }
    } catch(e) {
      queue.length=0
      if (id===this.id) this.notice("Ввод прерван. Проверьте команду. "+e.message,true)
    }
  }

  async poll(id,term) {
    let offset=0, disconnected=false
    while (this.id===id) {
      try {
        const output=await this.request("terminal-read",{id,offset})
        if (this.id!==id) return
        if (disconnected) this.notice()
        disconnected=false
        if (output.data) {
          const bytes=Uint8Array.from(atob(output.data),c=>c.charCodeAt(0))
          const mouse=term.modes.mouseTrackingMode
          await new Promise(resolve=>term.write(bytes,resolve))
          // On exit Far restores the original console dimensions even if the
          // browser was resized. Reassert the viewport when it releases the mouse.
          if (id===this.id && mouse!==term.modes.mouseTrackingMode && !output.eof) {
            this.clearButton.disabled=term.modes.mouseTrackingMode!=="none"
            if (!this.clearButton.disabled) this.enqueue("terminal-resize",{cols:term.cols,rows:term.rows})
          }
          offset=output.offset
        }
        if (this.id!==id) return
        if (output.eof) {
          this.finish(output.error || "Оболочка завершена. Код выхода "+output.exit_code,!!output.error)
          return
        }
      } catch(e) {
        if (id!==this.id) return
        if (e.status===400) return this.finish(e.message,true)
        disconnected=true
        this.notice("Нет ответа терминала. Повторное подключение… "+e.message,true)
        await new Promise(resolve=>setTimeout(resolve,1500))
      }
    }
  }

  finish(text,error=false) {
    this.id=null
    this.queue=[]
    this.term.options.disableStdin=true
    this.term.blur()
    this.notice(text,error)
    this.controls()
  }

  async stop() {
    if (!confirm("Завершить оболочку и все её дочерние процессы?")) return this.term.focus()
    const id=this.id
    await this.request("terminal-stop",{id})
    if (id===this.id) this.finish("Терминал остановлен.")
  }

  dispose() {
    this.id=null
    this.queue=[]
    this.observer.disconnect()
    this.term?.dispose()
    this.term=null
  }
}
