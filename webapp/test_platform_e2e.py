"""Explicit Windows acceptance run: python -B test_platform_e2e.py [--keep].

Creates its own supplier configuration, release, extension and customer database.
No existing infobase, release account or Dispatcher profile is used.
"""
import argparse
from pathlib import Path
import json
import re
import shutil
import subprocess
import tempfile
import uuid
from unittest.mock import patch
from xml.dom import minidom
from xml.etree import ElementTree as ET

from app import Desk
import engine
import releases


PRODUCT = "DispatcherAcceptance"
SUPPLIER = "DispatcherTest"
EXTENSION = "EF_DispatcherTest"
FIRST = "1.0.0.1"
SECOND = "1.0.0.2"
THIRD = "1.0.0.3"


def check(condition, message):
    if not condition:
        raise AssertionError(message)


def create_database(root, name, platform):
    path = root / name
    path.mkdir()
    log = root / (name + "-create.log")
    result = root / (name + "-create.result")
    run = subprocess.run(
        [platform, "CREATEINFOBASE", "File=.;", "/DisableStartupDialogs",
         "/DisableStartupMessages", "/Out", str(log), "/DumpResult", str(result)],
        cwd=path, stdin=subprocess.DEVNULL, creationflags=subprocess.CREATE_NO_WINDOW,
        timeout=120)
    check(run.returncode == 0 and result.is_file() and engine.read_text(result).strip() == "0",
          engine.read_text(log) if log.is_file() else f"CREATEINFOBASE {run.returncode}")
    check((path / "1Cv8.1CD").is_file(), "1C did not create its database")
    return dict(name=name, kind="file", connection=str(path), platform=platform, user="", secret=b"")


def fixture_version(source, version):
    xml = source / "Configuration.xml"
    doc = minidom.parse(str(xml))
    properties = doc.getElementsByTagName("Properties")[0]
    for key, value in (("Name", PRODUCT), ("Vendor", SUPPLIER), ("Version", version)):
        node = properties.getElementsByTagName(key)[0]
        for child in list(node.childNodes):
            node.removeChild(child)
        node.appendChild(doc.createTextNode(value))
    xml.write_bytes(doc.toxml(encoding="UTF-8"))


def add_client_probe(source, marker):
    """Observe the supplied /C argument and the DB version from an actual client."""
    ext = source / "Ext"
    ext.mkdir()
    bsl_path = str(marker).replace('"', '""')
    (ext / "ManagedApplicationModule.bsl").write_text(f'''
Процедура ПриНачалеРаботыСистемы()
    Текст = Новый ЗаписьТекста("{bsl_path}", КодировкаТекста.UTF8);
    Текст.ЗаписатьСтроку(Метаданные.Версия);
    Текст.ЗаписатьСтроку(ПараметрЗапуска);
    Текст.Закрыть();
    ЗавершитьРаботуСистемы(Ложь);
КонецПроцедуры
''', encoding="utf-8-sig")


