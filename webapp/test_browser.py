"""Explicit Chromium acceptance run. Requires Python Playwright and its Chromium installation."""
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import re
import socket
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request
import zipfile

from app import Desk, now, uid


def verify(root):
    from playwright.sync_api import expect, sync_playwright
    data=root/"profile"
    desk=Desk(data)
    for name in ("Учебная А","Учебная Б","Учебная В"):
        desk.post("/api/bases",dict(kind="file",name=name,connection=str(root/name)))
    desk.post("/api/bases",dict(kind="web",name="Веб-публикация",connection="https://example.test/1c/"))
    (data/"mcp-os.json").write_text(json.dumps({"profiles":{"observer":{
        "diagnostics":True,"roots":{"scripts":{"rights":["read"]}}
    },"runner":{"allow_any_program":True}}}),encoding="utf-8")
    server_profile=desk.post("/api/servers",dict(name="Тестовый кластер",host="cluster.example"))["id"]
    base_ids={base["name"]:base["id"] for base in desk.state()["bases"]}
    base=base_ids["Учебная А"]
    # Keep background configuration reads deterministic on hosts with a local 1C platform.
    for name in ("Учебная Б","Учебная В"):
        desk.remember_configuration(base_ids[name],dict(Name="Демо",Version="1.0"))
    with desk.db() as db:
        db.execute("INSERT INTO jobs VALUES(?,?,?,?,?,?,?,?,?)",
                   (uid(),base_ids["Учебная Б"],"Учебная Б","check","error",now(),now(),"Проверка подключения не пройдена","{}"))
        db.executemany("INSERT INTO jobs VALUES(?,?,?,?,?,?,?,?,?)",[
            (uid(),base,"Учебная А","check","success",now(),now(),f"Архивная строка {i}","{}") for i in range(305)])
    dt=root/"Внешняя копия.dt"
    dt.write_bytes(b"1CIBDmp" + b"\x00"*16)
    desk.post("/api/backups/import",dict(base_id=base,path=str(dt)))
    package=root/("ОбновлениеКонфигурации"*4+".cfu")
    package.write_bytes(b"fixture")
    desk.post("/api/packages",dict(path=str(package)))
    supplier_cf=root/"1Cv8.cf"
    supplier_cf.write_bytes(b"fixture")
    job_id=desk.state()["jobs"][0]["id"]
    # Store an instant in UTC and view it from two browsers outside the server zone.
    created=datetime(2026,12,13,3,0,25).astimezone()
    with desk.db() as db:
        db.execute("UPDATE jobs SET created=? WHERE id=?",(created.astimezone(timezone.utc).isoformat(),job_id))
    server_zone="UTC"+now()[-6:]
    with socket.socket() as sock:
        sock.bind(("127.0.0.1",0))
        port=sock.getsockname()[1]
    url=f"http://127.0.0.1:{port}"
    platform_root=root/"program-files"
    platform=platform_root/"1cv8"/"8.3.27.2074"/"bin"/"1cv8.exe"
    platform.parent.mkdir(parents=True)
    platform.write_bytes(b"MZ")
    desk.platforms=[str(platform)]
    desk.default=str(platform)
    server_env=dict(os.environ)
    server_env.update({
        "ProgramW6432":str(platform_root),
        "ProgramFiles":str(root/"empty-program-files"),
        "ProgramFiles(x86)":str(root/"empty-program-files-x86"),
    })
    # On Windows the venv launcher spawns another process that survives terminate().
    # Start the interpreter directly with this environment's packages.
    server_env["PYTHONPATH"]=os.pathsep.join(sys.path)
    proc=subprocess.Popen([sys._base_executable,"-B",Path(__file__).with_name("app.py"),"--port",str(port),"--data",str(data)],
                          stdout=subprocess.DEVNULL,creationflags=subprocess.CREATE_NO_WINDOW,env=server_env)
    try:
        for _ in range(100):
            try:
                with urllib.request.urlopen(url+"/api/health",timeout=1):
                    break
            except OSError:
                time.sleep(.1)
        with urllib.request.urlopen(url+"/",timeout=10) as response:
            assert response.status==200 and "WWW-Authenticate" not in response.headers
        try:
            with urllib.request.urlopen(url+"/api/settings",data=b"{}",timeout=10):
                raise AssertionError("Принят запрос без токена CSRF.")
        except urllib.error.HTTPError as error:
            assert error.code==401
            error.close()
        with sync_playwright() as pw:
            browser=pw.chromium.launch(headless=True,args=["--no-proxy-server"])
            import test_panel_login
            backup_preview=browser.new_page()
            test_panel_login.sign_in(backup_preview,url)
            def inherited_backup_state(route):
                result=route.fetch()
                state=result.json()
                if "update_defaults" in state:
                    state["backup_defaults"]={"backup_method":"sql"}
                    state["update_defaults"].update(backup_before=True,rollback=False)
                    state["sql_profiles"]=[dict(id="sql-fixture",name="PostgreSQL",kind="postgres")]
                for card in state["bases"]:
                    if card["name"]=="Учебная А":
                        card.update(kind="server",backup_method="",sql_profile_id="sql-fixture")
                    elif card["name"]=="Учебная Б":
                        card.update(kind="server",backup_method="dt",sql_profile_id="sql-fixture")
                route.fulfill(response=result,json=state)
            backup_preview.route(re.compile(r"/api/state(?:\?.*)?$"),inherited_backup_state)
            backup_preview.goto(url+"/#bases")
            for name in ("Учебная А","Учебная Б","Учебная В"):
                backup_preview.get_by_role("checkbox",name=f"Отметить базу «{name}»").check()
            backup_preview.get_by_role("button",name="Обновить выбранные",exact=True).click()
            copies=backup_preview.get_by_role("dialog").locator(".batch-bases")
            labels=[row.inner_text() for row in copies.locator("li").all()]
            assert sum("Копия средствами СУБД (PGDUMP) перед обновлением" in label for label in labels)==1,labels
            assert sum("Одна копия DT перед цепочкой" in label for label in labels)==2,labels
            backup_preview.close()
            remote=browser.new_page(timezone_id="Europe/Kaliningrad")
            test_panel_login.sign_in(remote,url)
            remote.goto(url+"/#jobs?base="+base)
            expect(remote.locator(f'tr[data-report-id="{job_id}"]')).to_contain_text("13.12.2026, 03:00")
            expect(remote.locator("#today")).to_contain_text(server_zone)

            alert=remote.locator("#delivery-notice")
            dismiss=remote.get_by_role("button",name="Скрыть предупреждение о передаче копий")
            deliveries=[uid(),uid()]
            def fail_delivery(identifier):
                with desk.db() as db:
                    db.execute("""INSERT INTO deliveries(job_id,path,destination,status,attempts,created,due,message)
                                  VALUES (?, '', '', 'error', 1, ?, ?, 'Тестовый сбой')""",
                               (identifier,time.time(),time.time()+3600))
            fail_delivery(deliveries[0])
            expect(alert).to_be_visible(timeout=12000)
            dismiss.click()
            expect(alert).to_be_hidden()
            remote.reload()
            expect(remote.locator(f'tr[data-report-id="{job_id}"]')).to_be_visible()
            expect(alert).to_be_hidden()
            fail_delivery(deliveries[1])
            expect(alert).to_be_visible(timeout=12000)
            dismiss.click()
            with desk.db() as db:
                db.executemany("DELETE FROM deliveries WHERE job_id=?",[(identifier,) for identifier in deliveries])

            def schedule_clock(route):
                result=route.fetch()
                state=result.json()
                state.update(server_now="2026-12-13T11:32:15+03:00",server_weekday=6)
                route.fulfill(response=result,json=state)
            remote.route(re.compile(r"/api/state(?:\?.*)?$"),schedule_clock)
            remote.goto(url+"/#schedules")
            remote.reload()
            remote.get_by_role("button",name="Добавить расписание").click()
            clock=remote.get_by_role("dialog")
            expect(clock.locator("[data-schedule-clock]")).to_have_text("На сервере 13.12.2026, 11:32 · UTC+03:00")
            clock.locator('input[name="time"]').fill("10:35")
            expect(clock.locator("[data-schedule-warning]")).to_be_visible()
            clock.locator('input[name="time"]').fill("12:35")
            expect(clock.locator("[data-schedule-warning]")).to_be_hidden()

            transfer_progress=dict(percent=40,phase="upload",bytes=4194304,total_bytes=10485760,
                                   filename="archive.dt",bytes_per_second=1048576,eta_seconds=6)
            transfer_status="running"
            def archive_progress_response(route):
                result=route.fetch()
                data=result.json()
                jobs=data["jobs"] if "jobs" in data else [data["job"]]
                for job in jobs:
                    if job["id"]==job_id:
                        job.update(action="send_archives",status=transfer_status,transfer_progress=transfer_progress)
                route.fulfill(response=result,json=data)
            remote.route(re.compile(r"/api/(?:history\?.*|jobs/"+job_id+r"\?view=journal)$"),archive_progress_response)
            remote.goto(url+"/#jobs?base="+base)
            remote.reload()
            transfer_row=remote.locator(f'tr[data-report-id="{job_id}"]')
            expect(transfer_row.get_by_text("Отправка архива · 40%",exact=True)).to_be_visible()
            transfer_row.get_by_role("button",name="Открыть отчёт").click()
            transfer_report=remote.get_by_role("dialog")
            expect(transfer_report.get_by_text("Отправка архива · 40%",exact=True)).to_be_visible()
            expect(transfer_report.locator(".archive-metrics")).to_contain_text("4 МБ из 10 МБ · 1 МБ/с · осталось ≈ 6 с")
            transfer_progress.update(percent=30,phase="verify",bytes=3145728)
            expect(transfer_report.get_by_text("Проверка SHA-256 в хранилище · 30%",exact=True)).to_be_visible()
            expect(transfer_row.locator("progress")).to_have_attribute("value","30")
            expect(transfer_report.locator(".archive-done")).to_contain_text("Файл отправлен")
            transfer_progress.update(percent=100,bytes=10485760)
            expect(transfer_report.locator(".archive-progress-text")).to_have_text("Сверка SHA-256")
            expect(transfer_report.locator(".archive-progress progress")).to_have_count(0)
            transfer_steps=transfer_report.get_by_role("tab",name="Этапы выполнения")
            transfer_steps.click()
            transfer_status="success"
            expect(transfer_report.locator(".archive-progress")).to_have_count(0)
            expect(transfer_steps).to_have_attribute("aria-selected","true")
            expect(transfer_steps).to_be_focused()
            expect(transfer_row.locator("[data-transfer-progress]")).to_be_hidden()
            remote.keyboard.press("Escape")
            expect(transfer_row.locator("[data-transfer-progress]")).to_be_hidden()
            expect(transfer_row.get_by_role("button",name="Принудительно отменить операцию")).to_have_count(0)
            remote.unroute_all(behavior="wait")
            remote.close()
            page=browser.new_page(timezone_id="America/Los_Angeles")
            test_panel_login.sign_in(page,url)
            errors=[]
            page.on("pageerror",lambda error:errors.append(str(error)))
            # Explicitly discard test drafts, without bypassing other browser dialogs.
            def discard_draft(prompt):
                if prompt.message.startswith(("Закрыть окно и потерять","Отменить несохранённые изменения в настройках?")):
                    prompt.accept()
            page.on("dialog",discard_draft)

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
            expect(page.locator(f'tr[data-report-id="{job_id}"]')).to_contain_text("13.12.2026, 03:00")
            expect(page.get_by_text("Время сервера · "+server_zone,exact=True)).to_be_visible()
            controls=page.locator('#job-base, #job-filter, #journal-query [name=search], #journal-query button[type=submit]')
            def journal_bounds():
                return controls.evaluate_all("""fields => fields.map(field => {
                    const {top, bottom} = field.getBoundingClientRect()
                    return [top, bottom]
                })""")
            bounds=journal_bounds()
            assert len(bounds)==4 and all(box==bounds[0] for box in bounds),bounds
            more_filters=page.locator(".journal-advanced > summary")
            more_filters.click()
            expect(page.locator('#journal-query [name=action]')).to_be_visible()
            assert journal_bounds()==bounds
            assert page.locator('#journal-query [name=since]').bounding_box()["x"]==page.get_by_label("Поиск по журналу").bounding_box()["x"]
            fits(320)
            mobile=journal_bounds()
            assert mobile[2]==mobile[3],mobile
            more_filters.click()
            page.set_viewport_size(dict(width=1280,height=800))
            page.locator("tr[data-report-id]").first.locator(".job-base").click()
            tabs=dialog.get_by_role("tablist",name="Разделы отчёта")
            summary=tabs.get_by_role("tab",name="Сводка")
            steps=tabs.get_by_role("tab",name="Этапы выполнения")
            log_tab=tabs.get_by_role("tab",name="Текстовый журнал")
            expect(summary).to_have_attribute("aria-selected","true")
            expect(dialog.get_by_text("13.12.2026 03:00:25 UTC"+created.isoformat()[-6:],exact=True)).to_be_visible()
            expect(tabs.get_by_role("tab",name="Доставка второй копии")).to_have_count(0)
            expect(dialog.get_by_role("tabpanel")).to_have_count(1)
            summary.press("ArrowRight")
            expect(steps).to_be_focused()
            expect(dialog.get_by_role("tabpanel",name="Этапы выполнения")).to_be_visible()
            expect(dialog.locator(".report-steps > li")).to_have_count(2)
            text_log=dialog.locator("#report-log-output")
            expect(text_log).to_be_hidden()
            steps.press("ArrowRight")
            expect(log_tab).to_be_focused()
            text_log.wait_for(timeout=1800)
            assert "[НАЧАЛО]" in text_log.text_content() and "[ГОТОВО]" in text_log.text_content()
            text_log.evaluate("node => node.dataset.original = 'true'")
            desk.log(data/"jobs"/job_id,"Новая строка из фонового процесса")
            expect(text_log).to_contain_text("Новая строка из фонового процесса",timeout=1800)
            assert text_log.get_attribute("data-original")=="true"
            desk.log(data/"jobs"/job_id,"\n".join(f"Строка журнала {index}" for index in range(1,81)))
            expect(text_log).to_contain_text("Строка журнала 80",timeout=1800)
            assert text_log.evaluate("node => node.scrollHeight - node.clientHeight - node.scrollTop < 2")
            text_log.evaluate("node => node.scrollTop = 80")
            summary.click()
            desk.log(data/"jobs"/job_id,"Запись во время чтения начала журнала")
            expect(text_log).to_contain_text("Запись во время чтения начала журнала",timeout=1800)
            log_tab.click()
            assert text_log.evaluate("node => node.scrollTop") == 80
            assert text_log.get_attribute("data-original")=="true"
            tabs.get_by_role("tab",name="Параметры и результаты").click()
            assert dialog.get_by_text("SHA-256 входного файла",exact=True).is_visible()
            tabs.get_by_role("tab",name="Файлы операции").click()
            assert dialog.get_by_text("DT · 23 байт",exact=True).is_visible()
            page.set_viewport_size(dict(width=390,height=844))
            assert dialog.evaluate("element => element.scrollWidth <= element.clientWidth")
            tabs.get_by_role("tab",name="Файлы операции").press("End")
            export=tabs.get_by_role("tab",name="Экспорт отчёта")
            expect(export).to_be_in_viewport(ratio=1)
            export.press("Home")
            expect(summary).to_be_in_viewport(ratio=1)
            page.set_viewport_size(dict(width=1280,height=800))
            export.click()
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
            page.get_by_label("Состояние",exact=True).select_option("failed")
            expect(page.get_by_text("Проверка подключения не пройдена",exact=True)).to_be_visible()
            assert page.locator("#content tbody tr").count()==1
            page.get_by_label("Состояние",exact=True).focus()
            with desk.db() as db:
                db.execute("UPDATE jobs SET message='Ошибка подключения к кластеру' WHERE base_id=?",(base_ids["Учебная Б"],))
            expect(page.get_by_text("Ошибка подключения к кластеру",exact=True)).to_be_visible(timeout=12000)
            expect(page.get_by_label("Состояние",exact=True)).to_be_focused()
            page.get_by_label("Поиск по журналу").fill("КЛАСТЕРУ")
            with page.expect_response(lambda r: "/api/history?search=" in r.url,timeout=5000) as response:
                page.locator("#journal-query button[type=submit]").click()
            assert response.value.ok
            expect(page.get_by_text("Ошибка подключения к кластеру",exact=True)).to_be_visible()
            page.get_by_label("База",exact=True).select_option(base)
            expect(page.get_by_text("Нет подходящих операций",exact=True)).to_be_visible()
            page.reload()
            expect(page.get_by_label("Состояние",exact=True)).to_have_value("failed")
            expect(page.get_by_label("Поиск по журналу")).to_have_value("КЛАСТЕРУ")
            page.get_by_role("link",name="Все операции").click()
            fits(320)
            page.set_viewport_size(dict(width=1280,height=800))
            page.goto(url+"/#bases")
            select_all=page.get_by_role("checkbox",name="Отметить все доступные базы в текущем списке")
            page.get_by_role("columnheader",name="Конфигурация",exact=True).wait_for()
            page.get_by_role("columnheader",name="Версия",exact=True).wait_for()
            page.get_by_role("columnheader",name="Переходов до актуальной",exact=True).wait_for()
            for label in ("Последняя копия","Последняя операция","Последний отчёт"):
                assert page.get_by_role("columnheader",name=label,exact=True).count()==0
            desk.remember_configuration(base,dict(Name="УчебнаяКонфигурация",Version="3.0.1.2"))
            base_row=page.get_by_role("row").filter(has_text="Учебная А")
            base_row.get_by_role("cell",name="УчебнаяКонфигурация",exact=True).wait_for(timeout=15000)
            assert base_row.get_by_role("cell",name="3.0.1.2",exact=True).is_visible()
            running_update=uid()
            with desk.db() as db:
                db.execute("INSERT INTO jobs(id,base_id,base_name,action,status,created,args) VALUES (?,?,?,'update','running',?,?)",
                           (running_update,base,"Учебная А",now(),json.dumps(dict(source_version="3.0.1.2",target_version="3.0.2.1"))))
            expect(base_row.locator('[data-label="Версия"]')).to_contain_text("3.0.1.2 → 3.0.2.1",timeout=12000)
            with desk.db() as db:
                db.execute("DELETE FROM jobs WHERE id=?",(running_update,))
            expect(base_row.get_by_role("cell",name="3.0.1.2",exact=True)).to_be_visible(timeout=12000)
            transitions=base_row.locator('[data-label="Переходов до актуальной"]')
            expect(transitions).to_have_text("—")
            with desk.db() as db:
                db.execute("INSERT INTO its_registry_releases VALUES (?,?,?,?,?,?)",
                           ("УчебнаяКонфигурация","3.0.1.2",desk.default,"3.0.9.4",now(),3))
            expect(transitions).to_have_text("3",timeout=15000)
            page.get_by_role("button",name="Есть обновления").click()
            expect(page.locator("[data-registry-base]")).to_have_count(1)
            expect(base_row).to_be_visible()
            page.keyboard.press("/")
            expect(page.locator("#base-search")).to_be_focused()
            page.locator("#base-search").fill("3.0.9.4")
            expect(base_row).to_be_visible()
            page.locator("#registry-clear").click()
            page.get_by_role("button",name="Требуют внимания",exact=False).click()
            problem=page.locator("[data-registry-base]")
            expect(problem).to_have_count(1)
            problem.get_by_role("button",name="Ошибка",exact=True).press("Enter")
            expect(dialog).to_contain_text("Ошибка подключения к кластеру")
            page.keyboard.press("Escape")
            expect(problem.get_by_role("button",name="Ошибка",exact=True)).to_be_focused()
            page.get_by_role("button",name="Все базы",exact=False).click()
            base_row.get_by_role("button",name="Учебная А",exact=True).click()
            expect(dialog.get_by_text("Последняя резервная копия",exact=True)).to_be_visible()
            dialog.get_by_role("button",name="Добавить расписание").click()
            expect(dialog.locator('input[name="base_ids"]:checked')).to_have_count(1)
            expect(dialog.locator('input[name="base_ids"]:checked')).to_have_value(base)
            dialog.get_by_role("button",name="Закрыть").click()
            lookup=page.get_by_role("searchbox",name="Найти базу")
            lookup.fill("3.0.1.2")
            expect(page.locator("[data-registry-base]")).to_have_count(1)
            lookup.fill("Несуществующее название")
            page.get_by_role("button",name="Сбросить фильтры").click()
            expect(lookup).to_be_focused()
            assert page.locator("#nav a").count()==10
            assert page.locator('#nav a[href="#backups"]').inner_text()=="Резервные копии"
            assert page.locator('#nav a[href="#servers"]').inner_text()=="Серверы 1С"
            assert page.locator('#nav a[href="#nodes"]').inner_text()=="Связи"
            assert not page.locator('#nav a[href="#cluster"],#nav a[href="#monitor"]').count()
            assert page.locator('#nav a[href="#server"]').inner_text()=="Сервер"
            assert page.get_by_role("button",name="Создать копии",exact=True).count()==0
            archive_button=base_row.get_by_role("button",name="Создать копию",exact=True)
            assert archive_button.is_visible()
            assert archive_button.get_attribute("title")=="Создать копию"
            assert not archive_button.text_content().strip()
            for label in ("Открыть","Копии","Настройки"):
                assert base_row.get_by_role("button",name=label,exact=True).count()==0
            for width in (320,390,768,930,931,1024,1440):
                fits(width)
            page.locator("#toggle-theme").click()
            page.goto(url+"/#schedules")
            page.get_by_role("button",name="Добавить расписание").click()
            selected_day=page.get_by_role("dialog").locator(".schedule-day:has(:checked)").first
            contrast=selected_day.evaluate("""element => {
                const parse=value => getComputedStyle(element)[value].match(/[\\d.]+/g).slice(0,3).map(Number);
                const luminance=rgb => rgb.map(channel => {
                    const value=channel/255;
                    return value<=0.04045 ? value/12.92 : ((value+0.055)/1.055)**2.4;
                }).reduce((sum,value,index) => sum+value*[0.2126,0.7152,0.0722][index],0);
                const text=luminance(parse('color'));
                const background=luminance(parse('backgroundColor'));
                return (Math.max(text,background)+0.05)/(Math.min(text,background)+0.05);
            }""")
            assert contrast>=4.5,contrast
            page.get_by_role("dialog").get_by_role("button",name="Закрыть").click()
            page.goto(url+"/#bases")
            page.locator("#collapse-sidebar").click()
            page.locator("#toggle-registry-tools-menu").click()
            page.locator("[data-cmd=registry-view]").click()
            view = dialog.locator("#registry-view")
            view.locator("[name=density]").select_option("compact")
            view.locator("[data-column-key=backup] input[type=checkbox]").check()
            view.locator("[data-column-key=base] input[type=number]").fill("480")
            view.locator("[data-column-key=version] input[type=number]").fill("240")
            view.locator("button[type=submit]").click()
            expect(dialog).to_be_hidden()
            page.reload()
            expect(page.locator(".registry-panel")).to_have_attribute("data-density","compact")
            expect(page.locator("html")).to_have_attribute("data-theme","graphite")
            expect(page.locator("html.rail")).to_have_count(1)
            expect(page.locator("th[data-col=backup]")).to_be_visible()
            page.set_viewport_size(dict(width=931,height=768))
            assert page.locator("th[data-col]").evaluate_all("(cells) => cells.every(c => c.offsetWidth >= 60)")
            assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
            page.set_viewport_size(dict(width=1440,height=800))
            page.locator("#toggle-registry-tools-menu").click()
            page.locator("[data-cmd=registry-view]").click()
            view.locator("[data-cmd=registry-defaults]").click()
            view.locator("button[type=submit]").click()
            page.locator("#toggle-theme").click()
            page.locator("#collapse-sidebar").click()
            page.get_by_role("button",name="Действия базы «Веб-публикация»").click()
            web_menu=page.get_by_role("group",name="Действия базы «Веб-публикация»")
            expect(web_menu.get_by_role("button",name="Диагностика")).to_have_count(0)
            web_menu.get_by_role("button",name="Настройки базы").click()
            expect(dialog.get_by_label("Адрес веб-публикации")).to_have_value("https://example.test/1c/")
            expect(dialog.get_by_role("tab",name="Обновление",exact=True)).to_have_count(0)
            dialog.get_by_role("button",name="Отмена").click()
            page.set_viewport_size(dict(width=320,height=850))
            menu_button=base_row.get_by_role("button",name="Действия базы «Учебная А»")
            menu=base_row.get_by_role("group",name="Действия базы «Учебная А»")
            menu_button.press("ArrowDown")
            menu.wait_for()
            expect(menu.get_by_role("button",name="Настройки базы")).to_be_focused()
            page.keyboard.press("End")
            expect(menu.get_by_role("button",name="Удалить из реестра")).to_be_focused()
            assert not dialog.is_visible()
            assert menu.evaluate("(el) => el.getBoundingClientRect().right <= innerWidth")
            page.keyboard.press("Escape")
            menu.wait_for(state="hidden")
            menu_button.click()
            menu.get_by_role("button",name="Копии и восстановление",exact=True).click()
            expect(dialog.locator('select[name="artifact_id"] option').first).to_contain_text("13.12.2026, 03:00:25")
            assert dialog.get_by_label("Куда восстановить").input_value()=="new"
            assert dialog.get_by_label("Новая папка").is_visible()
            assert dialog.get_by_role("button",name="Подключить файл DT").is_visible()
            dialog.get_by_label("Куда восстановить").select_option("existing")
            assert not dialog.get_by_label("Новая папка").is_visible()
            dialog.get_by_role("button",name="Закрыть").click()
            menu_button.click()
            menu.get_by_role("button",name="Настройки базы",exact=True).click()
            expect(dialog.get_by_role("heading",name="Настройки базы · Учебная А")).to_be_visible()
            settings_tab=dialog.get_by_role("tab",name="Основное",exact=True)
            update_tab=dialog.get_by_role("tab",name="Обновление",exact=True)
            expect(dialog.get_by_role("tab",name="Резервирование")).to_have_count(0)
            expect(settings_tab).to_have_attribute("aria-selected","true")
            rag_tab=dialog.get_by_role("tab",name="Поиск по коду",exact=True)
            rag_tab.click()
            rag_enabled=dialog.locator('[name="rag_enabled"]')
            expect(rag_enabled).not_to_be_checked()
            expect(dialog.locator("#rag-options")).to_be_hidden()
            rag_enabled.check()
            dialog.locator('[name="rag_time"]').fill("04:20")
            dialog.locator('[name="rag_extensions"]').check()
            assert dialog.evaluate("element => element.scrollWidth <= element.clientWidth")
            settings_tab.click()
            draft_name=dialog.get_by_label("Название",exact=True)
            draft_name.fill("Черновик настроек")
            advanced_tab=dialog.get_by_role("tab",name="Дополнительно",exact=True)
            advanced_tab.click()
            advanced=dialog.locator('[data-update-settings="base"]')
            route_tab=advanced.get_by_role("tab",name="Маршрут",exact=True)
            route_tab.click()
            search_policy=advanced.get_by_role("searchbox",name="Найти параметр")
            search_policy.fill("платформ")
            assert advanced.get_by_role("tab").count()>1
            expect(advanced.get_by_role("tabpanel")).to_have_count(1)
            search_policy.fill("maxdop")
            expect(advanced.get_by_text("Подходящих параметров нет.")).to_be_visible()
            expect(advanced.get_by_role("tabpanel")).to_have_count(0)
            advanced.get_by_role("button",name="Сбросить поиск").click()
            expect(search_policy).to_be_focused()
            expect(route_tab).to_have_attribute("aria-selected","true")
            steps_field=advanced.get_by_label("Максимум релизов за запуск",exact=True)
            steps_field.fill("12")
            assert dialog.evaluate("element => element.scrollWidth <= element.clientWidth")
            settings_tab.click()
            expect(draft_name).to_have_value("Черновик настроек")
            draft_name.fill("Учебная А")
            settings_tab.press("ArrowRight")
            expect(dialog.get_by_role("tab",name="Доступ и платформа")).to_be_focused()
            advanced_tab.click()
            expect(steps_field).to_have_value("12")
            steps_field.fill("1000")
            search_policy.fill("расширения")
            settings_tab.click()
            dialog.get_by_role("button",name="Сохранить",exact=True).click()
            expect(advanced_tab).to_have_attribute("aria-selected","true")
            expect(route_tab).to_have_attribute("aria-selected","true")
            expect(steps_field).to_be_focused()
            expect(search_policy).to_have_value("")
            steps_field.fill("12")
            update_tab.click()
            maximum=dialog.locator('[name="max_version"]')
            maximum.fill("ошибка")
            settings_tab.click()
            dialog.get_by_role("button",name="Сохранить",exact=True).click()
            expect(update_tab).to_have_attribute("aria-selected","true")
            expect(maximum).to_be_focused()
            maximum.fill("")
            with page.expect_response(lambda r:r.url.endswith("/api/bases/edit")) as saved:
                dialog.get_by_role("button",name="Сохранить",exact=True).click()
            assert saved.value.ok and saved.value.request.post_data_json["kind"]=="file"
            assert saved.value.request.post_data_json["update_policy"]=={"max_steps":12}
            assert saved.value.request.post_data_json["rag"]=={"enabled":True,"time":"04:20","extensions":True}
            menu_button.click()
            menu.get_by_role("button",name="Настройки базы",exact=True).click()
            rag_tab.click()
            expect(rag_enabled).to_be_checked()
            expect(dialog.locator('[name="rag_time"]')).to_have_value("04:20")
            expect(dialog.locator('[name="rag_extensions"]')).to_be_checked()
            rag_enabled.uncheck()
            dialog.get_by_role("tab",name="Хранилища",exact=True).click()
            repositories=dialog.locator("#base-repositories")
            main=repositories.locator('[data-repo-type="main"]')
            main.locator('[data-repo="path"]').fill("tcp://example.test/repo")
            main.locator('[data-repo="user"]').fill("tester")
            main.locator('[data-repo="password"]').fill("test-repo-only")
            main.get_by_role("button",name="Захваченные объекты").click()
            expect(main.get_by_role("status")).to_contain_text("укажите папку")
            main.locator('[data-repo="directory"]').fill(str(root/"missing"))
            repositories.get_by_role("button",name="Добавить расширение").click()
            extra=repositories.locator('[data-repo-type="extension"]')
            extra.get_by_label("Имя расширения").fill("ТестРасширение")
            extra.locator('[data-repo="path"]').fill(str(root/"extension"))
            extra.locator('[data-repo="user"]').fill("test2")
            extra.locator('[data-repo="password"]').fill("test-2-only")
            expect(extra.locator("[data-repo-folder]")).to_be_hidden()
            assert dialog.evaluate("element => element.scrollWidth <= element.clientWidth")
            dialog.get_by_role("button",name="Сохранить",exact=True).click()
            menu_button.click()
            menu.get_by_role("button",name="Настройки базы",exact=True).click()
            dialog.get_by_role("tab",name="Хранилища",exact=True).click()
            expect(main.locator('[data-repo="directory"]')).to_have_value(str(root/"missing"))
            expect(main.locator('[data-repo="password"]')).to_have_value("")
            extra.locator("summary").click()
            expect(extra.locator('[data-repo="user"]')).to_have_value("test2")
            expect(extra.locator('[data-repo="password"]')).to_have_value("")
            extra.get_by_role("button",name="Удалить",exact=True).click()
            main.get_by_role("button",name="Очистить",exact=True).click()
            dialog.get_by_role("button",name="Сохранить",exact=True).click()
            menu_button.click()
            menu.get_by_role("button",name="Конфигурация",exact=True).click()
            expect(dialog.get_by_role("button",name="Сравнить с БД")).to_be_visible()
            dialog.get_by_role("button",name="Применить к базе данных").click()
            expect(dialog.locator('input[name="action"]')).to_have_value("commit_config")
            expect(dialog.locator('input[name="confirm"]')).not_to_be_checked()
            dialog.get_by_role("button",name="Закрыть").click()
            menu_button.click()
            menu.get_by_role("button",name="Конфигурация",exact=True).click()
            dialog.get_by_role("button",name="Загрузить полный CF").click()
            dialog.get_by_label("Полный путь к полному файлу CF").fill(str(supplier_cf))
            dialog.get_by_role("button",name="Проверить файл").click()
            expect(dialog.locator('input[name="action"]')).to_have_value("load_cf")
            expect(dialog.locator('input[name="confirm"]')).not_to_be_checked()
            dialog.locator('[name="apply_mode"]').select_option("review")
            expect(dialog.get_by_label("Пакет").locator("option").filter(has_text=package.name)).to_have_count(0)
            dialog.get_by_role("button",name="Закрыть").click()
            menu_button.click()
            menu.get_by_role("button",name="Диагностика",exact=True).click()
            for label in ("Проверить подключение","Версия и расширения","Тестирование ИБ",
                          "Реиндексация ИБ","Тестирование и исправление ИБ"):
                expect(dialog.get_by_role("button",name=label,exact=True)).to_be_visible()
            expect(dialog.get_by_role("button",name="Проверить поддержку конфигурации",exact=True)).to_have_count(0)
            dialog.get_by_role("button",name="Закрыть").click()
            menu_button.click()
            menu.get_by_role("button",name="Обслуживание",exact=True).click()
            dialog.get_by_role("button",name="Проверить поддержку конфигурации",exact=True).click()
            expect(dialog.get_by_text("Диспетчер проверит режим поддержки основной конфигурации и конфигурации БД",exact=False)).to_be_visible()
            expect(dialog.locator('input[name="confirm"]')).to_have_count(0)
            dialog.get_by_role("button",name="Закрыть").click()
            menu_button.click()
            menu.get_by_role("button",name="Обслуживание",exact=True).click()
            expect(dialog.get_by_role("heading",name="Обновить из файла")).to_be_visible()
            expect(dialog.get_by_role("button",name="Выгрузить конфигурацию")).to_be_visible()
            dialog.get_by_label("Полный путь к файлу CFU или CF").fill(str(package))
            dialog.get_by_role("button",name="Проверить файл").click()
            expect(dialog.get_by_role("heading",name="Обновление из CFU или CF · Учебная А")).to_be_visible()
            expect(dialog.locator('input[name="confirm"]')).not_to_be_checked()
            dialog.get_by_role("button",name="Закрыть").click()
            menu_button.click()
            menu.get_by_role("button",name="Обслуживание",exact=True).click()
            dialog.get_by_role("button",name="Восстановить полную поддержку",exact=True).click()
            dialog.get_by_label("Полный путь к полному CF поставщика текущего релиза").fill(str(supplier_cf))
            dialog.get_by_role("button",name="Проверить файл").click()
            expect(dialog.get_by_text("Доработки основной конфигурации будут отменены.",exact=False)).to_be_visible()
            expect(dialog.locator('input[name="confirm"]')).not_to_be_checked()
            expect(dialog.get_by_label("Пакет").locator("option").filter(has_text=supplier_cf.name)).not_to_have_count(0)
            expect(dialog.get_by_label("Пакет").locator("option").filter(has_text=package.name)).to_have_count(0)
            dialog.get_by_role("button",name="Закрыть").click()
            page.set_viewport_size(dict(width=1280,height=800))
            menu_button.click()
            menu.get_by_role("link",name="История операций",exact=True).click()
            page.get_by_role("heading",name="История запусков · Учебная А").wait_for()
            page.get_by_role("button",name="Карточка базы").click()
            expect(dialog.get_by_role("heading",name="Учебная А",exact=True)).to_be_visible()
            dialog.get_by_role("button",name="Закрыть").click()
            page.get_by_role("button",name="Раньше").click()
            page.get_by_role("button",name="Новее").wait_for()
            assert page.locator("#content tbody tr").count()==6
            assert page.locator(".job-base").filter(has_text="Учебная Б").count()==0
            page.get_by_role("link",name="Все операции").click()
            page.get_by_role("heading",name="История запусков",exact=True).wait_for()
            page.goto(url+"/#bases")

            submitted=[]
            def update_request(route):
                body=route.request.post_data_json
                submitted.append(body)
                route.fulfill(json={"id":"a"*32})
            page.route("**/api/jobs",update_request)
            base_row.get_by_role("button",name="Обновить",exact=True).click()
            dialog.get_by_role("button",name="Поставить в очередь",exact=True).wait_for()
            assert submitted==[]
            dialog.get_by_role("button",name="Отмена",exact=True).click()
            assert submitted==[]
            preview="a"*32
            preview_url=f"**/api/jobs/{preview}?view=status"
            page.route(preview_url,lambda route:route.fulfill(json={
                "job":{"id":preview,"base_id":base,"base_name":"Учебная А","status":"success"},
                "facts":{"update_preview":{"current":"3.0.1.2","route":["3.0.9.4"],
                                           "source":"Тестовый маршрут","platform":"8.3","requirements":[]}}
            }))
            base_row.get_by_role("button",name="Обновить",exact=True).click()
            dialog.get_by_role("button",name="Подготовить план").click()
            expect(dialog.get_by_text("3.0.1.2 → 3.0.9.4")).to_be_visible()
            assert submitted==[{"base_id":base,"action":"plan_update","prepare":True}]
            dialog.get_by_role("button",name="Обновить",exact=True).click()
            assert len(submitted)==1
            dialog.get_by_role("checkbox",name=re.compile("Подтверждаю переходы")).check()
            dialog.get_by_role("button",name="Обновить",exact=True).click()
            dialog.wait_for(state="hidden")
            assert submitted[1]==dict(base_id=base,preview_id=preview,action="update_latest",confirm=True)
            page.unroute(preview_url)
            submitted.clear()
            base_row.get_by_role("button",name="Обновить",exact=True).click()
            dialog.get_by_role("button",name="Поставить в очередь",exact=True).click()
            expect(page.locator("#notice")).to_contain_text("Операция поставлена в очередь.")
            assert submitted==[{"base_id":base,"action":"update_latest","confirm":True}]
            assert not dialog.is_visible()
            submitted.clear()
            selected=page.get_by_role("checkbox",name="Отметить базу «Учебная А»")
            second=page.get_by_role("checkbox",name="Отметить базу «Учебная Б»")
            selected.check()
            second.check()
            third=page.get_by_role("checkbox",name="Отметить базу «Учебная В»")
            third.check()
            targets=[base,base_ids["Учебная Б"],base_ids["Учебная В"]]
            plans=[uid() for _ in targets]
            def batch_request(route):
                submitted.append(route.request.post_data_json)
                route.fulfill(json={"ids":plans})
            def batch_status(route):
                index=plans.index(route.request.url.split("/")[-1].split("?")[0])
                route.fulfill(json={
                    "job":{"id":plans[index],"base_id":targets[index],"base_name":f"База {index}",
                           "status":"error" if index==1 else "success","message":"Нет доступа"},
                    "facts":{} if index==1 else {"update_preview":{
                        "current":"1.0","route":["1.1"],"source":"Тест","platform":"8.3","requirements":[]}}
                })
            page.route("**/api/jobs/batch",batch_request)
            page.route("**/api/jobs/*?view=status",batch_status)
            page.get_by_role("button",name="Обновить выбранные",exact=True).click()
            dialog.get_by_role("button",name="Подготовить план").click()
            expect(dialog.get_by_text("Пропущено",exact=True)).to_have_count(1)
            expect(dialog.get_by_text("Нет доступа",exact=True)).to_be_visible()
            dialog.get_by_role("checkbox",name=re.compile("Подтверждаю переходы")).check()
            dialog.get_by_role("button",name="Обновить",exact=True).click()
            dialog.wait_for(state="hidden")
            assert submitted==[
                dict(action="plan_update",base_ids=targets,prepare=True),
                dict(action="update_latest",base_ids=targets[::2],
                     preview_ids={targets[0]:plans[0],targets[2]:plans[2]},confirm=True),
            ]
            submitted.clear()
            page.unroute("**/api/jobs/batch",batch_request)
            page.unroute("**/api/jobs/*?view=status",batch_status)
            third.uncheck()
            page.get_by_role("button",name="Обновить выбранные",exact=True).click()
            with page.expect_response(lambda r:r.url.endswith("/api/jobs/batch")) as response:
                dialog.get_by_role("button",name="Поставить в очередь",exact=True).click()
            assert response.value.request.post_data_json=={
                "action":"update_latest","base_ids":[base,base_ids["Учебная Б"]],"confirm":True
            }
            assert len(response.value.json()["ids"])==2
            dialog.wait_for(state="hidden")
            assert submitted==[]
            selected.uncheck()
            second.uncheck()
            page.unroute("**/api/jobs")
            archive_button.click()
            dialog.get_by_role("heading",name="Резервная копия базы · Учебная А").wait_for()
            dialog.get_by_role("button",name="Отмена",exact=True).click()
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
            expect(page.get_by_text("Вне списка: 2",exact=True)).to_be_visible()
            assert not page.get_by_role("checkbox",name="Отметить базу «Учебная В»").is_checked()
            page.get_by_role("button",name="Отмечено баз: 2",exact=True).click()
            expect(page.locator("[data-registry-base]")).to_have_count(2)
            expect(page.locator("[data-registry-base] input:checked")).to_have_count(2)
            expect(search).to_have_value("")
            page.get_by_role("button",name="Показать весь реестр").click()
            search.fill("Учебная В")
            page.get_by_role("button",name="Создать копии",exact=True).click()
            assert dialog.get_by_text("Отмеченные базы (2)",exact=True).is_visible()
            assert dialog.get_by_text("Учебная А",exact=True).count()==1
            assert dialog.get_by_text("Учебная Б",exact=True).count()==1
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
            assert page.get_by_role("button",name="Создать копии",exact=True).count()==0
            assert not select_all.evaluate("(input) => input.indeterminate")
            page.goto(url+"/#schedules")
            expect(page.get_by_text("Время сервера · "+server_zone,exact=True)).to_be_visible()
            page.get_by_role("button",name="Добавить расписание").click()
            expect(dialog.locator("[data-schedule-clock]")).to_contain_text(server_zone)
            expect(dialog.locator('input[name="time"]')).to_have_value("03:00")
            schedule_time=dialog.locator('input[name="time"]')
            schedule_time.fill("04:15")
            page.remove_listener("dialog",discard_draft)
            page.once("dialog",lambda prompt:prompt.dismiss())
            schedule_time.press("Escape")
            page.on("dialog",discard_draft)
            expect(schedule_time).to_have_value("04:15")
            schedule_time.fill("03:00")
            first_operation=dialog.get_by_role("combobox",name="Операция 1",exact=True)
            expect(first_operation).to_have_value("backup")
            expect(first_operation.get_by_role("option")).to_have_text([
                "Выберите операцию","Резервное копирование","Отправка во внешнее хранилище",
                "Индексирование","Тестирование и исправление","Обновление"])
            add_operation=dialog.get_by_role("button",name="Добавить операцию")
            assert add_operation.bounding_box()["y"]<first_operation.bounding_box()["y"]
            schedule_search=dialog.get_by_role("searchbox",name="Найти базу для расписания")
            schedule_search.fill("Учебная А")
            dialog.get_by_role("checkbox",name="Учебная А").check()
            schedule_search.fill("Учебная Б")
            dialog.get_by_label("Выбрать все показанные").check()
            dialog.get_by_role("button",name="Будни",exact=True).click()
            expect(dialog.get_by_label("Сб",exact=True)).not_to_be_checked()
            expect(dialog.locator("[data-schedule-summary]")).to_contain_text("Учебная А, Учебная Б")
            dialog.get_by_role("combobox",name="Операция 1",exact=True).select_option("update_latest")
            expect(dialog.locator('[name="confirm"]')).to_be_visible()
            dialog.get_by_role("combobox",name="Операция 1",exact=True).select_option("backup")
            expect(dialog.locator('[name="confirm"]')).to_be_disabled()
            assert dialog.evaluate("d=>d.scrollWidth<=d.clientWidth")
            with page.expect_response(lambda r:r.url.endswith("/api/group-schedules")) as response:
                dialog.get_by_role("button",name="Сохранить расписание").click()
            assert response.value.ok
            assert response.value.request.post_data_json["days"]==[0,1,2,3,4]
            assert set(response.value.request.post_data_json["base_ids"])=={base,base_ids["Учебная Б"]}
            dialog.wait_for(state="hidden")
            page.get_by_role("button",name="Учебная А",exact=True).click()
            dialog.get_by_role("link",name="Заданий · 1").click()
            expect(page.get_by_role("heading",name="Задания · Учебная А")).to_be_visible()
            page.get_by_role("link",name="Все расписания",exact=True).click()
            expect(page.get_by_role("heading",name="Задания",exact=True)).to_be_visible()
            with page.expect_response(lambda r:r.url.endswith("/api/group-schedules/toggle")) as response:
                page.get_by_role("button",name="Приостановить").click()
            assert response.value.ok
            page.get_by_text("На паузе",exact=True).wait_for()
            page.get_by_role("button",name="Изменить расписание").click()
            expect(dialog.get_by_label("Сб",exact=True)).not_to_be_checked()
            dialog.get_by_role("button",name="Каждый день",exact=True).click()
            dialog.get_by_label("Время").fill("04:00")
            dialog.get_by_role("button",name="Добавить операцию").click()
            expect(dialog.locator("[data-schedule-order]")).to_contain_text("Остальные базы продолжают работу")
            dialog.get_by_role("combobox",name="Операция 2",exact=True).select_option("reindex_db")
            dialog.get_by_role("button",name="Поднять операцию 2").click()
            expect(dialog.get_by_role("combobox",name="Операция 1",exact=True)).to_have_value("reindex_db")
            dialog.locator('[name="confirm"]').check()
            with page.expect_response(lambda r:r.url.endswith("/api/group-schedules/edit")) as response:
                dialog.get_by_role("button",name="Сохранить расписание").click()
            assert response.value.ok
            assert response.value.request.post_data_json["actions"]==["reindex_db","backup"]
            dialog.wait_for(state="hidden")
            page.get_by_text("Каждый день · 04:00",exact=True).wait_for()
            fits(320)
            desk.post("/api/schedules",dict(base_id=base,action="backup",time="23:57"))
            page.reload()
            daily=page.get_by_role("row").filter(has_text="Каждый день · 23:57")
            daily.get_by_role("button",name="Изменить расписание").click()
            expect(dialog.get_by_role("combobox",name="Операция 1",exact=True)).to_have_value("backup")
            dialog.get_by_role("button",name="Добавить операцию").click()
            second=dialog.get_by_role("combobox",name="Операция 2",exact=True)
            expect(second).to_be_focused()
            second.select_option("repair_db")
            dialog.locator('[name="confirm"]').check()
            with page.expect_response(lambda r:r.url.endswith("/api/group-schedules/edit")) as response:
                dialog.get_by_role("button",name="Сохранить расписание").click()
            assert response.value.ok
            assert response.value.request.post_data_json["actions"]==["backup","repair_db"]
            dialog.wait_for(state="hidden")
            page.reload()
            daily.get_by_role("button",name="Изменить расписание").click()
            expect(dialog.get_by_role("combobox",name="Операция 1",exact=True)).to_have_value("backup")
            expect(second).to_have_value("repair_db")
            dialog.get_by_role("button",name="Закрыть").click()

            page.goto(url+"/#packages")
            page.get_by_text(package.name,exact=True).wait_for()
            fits(320)
            fits(931)
            page.set_viewport_size(dict(width=1280,height=800))
            package.unlink()
            with page.expect_response(lambda r:r.url.endswith("/api/packages/check")) as response:
                page.get_by_role("button",name="Проверить наличие",exact=True).click()
            assert response.value.json()["removed"]==1
            expect(page.get_by_text(package.name,exact=True)).to_have_count(0)
            expect(page.locator("#notice")).to_contain_text("Удалено записей: 1")

            page.goto(url+"/#settings")
            count=page.locator('input[name="retain_count"]')
            previous=count.input_value()
            count.fill("86")
            page.click('[data-cmd="settings-reset"]')
            expect(count).to_have_value(previous)
            page.locator('input[name="retain_months"]').fill("2")
            with page.expect_response("**/api/settings") as saved:
                page.get_by_role("button",name="Сохранить настройки").click()
            assert saved.value.ok
            expect(page.locator("#notice")).to_contain_text("Настройки сохранены.")
            after=page.request.get(url+"/api/state").json()
            assert after["retain_count"]==int(previous) and after["retain_months"]==2
            page.locator('input[name="retain_count"]').fill("3")
            expect(page.get_by_role("tab",name="Хранение копий")).to_have_attribute("aria-selected","true")
            assert page.locator('input[name="retain_weeks"]').input_value()=="0"
            page.locator('input[name="retain_months"]').fill("8")
            page.get_by_role("tab",name="Платформа 1С",exact=True).click()
            expect(page.locator('input[name="release_source"]')).to_be_visible()
            with page.expect_response(lambda r:r.url.endswith("/api/settings")) as response:
                page.get_by_role("button",name="Сохранить настройки").click()
            assert response.value.ok
            page.locator("#notice").get_by_text("Настройки сохранены.",exact=True).wait_for()
            settings=page.request.get(url+"/api/state").json()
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
            policy_tabs=global_policy.get_by_role("tablist",name="Разделы настроек обновления")
            expect(policy_tabs.get_by_role("tab")).to_have_count(7)
            sources=policy_tabs.get_by_role("tab",name="Источники",exact=True)
            expect(sources).to_have_attribute("aria-selected","true")
            expect(global_policy.get_by_role("tabpanel")).to_have_count(1)
            steps=page.locator('[data-up-key="max_steps"] input')
            expect(steps).to_be_hidden()
            sources.press("ArrowRight")
            expect(steps).to_be_visible()
            steps.fill("1000")
            policy_tabs.get_by_role("tab",name="Платформа",exact=True).click()
            platform_min=global_policy.locator('[data-up-key="platform_min"] input')
            platform_min.fill("ошибка")
            sources.click()
            save_policy=global_policy.get_by_role("button",name="Сохранить",exact=True)
            save_policy.click()
            expect(steps).to_be_focused()
            steps.fill("5")
            save_policy.click()
            expect(platform_min).to_be_focused()
            platform_min.fill("")
            sources.click()
            expect(steps).to_be_hidden()
            only_changed=global_policy.get_by_role("checkbox",name="Только изменённые")
            only_changed.check()
            expect(steps).to_be_visible()
            expect(steps).to_have_value("5")
            only_changed.uncheck()
            expect(sources).to_have_attribute("aria-selected","true")
            page.get_by_role("searchbox",name="Найти параметр").fill("максимум релизов")
            expect(policy_tabs.get_by_role("tab")).to_have_count(1)
            expect(policy_tabs.get_by_role("tab").locator(".up-count")).to_have_text("1")
            expect(global_policy.get_by_role("tabpanel",name="Маршрут")).to_be_visible()
            page.once("dialog",lambda d:d.dismiss())
            global_policy.get_by_role("link",name="Отмена").click()
            expect(steps).to_have_value("5")
            page.wait_for_url("**/#settings/update")
            page.once("dialog",lambda d:d.accept())
            global_policy.get_by_role("link",name="Отмена").click()
            page.get_by_role("tab",name="Хранение копий").wait_for()
            update_tab.click()
            page.get_by_role("searchbox",name="Найти параметр").fill("максимум релизов")
            assert steps.input_value()==str(settings["update_defaults"]["max_steps"])
            steps.fill("6")
            global_policy.get_by_role("button",name="Сбросить поиск").click()
            expect(steps).to_be_hidden()
            with page.expect_response(lambda r:r.url.endswith("/api/update/policy")) as response:
                save_policy.click()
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
            expect(steps.locator("..").locator("[data-up-source]")).to_have_text("Общие настройки · 6")
            page.get_by_role("tab",name="Источники",exact=True).click()
            source=page.locator('[data-up-key="source_dirs"]')
            source.get_by_role("button",name="Выбрать каталог").click()
            picker=page.get_by_role("dialog",name="Выбрать каталог")
            picker.get_by_role("textbox",name="Путь к каталогу").fill(str(root))
            picker.get_by_role("button",name="Перейти").click()
            picker.get_by_role("button",name="Выбрать этот каталог").click()
            assert source.locator("textarea").input_value()==str(root)
            assert steps.input_value()=="7"
            page.once("dialog",lambda d:d.accept())
            page.goto(url+"/#bases")
            page.get_by_role("button",name="Действия базы «Учебная А»").click()
            page.get_by_role("button",name="Настройки базы",exact=True).click()
            advanced_tab.click()
            search_policy.fill("максимум релизов")
            expect(steps_field).to_have_value("12")
            update_tab=dialog.get_by_role("tab",name="Обновление",exact=True)
            update_tab.click()
            dialog.get_by_label("Группа настроек обновления").select_option("Сохранённая группа")
            advanced_tab.click()
            expect(advanced.locator('[data-up-key="max_steps"] [data-up-source]')).to_have_text("Группа «Сохранённая группа» · 7")
            steps_field.fill("")
            with page.expect_response(lambda r:r.url.endswith("/api/bases/edit")) as inherited:
                dialog.get_by_role("button",name="Сохранить",exact=True).click()
            assert inherited.value.ok and inherited.value.request.post_data_json["update_policy"]=={"max_steps":None}
            page.goto(url+"/#settings/group")

            page.set_viewport_size(dict(width=390,height=844))
            assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
            settings_nav.get_by_label("Раздел настроек").select_option("settings/servers")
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
            settings_nav.get_by_label("Раздел настроек").select_option("settings/sql")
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
            settings_nav.get_by_label("Раздел настроек").select_option("settings/backup")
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
            expect(dialog.locator("#base-kind")).to_have_value("auto")
            assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
            name_field=dialog.get_by_label("Название",exact=True)
            name_field.fill("Черновик базы")
            bounds=name_field.bounding_box()
            page.mouse.move(bounds["x"]+5,bounds["y"]+5)
            page.mouse.down()
            page.mouse.move(4,4)
            page.mouse.up()
            expect(dialog).to_be_visible()
            dialog.get_by_role("button",name="Выбрать каталог").click()
            expect(picker).to_be_visible()
            page.mouse.click(4,4)
            expect(picker).to_be_hidden()
            expect(name_field).to_have_value("Черновик базы")
            dialog.get_by_role("tab",name="Обновление",exact=True).click()
            force_sessions=dialog.locator('[name="force_terminate_sessions"]')
            expect(force_sessions).to_be_checked()
            expect(dialog.locator('[name="run_bsp"]')).to_be_checked()
            dialog.get_by_role("tab",name="Основное",exact=True).click()
            dialog.locator('[name="connection"]').fill(r"server1c\training")
            advanced_tab.click()
            search_policy.fill("MAXDOP")
            expect(advanced.get_by_label("Временный MAXDOP",exact=True)).to_be_visible()
            expect(advanced.get_by_text("Найдено параметров: 2",exact=True)).to_be_visible()
            dialog.get_by_role("tab",name="Резервирование",exact=True).click()
            expect(dialog.get_by_label("Подключение к СУБД",exact=True)).to_be_visible()
            dialog.get_by_role("tab",name="Обновление",exact=True).click()
            expect(force_sessions).to_be_visible()
            expect(force_sessions).to_be_checked()
            force_sessions.uncheck()
            expect(force_sessions).not_to_be_checked()
            force_sessions.check()
            expect(force_sessions).to_be_checked()
            page.mouse.click(4,4)
            expect(dialog).to_be_hidden()
            group_ids=[]
            for name in ("Ярославль","Архив"):
                page.get_by_role("button",name="Управление реестром").click()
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
            more=page.get_by_role("button",name="Ещё действия",exact=True)
            dropdown=page.get_by_role("group",name="Ещё действия",exact=True)
            expect(dropdown).to_be_hidden()
            more.click()
            expect(dropdown).to_be_visible()
            page.keyboard.press("Escape")
            expect(dropdown).to_be_hidden()
            more.press("ArrowDown")
            expect(dropdown.get_by_role("button",name="Добавить расписание")).to_be_focused()
            support=dropdown.get_by_role("button",name="Восстановить полную поддержку",exact=True)
            expect(support).to_be_hidden()
            dropdown.get_by_role("button",name="Обслуживание",exact=True).click()
            expect(dropdown.get_by_role("button",name="Проверить поддержку конфигурации")).to_be_visible()
            support.click()
            expect(dialog.locator('input[name="action"]')).to_have_value("restore_support")
            expect(dialog.locator('input[name="confirm"]')).not_to_be_checked()
            dialog.get_by_role("button",name="Закрыть").click()
            more.click()
            dropdown.get_by_role("button",name="Переместить в группу",exact=True).click()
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
            page.get_by_role("button",name="Управление реестром").click()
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
            dialog.get_by_role("checkbox",name="Переместить карточку в архив реестра").check()
            with page.expect_response(lambda r:r.url.endswith("/api/bases/remove")) as response:
                dialog.get_by_role("button",name="Удалить карточку",exact=True).click()
            assert response.value.ok
            page.get_by_role("row").filter(has_text="Учебная В").wait_for(state="hidden")
            assert marker.is_file()
            with desk.db() as db:
                saved_base=db.execute("SELECT * FROM bases WHERE id=?",(base,)).fetchone()
                queued=desk.enqueue(db,saved_base,"check",dict(retry_at="2099-01-01T00:00:00"))
                running=desk.enqueue(db,saved_base,"inspect",{})
                db.execute("UPDATE jobs SET status='running' WHERE id=?",(running,))
            search=page.get_by_role("searchbox",name="Найти базу")
            search.fill("Учебная А")
            expect(base_row.get_by_role("link",name="Выполняется")).to_be_visible(timeout=12000)
            page.goto(url+"/#jobs")
            page.locator(f'tr[data-report-id="{running}"]').get_by_role("button",name="Открыть отчёт").click()
            stop_button=dialog.locator("#report-job-actions").get_by_role("button",name="Принудительно отменить операцию")
            expect(stop_button).to_be_in_viewport()
            stop_button.click()
            dialog.get_by_role("button",name="Вернуться к отчёту").click()
            expect(stop_button).to_be_in_viewport()
            stop_button.click()
            with page.expect_response(lambda r:r.url.endswith("/api/jobs/stop")) as response:
                dialog.get_by_role("button",name="Принудительно отменить",exact=True).click()
            assert response.value.ok and response.value.request.post_data_json==dict(id=running,confirm=True)
            expect(dialog.get_by_role("heading",name="Отчёт об операции")).to_be_visible()
            expect(dialog.get_by_text("Принудительная отмена выполняется…",exact=True)).to_be_visible()
            with desk.db() as db:
                db.execute("UPDATE jobs SET status='success',finished=? WHERE id=?",(now(),running))
            expect(stop_button).to_have_count(0)
            expect(dialog.get_by_text("Принудительная отмена выполняется…",exact=True)).to_have_count(0,timeout=10000)
            dialog.get_by_role("button",name="Закрыть").click()
            page.goto(url+"/#bases")
            search.fill("Учебная А")
            expect(base_row.get_by_role("link",name="В очереди")).to_be_visible(timeout=12000)
            expect(search).to_be_focused()
            fits(320)
            page.goto(url+"/#jobs")
            waiting=page.locator(f'tr[data-report-id="{queued}"]')
            waiting.get_by_role("button",name="Отменить операцию").click()
            dialog.get_by_role("button",name="Подтвердить отмену").click()
            expect(waiting.get_by_text("Отменено",exact=True)).to_be_visible()
            assert waiting.get_by_role("button",name="Отменить операцию").count()==0
            with desk.db() as db:
                run=dict(schedule_run=uid(),schedule_steps=2,trigger="group_schedule",schedule_name="Проверка порядка")
                step=desk.enqueue(db,saved_base,"backup",dict(run,schedule_step=0,retry_at="2099-01-01T00:00:00"))
                tail=desk.enqueue(db,saved_base,"repair_db",dict(run,schedule_step=1))
            page.reload()
            first=page.locator(f'tr[data-report-id="{step}"]')
            second=page.locator(f'tr[data-report-id="{tail}"]')
            expect(first).to_contain_text("Шаг 1 из 2")
            expect(first).to_contain_text("Повтор с")
            fold=page.locator(f'[data-cmd="fold-run"][data-id="{run["schedule_run"]}"]')
            fold.click()
            expect(first).to_have_count(0)
            fold.click()
            first.get_by_role("button",name="Отменить операцию и следующие шаги для этой базы").click()
            expect(dialog.locator("ol li")).to_have_count(2)
            dialog.get_by_role("button",name="Подтвердить отмену").click()
            expect(second).to_contain_text("Шаг 2 из 2")
            expect(second).to_contain_text("Шаг 1 «Резервная копия базы» отменён")
            second.get_by_role("button",name="Открыть отчёт").click()
            expect(dialog.get_by_text("2 из 2",exact=True)).to_be_visible()
            dialog.get_by_role("tab",name="Связанные задания").click()
            dialog.get_by_role("link",name="Шаг, остановивший выполнение").click()
            expect(dialog.get_by_text("1 из 2",exact=True)).to_be_visible()
            dialog.get_by_role("button",name="Закрыть",exact=True).click()
            page.goto(url+"/#bases")
            expect(base_row.get_by_role("link",name="В очереди")).to_have_count(0)
            page.reload()
            base_row.wait_for()
            expect(search).to_have_value("Учебная А")
            search.fill("")
            menu_button.click()
            menu.wait_for()
            menu.get_by_role("button",name="Считать сведения из 1С",exact=True).click()
            expect(dialog.get_by_text("Диспетчер проверит доступ к базе и прочитает название и версию конфигурации.")).to_be_visible()
            with page.expect_response(lambda r:r.url.endswith("/api/jobs")) as response:
                dialog.get_by_role("button",name="Поставить в очередь",exact=True).click()
            assert response.value.ok
            assert response.value.request.post_data_json=={"base_id":base,"action":"check"}
            expect(dialog).to_be_hidden()
            page.set_viewport_size(dict(width=1280,height=800))
            page.goto(url+"/#settings")
            expect(page.get_by_role("link",name="SSH",exact=True)).to_have_count(0)
            compression=page.get_by_role("checkbox",name="Сжимать копии Microsoft SQL Server")
            dt_zip=page.get_by_role("checkbox",name="Сжимать выгрузки DT в ZIP")
            expect(dt_zip).to_be_checked()
            dt_zip.uncheck()
            expect(compression).to_be_checked()
            compression.uncheck()
            with page.expect_response("**/api/settings") as saved:
                page.get_by_role("button",name="Сохранить настройки").click()
            assert saved.value.ok and saved.value.request.post_data_json["mssql_compression"] is False
            assert saved.value.request.post_data_json["dt_zip"] is False
            page.reload()
            expect(dt_zip).not_to_be_checked()
            dt_zip.check()
            expect(compression).not_to_be_checked()
            compression.check()
            page.get_by_role("tab",name="Выполнение",exact=True).click()
            page.get_by_label("Рабочих потоков").fill("3")
            with page.expect_response(lambda r:r.url.endswith("/api/settings")) as response:
                page.get_by_role("button",name="Сохранить настройки").click()
            assert response.value.ok and response.value.request.post_data_json["job_workers"]==3
            assert response.value.request.post_data_json["mssql_compression"] is True
            assert response.value.request.post_data_json["dt_zip"] is True
            page.get_by_role("link",name="Внешние хранилища").click()
            page.get_by_role("button",name="Добавить хранилище").click()
            expect(dialog.get_by_role("tab",name="Отправка",exact=True)).to_have_count(0)
            fingerprint="SHA256:"+"A"*43
            expected_fingerprint=dialog.get_by_label("Отпечаток ключа SSH-сервера")
            dialog.get_by_label("Сервер",exact=True).fill("archive.example")
            page.route("**/api/archive-storages/fingerprint",lambda route:route.fulfill(json={"fingerprint":fingerprint}))
            with page.expect_response("**/api/archive-storages/fingerprint") as result:
                dialog.get_by_role("button",name="Получить отпечаток",exact=True).click()
            assert result.value.request.post_data_json=={"host":"archive.example","port":None}
            expect(expected_fingerprint).to_have_value(fingerprint)
            dialog.get_by_label("Порт",exact=True).fill("2222")
            expect(expected_fingerprint).to_have_value("")
            expect(dialog.get_by_label("Открытый SSH-ключ пользователя")).to_be_hidden()
            dialog.get_by_label("Способ входа").select_option("key")
            expect(dialog.get_by_label("Открытый SSH-ключ пользователя")).to_be_visible()
            expect(dialog.get_by_label("Открытый ключ SSH-сервера")).to_have_count(0)
            expect(dialog.get_by_label("Закрытый SSH-ключ пользователя")).to_be_hidden()
            dialog.get_by_label("Способ входа").select_option("private")
            expect(dialog.get_by_label("Закрытый SSH-ключ пользователя")).to_be_editable()
            expect(dialog.get_by_label("Пароль закрытого ключа")).to_be_editable()
            expect(dialog.get_by_label("Открытый SSH-ключ пользователя")).to_be_hidden()
            dialog.get_by_label("Способ входа").select_option("password")
            expect(dialog.get_by_label("Открытый SSH-ключ пользователя")).to_be_hidden()
            dialog.get_by_label("Название",exact=True).fill("WebDAV архив")
            dialog.get_by_label("Протокол").select_option("webdav")
            expect(expected_fingerprint).to_be_hidden()
            dialog.get_by_label("Адрес WebDAV").fill("https://archive.example/dav")
            page.route("**/api/archive-storages/check",lambda route:route.fulfill(json={"checks":[
                {"method":"WebDAV","ok":True,"message":"Пробный файл записан, прочитан и удалён."},
            ]}))
            dialog.get_by_role("button",name="Проверить подключение",exact=True).click()
            expect(dialog.get_by_text("Пробный файл записан, прочитан и удалён.")).to_be_visible()
            dialog.get_by_role("tab",name="Хранение",exact=True).click()
            dialog.get_by_label("Недель",exact=True).fill("4")
            with page.expect_response(lambda r:r.url.endswith("/api/archive-storages")) as response:
                dialog.get_by_role("button",name="Сохранить",exact=True).click()
            assert response.value.ok
            assert "schedule" not in response.value.request.post_data_json
            assert response.value.request.post_data_json["retention"]["weeks"]==4
            expect(page.get_by_text("WebDAV архив",exact=True)).to_be_visible()
            remote_sources=[dict(id=base_ids[name][:8],name=name,count=1) for name in ("Учебная А","Учебная Б")]

            def remote_copies(route):
                requested=route.request.post_data_json["source"]
                rows=[dict(source=group["name"],source_id=group["id"],filename=group["name"]+".dt",selection=group["id"],kind="dt",
                           purpose="backup",created="2026-12-13T03:00:25",size=128,verified=True,modes=["new","existing"])
                      for group in remote_sources if not requested or group["id"]==requested]
                route.fulfill(json=dict(source=requested,sources=remote_sources,items=rows,total=len(rows),next_offset=None))

            page.route("**/api/remote-archives/catalog",remote_copies)
            page.route("**/api/remote-archives/jobs",lambda route:route.fulfill(json=dict(id=job_id)))
            page.get_by_role("button",name="Копии",exact=True).click()
            expect(dialog.get_by_text("Учебная Б.dt",exact=True)).to_be_visible()
            dialog.get_by_role("button",name="Закрыть",exact=True).click()
            page.goto(url+"/#bases")
            menu_button.click()
            menu.get_by_role("button",name="Копии и восстановление",exact=True).click()
            dialog.get_by_role("button",name="Внешние копии",exact=True).click()
            expect(dialog.get_by_text("Учебная А.dt",exact=True)).to_be_visible()
            expect(dialog.get_by_text("Учебная Б.dt",exact=True)).to_have_count(0)
            dialog.get_by_label("База-источник").select_option("")
            dialog.get_by_text("Учебная Б.dt",exact=True).wait_for()
            dialog.get_by_role("button",name="Выбрать",exact=True).nth(1).click()
            expect(dialog.get_by_label("Куда восстановить")).to_have_value("new")
            dialog.get_by_label("Куда восстановить").select_option("existing")
            expect(dialog.get_by_label("Целевая база")).to_have_value("")
            dialog.get_by_label("Целевая база").select_option(base)
            confirm_remote=dialog.get_by_role("checkbox",name=re.compile("Подтверждаю замену данных"))
            expect(confirm_remote).to_have_accessible_name(re.compile("Учебная А"))
            confirm_remote.check()
            with page.expect_response("**/api/remote-archives/jobs") as restored:
                dialog.get_by_role("button",name="Восстановить",exact=True).click()
            assert restored.value.request.post_data_json==dict(
                base_id=base,mode="existing",confirm=True,selection=base_ids["Учебная Б"][:8])
            dialog.wait_for(state="hidden")
            page.goto(url+"/#settings/archives")
            page.get_by_role("button",name="Копии",exact=True).click()
            dialog.get_by_text("Учебная Б.dt",exact=True).wait_for()
            dialog.get_by_role("button",name="Выбрать",exact=True).nth(1).click()
            with page.expect_response("**/api/remote-archives/jobs") as downloaded:
                dialog.get_by_role("button",name="Скачать копию").click()
            assert downloaded.value.request.post_data_json==dict(mode="download",selection=base_ids["Учебная Б"][:8])
            dialog.wait_for(state="hidden")
            page.locator("#notice").get_by_role("button",name="Открыть отчёт").click()
            dialog.get_by_role("tab",name="Файлы операции").click()
            attachment=dialog.locator('a[href^="/api/artifacts/"]').first
            with page.expect_download() as downloaded_file:
                attachment.click()
            assert downloaded_file.value.path().read_bytes()==dt.read_bytes()
            dialog.get_by_role("button",name="Закрыть",exact=True).click()
            page.unroute("**/api/remote-archives/catalog")
            page.unroute("**/api/remote-archives/jobs")
            fits(320)
            page.get_by_label("Раздел настроек").select_option("settings/application")
            page.route("**/api/application/check-updates",lambda route:route.fulfill(json={
                "version":"9.0.0","available":True,"installable":True,"service":True,
                "link":"https://github.com/antoha-ndd/dispatcher-1c/releases/tag/v9.0.0",
            }))
            page.route("**/api/application/service",lambda route:route.fulfill(json={
                "installed":False,"running":False,"can_manage":True,"port":8792,
            }))
            page.get_by_role("button",name="Проверить обновления в GitHub").click()
            page.route("**/api/application/stage-update",lambda route:route.fulfill(json={"id":"a"*32,"version":"9.0.0"}))
            page.route("**/api/application/install-update",lambda route:route.fulfill(json={"ok":True,"msi":True}))
            page.route("**/api/health?update=*",lambda route:route.fulfill(json={"update":{"ok":False,"error":"Тест отката"}}))
            with page.expect_request("**/api/application/stage-update") as staged, \
                    page.expect_request("**/api/application/install-update") as installed:
                page.get_by_role("button",name="Установить обновление").click()
            assert staged.value.post_data_json==dict(version="9.0.0",confirm=True)
            assert installed.value.post_data_json==dict(id="a"*32,confirm=True)
            expect(page.locator("#notice")).to_contain_text("Тест отката")
            page.get_by_role("button",name="Показать состояние службы").click()
            page.get_by_role("button",name="Установить службу",exact=True).click()
            expect(dialog.get_by_role("heading",name="Установить службу Windows")).to_be_visible()
            dialog.get_by_role("button",name="Отмена",exact=True).click()
            page.get_by_role("button",name="Открыть меню").click()
            page.get_by_role("link",name="MCP",exact=True).click()
            assert page.locator("#nav a").all_text_contents()[:4]==["Базы","Журнал операций","Расписание","MCP"]
            page.get_by_role("button",name="Выдать токен").click()
            dialog.get_by_label("Владелец").fill("Тестовый аналитик")
            matrix=dialog.get_by_role("table",name="Права по группам")
            choose=lambda name:dialog.get_by_role("button",name=name,exact=True).click()
            choose("Веб-публикация")
            expect(matrix.get_by_label("Чтение · Данные и документы")).to_have_count(0)
            expect(matrix.get_by_text("query_infobase")).to_have_count(0)
            expect(dialog.get_by_role("button",name="Выдать токен")).to_be_disabled()
            dialog.get_by_label("Найти базу").fill("Учебная")
            choose("Учебная А")
            assert matrix.locator(":checked").count()==0
            data_rights=matrix.locator("details").filter(has_text="query_infobase")
            expect(data_rights.locator("summary")).to_contain_text("Запрашивать и изменять данные 1С")
            data_rights.locator("summary").click()
            expect(data_rights.locator("li").filter(has_text="query_infobase")).to_contain_text("Выполнить один запрос")
            expect(data_rights.locator("li").filter(has_text="create_document")).to_contain_text("Создать непроведённый документ")
            expect(matrix.get_by_text("run_infobase_scheduled_job",exact=True)).to_have_count(0)
            for width in (320,390,1280):
                page.set_viewport_size(dict(width=width,height=844))
                assert dialog.evaluate("element => element.scrollWidth <= element.clientWidth")
                assert matrix.evaluate("table => table.scrollWidth <= table.parentElement.clientWidth")
            data_rights.locator("summary").click()
            matrix.get_by_label("Чтение · Данные и документы").check()
            matrix.get_by_label("Чтение · Операции Диспетчера").check()
            choose("Учебная Б")
            expect(matrix.get_by_label("Чтение · Данные и документы")).not_to_be_checked()
            matrix.get_by_label("Чтение · Расширения").check()
            matrix.get_by_label("Запись · Расширения").check()
            matrix.get_by_label("Запись · Расширения").uncheck()
            choose("Диспетчер")
            agent=matrix.locator("details").filter(has_text="manage_1c_agent_service")
            agent.locator("summary").click()
            expect(agent.locator("li").first).to_contain_text("Показать службы агента 1С")
            expect(agent.locator("li").last).to_contain_text("Запустить, остановить или перезапустить")
            matrix.get_by_label("Чтение · Весь реестр баз и группы").check()
            matrix.get_by_label("Чтение · Хранилища архивов").check()
            choose("Windows")
            expect(matrix).to_be_hidden()
            dialog.get_by_label("Профиль ОС").select_option("runner")
            matrix.get_by_label("Запись · Запуск любых программ").check()
            expect(dialog.locator("[data-program-warning]")).to_be_visible()
            dialog.get_by_label("Профиль ОС").select_option("observer")
            expect(matrix.get_by_label("Чтение · v8unpack")).to_have_count(1)
            expect(matrix.get_by_label("Запись · v8unpack")).to_have_count(0)
            expect(matrix.get_by_text("v8unpack_list",exact=True)).to_have_count(1)
            expect(matrix.get_by_text("v8unpack_build",exact=True)).to_have_count(0)
            expect(matrix.get_by_label("Запись · Запуск любых программ")).to_have_count(0)
            expect(dialog.locator("[data-program-warning]")).to_be_hidden()
            matrix.get_by_label("Чтение · Профиль и диагностика").check()
            matrix.get_by_label("Чтение · Сценарии PowerShell").check()
            expect(matrix.get_by_label("Запись · Сценарии PowerShell")).to_have_count(0)
            expect(matrix.get_by_text("os_script_run",exact=True)).to_have_count(0)
            choose("Базы 1С")
            choose("Учебная А")
            expect(matrix.get_by_label("Чтение · Данные и документы")).to_be_checked()
            dialog.locator("[data-access-totals]").click()
            expect(dialog.locator("[data-access-preview]")).to_contain_text("Учебная Б")
            with page.expect_response(lambda r:r.url.endswith("/api/mcp/tokens")) as issued:
                dialog.get_by_role("button",name="Выдать токен").click()
            assert issued.value.ok
            assert issued.value.request.post_data_json["permissions"]=={
                "bases":{base:["data.read","operations.read"],base_ids["Учебная Б"]:["extensions.read"]},
                "common":["registry.read","storage.read"],"windows":["diagnostics.read","scripts.read"]
            }
            secret=dialog.get_by_label("Токен").input_value(timeout=10000)
            assert len(secret)==43
            dialog.get_by_role("button",name="Закрыть",exact=True).last.click()
            expect(dialog).to_be_hidden()
            page.get_by_role("link",name="Журнал MCP",exact=True).click()
            denied=page.request.post(url+"/mcp", headers={"Authorization":"Bearer "+secret}, data={
                "jsonrpc":"2.0","id":1,"method":"tools/call",
                "params":{"name":"query_infobase","arguments":{"base_id":base_ids["Учебная Б"],"query":"SELECT 1"}},
            })
            assert denied.json()["result"]["isError"]
            status=page.request.post(url+"/mcp", headers={"Authorization":"Bearer "+secret}, data={
                "jsonrpc":"2.0","id":2,"method":"tools/call",
                "params":{"name":"get_operation_status","arguments":{"job_id":job_id}},
            })
            assert json.loads(status.json()["result"]["content"][0]["text"])["job"]["id"]==job_id
            expect(page.get_by_role("cell",name="Отказано в доступе")).to_be_visible(timeout=10000)
            event=page.get_by_role("row").filter(has_text="query_infobase")
            expect(event).to_contain_text("Тестовый аналитик")
            expect(event).to_contain_text("Учебная Б")
            assert page.locator("#content").get_by_text(secret,exact=False).count()==0
            fits(320)
            page.get_by_role("link",name="Токены доступа",exact=True).click()
            issued_tools=page.get_by_role("row").filter(has_text="Тестовый аналитик").locator(".mcp-review")
            issued_tools.locator("summary").click()
            expect(issued_tools).to_contain_text("Чтение · Расширения")
            expect(issued_tools).not_to_contain_text("Запись · Расширения")
            page.get_by_role("button",name="Проверить права").click()
            extension_access=dialog.locator("details").filter(has_text="Учебная Б")
            extension_access.locator("summary").click()
            expect(extension_access).to_contain_text("check_infobase_extension_applicability")
            expect(extension_access).to_contain_text("Проверить применимость")
            expect(extension_access).not_to_contain_text("set_infobase_extensions_active")
            dialog.get_by_role("button",name="Закрыть",exact=True).last.click()
            page.get_by_role("button",name="Отозвать",exact=True).click()
            dialog.get_by_role("button",name="Отозвать",exact=True).click()
            page.get_by_role("link",name="Журнал MCP",exact=True).click()
            expect(page.get_by_role("cell",name="Отзыв токена")).to_be_visible()
            assert page.request.get(url+"/mcp",headers={"Authorization":"Bearer "+secret}).status==401
            page.get_by_role("button",name="Выдать токен").click()
            dialog.get_by_label("Владелец").fill("Тестовый администратор")
            dialog.get_by_label("Режим доступа").select_option("super")
            expect(dialog.get_by_role("table",name="Права по группам")).to_be_hidden()
            with page.expect_response(lambda r:r.url.endswith("/api/mcp/tokens")) as issued:
                dialog.get_by_role("button",name="Выдать токен").click()
            assert issued.value.ok and issued.value.request.post_data_json["super_access"] is True
            secret=dialog.get_by_label("Токен").input_value(timeout=10000)
            dialog.get_by_role("button",name="Закрыть",exact=True).last.click()
            response=page.request.post(url+"/mcp",headers={"Authorization":"Bearer "+secret},data={
                "jsonrpc":"2.0","id":1,"method":"tools/call",
                "params":{"name":"list_registered_infobases"},
            })
            rows=json.loads(response.json()["result"]["content"][0]["text"])["infobases"]
            assert any(row["name"]=="Веб-публикация" for row in rows)
            page.get_by_role("link",name="Токены доступа",exact=True).click()
            expect(page.get_by_text("Супер-токен · полный доступ",exact=True)).to_be_visible()
            page.get_by_role("link",name="Связи диспетчеров",exact=True).click()
            expect(page.locator("#node-save")).to_be_visible()
            expect(page.locator("#node-save [name=enabled]")).not_to_be_checked()
            expect(page.get_by_label("Текущий диспетчер")).to_be_enabled()
            fits(320)
            direct="https://1cfresh.com/downloads/platform/setuptc_8.3.27.2074_x86-64.exe"
            page.route("**/api/platform/thin-client/catalog",lambda route:route.fulfill(json={
                "versions":[{"version":"8.3.27.2074","downloads":{"x64":direct}}]}))
            page.goto(url+"/#settings/platform")
            expect(page.get_by_text("Нет сохранённых дистрибутивов")).to_be_visible()
            page.route("**/api/platform/thin-client/download",lambda route:route.fulfill(
                status=400,json={"error":"Дистрибутив недоступен на сайте 1С."}))
            with page.expect_response(lambda r:r.url.endswith("/thin-client/download")) as response:
                page.get_by_role("button",name="Скачать x64").click()
            assert response.value.request.post_data_json=={
                "version":"8.3.27.2074","architecture":"x64","url":direct
            }
            distribution=root/"setuptc64_8_3_27_2074.zip"
            with zipfile.ZipFile(distribution,"w") as archive:
                archive.writestr("setup.exe",b"MZ")
            page.get_by_role("button",name="Добавить файл").click()
            dialog.get_by_label("Файл дистрибутива").fill(str(distribution))
            dialog.get_by_role("button",name="Сохранить",exact=True).click()
            expect(dialog).to_be_hidden()
            expect(page.locator("td").filter(has_text="Windows x64").last).to_be_visible()
            fits(320)
            page.reload()
            link=page.get_by_role("link",name="Скачать файл")
            with page.expect_download() as downloaded:
                link.click()
            assert downloaded.value.suggested_filename==distribution.name
            with zipfile.ZipFile(downloaded.value.path()) as archive:
                assert archive.namelist()==["setup.exe"]
                assert archive.read("setup.exe")==b"MZ"
            web_a, web_b = (desk.post("/api/bases",dict(kind="file",name=name,
                connection=str(root/alias)))["id"] for name,alias in (("Веб А","web_a"),("Веб Б","web_b")))
            for base_id in (web_a,web_b):
                desk.remember_configuration(base_id,dict(Name="УчебнаяКонфигурация",Version="1.0"))
            conf=root/"httpd.conf"
            conf.write_text("# isolated browser test",encoding="utf-8")
            page.set_viewport_size(dict(width=1280,height=800))
            page.goto(url+"/#settings/publications")
            page.get_by_role("button",name="Добавить веб-сервер").click()
            dialog.get_by_label("Название").fill("Тестовый Apache")
            dialog.get_by_label("Веб-сервер",exact=True).select_option("apache24")
            editor=dialog.locator("textarea[name=restart_script]")
            assert "$httpd -k restart" in editor.input_value()
            editor.fill("Write-Output 'custom'")
            dialog.get_by_label("Веб-сервер",exact=True).select_option("iis")
            expect(editor).to_have_value("Write-Output 'custom'")
            dialog.get_by_role("button",name="Сгенерировать сценарий").click()
            assert "W3SVC" in editor.input_value()
            dialog.get_by_label("Веб-сервер",exact=True).select_option("apache24")
            assert "$httpd -k restart" in editor.input_value()
            expect(dialog.get_by_label("Адрес веб-сервера")).to_have_count(0)
            dialog.get_by_label("Корневая папка публикаций").fill(str(root/"published"))
            dialog.get_by_label("Файл конфигурации Apache").fill(str(conf))
            dialog.get_by_role("button",name="Сохранить",exact=True).click()
            expect(dialog).to_be_hidden()
            expect(page.get_by_text("Тестовый Apache",exact=True)).to_be_visible()
            page.goto(url+"/#bases")
            page.get_by_role("button",name="Действия базы «Веб А»").click()
            page.get_by_role("group",name="Действия базы «Веб А»").get_by_role("button",name="Веб-публикация",exact=True).click()
            dialog.get_by_role("button",name="Настроить публикацию").click()
            expect(dialog.get_by_label("Имя публикации")).to_have_value("web_a")
            dialog.get_by_label("Имя публикации").fill("web-a")
            dialog.get_by_label("Имя публикации").blur()
            expect(dialog.get_by_label("Имя публикации")).to_have_value("web-a")
            dialog.get_by_role("button",name="Сохранить",exact=True).click()
            expect(dialog).to_be_hidden()
            page.get_by_role("button",name="Действия базы «Веб А»").click()
            page.get_by_role("group",name="Действия базы «Веб А»").get_by_role("button",name="Веб-публикация",exact=True).click()
            dialog.get_by_role("button",name="Опубликовать или обновить публикацию").click()
            dialog.locator('[name="confirm"]').check()
            page.route("**/api/jobs",lambda route:route.fulfill(json={"id":"b"*32}))
            with page.expect_response(lambda r:r.url.endswith("/api/jobs")) as response:
                dialog.get_by_role("button",name="Поставить в очередь").click()
            assert response.value.request.post_data_json=={
                "base_id":web_a,"action":"publication_publish","confirm":True
            }
            expect(dialog).to_be_hidden()
            page.unroute("**/api/jobs")
            existing=root/"published"/"web-b"
            existing.mkdir(parents=True)
            (existing/"default.vrd").write_text(
                f'<point xmlns="http://v8.1c.ru/8.3/virtual-resource-system" base="/web-b" '
                f'ib="File=&quot;{root / "web_b"}&quot;;" enable="false">'
                '<httpServices publishByDefault="true" publishExtensionsByDefault="true"/>'
                '</point>',encoding="utf-8")
            conf.write_text(f'Alias "/web-b" "{existing.as_posix()}"\n',encoding="utf-8")
            page.get_by_role("button",name="Действия базы «Веб Б»").click()
            page.get_by_role("group",name="Действия базы «Веб Б»").get_by_role("button",name="Веб-публикация",exact=True).click()
            expect(dialog.get_by_text("Зарегистрирована",exact=True)).to_be_visible()
            dialog.get_by_role("button",name="Настроить публикацию").click()
            expect(dialog.get_by_label("Имя публикации")).to_have_value("web-b")
            expect(dialog.get_by_label("HTTP-сервисы по умолчанию",exact=True)).to_be_checked()
            expect(dialog.get_by_label("Клиентские приложения",exact=True)).not_to_be_checked()
            dialog.get_by_role("button",name="Закрыть",exact=True).click()
            page.get_by_role("checkbox",name="Отметить базу «Веб А»").check()
            page.get_by_role("checkbox",name="Отметить базу «Веб Б»").check()
            page.get_by_role("button",name="Ещё действия").click()
            page.get_by_role("button",name="Настроить публикации").click()
            expect(dialog.get_by_label("Веб А",exact=True)).to_have_value("web-a")
            expect(dialog.get_by_label("Веб Б",exact=True)).to_have_value("web-b")
            dialog.get_by_role("button",name="Сохранить",exact=True).click()
            expect(dialog).to_be_hidden()
            page.get_by_role("button",name="Ещё действия").click()
            page.get_by_role("group",name="Ещё действия").get_by_role("button",name="Проверить публикацию").click()
            expect(dialog.get_by_text("/web-a/",exact=True)).to_be_visible()
            expect(dialog.get_by_text("/web-b/",exact=True)).to_be_visible()
            with page.expect_response(lambda r:r.url.endswith("/api/jobs/batch")) as response:
                dialog.get_by_role("button",name="Поставить в очередь").click()
            assert response.value.ok
            assert set(response.value.request.post_data_json["base_ids"])=={web_a,web_b}
            assert len(response.value.json()["ids"])==2
            page.goto(url+"/#settings/publications")
            expect(page.get_by_role("heading",name="Найденные публикации")).to_be_visible()
            inventory=page.get_by_role("row").filter(has_text="/web-b")
            expect(inventory.get_by_role("button",name="Веб Б",exact=True)).to_be_visible()
            expect(inventory.get_by_text("HTTP расширений",exact=False)).to_be_visible()
            page.goto(url+"/#bases")
            page.get_by_role("button",name="Действия базы «Веб А»",exact=True).click()
            page.get_by_role("button",name="Отправить архивы",exact=True).click()
            dialog.get_by_label("Какие архивы отправить").select_option("latest")
            with page.expect_response(lambda r:r.url.endswith("/api/jobs")) as sent:
                dialog.get_by_role("button",name="Поставить в очередь").click()
            assert sent.value.ok and sent.value.request.post_data_json["archive_mode"]=="latest"
            destination=sent.value.request.post_data_json["storage_id"]
            dialog.wait_for(state="hidden")
            page.goto(url+"/#bases")
            if page.get_by_role("button",name="Снять отметки").is_visible():
                page.get_by_role("button",name="Снять отметки").click()
            page.get_by_role("checkbox",name="Отметить базу «Веб Б»").check()
            page.get_by_role("button",name="Ещё действия").click()
            page.get_by_role("group",name="Ещё действия").get_by_role("button",name="Отправить архивы").click()
            with page.expect_response(lambda r:r.url.endswith("/api/jobs/batch")) as batch:
                dialog.get_by_role("button",name="Поставить в очередь").click()
            assert batch.value.ok and batch.value.request.post_data_json["storage_id"]==destination
            dialog.wait_for(state="hidden")
            page.goto(url+"/#schedules")
            page.get_by_role("button",name="Добавить расписание").click()
            dialog.get_by_role("combobox",name="Операция 1",exact=True).select_option("send_archives")
            dialog.get_by_role("checkbox",name="Веб А",exact=True).check()
            with page.expect_response(lambda r:r.url.endswith("/api/group-schedules")) as schedule:
                dialog.get_by_role("button",name="Сохранить расписание").click()
            assert schedule.value.ok and schedule.value.request.post_data_json["storage_id"]==destination
            browser.close()
            assert not errors,errors
    finally:
        proc.terminate()
        proc.wait(timeout=15)
    print("PASS Chromium: job journal, bulk updates, copies, scheduling, settings, MCP, thin clients and publications.")


if __name__=="__main__":
    with tempfile.TemporaryDirectory(prefix="dispatcher-browser-") as temp:
        verify(Path(temp))
