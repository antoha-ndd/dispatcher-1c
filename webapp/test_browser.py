"""Explicit Chromium acceptance run. Requires Python Playwright and its Chromium installation."""
import json
from pathlib import Path
import socket
import subprocess
import sys
import tempfile
import time
import urllib.request

from app import Desk, now, uid


def verify(root):
    from playwright.sync_api import expect, sync_playwright
    data=root/"profile"
    desk=Desk(data)
    for name in ("Учебная А","Учебная Б","Учебная В"):
        desk.post("/api/bases",dict(kind="file",name=name,connection=str(root/name)))
    desk.post("/api/bases",dict(kind="web",name="Веб-публикация",connection="https://example.test/1c/"))
    server_profile=desk.post("/api/servers",dict(name="Тестовый кластер",host="cluster.example"))["id"]
    base_ids={base["name"]:base["id"] for base in desk.state()["bases"]}
    base=base_ids["Учебная А"]
    with desk.db() as db:
        db.execute("INSERT INTO jobs VALUES(?,?,?,?,?,?,?,?,?)",
                   (uid(),base_ids["Учебная Б"],"Учебная Б","check","success",now(),now(),"Другая база","{}"))
        db.executemany("INSERT INTO jobs VALUES(?,?,?,?,?,?,?,?,?)",[
            (uid(),base,"Учебная А","check","success",now(),now(),f"Архивная строка {i}","{}") for i in range(305)])
    dt=root/"Внешняя копия.dt"
    dt.write_bytes(b"1CIBDmp" + b"\x00"*16)
    desk.post("/api/backups/import",dict(base_id=base,path=str(dt)))
    package=root/("ОбновлениеКонфигурации"*4+".cfu")
    package.write_bytes(b"fixture")
    desk.post("/api/packages",dict(path=str(package)))
    job_id=desk.state()["jobs"][0]["id"]
    with socket.socket() as sock:
        sock.bind(("127.0.0.1",0))
        port=sock.getsockname()[1]
    url=f"http://127.0.0.1:{port}"
    proc=subprocess.Popen([sys.executable,"-B",Path(__file__).with_name("app.py"),"--port",str(port),"--data",str(data)],
                          stdout=subprocess.DEVNULL,creationflags=subprocess.CREATE_NO_WINDOW)
    try:
        for _ in range(100):
            try:
                with urllib.request.urlopen(url+"/api/health",timeout=1):
                    break
            except OSError:
                time.sleep(.1)
        with sync_playwright() as pw:
            browser=pw.chromium.launch(headless=True,args=["--no-proxy-server"])
            page=browser.new_page()
            errors=[]
            page.on("pageerror",lambda error:errors.append(str(error)))

            def fits(width):
                page.set_viewport_size(dict(width=width,height=850))
                overflowing=page.evaluate("""() => {
                    if (document.documentElement.scrollWidth > innerWidth) return ["page"]
                    return [...document.querySelectorAll('main .tablewrap, main td, main .rowtools')]
                        .filter(el => el.scrollWidth > el.clientWidth + 1)
                        .map(el => el.textContent.trim().slice(0, 60))
                }""")
                assert not overflowing,(page.url,width,overflowing)

            page.goto(url+"/#jobs")
            dialog=page.get_by_role("dialog")
            page.locator("tr[data-report-id]").first.get_by_role("cell",name="Учебная А",exact=True).click()
            dialog.get_by_role("heading",name="Этапы выполнения").wait_for()
            text_log=dialog.locator("#report-log-output")
            text_log.wait_for(timeout=1800)
            assert "[НАЧАЛО]" in text_log.text_content() and "[ГОТОВО]" in text_log.text_content()
            text_log.evaluate("node => node.dataset.original = 'true'")
            desk.log(data/"jobs"/job_id,"Новая строка из фонового процесса")
            expect(text_log).to_contain_text("Новая строка из фонового процесса",timeout=1800)
            assert text_log.get_attribute("data-original")=="true"
            desk.log(data/"jobs"/job_id,"\n".join(f"Строка журнала {index}" for index in range(1,81)))
            expect(text_log).to_contain_text("Строка журнала 80",timeout=1800)
            assert text_log.evaluate("node => node.scrollHeight - node.clientHeight - node.scrollTop < 2")
            text_log.evaluate("node => node.scrollTop = 0")
            desk.log(data/"jobs"/job_id,"Запись во время чтения начала журнала")
            expect(text_log).to_contain_text("Запись во время чтения начала журнала",timeout=1800)
            assert text_log.evaluate("node => node.scrollTop") == 0
            assert dialog.get_by_text("SHA-256 входного файла",exact=True).is_visible()
            assert dialog.get_by_text("DT · 23 байт",exact=True).is_visible()
            page.set_viewport_size(dict(width=390,height=844))
            assert dialog.evaluate("element => element.scrollWidth <= element.clientWidth")
            page.set_viewport_size(dict(width=1280,height=800))
            dialog.get_by_text("Экспорт отчёта",exact=True).click()
            with page.expect_popup() as popup:
                dialog.get_by_role("link",name="HTML-отчёт").click()
            html_report=popup.value
            html_report.get_by_role("heading",name="Этапы выполнения").wait_for()
            html_report.close()
            with page.expect_download() as downloaded:
                dialog.get_by_role("link",name="JSON-отчёт").click()
            data_report=json.loads(downloaded.value.path().read_text(encoding="utf-8"))
            assert data_report["timing"]["duration_seconds"] >= 0 and len(data_report["steps"]) == 2
            dialog.get_by_role("button",name="Закрыть").click()
            page.get_by_role("button",name="Раньше").click()
            page.get_by_role("button",name="Новее").wait_for()
            assert page.locator("#content tbody tr").count()==7
            page.get_by_role("button",name="Открыть отчёт").first.click()
            dialog.get_by_text("Архивная строка 5",exact=True).wait_for()
            dialog.get_by_role("button",name="Закрыть").click()
            page.get_by_role("button",name="Новее").click()
            fits(320)
            page.set_viewport_size(dict(width=1280,height=800))
            page.goto(url+"/#bases")
            select_all=page.get_by_role("checkbox",name="Отметить все доступные базы в текущем списке")
            page.get_by_role("columnheader",name="Конфигурация",exact=True).wait_for()
            page.get_by_role("columnheader",name="Версия",exact=True).wait_for()
            for label in ("Последняя копия","Последняя операция","Последний отчёт"):
                assert page.get_by_role("columnheader",name=label,exact=True).count()==0
            desk.remember_configuration(base,dict(Name="УчебнаяКонфигурация",Version="3.0.1.2"))
            base_row=page.get_by_role("row").filter(has_text="Учебная А")
            base_row.get_by_role("cell",name="УчебнаяКонфигурация",exact=True).wait_for(timeout=15000)
            assert base_row.get_by_role("cell",name="3.0.1.2",exact=True).is_visible()
            assert page.locator("#nav a").count()==4
            assert page.get_by_role("button",name="Архивировать выбранные",exact=True).count()==0
            archive_button=base_row.get_by_role("button",name="Архивировать",exact=True)
            assert archive_button.is_visible()
            assert archive_button.get_attribute("title")=="Архивировать"
            assert not archive_button.text_content().strip()
            for label in ("Открыть","Копии","Настройки"):
                assert base_row.get_by_role("button",name=label,exact=True).count()==0
            for width in (320,390,768,930,931,1024,1440):
                fits(width)
            page.set_viewport_size(dict(width=320,height=850))
            menu_button=base_row.get_by_role("button",name="Действия базы «Учебная А»")
            menu=base_row.get_by_role("group",name="Действия базы «Учебная А»")
            menu_button.click()
            menu.wait_for()
            assert not dialog.is_visible()
            assert menu.evaluate("(el) => el.getBoundingClientRect().right <= innerWidth")
            page.keyboard.press("Escape")
            menu.wait_for(state="hidden")
            menu_button.click()
            menu.get_by_role("button",name="Копии",exact=True).click()
            assert dialog.get_by_label("Куда восстановить").input_value()=="new"
            assert dialog.get_by_label("Новая папка").is_visible()
            assert dialog.get_by_role("button",name="Подключить файл DT").is_visible()
            dialog.get_by_label("Куда восстановить").select_option("existing")
            assert not dialog.get_by_label("Новая папка").is_visible()
            dialog.get_by_role("button",name="Закрыть").click()
            menu_button.click()
            menu.get_by_role("button",name="Настройки",exact=True).click()
            assert dialog.get_by_role("button",name="Изменить карточку",exact=True).is_visible()
            assert dialog.get_by_role("button",name="Обновить из файла",exact=True).is_visible()
            dialog.get_by_role("button",name="Закрыть").click()
            page.set_viewport_size(dict(width=1280,height=800))
            menu_button.click()
            menu.get_by_role("link",name="Отчёты",exact=True).click()
            page.get_by_role("heading",name="История запусков · Учебная А").wait_for()
            page.get_by_role("button",name="Раньше").click()
            page.get_by_role("button",name="Новее").wait_for()
            assert page.locator("#content tbody tr").count()==6
            assert page.get_by_role("cell",name="Учебная Б",exact=True).count()==0
            page.get_by_role("link",name="Все операции").click()
            page.get_by_role("heading",name="История запусков",exact=True).wait_for()
            page.goto(url+"/#bases")

            preview_id="a"*32
            submitted=[]
            def preview_request(route):
                body=route.request.post_data_json
                submitted.append(body)
                route.fulfill(json={"id":preview_id})
            page.route("**/api/jobs",preview_request)
            page.route(f"**/api/jobs/{preview_id}?view=status",lambda route:route.fulfill(json={
                "job":{"id":preview_id,"base_id":base,"base_name":"Учебная А","status":"success"},
                "facts":{"update_preview":{"current":"3.0.121.2","route":["3.0.122.1"],"target":"3.0.122.1",
                    "source":"Локальный пакет","platform":"8.3.27.2074","requirements":[],"bsp":False}},
            }))
            base_row.get_by_role("button",name="Обновить",exact=True).click()
            page.locator("#notice").get_by_text("Обновление поставлено в очередь.",exact=False).wait_for()
            assert submitted==[{"base_id":base,"action":"update_latest","confirm":True}]
            assert not dialog.is_visible()
            submitted.clear()
            selected=page.get_by_role("checkbox",name="Отметить базу «Учебная А»")
            selected.check()
            page.get_by_role("button",name="Обновить выбранные",exact=True).click()
            dialog.get_by_text("3.0.121.2 → 3.0.122.1",exact=True).wait_for()
            assert not dialog.locator("form").evaluate("(form) => form.checkValidity()")
            dialog.locator('[name="confirm"]').check()
            dialog.get_by_role("button",name="Обновить",exact=True).click()
            dialog.wait_for(state="hidden")
            assert submitted==[
                {"base_id":base,"action":"plan_update","prepare":True},
                {"base_id":base,"preview_id":preview_id,"action":"update_latest","confirm":True},
            ]
            selected.uncheck()
            page.unroute("**/api/jobs")
            assert page.get_by_role("checkbox",name="Отметить базу «Веб-публикация»").is_disabled()
            page.get_by_role("checkbox",name="Отметить базу «Учебная Б»").check()
            assert select_all.evaluate("(input) => input.indeterminate")
            search=page.get_by_role("searchbox",name="Найти базу")
            search.fill("Учебная А")
            select_all.check()
            assert page.get_by_text("Отмечено баз: 2",exact=True).is_visible()
            select_all.uncheck()
            assert page.get_by_text("Отмечено баз: 1",exact=True).is_visible()
            select_all.check()
            search.fill("Учебная В")
            assert not page.get_by_role("checkbox",name="Отметить базу «Учебная В»").is_checked()
            page.get_by_role("button",name="Архивировать выбранные",exact=True).click()
            assert dialog.get_by_text("Отмеченные базы (2)",exact=True).is_visible()
            assert dialog.get_by_text("Учебная А",exact=False).count()==1
            assert dialog.get_by_text("Учебная Б",exact=False).count()==1
            assert dialog.get_by_text("Учебная В",exact=False).count()==0
            with page.expect_response(lambda r:r.url.endswith("/api/jobs/batch")) as response:
                dialog.get_by_role("button",name="Поставить в очередь").click()
            assert response.value.request.post_data_json=={
                "action":"backup","base_ids":[base_ids["Учебная А"],base_ids["Учебная Б"]]
            }
            assert len(response.value.json()["ids"])==2
            dialog.wait_for(state="hidden")
            search.fill("")
            assert page.get_by_role("checkbox",name="Отметить базу «Учебная А»").is_checked()
            assert page.get_by_role("checkbox",name="Отметить базу «Учебная Б»").is_checked()
            page.get_by_role("button",name="Снять отметки").click()
            assert page.get_by_role("button",name="Архивировать выбранные",exact=True).count()==0
            assert not select_all.evaluate("(input) => input.indeterminate")
            page.goto(url+"/#schedules")
            page.get_by_role("button",name="Добавить расписание").click()
            assert dialog.get_by_label("Операция").input_value()=="backup"
            dialog.get_by_role("checkbox",name="Учебная А").check()
            with page.expect_response(lambda r:r.url.endswith("/api/group-schedules")) as response:
                dialog.get_by_role("button",name="Сохранить расписание").click()
            assert response.value.ok
            dialog.wait_for(state="hidden")
            with page.expect_response(lambda r:r.url.endswith("/api/group-schedules/toggle")) as response:
                page.get_by_role("button",name="Приостановить").click()
            assert response.value.ok
            page.get_by_text("На паузе",exact=True).wait_for()
            page.get_by_role("button",name="Изменить расписание").click()
            dialog.get_by_label("Время").fill("04:00")
            with page.expect_response(lambda r:r.url.endswith("/api/group-schedules/edit")) as response:
                dialog.get_by_role("button",name="Сохранить расписание").click()
            assert response.value.ok
            dialog.wait_for(state="hidden")
            page.get_by_text("Каждый день · 04:00",exact=True).wait_for()
            fits(320)

            page.goto(url+"/#packages")
            page.get_by_text(package.name,exact=True).wait_for()
            fits(320)
            fits(931)
            page.set_viewport_size(dict(width=1280,height=800))

            page.goto(url+"/#settings")
            page.locator('input[name="retain_count"]').fill("3")
            page.get_by_role("tab",name="Источники и хранение",exact=True).click()
            assert page.locator('input[name="retain_weeks"]').count()==0
            page.locator('input[name="retain_months"]').fill("8")
            with page.expect_response(lambda r:r.url.endswith("/api/settings")) as response:
                page.get_by_role("button",name="Сохранить настройки").click()
            assert response.value.ok
            page.locator("#notice").get_by_text("Настройки сохранены.",exact=True).wait_for()
            with urllib.request.urlopen(url+"/api/state") as result:
                settings=json.load(result)
            assert settings["retain_count"]==3 and settings["retain_months"]==8
            settings_nav=page.get_by_role("navigation",name="Разделы настроек")
            update_tab=settings_nav.get_by_role("link",name="Настройки обновления")
            update_tab.click()
            page.get_by_role("heading",name="Настройки обновления",exact=True).wait_for()
            assert update_tab.get_attribute("aria-current")=="page"
            assert not dialog.is_visible()
            global_policy=page.locator('main form[data-form="update-policy"][data-scope="global"]')
            assert global_policy.locator('[data-up-key="package_priority"]').count()==1
            assert global_policy.locator('[data-up-key="min_age"]').count()==0
            steps=page.locator('[data-up-key="max_steps"] input')
            page.get_by_role("searchbox",name="Найти параметр").fill("максимум релизов")
            steps.fill("5")
            global_policy.get_by_role("link",name="Отмена").click()
            page.get_by_role("tab",name="Копии и запуск").wait_for()
            update_tab.click()
            page.get_by_role("searchbox",name="Найти параметр").fill("максимум релизов")
            assert steps.input_value()==str(settings["update_defaults"]["max_steps"])
            steps.fill("6")
            with page.expect_response(lambda r:r.url.endswith("/api/update/policy")) as response:
                global_policy.get_by_role("button",name="Сохранить",exact=True).click()
            assert response.value.ok
            assert response.value.request.post_data_json=={
                "scope":"global","owner":"","values":{"max_steps":6}
            }
            page.locator("#notice").get_by_text("Настройки обновления сохранены.",exact=True).wait_for()
            page.reload()
            page.get_by_role("searchbox",name="Найти параметр").fill("максимум релизов")
            assert steps.input_value()=="6"
            assert not dialog.is_visible()
            assert settings_nav.get_by_role("link",name="Групповые настройки").count()==0
            desk.post("/api/update/policy",dict(scope="group",owner="Сохранённая группа",values={"max_steps":7}))
            page.reload()
            settings_nav.get_by_role("link",name="Групповые настройки").click()
            page.get_by_text("Параметры обновления · Сохранённая группа",exact=True).wait_for()
            page.get_by_role("tab",name="Маршрут",exact=True).click()
            assert steps.input_value()=="7"
            page.get_by_role("tab",name="Источники",exact=True).click()
            source=page.locator('[data-up-key="source_dirs"]')
            source.get_by_role("button",name="Выбрать каталог").click()
            picker=page.get_by_role("dialog",name="Выбрать каталог")
            picker.get_by_role("textbox",name="Путь к каталогу").fill(str(root))
            picker.get_by_role("button",name="Перейти").click()
            picker.get_by_role("button",name="Выбрать этот каталог").click()
            assert source.locator("textarea").input_value()==str(root)
            page.get_by_role("tab",name="Маршрут",exact=True).click()
            assert steps.input_value()=="7"
            assert page.get_by_role("tab",name="События",exact=True).count()==0

            page.set_viewport_size(dict(width=390,height=844))
            assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
            settings_nav.get_by_role("link",name="Серверы 1С").click()
            page.route("**/api/servers/check",lambda route:route.fulfill(json={"checks":[
                {"method":"Агент 1С (COM)","ok":True,"message":"Доступ подтверждён."},
            ]}))
            page.get_by_role("button",name="Добавить сервер").click()
            assert dialog.locator("fieldset").count()==0
            dialog.get_by_label("Узел кластера").fill("draft.example")
            with page.expect_response(lambda r:r.url.endswith("/api/servers/check")) as response:
                dialog.get_by_role("button",name="Проверить подключение",exact=True).click()
            payload=response.value.request.post_data_json
            assert payload["id"]=="" and payload["settings"]["host"]=="draft.example"
            dialog.get_by_text("Доступ подтверждён.",exact=True).wait_for()
            assert dialog.get_by_label("Узел кластера").input_value()=="draft.example"
            dialog.get_by_role("button",name="Закрыть").click()
            with page.expect_response(lambda r:r.url.endswith("/api/servers/check")) as response:
                page.get_by_role("button",name="Проверить подключение",exact=True).click()
            assert response.value.request.post_data_json=={"id":server_profile}
            dialog.get_by_text("Доступ подтверждён.",exact=True).wait_for()
            dialog.get_by_role("button",name="Закрыть").click()
            settings_nav.get_by_role("link",name="Подключения к СУБД").click()
            page.get_by_role("button",name="Добавить подключение").click()
            page.route("**/api/sql-profiles/check",lambda route:route.fulfill(json={"checks":[
                {"method":"СУБД","ok":False,"message":"Сервер отклонил подключение."},
            ]}))
            dialog.get_by_label("Сервер СУБД").fill("db.example")
            dialog.locator('select[name="kind"]').select_option("mssql")
            certificate=dialog.locator('input[name="trust_server_certificate"]')
            assert not certificate.is_checked()
            certificate.check()
            with page.expect_response(lambda r:r.url.endswith("/api/sql-profiles/check")) as checked:
                dialog.get_by_role("button",name="Проверить подключение",exact=True).click()
            sent=checked.value.request.post_data_json["settings"]
            assert sent["kind"]=="mssql" and sent["trust_server_certificate"] is True
            dialog.get_by_text("Сервер отклонил подключение.",exact=True).wait_for()
            assert dialog.get_by_label("Название").input_value()==""
            dialog.get_by_label("Название").fill("Тестовый PostgreSQL")
            dialog.locator('select[name="kind"]').select_option("postgres")
            assert not certificate.is_visible()
            with page.expect_response(lambda r:r.url.endswith("/api/sql-profiles")) as response:
                dialog.get_by_role("button",name="Сохранить",exact=True).click()
            assert response.value.ok
            profile_id=response.value.json()["id"]
            dialog.wait_for(state="hidden")
            with page.expect_response(lambda r:r.url.endswith("/api/sql-profiles/check")) as response:
                page.get_by_role("button",name="Проверить подключение",exact=True).click()
            assert response.value.request.post_data_json=={"id":profile_id}
            dialog.get_by_text("Сервер отклонил подключение.",exact=True).wait_for()
            dialog.get_by_role("button",name="Закрыть").click()
            settings_nav.get_by_role("link",name="Резервирование",exact=True).click()
            page.get_by_label("Способ резервирования").select_option("sql")
            assert page.locator('select[name="sql_profile_id"]').count()==0
            with page.expect_response(lambda r:r.url.endswith("/api/backup-policy")) as response:
                page.get_by_role("button",name="Сохранить настройки").click()
            assert response.value.ok
            assert response.value.request.post_data_json=={"backup_method":"sql"}
            fits(320)
            page.goto(url+"/#bases")
            page.get_by_role("button",name="Добавить базу").click()
            assert dialog.get_by_text("Папка базы или сервер и имя базы",exact=True).is_visible()
            assert not dialog.locator("#base-kind").is_visible()
            assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
            dialog.get_by_role("button",name="Закрыть").click()
            group_ids=[]
            for name in ("Ярославль","Архив"):
                page.get_by_role("button",name="Новая группа",exact=True).click()
                dialog.get_by_label("Название группы").fill(name)
                with page.expect_response(lambda r:r.url.endswith("/api/registry/groups")) as response:
                    dialog.get_by_role("button",name="Создать",exact=True).click()
                assert response.value.ok
                group_ids.append(response.value.json()["id"])
                dialog.wait_for(state="hidden")
            yar, archive=group_ids
            page.get_by_role("checkbox",name="Отметить базу «Учебная А»").check()
            page.get_by_role("checkbox",name="Отметить базу «Учебная Б»").check()
            page.get_by_role("button",name="Переместить в группу",exact=True).click()
            dialog.get_by_label("Группа реестра",exact=True).select_option(yar)
            with page.expect_response(lambda r:r.url.endswith("/api/registry/assign")) as response:
                dialog.get_by_role("button",name="Переместить",exact=True).click()
            assert response.value.ok
            dialog.wait_for(state="hidden")
            page.get_by_role("button",name="Снять отметки").click()
            page.get_by_role("button",name="Свернуть группу «Ярославль»",exact=True).click()
            base_row.wait_for(state="hidden")
            search.fill("Учебная А")
            base_row.wait_for()
            search.fill("")
            base_row.wait_for(state="hidden")
            page.reload()
            page.get_by_role("button",name="Развернуть группу «Ярославль»",exact=True).click()
            base_row.wait_for()
            page.get_by_role("button",name="Порядок",exact=True).click()
            page.get_by_role("button",name="По названию А–Я",exact=True).click()
            groups=page.locator("[data-registry-group]")
            expect(groups.first).to_have_attribute("data-registry-group",archive)
            page.get_by_role("button",name="Поднять группу «Ярославль»",exact=True).click()
            expect(groups.first).to_have_attribute("data-registry-group",yar)
            page.get_by_role("button",name="Поднять базу «Учебная Б»",exact=True).click()
            expect(page.locator("[data-registry-base]").first).to_have_attribute("data-registry-base",base_ids["Учебная Б"])
            fits(320)
            fits(1280)
            directory=root/"Учебная В"
            directory.mkdir()
            marker=directory/"marker.txt"
            marker.write_text("fixture",encoding="utf-8")
            page.get_by_role("button",name="Действия базы «Учебная В»",exact=True).click()
            page.get_by_role("group",name="Действия базы «Учебная В»").get_by_role("button",name="Удалить из реестра").click()
            dialog.get_by_role("heading",name="Удалить базу из реестра",exact=True).wait_for()
            with page.expect_response(lambda r:r.url.endswith("/api/bases/remove")) as response:
                dialog.get_by_role("button",name="Удалить карточку",exact=True).click()
            assert response.value.ok
            page.get_by_role("row").filter(has_text="Учебная В").wait_for(state="hidden")
            assert marker.is_file()
            browser.close()
            assert not errors,errors
    finally:
        proc.terminate()
        proc.wait(timeout=15)
    print("PASS Chromium: journal, update confirmation, copies, scheduling, settings and mobile layout.")


if __name__=="__main__":
    with tempfile.TemporaryDirectory(prefix="dispatcher-browser-") as temp:
        verify(Path(temp))