def add_bsp_probe(source, handlers_marker, confirmation_marker):
    """Provide deterministic BSP API responses through the real COM connector."""
    markers = [str(path).replace('"', '""') for path in (handlers_marker, confirmation_marker)]
    modules = {
        "ОбновлениеИнформационнойБазы": f'''
Функция НеобходимоОбновлениеИнформационнойБазы() Экспорт
    Возврат Ложь;
КонецФункции

Функция ОтложенноеОбновлениеЗавершено() Экспорт
    Возврат Метаданные.Версия = "{THIRD}";
КонецФункции
''',
        "ОбновлениеИнформационнойБазыВызовСервера": f'''
Функция ВыполнитьОбновлениеИнформационнойБазы(ВыполнятьОтложенныеОбработчики = Ложь) Экспорт
    Текст = Новый ЗаписьТекста("{markers[0]}", КодировкаТекста.UTF8, , Истина);
    Текст.ЗаписатьСтроку(Метаданные.Версия);
    Текст.Закрыть();
    Возврат "Успешно";
КонецФункции
''',
        "ОбновлениеИнформационнойБазыСлужебный": f'''
Функция ТребуетсяПроверитьЛегальностьПолученияОбновления() Экспорт
    ФайлПодтверждения = Новый Файл("{markers[1]}");
    Возврат Не ФайлПодтверждения.Существует();
КонецФункции
''',
        "ОбновлениеКонфигурации": f'''
Функция ЕстьПраваНаУстановкуОбновления() Экспорт
    Возврат Истина;
КонецФункции

Процедура ЗавершитьОбновление(Результат, Почта, Администратор) Экспорт
    Текст = Новый ЗаписьТекста("{markers[1]}", КодировкаТекста.UTF8, , Истина);
    Текст.ЗаписатьСтроку(Метаданные.Версия);
    Текст.Закрыть();
КонецПроцедуры
''',
    }
    configuration = source / "Configuration.xml"
    doc = minidom.parse(str(configuration))
    children = doc.getElementsByTagName("ChildObjects")[0]
    attrs = " ".join(f'{key}="{doc.documentElement.getAttribute(key)}"' for key in doc.documentElement.attributes.keys())
    for name,bsl in modules.items():
        child = doc.createElement("CommonModule")
        child.appendChild(doc.createTextNode(name))
        children.appendChild(child)
        module = source / "CommonModules" / name / "Ext" / "Module.bsl"
        module.parent.mkdir(parents=True)
        module.parent.parent.with_suffix(".xml").write_text(
            f'<MetaDataObject {attrs}><CommonModule uuid="{uuid.uuid4()}"><Properties><Name>{name}</Name>'
            '<Server>true</Server><ExternalConnection>true</ExternalConnection><ReturnValuesReuse>DontUse</ReturnValuesReuse>'
            '</Properties></CommonModule></MetaDataObject>', encoding="utf-8")
        module.write_text(bsl, encoding="utf-8-sig")
    configuration.write_bytes(doc.toxml(encoding="UTF-8"))


def make_extension(clean_xml, dest):
    """Generate an independent patch with fresh object IDs and no borrowed objects."""
    doc = minidom.parse(str(clean_xml))
    cfg = doc.getElementsByTagName("Configuration")[0]
    cfg.setAttribute("uuid", str(uuid.uuid4()))
    for node in cfg.getElementsByTagName("xr:ObjectId"):
        node.firstChild.data = str(uuid.uuid4())
    props = cfg.getElementsByTagName("Properties")[0]
    mode = props.getElementsByTagName("ConfigurationExtensionCompatibilityMode")[0].firstChild.data
    for node in (props, cfg.getElementsByTagName("ChildObjects")[0]):
        for child in list(node.childNodes):
            node.removeChild(child)
    fields = (("ObjectBelonging", "Adopted"), ("Name", EXTENSION),
              ("ConfigurationExtensionPurpose", "Patch"),
              ("KeepMappingToExtendedConfigurationObjectsByIDs", "true"),
              ("NamePrefix", "EFTest_"), ("ConfigurationExtensionCompatibilityMode", mode),
              ("ScriptVariant", "Russian"), ("Vendor", SUPPLIER), ("Version", "1.0.0.1"))
    for name, value in fields:
        node = doc.createElement(name)
        node.appendChild(doc.createTextNode(value))
        props.appendChild(node)
    dest.mkdir()
    (dest / "Configuration.xml").write_bytes(doc.toxml(encoding="UTF-8"))


