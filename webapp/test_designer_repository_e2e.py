"""Explicit acceptance run. Creates a disposable database and two local repositories."""
from pathlib import Path
import tempfile

from app import Desk
import designer_repository
import engine
import mcp_access
from test_platform_e2e import EXTENSION, FIRST, SECOND, create_database, fixture_version, make_extension


def run(root):
    desk = Desk(root / "dispatcher")
    platform = desk.default
    print("Designer", platform, flush=True)
    base = create_database(root, "demo", platform)

    def batch(argv, step):
        return engine.designer(base, platform, argv, root, step, timeout=90)

    def profile(name, extension):
        path = root / name
        path.mkdir()
        return dict(path=str(path), extension=extension, user="Tester", password="test-local")

    main = profile("main", "")
    patch = profile("patch", EXTENSION)
    base_id = desk.post("/api/bases", dict(base, repositories=dict(main=main, extensions=[patch])))["id"]
    token = desk.post("/api/mcp/tokens", dict(owner="Testing", tools=list(designer_repository.TOOLS),
                      grants={base_id: ["config_read", "config_write"]}))
    with desk.db() as db:
        access = mcp_access.lookup(db, mcp_access.token_digest(token["token"]))
    source = root / "configuration"
    source.mkdir()
    batch(["/DumpConfigToFiles", source], "empty")
    make_extension(source / "Configuration.xml", root / "extension")
    fixture_version(source, FIRST)
    batch(["/LoadConfigFromFiles", source], "fixture")
    batch(["/LoadConfigFromFiles", root / "extension", "-Extension", EXTENSION], "build-extension")

    for row, folder in ((main, source), (patch, root / "extension")):
        ext = row["extension"]
        suffix = ["-Extension", ext] if ext else []
        credentials = ["/ConfigurationRepositoryF", row["path"], "/ConfigurationRepositoryN", row["user"],
                       "/ConfigurationRepositoryP", row["password"]]
        batch([*credentials, "/ConfigurationRepositoryCreate", *suffix], "create-" + (ext or "main"))

        def call(name, **args):
            name = "repository_" + name
            args["base_id"] = base_id
            if ext:
                args["extension"] = ext
            if name in designer_repository.WRITE_TOOLS:
                args["confirm"] = True
            result = desk.designer.call(access, name, args)
            print(ext or "main", name, result, flush=True)
            assert result.get("ok"), result
            return result

        call("disconnect")
        backup = call("connect", replace_configuration=True)["backup"]
        assert (desk.root / "mcp-designer" / base_id / "0" / backup).stat().st_size
        assert call("version")["revision"] == 1
        selection = dict(objects=["Конфигурация"])
        call("lock", **selection)
        assert call("locks")["total"] == 1
        call("unlock", **selection)
        assert call("locks")["total"] == 0
        call("lock", **selection)
        xml = folder / "Configuration.xml"
        xml.write_bytes(xml.read_bytes().replace(FIRST.encode(), SECOND.encode()))
        batch([*credentials, "/LoadConfigFromFiles", folder, "-files", "Configuration.xml", *suffix],
              "modify-" + (ext or "main"))
        result = call("commit", **selection, comment="Обновление версии", label="Тест 2", label_comment="Проверка")
        assert result["revision"] == 2 and result["label_verified"]
        assert call("version", revision=2)["comment"] == "Обновление версии"
        assert call("locks")["total"] == 0
        call("set_label", revision=1, label="Начальная версия")


if __name__ == "__main__":
    with tempfile.TemporaryDirectory(prefix="dispatcher-mcp-repository-") as directory:
        run(Path(directory))
