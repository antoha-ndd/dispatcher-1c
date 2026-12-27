"""Run directly with Playwright. Only the temporary profile is modified."""
from pathlib import Path
import sys
import tempfile

from playwright.sync_api import expect, sync_playwright

import test_nodes
import test_panel_login


def gallery(page, url):
    page.goto(url + "/#settings/appearance")
    expect(page.locator(".theme-card.active")).to_have_count(1)


def selected(page, key):
    expect(page.locator("html")).to_have_attribute("data-theme-id", key)
    expect(page.locator(".theme-card.active")).to_have_attribute("data-theme-card", key)
    expect(page.locator("#active-theme-title")).to_have_text(page.inner_text(".theme-card.active h2"))
    assert page.evaluate("""() => document.querySelector('meta[name=theme-color]').content ===
        getComputedStyle(document.documentElement).getPropertyValue('--canvas').trim()""")


def keyboard_and_editor(page, other, shots):
    for key in ("petrol", "sapphire", "graphite", "night"):
        button = page.locator(f'[data-theme-card="{key}"] .theme-card-main')
        button.focus()
        page.keyboard.press("Shift+Tab")
        page.keyboard.press("Tab")
        expect(button).to_be_focused()
        page.keyboard.press("Enter")
        selected(page, key)
        selected(other, key)
        assert button.evaluate("""el => el.matches(':focus-visible') &&
            getComputedStyle(el).outlineStyle === 'solid' && parseInt(getComputedStyle(el).outlineOffset) < 0""")
        if shots and key == "sapphire":
            page.keyboard.press("Tab")
            page.screenshot(path=shots / "focus.png")
    page.click("[data-theme-card=sapphire] button")
    page.click("#toggle-theme")
    selected(page, "night")
    page.click("#toggle-theme")
    selected(page, "sapphire")
    page.locator("[data-cmd=theme-create]").first.click()
    form = page.locator("#theme-editor")
    for choice in ("[data-editor-accent=mint]", "[data-editor-base=night]"):
        form.locator(choice).click()
        with page.expect_event("dialog") as prompt:
            page.once("dialog", lambda dialog: dialog.dismiss())
            page.keyboard.press("Escape")
        assert "потерять" in prompt.value.message
        expect(form).to_be_visible()
    form.locator("[name=name]").fill("Вечер")
    form.locator("[name=description]").fill("Я" * 120)
    other.click("[data-theme-card=graphite] button")
    selected(page, "graphite")
    expect(form.locator("[name=name]")).to_have_value("Вечер")
    form.locator("[type=submit]").click()
    expect(form).to_be_hidden()
    key = page.locator(".theme-card.active").get_attribute("data-theme-card")
    assert key.startswith("custom-")
    selected(other, key)
    page.click("#toggle-theme")
    page.reload()
    selected(page, "sapphire")
    page.click("#toggle-theme")
    selected(page, key)
    for width in (1440, 390, 320):
        page.set_viewport_size(dict(width=width, height=844))
        assert page.evaluate("""() => document.documentElement.scrollWidth <= innerWidth &&
            [...document.querySelectorAll('.theme-card.active p,.active-theme-panel > p')]
            .every(el => el.scrollWidth <= el.clientWidth)""")
        if shots and width == 390:
            page.screenshot(path=shots / "mobile.png", full_page=True)
    page.set_viewport_size(dict(width=1440, height=900))
    other.locator(".theme-card.active [data-cmd=theme-edit]").click()
    other.fill("#theme-editor [name=name]", "Черновик")
    page.once("dialog", lambda dialog: dialog.accept())
    page.click(".theme-card.active [data-cmd=theme-delete]")
    selected(other, "petrol")
    expect(other.locator(".theme-card")).to_have_count(4)
    other.click("#theme-editor [type=submit]")
    expect(other.locator("[data-editor-error]")).to_contain_text("другой вкладке")
    expect(other.locator("#theme-editor [name=name]")).to_have_value("Черновик")
    other.once("dialog", lambda dialog: dialog.accept())
    other.keyboard.press("Escape")
    expect(other.locator("#theme-editor")).to_be_hidden()
    if shots:
        page.reload()
        selected(page, "petrol")
        page.evaluate("window.scrollTo(0,0)")
        page.screenshot(path=shots / "themes.png", full_page=True)
    print("PASS keyboard focus, browser color, editor, switching, synchronization, mobile layout")