def check_support_restore(desk, root, platform, baseline, different_release):
    customer=create_database(root,"support-customer",platform)
    engine.designer(customer,platform,["/LoadCfg",baseline,"/UpdateDBCfg"],root,"support-install")
    base_id=desk.post("/api/bases",customer)["id"]

    def audit(main,applied,automatic):
        job_id=desk.post("/api/jobs",dict(base_id=base_id,action="check_support"))["id"]
        check(desk.tick(),"Support diagnosis was not admitted")
        detail=desk.detail(job_id)
        facts=detail["facts"]
        check(detail["job"]["status"]=="success",detail["log"])
        check((facts["main_support"],facts["database_support"],facts["automatic_update"])==(main,applied,automatic),detail["log"])
        check(not detail["artifacts"],detail["log"])

    audit("full","full",True)
    engine.designer(customer,platform,["/ManageCfgSupport","-disableSupport","-force"],root,"support-disable")
    audit("unsupported","full",False)
    engine.designer(customer,platform,["/UpdateDBCfg"],root,"support-apply-unsupported")
    audit("unsupported","unsupported",False)
    settings=root/"support-merge.xml"
    settings.write_text('''<Settings xmlns="http://v8.1c.ru/8.3/config/merge/settings" version="1.1">
  <Objects><Configuration><MergeRule>DoNotMerge</MergeRule></Configuration></Objects>
</Settings>''',encoding="utf-8")
    engine.designer(customer,platform,["/MergeCfg",baseline,"-Settings",settings,"-EnableSupport"],root,"support-enable-editing")
    engine.designer(customer,platform,["/UpdateDBCfg"],root,"support-apply-editable")
    editable=root/"editable.cf"
    engine.designer(customer,platform,["/DumpDBCfg",editable],root,"support-export-editable")
    audit("editable","editable",False)

    def restore(package, expected_status):
        package_id=desk.post("/api/packages",{"path":str(package)})["id"]
        job_id=desk.post("/api/jobs",dict(base_id=base_id,action="restore_support",package_id=package_id,confirm=True))["id"]
        check(desk.tick(),"Support restoration was not admitted")
        detail=desk.detail(job_id)
        check(detail["job"]["status"]==expected_status,detail["log"])
        return detail

    rejected=restore(editable,"error")
    check("Файл не устанавливает режим полной поддержки" in rejected["job"]["message"] and not rejected["artifacts"],rejected["log"])
    rejected=restore(different_release,"error")
    check("Требуется полная поставка конфигурации" in rejected["job"]["message"] and not rejected["artifacts"],rejected["log"])
    restored=restore(baseline,"success")
    check(restored["facts"]["verified_version"]==FIRST,restored["log"])
    check([entry["kind"] for entry in restored["artifacts"]]==["dt"],restored["log"])
    with patch("maintenance.session_guard",side_effect=AssertionError("No session changes expected on an already supported base")):
        skipped=restore(different_release,"success")
    check("Восстановление не требуется" in skipped["job"]["message"],skipped["log"])
    check(not skipped["artifacts"] and not any(step["code"]=="support-restore" for step in skipped["steps"]),skipped["log"])


