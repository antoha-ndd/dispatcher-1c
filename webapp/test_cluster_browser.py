"""Run explicitly with Playwright, against a temporary local registry."""
if __name__=="__main__":
    from test_cluster_admin import ConsoleTest
    import app,threading,tempfile
    from pathlib import Path
    from playwright.sync_api import sync_playwright,expect
    test=ConsoleTest("test_inventory")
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
                    q('.rac-tabs [data-key="'+name+'"]').click()
                    q("#rac-list").wait_for()
                def submit():
                    q("#rac-form [name=confirm]").check()
                    q("#rac-form [type=submit]").click()
                    q("#rac-form").wait_for(state="hidden")
                    q("#rac-feedback:not(:empty)").wait_for()
                try:
                    page.goto(f"http://127.0.0.1:{s.server_port}/#settings/servers")
                    q("a.rac-link").first.click()
                    q(".rac-stats").wait_for()
                    page.screenshot(path=temp/"overview.png")
                    page.set_viewport_size({"width":390,"height":780})
                    page.screenshot(path=temp/"mobile.png",full_page=True)
                    assert page.evaluate("document.documentElement.scrollWidth<=390")
                    page.set_viewport_size({"width":1366,"height":780})
                    tab("infobase")
                    click("sessions")
                    q("#rac-search").fill("Петров")
                    expect(q("#rac-list")).to_contain_text("Trade")
                    click("locks")
                    expect(q("#rac-list")).to_contain_text("Документ")
                    tab("session")
                    click("detail")
                    click("interrupt")
                    submit()
                    tab("infobase")
                    click("detail")
                    click("login")
                    q("[name=ib_user]").fill("one-time")
                    q("[name=ib_password]").fill("sensitive")
                    q("#rac-login button").click()
                    click("edit")
                    q('[data-field="scheduled-jobs-deny"]').select_option("on")
                    page.screenshot(path=temp/"form.png")
                    submit()
                    tab("rule")
                    click("insert")
                    q('[data-field="object-type"]').fill("ClientConnection")
                    submit()
                    expect(q("#rac-list tbody tr")).to_have_count(2)
                    click("apply")
                    submit()
                    q("#rac-more").select_option("events")
                    expect(q("#rac-list tbody tr")).to_have_count(4)
                    for k in ["license","service-setting","binary-data-storage","admin","counter","profile","manager"]:
                        q("#rac-more").select_option(k)
                        q("#rac-list").wait_for()
                    tab("process")
                    click("detail")
                    click("turn-off")
                    submit()
                    assert test.rows["process"][0]["turned-on"]=="no"
                    print("browser checks passed",len(test.writes),errors)
                    assert not errors
                except:
                    print(errors,q("body").inner_text()[-950:])
                    raise
        finally:
            s.shutdown()
            test.doCleanups()
            capture.cleanup()
