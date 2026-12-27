"""Run explicitly with Playwright, against a temporary local registry."""
if __name__=="__main__":
    from test_cluster_admin import ConsoleTest
    import app,threading,tempfile,re,sys
    from pathlib import Path
    from playwright.sync_api import sync_playwright,expect
    test=ConsoleTest("test_inventory")
    test.setUp()
    capture=tempfile.TemporaryDirectory()
    temp=Path(sys.argv[1]) if len(sys.argv)>1 else Path(capture.name)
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
                    url=f"http://127.0.0.1:{s.server_port}/"
                    page.goto(url+"#cluster?server=unavailable")
                    expect(q("#server-pane")).to_contain_text("Сервер недоступен")
                    expect(q(".rac-stats")).to_have_count(0)
                    page.goto(url+"#cluster?server="+test.server+"&session="+test.ids["session"])
                    expect(q(".ov-table tbody tr")).to_have_count(1)
                    expect(q("#rac-server")).to_have_value(test.server)
                    assert "#servers?" in page.url
                    page.goto(url+"#settings/servers")
                    q("a.rac-link").first.click()
                    q(".rac-stats").wait_for()
                    page.screenshot(path=temp/"overview.png")
                    page.set_viewport_size({"width":390,"height":780})
                    page.screenshot(path=temp/"mobile.png",full_page=True)
                    assert page.evaluate("document.documentElement.scrollWidth<=390")
                    page.set_viewport_size({"width":1366,"height":780})
                    q("#rac-version").select_option("8.5.1.1343")
                    expect(q(".rac-stats")).to_be_visible()
                    q("#rac-interval").select_option("300")
                    tab("bases")
                    expect(q("#rac-version")).to_have_value("8.5.1.1343")
                    expect(q("#rac-interval")).to_have_value("300")
                    expect(q(".rac-list-actions")).to_contain_text("Подключить существующую БД")
                    q('[data-ov="baseSessions"]').click()
                    q("#ov-search").fill("Петров")
                    expect(q(".ov-table")).to_contain_text("Trade")
                    q("#ov-search").blur()
                    assert q('.ov-table td[data-label="PID"]').evaluate("td=>td.innerText==='2244' && td.scrollWidth<=td.clientWidth")
                    page.screenshot(path=temp/"sessions.png")
                    page.set_viewport_size({"width":390,"height":780})
                    assert page.evaluate("document.documentElement.scrollWidth<=390")
                    page.screenshot(path=temp/"sessions-mobile.png",full_page=True)
                    q("#server-tab").select_option("process")
                    expect(q('[data-ov="process"]')).to_be_visible()
                    expect(q("#rac-server")).to_have_value(test.server)
                    q("#server-tab").select_option("session")
                    expect(q('[data-ov="details"]').first).to_be_visible()
                    page.set_viewport_size({"width":1366,"height":780})
                    q('.ov-table a[href*="view=objects"]').click()
                    expect(q("#rac-list")).to_contain_text("Документ")
                    tab("process")
                    page.screenshot(path=temp/"process.png")
                    q('.ov-table a[href*="tab=connection"]').click()
                    expect(q("#rac-list")).to_contain_text("2244")
                    expect(q("#rac-limit")).to_contain_text("PID 2244")
                    tab("process")
                    q('[data-ov="process"]').click()
                    expect(q(".ov-table")).to_contain_text("Trade")
                    expect(q(".ov-panel")).to_contain_text("Снять отбор · PID 2244")
                    q("#rac-server").select_option("")
                    expect(q("#ov-fleet")).to_be_visible()
                    expect(q("#rac-version")).to_have_count(0)
                    q("#rac-server").select_option(test.server)
                    expect(q("#rac-version")).to_be_visible()
                    q('[data-ov="details"]').first.click()
                    q('#modal a[href*="tab=licenses"]').click()
                    expect(q("#modal")).not_to_be_visible()
                    expect(q(".server-tabs a.active")).to_have_text("Лицензии")
                    tab("session")
                    q('[data-ov="details"]').first.click()
                    click("interrupt")
                    submit()
                    tab("bases")
                    click("detail")
                    click("login")
                    q("[name=ib_user]").fill("one-time")
                    q("[name=ib_password]").fill("sensitive")
                    q("#rac-login button").click()
                    click("edit")
                    q('[data-field="scheduled-jobs-deny"]').select_option("on")
                    page.screenshot(path=temp/"form.png")
                    submit()
                    tab("manage")
                    q("#rac-more").select_option("rule")
                    click("insert")
                    q('[data-field="object-type"]').fill("ClientConnection")
                    submit()
                    expect(q("#rac-list tbody tr")).to_have_count(2)
                    click("apply")
                    submit()
                    tab("events")
                    expect(q("#rac-list tbody tr")).to_have_count(4)
                    tab("licenses")
                    tab("manage")
                    for k in ["service-setting","binary-data-storage","admin","counter","profile","manager"]:
                        q("#rac-more").select_option(k)
                        expect(q("#rac-more")).to_have_value(k)
                        expect(q("#rac-reload")).to_be_enabled()
                    tab("process")
                    click("detail")
                    click("turn-off")
                    submit()
                    assert test.rows["process"][0]["turned-on"]=="no"
                    tab("session")
                    q('[data-ov="details"]').first.click()
                    click("terminate")
                    submit()
                    expect(q(".ov-table tbody tr")).to_have_count(0)
                    assert not test.rows["session"]
                    print("browser checks passed",len(test.writes),errors)
                    assert not errors
                except:
                    print(errors,q("body").inner_text()[-950:])
                    raise
        finally:
            s.shutdown()
            test.doCleanups()
            capture.cleanup()
