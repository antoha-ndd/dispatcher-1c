"""Chromium check and optional guide captures using a throwaway dispatcher."""
from datetime import datetime, timedelta, timezone
from pathlib import Path
import sys

import mcp_access
import test_mcp_activity
import test_panel_login


def verify(test, captures):
    from playwright.sync_api import expect, sync_playwright
    desk = test.desk
    base_ids = [desk.post("/api/bases",dict(name=name,kind="file",connection=str(desk.root/name)))["id"]
                for name in ("Бухгалтерия","Управление торговлей","Зарплата")]
    clients = [("Codex","0.125.0",test.issued)]
    for name,version,owner in [("Claude Desktop","1.3.2","Иван Петров"),("Cursor","2.1.4","Елена"),
                                ("BI-отчёты","3.7","Отдел аналитики")]:
        issued = desk.post("/api/mcp/tokens",dict(owner=owner, grants={base_ids[0]:["data_read","config_read"]}))
        clients.append((name,version,issued))
    url=f"http://127.0.0.1:{test.server.server_port}"
    with sync_playwright() as pw:
        browser=pw.chromium.launch(headless=True,args=["--no-proxy-server"])
        page=browser.new_page(viewport=dict(width=1480,height=1000))
        page.set_default_timeout(6000)
        errors=[]
        page.on("pageerror",lambda error:errors.append(str(error)))
        test_panel_login.sign_in(page,url)
        page.add_init_script("localStorage.setItem('dispatcher-active-theme','sapphire')")
        page.goto(url+"/#mcp")
        q=page.locator

        def capture(name):
            if captures:
                page.screenshot(path=captures/(name+".png"),full_page=name=="mcp-mobile")

        def fit(width):
            page.set_viewport_size(dict(width=width,height=1000))
            assert page.evaluate("document.documentElement.scrollWidth <= innerWidth"),width
            assert q("#mcp-activity").evaluate("e => e.scrollWidth <= e.clientWidth"),width

        def click(action):
            q('[data-ma="'+action+'"]').first.click()

        try:
            expect(q(".ma-empty")).to_contain_text("Сейчас нет")
            click("auto")
            expect(q(".ma-status")).to_contain_text("Пауза")
            events=[]
            with desk.db() as db:
                for tool,counts in [
                        ("query_infobase",[3,2,0,3]),("describe_infobase",[2,1,2,0]),
                        ("read_infobase_event_log",[1,2,1,0]),("list_infobase_sessions",[1,1,1,0])]:
                    for (name,version,token),amount in zip(clients,counts):
                        for _ in range(amount):
                            event=mcp_access.start_event(db,token,tool,base_ids[len(events)%3],client=(name,version))
                            started=datetime.now(timezone.utc)-timedelta(seconds=63-3*len(events))
                            db.execute("UPDATE mcp_journal SET started=? WHERE id=?", (started.isoformat(timespec="seconds"),event))
                            events.append(event)
            click("refresh")
            expect(q(".ma-status")).to_contain_text("20 вызовов")
            click("auto")
            expect(q(".ma-status")).to_contain_text("Сейчас")
            expect(q(".ma-hub b")).to_have_text(["4","4"])
            expect(q(".ma-entry b")).to_have_text(["8","5","4","3","7","6","4","3"])
            expect(q(".ma-mini")).to_have_count(4)
            capture("mcp-activity")
            page.locator("#toggle-theme").click()
            capture("mcp-dark")
            page.locator("#toggle-theme").click()
            for width in (320,390,768,1024,1280,1480):
                fit(width)
                if width==390:
                    capture("mcp-mobile")
                    expect(q(".ma-matrix thead")).to_be_hidden()
            chart=q(".ma-chart").last.locator("svg")
            size=chart.bounding_box()["width"]
            chart.click(position={"x":.8*size,"y":.25*size})
            expect(q(".ma-chart").first).to_contain_text("Codex · 7 вызовов")
            expect(q(".ma-entry[data-ma=service] b")).to_have_text(["3","2","1","1"])
            q(".ma-matrix [data-ma=match]").first.click()
            expect(q(".ma-calls tr")).to_have_count(4)
            expect(q(".ma-calls")).to_contain_text("Анна")
            expect(q(".ma-calls")).to_contain_text("0.125.0")
            expect(q(".ma-calls")).to_contain_text("query_infobase")
            capture("mcp-calls")
            fit(320)
            fit(1480)
            click("clear")
            q('[data-ma="mode"][data-key="1"]').click()
            expect(q(".ma-chart").first).to_contain_text("query_infobase")
            q('[data-ma="detail"][data-key="0"]').click()
            click("auto")
            with desk.db() as db:
                for event in events:
                    mcp_access.finish_event(db,event,"success")
                event=mcp_access.start_event(db,test.issued,"query_infobase",client=('<img src=x onerror=alert()>',"1"))
            page.wait_for_timeout(5200)
            expect(q(".ma-status")).to_contain_text("20 вызовов")
            click("refresh")
            expect(q(".ma-status")).to_contain_text("1 вызов")
            expect(q(".ma-chart").last).to_contain_text("<img src=x")
            expect(q("#mcp-activity img")).to_have_count(0)
            with desk.db() as db:
                mcp_access.finish_event(db,event,"success")
                for i in range(7):
                    mcp_access.start_event(db,test.issued,"query_infobase",client=("Клиент "+str(i),"1"))
                mcp_access.start_event(db,test.issued,"query_infobase")
            click("refresh")
            expect(q(".ma-matrix thead")).to_be_hidden()
            expect(q(".ma-hub b")).to_have_text(["1","7"])
            fit(320)
            fit(1480)
            page.route("**/api/mcp/activity",lambda route:route.fulfill(status=503,json={"error":"Нет связи."}))
            click("refresh")
            expect(q(".ma-error")).to_contain_text("Нет связи.")
            expect(q(".ma-status")).to_contain_text("Данные устарели")
            page.unroute("**/api/mcp/activity")
            # Resume the same view. A new snapshot must replace the stale values.
            with desk.db() as db:
                db.execute("DELETE FROM mcp_journal WHERE id>?",(events[-1],))
                db.execute("DELETE FROM mcp_clients WHERE name NOT IN (?,?,?,?)",[item[0] for item in clients])
            click("auto")
            expect(q(".ma-empty")).to_be_visible(timeout=8000)
            with desk.db() as db:
                extra=mcp_access.start_event(db,test.issued,"query_infobase",base_ids[0],client=("Codex","0.125.0"))
            expect(q(".ma-status")).to_contain_text("1 вызов",timeout=8000)
            with desk.db() as db:
                mcp_access.finish_event(db,extra,"success")
            page.get_by_role("link",name="Журнал MCP",exact=True).click()
            expect(page.get_by_role("heading",name="События доступа")).to_be_visible()
            expect(q("#content")).to_contain_text("Codex 0.125.0")
            expect(q("#content img")).to_have_count(0)
            if captures:
                page.screenshot(path=captures/"mcp.png")
            page.get_by_role("link",name="Токены доступа",exact=True).click()
            expect(page.get_by_role("heading",name="Действующие токены")).to_be_visible()
            expect(q(".mcp-known").filter(has_text="Claude Desktop 1.3.2")).to_contain_text("Последние клиенты")
            capture("tokens")
            page.get_by_role("link",name="Активность",exact=True).click()
            expect(q(".ma-empty")).to_be_visible()
            assert not errors,errors
            print("MCP dashboard browser checks passed")
        except Exception:
            print(errors)
            capture("mcp-failed")
            raise
        finally:
            browser.close()


if __name__=="__main__":
    test=test_mcp_activity.ActivityTests()
    try:
        test.setUp()
        verify(test,Path(sys.argv[1]) if len(sys.argv)>1 else None)
    finally:
        test.doCleanups()
