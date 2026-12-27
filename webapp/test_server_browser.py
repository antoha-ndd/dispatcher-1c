"""Run explicitly with Python Playwright and Chromium on Windows."""
from pathlib import Path
import os
import socket
import re
import subprocess
import sys
import tempfile
import time
import urllib.request
import zipfile



def verify(home, captures, executable=sys.executable, application=Path(__file__).with_name("app.py")):
    from playwright.sync_api import sync_playwright, expect
    profile = home / "profile"
    folder = home / "files"
    folder.mkdir()
    (folder / "Работа").mkdir()
    text = folder / "Пример.txt"
    text.write_bytes("Первая\r\nВторая".encode("utf-8-sig"))
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
    url = f"http://127.0.0.1:{port}"
    proc = subprocess.Popen([executable, "-B", application,
                             "--port", str(port), "--data", str(profile)],
                            stdout=subprocess.DEVNULL, creationflags=subprocess.CREATE_NO_WINDOW)
    try:
        for _ in range(100):
            try:
                with urllib.request.urlopen(url + "/api/health", timeout=1):
                    break
            except OSError:
                time.sleep(.1)
        with sync_playwright() as pw:
            browser = pw.chromium.launch(headless=True, args=["--no-proxy-server"])
            page = browser.new_page(viewport={"width": 1366, "height": 780})
            import test_panel_login
            test_panel_login.sign_in(page,url)
            page.set_default_timeout(10000)
            errors = []
            page.on("pageerror", lambda error: errors.append(str(error)))
            prompt_values = iter(["Проверка", "Новое имя"])
            page.on("dialog", lambda dialog: dialog.accept(next(prompt_values)) if dialog.type=="prompt" else dialog.accept())
            page.goto(url + "/#server")
            state = page.request.get(url + "/api/state").json()
            headers = {"X-CSRF":state["token"]}
            assert page.request.post(url+"/api/server/list",headers=headers,data={"path":str(folder)}).status == 200
            assert page.request.post(url+"/api/server/list",data={}).status == 403
            assert page.request.post(url+"/api/server/services",headers=headers,data={}).status == 403
            assert page.request.post(url+"/api/server/login",data={}).status == 403
            def click(name):
                page.locator(f'[data-server="{name}"]').first.click()
            try:
                expect(page.locator("#srv-key")).to_have_count(0)
                left, right = [page.locator(f'[data-pane="{i}"]') for i in range(2)]
                def navigate(pane, path):
                    field = pane.locator('[name="path"]')
                    field.fill(str(path))
                    field.press("Enter")
                    page.wait_for_selector("#server-tools:not([aria-busy])")
                    expect(field).to_have_value(str(path))
                def command(action):
                    page.locator(f'[data-file="{action}"]').first.click()
                left.locator("tbody").wait_for()
                navigate(left,folder)
                navigate(right,folder/"Работа")
                left.locator(".fm-scroll").focus()
                left.locator(".fm-scroll").press("Tab")
                expect(right.locator(".fm-scroll")).to_be_focused()
                right.locator(".fm-scroll").press("Tab")
                expect(left.locator(".fm-scroll")).to_be_focused()
                page.get_by_text("Пример.txt", exact=True).wait_for()
                page.screenshot(path=captures / "files.png")
                page.set_viewport_size({"width":390, "height":780})
                page.screenshot(path=captures / "files-mobile.png")
                page.locator('[data-file="switch"][data-id="1"]').click()
                expect(right).to_be_visible()
                expect(left).to_be_hidden()
                page.locator('[data-file="switch"][data-id="0"]').click()
                assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
                page.set_viewport_size({"width":1366, "height":780})
                page.get_by_text("Пример.txt", exact=True).click()
                expect(page.locator("#srv-text")).to_have_value("Первая\nВторая")
                page.locator("#srv-text").fill("Изменено\nТест")
                click("save")
                page.wait_for_selector("#srv-editor", state="detached")
                page.wait_for_selector("#server-tools:not([aria-busy])")
                assert text.read_bytes() == "Изменено\r\nТест".encode("utf-8-sig")
                page.locator("#srv-upload").set_input_files({"name":"данные.bin", "mimeType":"application/octet-stream",
                                                            "buffer": b"\x00\x01"*100000})
                page.get_by_text("данные.bin", exact=True).wait_for()
                with page.expect_download() as download:
                    left.locator("tr",has_text="данные.bin").get_by_label("Скачать").click()
                assert download.value.path().read_bytes() == b"\x00\x01"*100000
                left.get_by_label("Выбрать Пример.txt").check()
                left.get_by_label("Выбрать данные.bin").check()
                with page.expect_download() as download:
                    command("download")
                with zipfile.ZipFile(download.value.path()) as archive:
                    assert archive.read(text.name) == text.read_bytes()
                    assert archive.read("данные.bin") == b"\x00\x01"*100000
                page.keyboard.press("F5")
                right.get_by_text(text.name,exact=True).wait_for()
                assert (folder/"Работа"/text.name).read_bytes() == text.read_bytes()
                left.get_by_label("Выбрать Работа").check()
                with page.expect_download() as download:
                    command("download")
                with zipfile.ZipFile(download.value.path()) as archive:
                    assert archive.read("Работа/Пример.txt") == text.read_bytes()
                right.get_by_label("Выбрать всё").check()
                command("delete")
                right.get_by_text("Список пуст").wait_for()
                assert not (folder/"Работа"/text.name).exists()
                left.get_by_label("Выбрать данные.bin").check()
                page.keyboard.press("F6")
                right.get_by_text("данные.bin",exact=True).wait_for()
                assert not (folder/"данные.bin").exists()
                assert (folder/"Работа"/"данные.bin").read_bytes() == b"\x00\x01"*100000
                left.get_by_label("Выбрать Пример.txt").check()
                command("remember")
                right.locator(".fm-scroll").focus()
                command("paste")
                right.get_by_text(text.name,exact=True).wait_for()
                page.screenshot(path=captures / "both.png")
                right.locator(".fm-scroll").press("F7")
                right.get_by_label("Выбрать Проверка").check()
                page.keyboard.press("F2")
                right.get_by_text("Новое имя",exact=True).wait_for()
                assert (folder/"Работа"/"Новое имя").is_dir()
                left.evaluate("""pane => {
                    const dataTransfer = new DataTransfer()
                    dataTransfer.items.add(new File(['тест'], 'Проба.txt'))
                    dataTransfer.items.add(new File([], 'Пустой.txt'))
                    pane.dispatchEvent(new DragEvent('drop', {bubbles:true, dataTransfer}))
                }""")
                left.get_by_text("Пустой.txt",exact=True).wait_for()
                assert (folder/"Проба.txt").read_bytes() == "тест".encode()
                assert (folder/"Пустой.txt").read_bytes() == b""
                assert not (folder/"Работа"/"Проба.txt").exists()
                left.get_by_label("Поиск в папке").fill("Проба")
                expect(left.locator("tbody tr")).to_have_count(1)
                expect(right.locator("tbody tr")).to_have_count(3)
                left.locator(".fm-scroll").press("ArrowDown")
                page.keyboard.press("Space")
                expect(left.get_by_label("Выбрать Проба.txt")).to_be_checked()
                page.keyboard.press("F3")
                expect(page.locator("#srv-text")).to_have_value("тест")
                expect(page.locator("#srv-text")).not_to_be_editable()
                expect(page.locator('[data-server="save"]')).to_have_count(0)
                page.keyboard.press("Escape")
                page.wait_for_selector("#srv-editor", state="detached")
                left.get_by_label("Поиск в папке").fill("")
                page.locator("#toggle-theme").click()
                page.screenshot(path=captures / "files-dark.png")
                page.locator("#toggle-theme").click()
                # Delay the second HTTP part deterministically. The worker must
                # actually stop consuming bytes, even after this block arrives.
                source = home / "Выгрузка.dt"
                source.write_bytes(bytes(range(256))*32768)
                held = []
                def hold_second(route):
                    if route.request.headers.get("x-offset")==str(2*1024**2):
                        held.append(route)
                    else:
                        route.continue_()
                page.route("**/api/server/upload-part",hold_second)
                for cancel in (False,True):
                    if cancel:
                        source.write_bytes(b"x"*source.stat().st_size)
                    page.locator("#srv-upload").set_input_files(source)
                    job = page.locator('.fm-op-rows article[data-status="running"]').first
                    expect(job.locator(".fm-op-percent")).to_have_text("25%")
                    job.locator("[data-control=toggle]").click()
                    paused = page.locator('.fm-op-rows article[data-status="paused"]')
                    expect(paused.locator(".fm-op-state")).to_have_text("На паузе")
                    held.pop().continue_()
                    if not cancel:
                        page.screenshot(path=captures / "operations.png")
                        page.set_viewport_size({"width":390, "height":780})
                        page.screenshot(path=captures / "operations-mobile.png")
                        assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
                        page.set_viewport_size({"width":1366,"height":780})
                    status=page.request.post(url+"/api/server/operations",headers=headers,data={}).json()["operations"][0]
                    assert status["completed"]==2*1024**2 and status["status"]=="paused"
                    if cancel:
                        paused.locator("[data-control=cancel]").click()
                        page.locator('.fm-op-rows article[data-status="cancelled"]').wait_for()
                    else:
                        paused.locator("[data-control=toggle]").click()
                        left.get_by_text(source.name,exact=True).wait_for()
                    assert (folder/source.name).read_bytes()==bytes(range(256))*32768
                    assert not list(folder.glob(".dispatcher-*"))
                page.unroute("**/api/server/upload-part",hold_second)
                page.wait_for_selector("#server-tools:not([aria-busy])")
                click("terminal")
                expect(page.locator("#srv-key")).to_have_count(0)
                for shell in ("cmd","powershell"):
                    page.select_option("#srv-shell",shell)
                    click("term-start")
                    screen=page.locator("#srv-console .xterm-rows")
                    expect(screen).to_contain_text("Windows" if shell=="cmd" else "PS ")
                    expect(page.locator("#srv-console textarea")).to_be_focused()
                    page.keyboard.type("echo ")
                    page.keyboard.insert_text("Привет")
                    page.keyboard.press("Enter")
                    expect(screen).to_contain_text(re.compile("Привет.*Привет",re.S))
                    page.screenshot(path=captures / (shell+".png"))
                    if shell=="cmd":
                        click("list")
                        left.locator("tbody").wait_for()
                        click("terminal")
                        expect(screen).to_contain_text("Привет")
                        far=Path(os.environ["ProgramFiles"])/"Far Manager"/"Far.exe"
                        if far.is_file():
                            # Separate settings, no plugins, both panels inside the fixture.
                            right_dir=folder/"far-right"
                            right_dir.mkdir()
                            (right_dir/"only.txt").write_text("TEST-TERMINAL-FAR",encoding="ascii")
                            page.keyboard.insert_text(f'"{far}" /p /s .\\far-profile /w . far-right')
                            page.keyboard.press("Enter")
                            expect(screen).to_contain_text("only.txt")
                            page.screenshot(path=captures / "far.png")
                            page.keyboard.press("Tab")
                            page.keyboard.press("ArrowDown")
                            page.keyboard.press("F3")
                            expect(screen).to_contain_text("TEST-TERMINAL-FAR")
                            page.keyboard.press("Escape")
                            expect(screen).not_to_contain_text("TEST-TERMINAL-FAR")
                            page.keyboard.press("F5")
                            expect(screen).to_contain_text(re.compile("Copy only.txt|Копировать only.txt"))
                            page.keyboard.press("Escape")
                            initial=screen.locator(":scope > div").count()
                            with page.expect_response("**/api/server/terminal-resize") as resize:
                                click("term-expand")
                            assert resize.value.ok and screen.locator(":scope > div").count()>initial
                            expect(screen).to_contain_text("only.txt")
                            page.locator('[data-key="F10"]').click()
                            expect(screen).to_contain_text(re.compile("quit Far|выйти из Far",re.I))
                            page.keyboard.press("Enter")
                            expect(screen).to_contain_text("Far Manager, version")
                            expect(screen).not_to_contain_text("only.txt")
                            click("term-expand")
                        page.keyboard.type("exit 7")
                        page.keyboard.press("Enter")
                        expect(page.locator(".srv-term-status")).to_contain_text("Код выхода 7")
                        continue
                    page.set_viewport_size({"width":390,"height":780})
                    page.screenshot(path=captures / "terminal-mobile.png")
                    assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
                    page.set_viewport_size({"width":1366,"height":780})
                    click("term-stop")
                    page.wait_for_selector('[data-server="term-start"]')
                for tab in ("processes","services"):
                    click(tab)
                    page.wait_for_selector("#srv-results tbody")
                    table=page.locator("#srv-results table")
                    assert table.evaluate("""t => {
                      const rows=Array.from(t.tBodies[0].rows)
                      return rows.some(row=>row.offsetHeight<=36) &&
                        rows.every(row=>Array.from(row.querySelectorAll("button")).every(
                          button=>button.offsetHeight<=30 && button.scrollWidth<=button.clientWidth+1))
                    }"""), tab
                    page.screenshot(path=captures / (tab+".png"))
                    page.set_viewport_size({"width":390,"height":780})
                    page.screenshot(path=captures / (tab+"-mobile.png"))
                    for width in (390,320):
                        page.set_viewport_size({"width":width,"height":780})
                        assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
                        assert table.evaluate("""t => Array.from(t.tBodies[0].rows).some(
                          row=>row.offsetHeight<=125)"""), tab
                    page.set_viewport_size({"width":1366,"height":780})
                page.locator("#toggle-theme").click()
                page.screenshot(path=captures / "dark.png")
                with page.expect_response("**/api/server/logout") as logout:
                    click("logout")
                assert logout.value.ok
                left.locator("tbody").wait_for()
                expect(page.locator("#srv-key")).to_have_count(0)
                click("services")
                page.wait_for_selector("#srv-results tbody")
                click("list")
                left.locator("tbody").wait_for()
                assert not errors, errors
            except Exception:
                print(errors, page.locator("#srv-message").all_text_contents(),page.locator("#srv-problem").all_text_contents())
                page.screenshot(path=captures / "error.png")
                raise
            finally:
                browser.close()
    finally:
        proc.terminate()
        proc.wait(timeout=10)


if __name__ == "__main__":
    with tempfile.TemporaryDirectory() as directory:
        captures=Path(tempfile.mkdtemp(prefix="dispatcher-server-ui-"))
        print(captures,flush=True)
        verify(Path(directory),captures)
