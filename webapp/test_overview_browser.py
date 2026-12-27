"""Headless panel checks against a temporary profile; no live 1C connections."""
if __name__=="__main__":
    from pathlib import Path
    from uuid import uuid4
    import datetime as dt
    import sys
    import threading
    import app
    import sql_profiles
    import test_panel_login
    import test_cluster_admin
    from test_overview import seed,second_cluster
    from playwright.sync_api import sync_playwright,expect
    test=test_cluster_admin.ConsoleTest("test_inventory")
    test.setUp()
    seed(test)
    with test.desk.db() as db:
        sql_profiles.save(db,dict(name="Проверка",kind="postgres",host="isolated.test"))
        db.execute("UPDATE artifacts SET kind='pgdump',name='example.pgdump'")
    sessions=test.rows["session"]
    now=dt.datetime.now().astimezone()
    sessions[0].update({"license-type":"soft","short-presentation":"Клиентская лицензия","series":"DEMO","started-at":(now-dt.timedelta(hours=1)).isoformat(),"last-active-at":now.isoformat()})
    for n,name,app_id in ((43,"Анна Сергеева","Designer"),(44,"Регламентное задание","BackgroundJob"),(45,"Склад","1CV8C")):
        sessions.append(dict(sessions[0],session=str(uuid4()),**{"session-id":str(n),"user-name":name,"app-id":app_id,
                      "blocked-by-dbms":"42" if n==45 else "0","host":f"PC-{n}","duration-current":str(n*32)}))
    for name in ("Бухгалтерия","Зарплата","Демонстрационная"):
        test.desk.post("/api/bases",dict(name=name,kind="server",connection="cluster.test\\"+name,server_id=test.server))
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
                page=browser.new_page(viewport={"width":1440,"height":850})
                test_panel_login.sign_in(page,f"http://127.0.0.1:{s.server_port}")
                page.set_default_timeout(5500)
                errors=[]
                page.on("pageerror",lambda e: errors.append(str(e)))
                page.on("response",lambda r:print(r.status,r.url) if r.status>=400 else None)
                q=page.locator
                def click(key):
                    q('[data-ov="'+key+'"]').first.click()
                def capture(name):
                    if len(sys.argv)>1:
                        page.screenshot(path=Path(sys.argv[1])/(name+".png"))
                try:
                    page.goto(f"http://127.0.0.1:{s.server_port}/#settings/servers")
                    q('[data-cmd="add-server"]').click()
                    if len(sys.argv)>1:
                        page.set_viewport_size(dict(width=1440,height=1200))
                        q('#modal [name="name"]').fill("Учебный сервер")
                        q('#modal [name="host"]').fill("srv-demo.example")
                        q('#modal [name="ras_port"]').fill("1545")
                        q('#modal [name="ras_port"]').blur()
                        q("#modal").screenshot(path=Path(sys.argv[1])/"servers.png")
                        page.set_viewport_size(dict(width=1440,height=850))
                    q('[name="temporary"]').check()
                    expect(q('[name="ras_port"]')).to_be_disabled()
                    q('[name="temporary"]').uncheck()
                    expect(q('[name="ras_port"]')).to_be_enabled()
                    page.goto(f"http://127.0.0.1:{s.server_port}/")
                    page.reload()
                    page.goto(f"http://127.0.0.1:{s.server_port}/#monitor")
                    expect(q(".ov-table tbody tr")).to_have_count(4)
                    assert page.url.endswith("/#servers")
                    expect(q('#nav a[aria-current="page"]')).to_have_text("Серверы 1С")
                    capture("monitor")
                    q('.ov-flag [data-ov="details"]').click()
                    expect(q("#modal-title")).to_contain_text("42")
                    expect(q("#modal-body")).to_contain_text("Иван Петров")
                    page.keyboard.press("Escape")
                    node="a"*64
                    peer=f"**/nodes/{node}/api/cluster/"
                    page.route("**/api/nodes",lambda route:route.fulfill(json=dict(peers=[
                        dict(id=node,name="Филиал",managing=True,online=True),
                        dict(id="b"*64,name="Архив",managing=True,online=False)])))
                    page.route(peer+"catalog",lambda route:route.fulfill(json=dict(token="mock",servers=[dict(id=test.server,name="Второй")])))
                    def observe(route):
                        assert route.request.headers["x-csrf"]=="mock"
                        data=test.desk.post("/api/cluster/monitor",route.request.post_data_json)
                        route.fulfill(json=data)
                    page.route(peer+"monitor",observe)
                    q("#ov-fleet").check()
                    expect(q(".ov-table tbody tr")).to_have_count(8)
                    expect(q(".ov-table input[data-row]")).to_have_count(4)
                    expect(q(".ov-errors")).to_contain_text("Архив")
                    q("#rac-server").select_option("/nodes/"+node+"|"+test.server)
                    expect(q(".ov-table tbody tr")).to_have_count(4)
                    expect(q(".ov-table input[data-row]")).to_have_count(0)
                    q('.server-tabs a[href*="tab=process"]').click()
                    expect(q(".ov-table tbody tr")).to_have_count(1)
                    expect(q("#rac-server")).to_have_value("/nodes/"+node+"|"+test.server)
                    q('.server-tabs a[href*="tab=session"]').click()
                    expect(q(".ov-table input[data-row]")).to_have_count(0)
                    expect(q(".ov-table tbody tr")).to_have_count(4)
                    q("#rac-server").select_option("")
                    expect(q(".ov-table tbody tr")).to_have_count(8)
                    q("#ov-fleet").uncheck()
                    expect(q(".ov-table tbody tr")).to_have_count(4)
                    page.unroute("**/api/nodes")
                    q('[data-val="Конфигуратор"]').click()
                    expect(q(".ov-table tbody tr")).to_have_count(1)
                    q("input[data-row]").check()
                    q("#rac-reload").click()
                    expect(q('#rac-reload')).to_be_enabled()
                    expect(q("input[data-row]")).to_be_checked()
                    click("end")
                    expect(q("#ov-dialog")).to_contain_text("Анна")
                    page.keyboard.press("Escape")
                    q('a[href^="#servers?tab=licenses"]').click()
                    expect(q(".ov-table")).to_contain_text("Клиентская")
                    click("capacity")
                    q('#ov-dialog [name="places"]').fill("6")
                    q('#ov-dialog [type="submit"]').click()
                    expect(q(".ov-stats")).to_contain_text("остаток 2 из 6")
                    capture("license-monitor")
                    q('a[href^="#servers?tab=process"]').click()
                    expect(q(".ov-table")).to_contain_text("2244")
                    q('a[href^="#servers?tab=bases"]').click()
                    expect(q(".ov-table")).to_contain_text("Журнал базы")
                    second_cluster(test)
                    sessions.clear()
                    test.rows["connection"].clear()
                    q("#rac-reload").click()
                    expect(q('[data-ov="transfer"]')).to_be_visible()
                    click("transfer")
                    q('#ov-dialog [type="submit"]').click()
                    expect(q('#ov-dialog [name="repeat"]')).to_be_visible()
                    q('#ov-dialog [name="repeat"]').fill("Trade")
                    q('#ov-dialog [type="checkbox"]').check()
                    q('#ov-dialog [type="submit"]').click()
                    expect(q(".ov-table tbody tr")).to_have_count(2)
                    page.route("**/api/cluster/windows",lambda route:route.fulfill(json=dict(rows=[
                        dict(kind="component",name="ragent.exe",state="Служба не найдена"),
                        dict(kind="process",name="rphost.exe",uptime=3660,pid=44)])))
                    q('a[href^="#servers?tab=windows"]').click()
                    expect(q(".ov-table")).to_contain_text("1 ч 1 мин")
                    q('[data-val="Без службы"]').click()
                    expect(q(".ov-table tbody tr")).to_have_count(1)
                    page.route("**/api/server/*",lambda route:route.fulfill(json=dict(session="test",user="Admin",rows=[])))
                    q('a[href="#server?tab=services"]').click()
                    expect(q('#srv-results')).to_be_visible()
                    expect(q('[data-server="services"]')).to_have_attribute("aria-current","page")
                    q('#nav a[href="#backups"]').click()
                    expect(q(".ov-table tbody tr")).to_have_count(4)
                    page.reload()
                    expect(q(".ov-table tbody tr")).to_have_count(4)
                    capture("backup-overview")
                    click("deadline")
                    q('#ov-dialog [name="hours"]').fill("48")
                    q('#ov-dialog [type="submit"]').click()
                    expect(q(".ov-table")).to_contain_text("48 ч")
                    page.set_viewport_size({"width":390,"height":820})
                    capture("mobile")
                    assert page.evaluate("document.documentElement.scrollWidth<=390")
                    q('a[href="#backups?tab=history"]').click()
                    expect(q(".ov-table")).to_contain_text("example.pgdump")
                    click("restore")
                    expect(q('#ov-dialog [name="profile"]')).to_contain_text("isolated.test")
                    page.keyboard.press("Escape")
                    click("verify")
                    page.wait_for_url("**/#jobs?base=*")
                    assert not errors,errors
                    print("Overview browser checks passed")
                except:
                    print(errors,q("body").inner_text()[-1150:])
                    raise
        finally:
            s.shutdown()
            test.doCleanups()