def storage_errors(page):
    page.evaluate("""() => localStorage.setItem('dispatcher-custom-themes',
        JSON.stringify(Array.from({length:50},(_,i)=>({id:'custom-'+i, name:'Тема '+i,
        base:'petrol',accent:'amber'}))))""")
    page.reload()
    expect(page.locator(".theme-card")).to_have_count(54)
    page.locator("[data-cmd=theme-create]").first.click()
    form = page.locator("#theme-editor")
    form.locator("[name=name]").fill("Лишняя")
    form.locator("[type=submit]").click()
    expect(form.locator("[data-editor-error]")).to_contain_text("до 50")
    page.once("dialog", lambda dialog: dialog.accept())
    page.keyboard.press("Escape")
    page.click("[data-theme-card=custom-0] [data-cmd=theme-edit]")
    form.locator("[name=name]").fill("Новая")
    form.locator("[type=submit]").click()
    page.reload()
    expect(page.locator("#active-theme-title")).to_have_text("Новая")
    page.evaluate("""() => {Storage.prototype.setItem = () => { throw new DOMException('full','QuotaExceededError') }}""")
    page.click(".theme-card.active [data-cmd=theme-edit]")
    form.locator("[name=name]").fill("Несохранённая")
    form.locator("[type=submit]").click()
    expect(form.locator("[data-editor-error]")).to_contain_text("Не удалось сохранить")
    expect(form.locator("[name=name]")).to_have_value("Несохранённая")
    page.once("dialog", lambda dialog: dialog.accept())
    page.keyboard.press("Escape")
    page.once("dialog", lambda dialog: dialog.accept())
    page.click(".theme-card.active [data-cmd=theme-delete]")
    expect(page.locator("#notice")).to_contain_text("Не удалось удалить")
    page.click("#toggle-theme")
    expect(page.locator("#notice")).to_contain_text("только в этой вкладке")
    page.reload()
    expect(page.locator("#active-theme-title")).to_have_text("Новая")
    expect(page.locator(".theme-card")).to_have_count(54)
    print("PASS storage limit, editing at limit, failed save, removal and temporary activation")


def roles(page, other, url, dt):
    page.goto(url + "/#users")
    expect(page.locator("#account-list [data-account=user]").first).to_be_visible()
    page.click('[data-account=user][data-key=""]')
    page.fill("#modal [name=login]", "Несохранённая запись")
    prompts = []
    def reject_prompt(dialog):
        prompts.append(dialog.type)
        dialog.dismiss()
    page.on("dialog", reject_prompt)
    other.click("#session-exit")
    expect(page.locator("#login")).to_be_visible()
    expect(page.locator("#account-list")).to_have_count(0)
    assert not prompts, prompts
    page.remove_listener("dialog", reject_prompt)
    other.fill("#login [name=login]", "viewer")
    other.fill("#login [name=password]", test_panel_login.PASSWORD)
    other.click("#login button")
    for tab in (page, other):
        expect(tab.locator("#session-exit")).to_contain_text("viewer")
        expect(tab.locator("#account-list")).to_have_count(0)
        tab.click("#manage-themes")
        expect(tab.locator("#content h1")).to_have_text("Цветовые схемы")
        expect(tab.locator("#theme-gallery-title")).to_be_visible()
        expect(tab.locator(".settings-directory")).to_have_count(0)
        expect(tab.locator("#settings-parent")).to_be_hidden()
    assert page.request.get(url + "/api/users").status == 403
    # Change the cookie directly. The periodic identity check must also catch
    # changes that did not generate any localStorage events.
    assert other.request.post(url + "/api/auth/login",
                              data=dict(login="operator", password=test_panel_login.PASSWORD)).ok
    expect(page.locator("#session-exit")).to_contain_text("operator", timeout=10000)
    expect(page.locator("#theme-gallery-title")).to_be_visible()
    page.goto(url + "/#bases")
    page.locator("[data-registry-base] [popovertarget]").first.click()
    page.locator("[data-cmd=copies]").first.click()
    page.click("[data-cmd=import-backup]")
    page.click("[data-form=import-backup] [data-pick=dt]")
    expect(page.locator("[data-picker-up]")).to_be_disabled()
    page.locator("[data-picker-entry]", has_text=dt.name).click()
    expect(page.locator("[data-form=import-backup] [name=path]")).to_have_value(str(dt))
    print("PASS account change, restricted menus and operator DT picker")


def run(shots=None):
    if shots:
        shots.mkdir(exist_ok=True, parents=True)
    with tempfile.TemporaryDirectory() as tmp, sync_playwright() as pw:
        lab = test_nodes.NodeTests()
        try:
            server = lab.start(Path(tmp) / "panel")
            url = f"http://127.0.0.1:{server.server_port}"
            auth = server.desk.accounts
            admin = auth.authenticate(test_panel_login.LOGIN, test_panel_login.PASSWORD)
            for role in ("viewer", "operator"):
                auth.admin(admin, "user", dict(login=role, role=role, password=test_panel_login.PASSWORD))
            server.desk.post("/api/bases", dict(kind="file", name="Учебная", connection=str(Path(tmp)/"test")))
            dt = server.desk.backup_directory() / "Тест.DT"
            dt.parent.mkdir(exist_ok=True, parents=True)
            dt.touch()
            browser = pw.chromium.launch(headless=True, args=["--no-proxy-server"])
            context = browser.new_context(viewport=dict(width=1440, height=900))
            context.set_default_timeout(8000)
            errors = []
            context.on("page", lambda tab: tab.on("pageerror", lambda error: errors.append(error.stack or str(error))))
            page, other = context.new_page(), context.new_page()
            test_panel_login.sign_in(page, url)
            gallery(page, url)
            gallery(other, url)
            keyboard_and_editor(page, other, shots)
            storage_errors(page)
            roles(page, other, url, dt)
            browser.close()
            assert not errors, errors
        finally:
            lab.doCleanups()


if __name__ == "__main__":
    run(Path(sys.argv[1]) if len(sys.argv) > 1 else None)
