"""Run with Playwright against an empty, temporary profile."""
from pathlib import Path
import tempfile
import sys
from playwright.sync_api import sync_playwright,expect
import test_nodes
from test_panel_login import PASSWORD


def verify(captures):
    captures.mkdir(exist_ok=True,parents=True)
    test=test_nodes.NodeTests()
    try:
        with tempfile.TemporaryDirectory() as tmp, sync_playwright() as pw:
            server=test.start(Path(tmp)/"fresh",setup=False)
            try:
                url=f"http://127.0.0.1:{server.server_port}"
                browser=pw.chromium.launch(headless=True,args=["--no-proxy-server"])
                page=browser.new_page(viewport={"width":1366,"height":920})
                page.set_default_timeout(6000)
                errors=[]
                page.on("pageerror",lambda e: errors.append(e.stack or str(e)))
                PASSWORD="7"
                page.goto(url)
                expect(page.locator("#repeat")).to_be_visible()
                page.screenshot(path=captures/"setup.png")
                page.fill("#login [name=password]",PASSWORD)
                page.fill("#login [name=repeat]",PASSWORD)
                page.click("#login button")
                page.click("#nav a[href='#users']")
                page.click('[data-account="role"][data-key=""]')
                page.fill("[name=name]","Диспетчеры филиалов")
                page.check('[name=rights][value=remote]')
                page.click("#modal [type=submit]")
                expect(page.get_by_text("Диспетчеры филиалов",exact=True).first).to_be_visible()
                page.click('[data-account="user"][data-key=""]')
                page.fill("[name=login]","Ирина")
                page.fill("[name=password]",PASSWORD)
                page.select_option("[name=role]",label="Диспетчеры филиалов")
                page.click("#modal [type=submit]")
                expect(page.get_by_text("Ирина",exact=True).first).to_be_visible()
                page.screenshot(path=captures/"users.png",full_page=True)
                page.click("#session-exit")
                page.fill("#login [name=login]","Ирина")
                page.fill("#login [name=password]",PASSWORD)
                page.click("#login button")
                expect(page.locator("#session-exit")).to_contain_text("Ирина")
                expect(page.locator("#nav a[href='#server']")).to_have_count(0)
                expect(page.locator("#nav a[href='#servers']")).to_have_count(0)
                for route in ("servers","monitor","cluster"):
                    page.goto(url+"/#"+route)
                    expect(page.locator("#nav a[href='#bases']")).to_have_attribute("aria-current","page")
                    expect(page.locator("#servers-tools")).to_have_count(0)
                expect(page.locator('[data-cmd="base"]')).to_have_count(0)
                assert page.request.get(url+"/api/users").status==403
                for width in (390,320):
                    page.set_viewport_size({"width":width,"height":800})
                    page.goto(url+"/#users")
                    expect(page.get_by_role("heading",name="Учётная запись")).to_be_visible()
                    assert page.evaluate("document.documentElement.scrollWidth<=innerWidth")
                page.set_viewport_size({"width":1366,"height":920})
                page.click('[data-account="password"]')
                page.fill("#modal [name=current]",PASSWORD)
                page.fill("#modal [name=password]",PASSWORD+"-new")
                page.fill("#modal [name=repeat]",PASSWORD+"-new")
                page.click("#modal [type=submit]")
                expect(page.locator("#login button")).to_be_enabled()
                page.fill("#login [name=login]","Ирина")
                page.fill("#login [name=password]",PASSWORD)
                page.click("#login button")
                expect(page.locator("#login-error")).to_be_visible()
                page.fill("#login [name=password]",PASSWORD+"-new")
                page.click("#login button")
                expect(page.locator("#session-exit")).to_contain_text("Ирина")
                browser.close()
                assert not errors,errors
            finally:
                test.stop(server)
    finally:
        test.doCleanups()
    print("PASS first admin, new role, new account, logout, login, API restrictions, mobile")


def linked_login(captures):
    test=test_nodes.NodeTests()
    try:
        test.setUp()
        _,link=test.pair()
        source=test.a.desk.accounts
        admin=source.authenticate("Admin",PASSWORD)
        source.admin(admin,"user",dict(login="Анна",role="operator",password="8"))
        url=f"http://127.0.0.1:{test.b.server_port}"
        test_nodes.until(lambda:len(test_nodes.request(test.b,"/api/users")[1]["imported"])==2)
        with sync_playwright() as pw:
            browser=pw.chromium.launch(headless=True,args=["--no-proxy-server"])
            page=browser.new_page(viewport={"width":1280,"height":800})
            page.set_default_timeout(8000)
            page.goto(url)
            page.select_option("#login [name=peer]",test.a.desk.nodes.id)
            page.fill("#login [name=login]","Анна")
            page.screenshot(path=captures/"login-controller.png")
            page.fill("#login [name=password]","8")
            page.click("#login button")
            expect(page.locator("#session-exit")).to_contain_text("Анна")
            expect(page.locator("#nav a[href='#nodes']")).to_have_count(0)
            page.goto(url+"/#users")
            expect(page.get_by_text("Пароль меняется на управляющем сервере.",exact=False)).to_be_visible()
            test.action(test.b,"end",link)
            expect(page.locator("#login button")).to_be_enabled(timeout=15000)
            expect(page.locator("#login-source")).to_be_hidden()
            browser.close()
        print("PASS login on managed server, restricted profile, automatic logout on revocation")
    finally:
        test.doCleanups()


if __name__=="__main__":
    captures=Path(sys.argv[1]) if len(sys.argv)>1 else Path(__file__).resolve().parents[1]/"outputs"/"auth-shots"
    verify(captures)
    linked_login(captures)