def run(root, platform):
    supplier = create_database(root, "supplier", platform)
    customer = create_database(root, "customer", platform)
    catalog = root / "catalog"
    catalog.mkdir()
    source = root / "configuration"
    source.mkdir()

    def build(args, label):
        print("1C:", label, flush=True)
        return engine.designer(supplier, platform, args, root, label)

    build(["/DumpConfigToFiles", source], "empty")
    original = ET.parse(source / "Configuration.xml")
    children = original.find(".//{*}ChildObjects")
    check(children is not None and all(x.tag.endswith("}Language") for x in children)
          and not list(source.rglob("*.bsl")), "Fresh infobase contains application objects or code")
    baseline = root / "baseline.cf"
    extension_source = root / "extension"
    make_extension(source / "Configuration.xml", extension_source)
    client_marker = root / "client-observed.txt"
    handlers_marker = root / "bsp-handlers.txt"
    confirmation_marker = root / "bsp-confirmation.txt"
    previous_version = ""
    previous_cf = None
    for version in (FIRST, SECOND, THIRD):
        if version == SECOND:
            add_client_probe(source, client_marker)
            add_bsp_probe(source, handlers_marker, confirmation_marker)
        fixture_version(source, version)
        build(["/LoadConfigFromFiles", source, "/UpdateDBCfg"], f"build-{version}")
        distribution = baseline if version == FIRST else root / (version + ".cf")
        args = ["/CreateDistributionFiles", "-cffile", distribution]
        if previous_cf is not None:
            release = catalog / version
            release.mkdir()
            args += ["-cfufile", release / "update.cfu", "-f", previous_cf]
            (release / "1cv8.mft").write_text(f"Name={PRODUCT}\nVendor={SUPPLIER}\nVersion={version}\n")
            (release / "UpdInfo.txt").write_text(f"Version={version}\nFromVersions={previous_version}\n")
        build(args, f"supplier-{version}")
        previous_version, previous_cf = version, distribution
    engine.designer(customer, platform, ["/LoadCfg", baseline, "/UpdateDBCfg"], root, "install-v1")

    # Redirect the initial catalog scan, keeping the real user template tree out of this run.
    with patch("engine.template_root", return_value=str(catalog)):
        desk = Desk(root / "dispatcher")
        desk.post("/api/settings",dict(dt_zip=False))
    check_support_restore(desk,root,platform,baseline,root/(SECOND+".cf"))
    base_id = desk.post("/api/bases", dict(customer, run_bsp=True, after_update_backup=True))["id"]

    def job(action, card=base_id, **options):
        ident = desk.post("/api/jobs", dict(base_id=card, action=action, **options))["id"]
        check(desk.tick(), "No operation was admitted")
        detail = desk.detail(ident)
        print(action, detail["job"]["status"], detail["job"]["message"], flush=True)
        check(detail["job"]["status"] == "success", detail["log"])
        return detail

    def current(expected, stage):
        meta = engine.configuration(customer, platform, root, stage)
        check(meta == dict(Name=PRODUCT, Vendor=SUPPLIER, Version=expected), str(meta))

    def listed(expected, card=base_id):
        base = next(row for row in desk.state()["bases"] if row["id"] == card)
        check((base["config_name"],base["config_version"]) == (PRODUCT,expected),
              f"Registry configuration: {base['config_name']} {base['config_version']}, expected {PRODUCT} {expected}")

    def artifact_file(report, kind, purpose):
        artifacts = report["artifacts"]
        check(len(artifacts) == 1 and artifacts[0]["kind"] == kind, str(artifacts))
        artifact = artifacts[0]
        with desk.db() as db:
            path = Path(db.execute("SELECT path FROM artifacts WHERE id=?", (artifact["id"],)).fetchone()[0])
        check(path.is_relative_to(desk.root / "backups") and f"_{purpose}_" in path.name, str(path))
        return artifact["id"], path

    current(FIRST, "before")
    desk.post("/api/settings",dict(dt_zip=True))
    backup = job("backup")
    desk.post("/api/settings",dict(dt_zip=False))
    listed(FIRST)
    check(any(stage["method"] == "Конфигуратор" and stage["platform_result"] == "0" for stage in backup["steps"]),
          "The backup report is missing the confirmed Configurator result")
    initial_dt, _ = artifact_file(backup, "dt_zip", "backup")
    check(SECOND in job("find")["job"]["message"], "Fixture CFU was not offered")
    # Bound client startup for unattended test runs. All 1C processes remain real.
    actual_run = subprocess.run
    def bounded_run(*args, **kwargs):
        kwargs.setdefault("timeout", 120)
        ui = subprocess.STARTUPINFO()
        ui.dwFlags |= subprocess.STARTF_USESHOWWINDOW
        ui.wShowWindow = subprocess.SW_HIDE
        kwargs.setdefault("startupinfo", ui)
        return actual_run(*args, **kwargs)

    actual_designer=engine.designer
    transitions=[]
    def observe_transition(base,platform,options,folder,step,**kwargs):
        if step=="update":
            card=next(row for row in desk.state(live=True)["bases"] if row["id"]==base_id)
            transitions.append((card["update_from_version"],card["update_to_version"]))
        return actual_designer(base,platform,options,folder,step,**kwargs)

    with patch.object(subprocess, "run", bounded_run), patch.object(engine,"designer",side_effect=observe_transition):
        applied = job("auto_update", confirm=True, override={"bsp_mode":"client"})
    check(transitions==[(FIRST,SECOND)],f"Unexpected running transition: {transitions}")
    artifact_file(applied, "dt", "before-change")
    expected_args = "ЗапуститьОбновлениеИнформационнойБазы;ВыполнитьОбновлениеИЗавершитьРаботу"
    check(client_marker.is_file() and engine.read_text(client_marker).splitlines() ==
          [SECOND, expected_args], "1C did not observe the released DB version and /C argument")
    monitor = next(stage["bsp_monitor"] for stage in applied["steps"] if stage["code"] == "bsp-client")
    check(monitor["state"] == "exited" and monitor["exit_code"] == 0
          and monitor["application"]["state"] == "deferred_pending", str(monitor))
    current(SECOND, "after-update")
    listed(SECOND)
    _, backup_path = artifact_file(job("backup"), "dt", "backup")
    job("restore", artifact_id=initial_dt, confirm=True)
    current(FIRST, "after-restore")
    listed(FIRST)

    recovery_parent = root / "recovery location"
    recovery_parent.mkdir()
    recovered = dict(customer, name="disaster recovery", connection=str(recovery_parent / "new-base"))
    external_dt = root / "external.dt"
    shutil.copyfile(backup_path, external_dt)
    recorded = desk.post("/api/backups/import", {"path": str(external_dt), "base_id": base_id})
    external_dt.unlink()
    restore_id=desk.post("/api/backups/restore-new",dict(base_id=base_id,artifact_id=recorded["id"],
                         name=recovered["name"],connection=recovered["connection"],confirm=True))["id"]
    check(desk.tick(),"Restore to a new base was not admitted")
    restored=desk.detail(restore_id)
    check(restored["job"]["status"]=="success",restored["log"])
    recovery_meta = engine.configuration(recovered, platform, root, "after-disaster-recovery")
    check(recovery_meta == dict(Name=PRODUCT, Vendor=SUPPLIER, Version=SECOND), str(recovery_meta))

    ef = catalog / (EXTENSION + ".cfe")
    build(["/LoadConfigFromFiles", extension_source, "-Extension", EXTENSION], "build-extension")
    build(["/DumpCfg", ef, "-Extension", EXTENSION], "export-extension")
    desk.post("/api/packages", {"path": str(ef)})
    package = next(p for p in desk.state()["packages"] if p["path"] == str(ef))
    for action, expected in (("apply_patch", True), ("revoke_patch", False)):
        selected = {"package_id": package["id"]} if expected else {"extension": EXTENSION}
        job(action, **selected, confirm=True)
        listing = engine.designer(customer, platform, ["/DumpDBCfgList", "-AllExtensions"],
                                  root, action + "-inventory")
        present = re.search(r"(?<!\w)" + re.escape(EXTENSION) + r"(?!\w)", listing) is not None
        check(present == expected, f"{action}: extension inventory {listing!r}")

    engine.designer(customer,platform,["/LoadCfg",root/(THIRD+".cf")],root,"unapplied-main")
    check(engine.pending_changes(customer,platform,root,"pending-before-preview"),"Fixture main configuration was applied")
    installed=engine.applied_configuration(customer,platform,root,"original-db")
    check(installed["Version"]==FIRST,str(installed))
    with desk.db() as db:
        db.execute("INSERT INTO pending_config VALUES(?,?,?)",(base_id,json.dumps(installed),backup["job"]["id"]))

    next_package=next(p["id"] for p in desk.state()["packages"] if p["kind"]=="CFU" and p["version"]==SECOND)
    failed_id=desk.post("/api/jobs",dict(base_id=base_id,action="update",package_id=next_package,
                        confirm=True,override={"rollback":True}))["id"]
    designer=engine.designer
    def interrupt_update(base,platform,options,folder,step,**kwargs):
        if step=="update":
            check(not engine.pending_changes(base,platform,folder,"before-injected-error"),"Main configuration was not reset")
            raise ValueError("Injected update failure")
        return designer(base,platform,options,folder,step,**kwargs)

    with patch.object(engine,"designer",side_effect=interrupt_update):
        check(desk.tick(),"Failing update was not admitted")
    failed=desk.detail(failed_id)
    check(failed["job"]["status"]=="error" and "Восстановление предоперационной DT выполнено" in failed["log"],failed["log"])
    current(THIRD,"after-failed-update")
    check(next(b for b in desk.state()["bases"] if b["id"]==base_id)["pending_config"]==backup["job"]["id"],
          "Rollback did not restore the pending configuration record")

    with patch.object(subprocess, "run", bounded_run), patch("releases.latest",side_effect=TimeoutError("ИТС недоступен")):
        preview=job("plan_update",prepare=True)
        check(preview["facts"]["update_preview"]["route"]==[SECOND,THIRD],preview["log"])
    current(THIRD,"after-preview")
    client_marker.unlink()
    with patch.object(subprocess,"run",bounded_run), patch("releases.latest",side_effect=AssertionError("Approval recomputed its route")):
        chain=job("update_latest",confirm=True,preview_id=preview["job"]["id"])
    check("Используются локальные пакеты" in chain["job"]["message"],chain["log"])
    current(THIRD, "after-chain")
    listed(THIRD)
    check(not client_marker.exists(), "The COM chain started the client")
    check(engine.read_text(handlers_marker).splitlines() == [THIRD], "Expected one COM handler call on the final release")
    check(engine.read_text(confirmation_marker).splitlines() == [THIRD], "Expected one COM confirmation on the final release")
    with desk.db() as db:
        children = [row["id"] for row in db.execute(
            "SELECT id, args FROM jobs WHERE action='update' ORDER BY rowid")
            if json.loads(row["args"]).get("parent_id") == chain["job"]["id"]]
    check(len(children) == 2, f"Expected exactly two transition reports, found {len(children)}")
    for step, (child_id, before, after) in enumerate(zip(children, (FIRST, SECOND), (SECOND, THIRD)), 1):
        child = desk.detail(child_id)
        check(child["job"]["status"] == "success", child["log"])
        bsp_steps = [stage for stage in child["steps"] if stage["method"] == "Клиент 1С" or stage["code"] == "bsp-update"]
        check(len(bsp_steps) == int(step==2), f"Unexpected BSP stages: {bsp_steps}")
        if bsp_steps:
            monitor = bsp_steps[0]["bsp_monitor"]
            check(monitor["state"] == "exited" and monitor["application"]["state"] == "confirmed", str(monitor))
        check(child["facts"]["source_version"] == before and child["facts"]["verified_version"] == after,
              "The transition report is missing the verified versions")
        check(f"{before} → {after}" in chain["log"], chain["log"])
        check(len(child["artifacts"]) == int(step==1), f"Unexpected transition artifacts: {child}")
        check(any(stage["code"]=="return-to-db-config" for stage in child["steps"])==(step==1),
              "The return to DB configuration ran on the wrong transition")
        if step==1:
            _, saved_cf = artifact_file(child, "cf", "main-before-reset")
            engine.designer(recovered,platform,["/LoadCfg",saved_cf],root,"restore-saved-main")
            check(engine.configuration_from_files(recovered,platform,root,"saved-main")["Version"]==THIRD,
                  "The saved CF did not contain the unapplied configuration")
    _, saved = artifact_file(chain, "dt", "before-change")
    engine.designer(recovered,platform,["/RestoreIB",saved],root,"read-chain-backup")
    restored=engine.applied_configuration(recovered,platform,root,"chain-predecessor")
    check(restored==dict(Name=PRODUCT,Vendor=SUPPLIER,Version=FIRST),str(restored))


def check_public_catalog(platform):
    """Verify anonymous release and patch metadata against the actual 1C service."""
    data = releases.check(dict(product="HRM", version="3.1.39.53",
                               platform=Path(platform).parent.parent.name))
    check(data["version"] and data["sequence_count"] > 0, str(data["message"]))
    check("Каталог исправлений недоступен" not in data["message"], data["message"])
    print("Release catalog:", data["version"], "sequence:", data["sequence_count"],
          "patch records:", len(data["patches"]), flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--keep", action="store_true", help="retain this run's temporary directory")
    parser.add_argument("--catalog", action="store_true",
                        help="also request anonymous release metadata from 1C")
    args = parser.parse_args()
    platform = engine.default_platform(engine.platforms())
    if not platform:
        parser.error("An installed 1C:Enterprise 8 platform is required")
    root = Path(tempfile.mkdtemp(prefix="dispatcher-platform-e2e-")).resolve()
    print("Fixture:", root, "Platform:", platform, flush=True)
    try:
        run(root, platform)
        if args.catalog:
            check_public_catalog(platform)
        print("PASS", flush=True)
    finally:
        if not args.keep:
            shutil.rmtree(root)
