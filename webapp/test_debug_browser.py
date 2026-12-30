"""Run against a temporary profile and disposable file base. No production connections."""
import os
from pathlib import Path
import sys
import tempfile
import threading

import app
import engine
from test_panel_login import sign_in
from test_platform_e2e import create_database


def verify(root, output):
    from playwright.sync_api import sync_playwright, expect
    platform = engine.default_platform(engine.platforms())
    base = create_database(root, "probe", platform)
    src = root / "xml"
    src.mkdir()
    engine.designer(base,platform,["/DumpConfigToFiles",src],root,"dump")
    (src/"Ext").mkdir(exist_ok=True)
    (src/"Ext/ManagedApplicationModule.bsl").write_text("""Процедура ПриНачалеРаботыСистемы()
    Количество = 12;
    Цена = 350;
    Сумма = Количество * Цена;
    ЗавершитьРаботуСистемы(Ложь);
КонецПроцедуры
""","utf-8-sig")
    engine.designer(base,platform,["/LoadConfigFromFiles",src,"/UpdateDBCfg"],root,"install")
    desk = app.Desk(root/"profile")
    bid = desk.post("/api/bases",dict(kind="file",name="Тестовая база",connection=base["connection"],platform=platform))["id"]
    with app.LocalServer(("127.0.0.1",0),app.Handler) as s, sync_playwright() as pw:
        s.desk, s.active_posts, s.request_lock = desk, 0, threading.Lock()
        s.hosts = {f"127.0.0.1:{s.server_port}"}
        app.Handler.log_request=lambda *args:None
        threading.Thread(target=s.serve_forever,daemon=True).start()
        browser = pw.chromium.launch(headless=True,args=["--no-proxy-server"])
        page = browser.new_page(viewport={"width":1440,"height":950})
        page.set_default_timeout(15000)
        errors=[]
        page.on("pageerror",lambda err:errors.append(str(err)))
        page.on("dialog",lambda d:d.accept())
        page.on("response",lambda r:print(r.status,r.url) if r.status>=400 else None)
        url=f"http://127.0.0.1:{s.server_port}"
        q=page.locator
        def press(op):
            q(f'.dbg [data-dbg="{op}"]').click()
        try:
            sign_in(page,url)
            page.goto(url+"/#servers?tab=debug")
            q(".dbg [name=database]").wait_for()
            page.goto(url+"/#bases")
            q(f'[data-menu-base="{bid}"]:visible').first.click()
            q('[data-admin="debug"]:visible').first.click()
            q(".dbg [name=enabled]").check()
            q(".dbg [name=pauseTime]").fill("90")
            q(".dbg [type=submit]").click()
            press("start")
            expect(q(".dbg .dbg-code")).to_contain_text("Количество",timeout=180000)
            q('.dbg [value=ManagedClient]').check()
            press("auto_attach")
            q('.dbg [data-line="4"]').click()
            expect(q('.dbg [data-line="4"]')).to_have_attribute("aria-pressed","true")
            press("client")
            expect(q(".dbg [data-vars]")).to_contain_text("350",timeout=35000)
            q(".dbg .dbg-line strong").evaluate("el=>el.textContent=String.raw`C:\\1C\\Test`")
            page.screenshot(path=str(output/"debug.png"))
            for w in (390,1024,1440):
                page.set_viewport_size({"width":w,"height":850})
                assert q("#modal").evaluate("d=>d.scrollWidth<=d.clientWidth+1"),w
            press("snapshot")
            expect(q("[data-shots]")).to_contain_text("Снимок")
            press("continue")
            desk.debugger.active[bid].client.wait(35)
            press("stop")
            q('.dbg [data-dbg="start"]').wait_for()
            assert not errors,errors
            print("PASS")
        except Exception:
            print(errors, q("body").inner_text()[-1200:])
            page.screenshot(path=str(output/"debug-failure.png"))
            raise
        finally:
            desk.debugger.shutdown()
            browser.close()
            s.shutdown()


if __name__=="__main__":
    os.environ.setdefault("PLAYWRIGHT_BROWSERS_PATH",str(Path(__file__).resolve().parents[1]/".playwright-browsers"))
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
        verify(Path(tmp), Path(sys.argv[1]) if len(sys.argv)>1 else Path(tmp))
