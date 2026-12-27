"""Chromium checks for local packages using a temporary catalog and profile."""
from pathlib import Path
import re
import tempfile
from unittest.mock import patch

import test_nodes
import test_panel_login


def verify(root, server, page):
    from playwright.sync_api import expect

    url = f"http://127.0.0.1:{server.server_port}"
    test_panel_login.sign_in(page, url)
    page.goto(url + "/#packages")
    expect(page.get_by_text("Пакетов пока нет", exact=True)).to_be_visible()
    product = page.get_by_role("combobox", name="Конфигурация", exact=True)
    grouped = page.get_by_role("checkbox", name="Группировать по конфигурации")
    accounting = page.get_by_role("button", name=re.compile("^БухгалтерияПредприятия"))
    versions = page.locator('.package-table td[data-label="Версия"]')
    expect(product).to_have_count(0)

    for folder, name, version in [
        ("A", "БухгалтерияПредприятия", "3.0.9.1"),
        ("B", "ЗарплатаИУправлениеПерсоналом", "3.1.1"),
        ("C", "бухгалтерияпредприятия", "3.0.10.1"),
    ]:
        release = root / folder
        release.mkdir()
        (release / "1cv8.mft").write_text(f"Name={name}\nVersion={version}", encoding="utf-8")
        package = release / "1cv8.cfu"
        package.write_bytes(b"fixture")
        server.desk.post("/api/packages", dict(path=str(package)))
    manual = root / "manual.cf"
    manual.write_bytes(b"fixture")
    server.desk.post("/api/packages", dict(path=str(manual)))
    page.reload()
    expect(grouped).to_be_checked()
    expect(product.locator("option")).to_have_text([
        "Все конфигурации", "БухгалтерияПредприятия", "ЗарплатаИУправлениеПерсоналом", "Без конфигурации",
    ])
    expect(accounting.locator(".count")).to_have_text("2")
    expect(versions).to_have_text(["3.0.10.1", "3.0.9.1", "3.1.1", "—"])
    accounting.press("Enter")
    expect(accounting).to_have_attribute("aria-expanded", "false")
    expect(accounting).to_be_focused()
    expect(versions).to_have_text(["3.1.1", "—"])
    product.focus()
    product.select_option(label="БухгалтерияПредприятия")
    expect(versions).to_have_text(["3.0.10.1", "3.0.9.1"])
    expect(product).to_be_focused()
    expect(page.locator(".panelhead .count")).to_have_text("2 из 4")
    grouped.uncheck()
    expect(page.get_by_role("columnheader", name="Конфигурация")).to_be_visible()
    page.reload()
    expect(grouped).not_to_be_checked()
    expect(versions).to_have_text(["3.0.9.1", "3.0.10.1"])
    product.select_option(label="Без конфигурации")
    expect(page.locator('.package-table td[data-label="Файл"] strong')).to_have_text(["manual.cf"])
    page.set_viewport_size(dict(width=320, height=800))
    grouped.check()
    product.select_option(label="Все конфигурации")
    expect(accounting).to_be_visible()
    assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
    product.select_option(label="ЗарплатаИУправлениеПерсоналом")
    expect(versions).to_have_text(["3.1.1"])

    # Checking files still covers the full catalog, including hidden configurations.
    (root / "B" / "1cv8.cfu").unlink()
    manual.unlink()
    with page.expect_response("**/api/packages/check") as response:
        page.get_by_role("button", name="Проверить наличие").click()
    assert response.value.json()["removed"] == 2
    expect(product.locator("option:checked")).to_have_text("Все конфигурации")
    expect(versions).to_have_text(["3.0.10.1", "3.0.9.1"])
    expect(page).to_have_url(url + "/#packages")


if __name__ == "__main__":
    from playwright.sync_api import sync_playwright

    with tempfile.TemporaryDirectory() as temp, sync_playwright() as pw:
        root = Path(temp)
        lab = test_nodes.NodeTests()
        try:
            with patch("engine.template_root", return_value=str(root / "templates")):
                server = lab.start(root / "panel")
            browser = pw.chromium.launch(headless=True, args=["--no-proxy-server"])
            page = browser.new_page()
            errors = []
            page.on("pageerror", lambda error: errors.append(str(error)))
            verify(root, server, page)
            browser.close()
            assert not errors, errors
            print("PASS Chromium: package grouping, filtering and availability")
        finally:
            lab.doCleanups()
