"""Launch the real panel on an isolated registry with deterministic RAC responses."""
from pathlib import Path
import math
import re
import sys
import threading
import time
from unittest.mock import patch
from uuid import uuid4

import app
import cluster_admin
import test_cluster_admin
import test_panel_login


def fixture(t):
    ids=t.ids
    t.rows["infobase"]=[]
    t.rows["session"]=[]
    procs=t.rows["process"]
    procs[0]["pid"]="6420"
    for pid in (7536,8212,9104):
        procs.append(dict(procs[0],pid=str(pid),process=str(uuid4())))
    for index,(name,n,bg) in enumerate([("ERP",48,6),("Управление торговлей",32,3),("Бухгалтерия",21,2),
                                           ("Зарплата и кадры",12,2),("Документооборот",9,1),("Розница",6,1)]):
        base=ids["infobase"] if index==0 else str(uuid4())
        t.rows["infobase"].append(dict(name=name,infobase=base))
        for i in range(n):
            pos=len(t.rows["session"])
            waiting=1<=pos<=6
            duration=270000 if pos==0 else (185-30*pos)*1000 if 1<=pos<=4 else 31000 if waiting else 0
            rec=dict(session=str(uuid4()),infobase=base,process=procs[pos%4]["process"],**{
                "session-id":str(4128+pos),"app-id":"BackgroundJob" if i==0 or i>n-bg else "1CV8C",
                "user-name":"Учебный пользователь","blocked-by-ls":"4128" if waiting else "0",
                "blocked-by-dbms":"0","duration-current":str(duration)})
            if pos<94:
                rec.update({"license-type":"soft","short-presentation":"Пул учебной базы","series":"DEMO"})
            t.rows["session"].append(rec)
    pool=cluster_admin.revision(["session","soft","demo"])
    stamp=int(time.time())
    with t.desk.db() as db:
        db.execute("UPDATE servers_1c SET name='SRV-1C' WHERE id=?",(t.server,))
        db.execute("INSERT INTO license_inventory VALUES(?,?,?,?,?)",(t.server,ids["cluster"],pool,120,""))
        for j in range(120):
            n=int(62+j*.62+14*math.sin(j*.19)+5*math.sin(j*.68)+2*math.cos(j*2.7))
            db.execute("INSERT INTO watch_points VALUES(?,?,?,?,?,?,?)",
                       (t.server,ids["cluster"],stamp-3600+30*j,n,9+j//20,0,0))
    t.desk.watch.read(dict(server_id=t.server))
    source=t.desk.watch.sources[t.server]
    # Simulate the passage of time without sleeping or editing the host clock.
    for j,item in enumerate(source.last["affected"]):
        item["since"]-=max(30,180-30*j)
    with t.desk.db() as db:
        db.execute("UPDATE watch_events SET stamp=stamp-3600 WHERE kind='info'")
        db.execute("UPDATE watch_events SET stamp=stamp-30 WHERE kind='lock'")
        db.execute("INSERT INTO watch_events VALUES(?,?,?,?,?,?)",
                   (t.server,ids["cluster"],stamp-150,"lock","ERP · Ждут блокировку · 1",ids["infobase"]))


def run(output):
    from playwright.sync_api import sync_playwright,expect
    t=test_cluster_admin.ConsoleTest("test_inventory")
    t.setUp()
    try:
        fixture(t)
        with app.LocalServer(("127.0.0.1",0),app.Handler) as s, sync_playwright() as pw:
            s.desk=t.desk
            s.hosts={f"127.0.0.1:{s.server_port}"}
            s.active_posts=0
            s.request_lock=threading.Lock()
            app.Handler.log_request=lambda *args:None
            threading.Thread(target=s.serve_forever,daemon=True).start()
            browser=pw.chromium.launch(args=["--no-proxy-server","--disable-lcd-text"])
            page=browser.new_page(viewport={"width":1440,"height":920},reduced_motion="reduce")
            root=f"http://127.0.0.1:{s.server_port}"
            test_panel_login.sign_in(page,root)
            page.set_default_timeout(5500)
            errors=[]
            page.on("pageerror",lambda e: errors.append(str(e)))
            page.on("response",lambda r:print(r.status,r.url) if r.status>=400 else None)
            q=page.locator
            def click(key):
                q('[data-watch="'+key+'"]:visible').first.click()
            def snap(name):
                if output:
                    page.mouse.move(1,1)
                    page.screenshot(path=output/(name+".png"),full_page=name!="monitor-mobile")
            machine=dict(local=True,cpu=54,total=64*1024**3,free=22*1024**3,cores=16,stamp=int(time.time()))
            with patch.object(t.desk.watch,"machine",return_value=machine):
                try:
                    page.goto(root+"/#monitor")
                    q('a[href="#servers?tab=watch"]').click()
                    expect(q(".cw .db-row")).to_have_count(6)
                    expect(q(".cw .banner")).to_contain_text("6 сеансов")
                    expect(q(".cw .meters")).to_contain_text("120")
                    snap("monitor-watch")
                    page.set_viewport_size(dict(width=1920,height=1080))
                    click("wide")
                    expect(q("body")).to_have_class(re.compile("watch-mode"))
                    page.wait_for_timeout(140)
                    snap("monitor-wall")
                    started=q(".cw .elapsed span").inner_text().removeprefix("с ")
                    expect(q(".cw .flag")).to_contain_text("ERP")
                    expect(q(".cw .flag")).to_contain_text(started)
                    q(".cw .flag").click()
                    expect(q(".watch-dialog")).to_contain_text("Ждут блокировку · 1")
                    page.keyboard.press("Escape")
                    click("incident")
                    expect(q(".watch-dialog")).to_contain_text("4128")
                    snap("monitor-detail")
                    q(".watch-dialog a").first.click()
                    expect(q(".ov-table tbody tr")).to_have_count(1)
                    expect(q(".ov-table")).to_contain_text("4128")
                    expect(q(".sidebar")).to_be_visible()
                    q('a[href*="tab=watch"]').first.click()
                    expect(q(".cw .db-row")).to_have_count(6)
                    click("db:0")
                    expect(q(".watch-dialog")).to_contain_text("48")
                    page.keyboard.press("Escape")
                    click("settings")
                    q("#watch-settings select").select_option("15")
                    q('#watch-settings [name="pin"]').check()
                    q('#watch-settings button[type="submit"]').click()
                    expect(q("#modal")).not_to_be_visible()
                    expect(q("#watch-info")).to_contain_text("Фоновый сбор")
                    click("range:15")
                    expect(q('[data-watch="range:15"]')).to_have_attribute("aria-pressed","true")
                    q("#watch-range").select_option("1440")
                    expect(q("#watch-info")).to_contain_text("Фоновый сбор")
                    click("theme")
                    expect(q(".cw")).to_have_attribute("data-tone","light")
                    page.set_viewport_size(dict(width=390,height=844))
                    snap("monitor-mobile")
                    assert page.evaluate("document.documentElement.scrollWidth<=390")
                    click("theme")
                    page.set_viewport_size(dict(width=1440,height=920))
                    src=t.desk.watch.sources[t.server]
                    src.tick=0
                    clusters=t.rows["cluster"]
                    t.rows["cluster"]=[]
                    click("reload")
                    expect(q(".cw .banner")).to_contain_text("Нет свежих данных")
                    expect(q(".cw .faded .big")).to_have_text("128")
                    snap("monitor-stale")
                    expect(q(".cw .flag")).to_have_count(0)
                    # Compare competing waits, a changed count and an unusually long base name.
                    t.rows["cluster"]=clusters
                    long_name="Ярославль · "+("Управление производственным предприятием " * 3).strip()
                    t.rows["infobase"][0]["name"]=long_name
                    for j in range(10):
                        t.rows["infobase"].append(dict(name=f"Архив {j}",infobase=str(uuid4())))
                    def reload_sample():
                        src.tick=-100
                        click("reload")
                        expect(q('.watch-picker [data-watch="reload"]')).to_be_enabled()
                    reload_sample()
                    expect(q(".cw .db-row")).to_have_count(16)
                    expect(q(".cw .db-row").first).to_contain_text(long_name)
                    for item in src.last["affected"]:
                        if item["ls"]:
                            item["since"]-=90
                    t.rows["session"][6]["blocked-by-ls"]="0"
                    t.rows["session"][50]["blocked-by-dbms"]="109"
                    reload_sample()
                    expect(q(".cw .alert-summary")).to_contain_text("5 сеансов ждут блокировку")
                    expect(q(".cw .banner")).to_contain_text("ещё 1")
                    expect(q(".cw .flag")).to_contain_text(long_name)
                    expect(q(".cw .flag")).to_contain_text(q(".cw .elapsed span").inner_text().removeprefix("с "))
                    assert q(".cw .banner h1").evaluate("el=>el.scrollWidth<=el.clientWidth+1")
                    assert q(".cw .alert-base").evaluate("el=>el.scrollWidth>el.clientWidth")
                    snap("monitor-many")
                    q(".cw .flag").click()
                    expect(q(".watch-dialog")).to_contain_text("СУБД")
                    click("ack")
                    expect(q(".cw .banner")).to_contain_text("Принято")
                    for row in t.rows["session"]:
                        row.update({"blocked-by-ls":"0","blocked-by-dbms":"0","duration-current":"0"})
                    reload_sample()
                    expect(q(".cw .flag")).to_have_count(0)
                    expect(q(".cw .banner")).to_contain_text("Нет сеансов в ожидании")
                    snap("monitor-normal")
                    click("wide")
                    expect(q("body")).to_have_class(re.compile("watch-mode"))
                    page.keyboard.press("Escape")
                    expect(q("body")).not_to_have_class(re.compile("watch-mode"))
                    q('a[href*="tab=session"]').first.click()
                    expect(q("#ov-search")).to_be_visible()
                    assert not q("#watch-board").count()
                    assert not t.writes
                    assert not errors,errors
                    print("Wall display, history, session link, preferences, mobile, stale and tab cleanup OK")
                except BaseException:
                    print("Page errors:",errors)
                    print(q("body").inner_text()[-1400:])
                    snap("failed")
                    raise
                finally:
                    browser.close()
                    s.shutdown()
    finally:
        t.doCleanups()


if __name__=="__main__":
    output=Path(sys.argv[1]) if len(sys.argv)>1 else None
    if output:
        output.mkdir(parents=True,exist_ok=True)
    run(output)
