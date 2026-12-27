"""Explicit two-instance acceptance run: python test_nodes_browser.py [capture-dir]."""
from pathlib import Path
import sys

from playwright.sync_api import expect, sync_playwright
import test_nodes
import test_panel_login


def verify(captures=None):
    test = test_nodes.NodeTests()
    try:
        test.setUp()
        test.b.desk.post("/api/bases", dict(name="База филиала",kind="web",connection="https://example.test/1c/"))
        errors = []
        with sync_playwright() as pw:
            browser = pw.chromium.launch(headless=True, args=["--no-proxy-server"])
            a, b = [browser.new_page(viewport={"width":1440, "height":960}) for _ in range(2)]
            for page, server in [(a, test.a), (b, test.b)]:
                page.on("pageerror", lambda exc: errors.append(str(exc)))
                page.on("dialog", lambda dialog: dialog.accept())
                test_panel_login.sign_in(page,f"http://127.0.0.1:{server.server_port}")
                page.goto(f"http://127.0.0.1:{server.server_port}/#nodes")
                expect(page.locator("#node-save")).to_be_visible()
            b.locator("#node-join [name=host]").fill("127.0.0.1")
            b.locator("#node-join [name=port]").fill(str(test.port))
            b.locator("#node-join button").click()
            expect(b.locator(".node-code")).to_be_visible(timeout=10000)
            expect(a.locator(".node-code")).to_have_text(b.locator(".node-code").inner_text(), timeout=10000)
            if captures:
                captures.mkdir(parents=True, exist_ok=True)
                b.screenshot(path=captures/"pending.png",full_page=True)
            expect(a.locator("#nav a[href='#nodes']")).to_contain_text("(1)")
            if captures:
                a.screenshot(path=captures/"incoming.png",full_page=True)
            a.locator("[data-node=accept]").click()
            expect(b.locator("[data-node=request]")).to_be_visible(timeout=12000)
            expect(a.get_by_role("link", name="Управлять",exact=True)).to_have_count(0)
            a.locator("[data-node=request]").click(timeout=10000)
            expect(b.locator("[data-node=allow]")).to_be_visible(timeout=12000)
            expect(b.locator("#nav a[href='#nodes']")).to_contain_text("(1)")
            if captures:
                b.screenshot(path=captures/"control.png",full_page=True)
            b.locator("[data-node=allow]").click(timeout=10000)
            expect(a.get_by_role("link",name="Управлять",exact=True)).to_be_visible(timeout=15000)
            expect(b.locator("#node-switch option")).to_have_count(2)
            expect(a.locator("[data-node=recovery]")).to_have_count(0)
            b.locator("[data-node=recovery]").click()
            form = b.locator("#node-recovery")
            expect(form.locator("[name=enabled]")).to_be_checked()
            expect(form.locator("[name=initial_delay]")).to_have_value("1")
            expect(form.locator("[name=max_delay]")).to_have_value("30")
            expect(form.locator("[name=max_attempts]")).to_have_value("0")
            form.locator("[name=initial_delay]").fill("31")
            assert not form.evaluate("form=>form.checkValidity()")
            form.locator("[name=initial_delay]").fill("1")
            form.locator("[name=max_delay]").fill("2")
            form.locator("[name=max_attempts]").fill("5")
            for width in (320,390,1440):
                b.set_viewport_size({"width":width,"height":900})
                assert form.evaluate("form=>form.scrollWidth<=form.clientWidth && form.clientWidth<=innerWidth")
                if captures:
                    b.screenshot(path=captures/f"recovery-{width}.png", full_page=True)
            form.locator("button[type=submit]").click()
            expect(form).to_have_count(0)
            assert test.recovery()["max_attempts"] == 5
            a.reload()
            expect(a.locator(".node-status")).to_have_text("На связи")
            for width in (1440, 390, 320):
                a.set_viewport_size({"width":width, "height":900})
                assert a.evaluate("document.documentElement.scrollWidth <= innerWidth"), width
                if captures:
                    a.screenshot(path=captures/f"screen-{width}.png", full_page=True)
            a.set_viewport_size({"width":1440,"height":960})
            a.get_by_role("link",name="Управлять",exact=True).click()
            expect(a.locator("#node-switch")).to_have_value(test.b.desk.nodes.id)
            expect(a.get_by_text("База филиала",exact=True).first).to_be_visible()
            if captures:
                a.screenshot(path=captures/"remote.png",full_page=True)
            # A saved remote URL must remain remote, even on a cold load while offline.
            remote_url = a.url
            local_calls = []
            def track_request(request):
                local_api = f"http://127.0.0.1:{test.a.server_port}/api/"
                if request.url.startswith(local_api) and request.url != local_api+"nodes":
                    local_calls.append(request.url)

            a.on("request", track_request)
            test.action(test.a, "save", dict(test.settings, enabled=False))
            expect(a.locator("#connection-label")).to_have_text("Нет связи с сервером",timeout=12000)
            a.reload()
            expect(a.locator("#node-switch")).to_have_value(test.b.desk.nodes.id)
            expect(a.locator("#node-switch option").nth(1)).to_be_disabled()
            expect(a.locator("#connection-label")).to_have_text("Нет связи с сервером",timeout=12000)
            test.action(test.a, "save", test.settings)
            expect(a.locator("#connection-label")).to_have_text("Сервер подключён",timeout=20000)
            expect(a.get_by_text("База филиала",exact=True).first).to_be_visible()
            a.remove_listener("request", track_request)
            assert a.url == remote_url and not local_calls, local_calls
            b.locator("[data-node=recovery]").click()
            expect(form.locator("[name=max_attempts]")).to_have_value("5")
            form.locator("[name=enabled]").uncheck()
            expect(form.locator("[name=initial_delay]")).to_be_disabled()
            form.locator("button[type=submit]").click()
            expect(form).to_have_count(0)
            test.action(test.a, "save", dict(test.settings, enabled=False))
            expect(b.locator(".node-retry")).to_have_text("Восстановление вручную")
            expect(b.locator("[data-node=reconnect]")).to_be_visible()
            test.action(test.a, "save", test.settings)
            b.locator("[data-node=recovery]").click()
            form.locator("[name=enabled]").check()
            form.locator("[name=initial_delay]").fill("60")
            form.locator("[name=max_delay]").fill("300")
            form.locator("button[type=submit]").click()
            expect(b.locator(".node-retry")).to_contain_text("Попытка 1 из 5 в")
            for width in (320,390,1440):
                b.set_viewport_size({"width":width,"height":900})
                assert b.evaluate("document.documentElement.scrollWidth <= innerWidth"), width
                if captures:
                    b.screenshot(path=captures/f"waiting-{width}.png",full_page=True)
            b.locator("[data-node=reconnect]").click()
            expect(b.locator(".node-status")).to_have_text("На связи", timeout=12000)
            expect(b.locator("[data-node=reconnect]")).to_have_count(0)
            expect(a.locator("#connection-label")).to_have_text("Сервер подключён",timeout=20000)
            a.locator("#nav a[href='#mcp']").click()
            expect(a.get_by_role("button", name="Выдать токен")).to_be_enabled()
            b.locator("[data-node=end]").click()
            expect(a.locator("#node-save")).to_be_visible(timeout=12000)
            expect(a.locator("#node-switch")).to_have_value("")
            expect(a.locator("#connection-label")).to_have_text("Сервер подключён")
            expect(a.get_by_text("База филиала",exact=True)).to_have_count(0)
            b.locator("[data-node=request]").click(timeout=15000)
            a.locator("[data-node=allow]").click(timeout=15000)
            expect(b.locator("#node-switch option").nth(1)).to_have_attribute("value",test.a.desk.nodes.id,timeout=15000)
            b.locator("#node-switch").select_option(test.a.desk.nodes.id)
            expect(b.locator("#node-switch")).to_have_value(test.a.desk.nodes.id)
            b.locator("#nav a[href='/#nodes']").click()
            expect(b.locator("#node-save")).to_be_visible()
            b.locator("[data-node=end]").click()
            expect(a.locator("[data-node=request]")).to_be_visible(timeout=12000)
            browser.close()
        assert not errors, errors
    finally:
        test.doCleanups()
    print("PASS Chromium: pair, verify, switch, offline reload, reconnect, revoke, local recovery.")


if __name__ == "__main__":
    verify(Path(sys.argv[1]) if len(sys.argv)>1 else None)
