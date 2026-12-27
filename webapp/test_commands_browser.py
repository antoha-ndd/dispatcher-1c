"""Run explicitly with Playwright, against a temporary local registry."""
if __name__=="__main__":
    from test_cluster_commands import ConsoleCommands
    import app,threading,tempfile,re
    from pathlib import Path
    from playwright.sync_api import sync_playwright,expect
    test=ConsoleCommands("test_storage")
    test.setUp()
    capture=tempfile.TemporaryDirectory()
    temp=Path(capture.name)
    with app.LocalServer(("127.0.0.1",0),app.Handler) as s:
        s.desk=test.desk
        s.hosts={f"127.0.0.1:{s.server_port}"}
        s.active_posts=0
        s.request_lock=threading.Lock()
        app.Handler.log_request=lambda *args:None
        threading.Thread(target=s.serve_forever,daemon=True).start()
        try:
            with sync_playwright() as pw:
                browser=pw.chromium.launch(headless=True,args=["--no-proxy-server"])
                page=browser.new_page(viewport={"width":1366,"height":780})
                import test_panel_login
                test_panel_login.sign_in(page,f"http://127.0.0.1:{s.server_port}")
                page.set_default_timeout(7000)
                errors=[]
                page.on('pageerror',lambda e: errors.append(str(e)))
                page.on('dialog',lambda d:d.accept())
                page.on('response',lambda r:print(r.status,r.url) if r.status>=400 else None)
                q=page.locator
                def click(action):
                    q('[data-rac="'+action+'"]').first.click()
                def tab(name):
                    q('.server-tabs a[href*="tab='+name+'"]').click()
                    expect(q('.server-tabs a[aria-current="page"]')).to_have_attribute("href",re.compile("tab="+name))
                    expect(q("#rac-reload")).to_be_enabled()
                def submit():
                    q("#rac-form [name=confirm]").check()
                    q("#rac-form [type=submit]").click()
                    q("#rac-form").wait_for(state="hidden")
                    q("#rac-feedback:not(:empty)").wait_for()
                try:
                    page.goto(f"http://127.0.0.1:{s.server_port}/#settings/servers")
                    q("a.rac-link").first.click()
                    q(".rac-stats").wait_for()
                    def more(name):
                        if not q("#rac-more").count(): tab("manage")
                        q("#rac-more").select_option(name)
                        expect(q("#rac-more")).to_have_value(name)
                        expect(q("#rac-reload")).to_be_enabled()
                    def edit(cmd,params,phrase=None,idx=None):
                        if idx is not None:
                            link="[data-rac=menu]" if q("[data-rac=menu]").count() else "tr td:first-child [data-rac=detail]"
                            q(link).nth(idx).click()
                        scope="#rac-menu" if idx is not None else ".rac-tools"
                        q(scope+' [data-key="'+cmd+'"]').click()
                        for k,v in params.items():
                            ctrl=q('[data-param="'+k+'"]')
                            if ctrl.evaluate("e=>e.tagName")=="SELECT":
                                ctrl.select_option(v)
                            else:
                                ctrl.fill(v)
                        if phrase:
                            q('#rac-form [name=phrase]').fill(phrase)
                        submit()
                        expect(q("#rac-status")).not_to_contain_text("Запрашиваю")
                    tab("bases")
                    edit("register",{"name":"Demo","db-server":"db","db-name":"sales"})
                    q('[data-ov="sort"][data-val="name"]').click()
                    edit("detach",{},"Demo",0)
                    expect(q(".ov-table")).to_contain_text("Trade")
                    more("profile")
                    click("child")
                    edit("add",{"alias":"Home","physicalPath":"D:\\test","allowedRead":"yes"})
                    edit("edit",{"allowedWrite":"yes"},idx=0)
                    edit("remove",{},"Home",0)
                    q("#rac-child").select_option("inet")
                    q("#rac-list").wait_for()
                    edit("add",{"name":"Example","protocol":"https","port":"443"})
                    click("parent")
                    q("#rac-list").wait_for()
                    edit("add",{"name":"User"})
                    edit("edit",{"crypto":"yes"},idx=1)
                    more("counter")
                    edit("add",{"name":"Perf","duration":"analyze"})
                    click("child")
                    q("#rac-child").select_option("accumulated-values")
                    q("#rac-object input").fill("user=Ivan")
                    q("#rac-object button").click()
                    q("#rac-list").wait_for()
                    more("limit")
                    edit("add",{"name":"Stop","action":"none","counter":"Perf","memory":"100"})
                    more("admin")
                    edit("add",{"name":"Administrator","pwd":"private"},"Administrator")
                    edit("remove",{},"Administrator",0)
                    more("agent-admin")
                    click("credentials")
                    q("#rac-access [name=agent-user]").fill("admin")
                    q("#rac-access [name=agent-pwd]").fill("pwd")
                    q("#rac-access button").first.click()
                    expect(q("#rac-status")).not_to_contain_text("Запрашиваю")
                    more("service-setting")
                    edit("add",{"service-name":"Service"})
                    click("transfer")
                    q("#rac-list").wait_for()
                    click("parent")
                    q("#rac-list").wait_for()
                    edit("apply",{},"Сервер 01")
                    more("binary-data-storage")
                    edit("create-full-backup",{"server-path":"D:\\file"})
                    edit("load-diff-backup",{"server-path":"D:\\diff","full-backup-server-path":"D:\\file"},"Trade")
                    page.set_viewport_size({"width":390,"height":780})
                    assert page.evaluate("document.documentElement.scrollWidth<=390")
                    edit("clear-unused-space",{"by-universal-date":"2020-01-01T10:00"},"Store",0)
                    assert len(test.writes)==17
                    print("browser checks passed",len(test.writes),errors)
                    assert not errors
                except:
                    print(errors,q("body").inner_text()[-950:])
                    raise
        finally:
            s.shutdown()
            test.doCleanups()
            capture.cleanup()
