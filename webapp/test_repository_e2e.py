"""Explicit acceptance run with two disposable repositories and an isolated infobase."""
from pathlib import Path
import tempfile

import engine
from app import Desk
from test_platform_e2e import EXTENSION, create_database, make_extension


def run(root):
    desk = Desk(root / "dispatcher")
    platform = desk.default
    base = create_database(root, "demo", platform)
    base_id = desk.post("/api/bases", {key: base[key] for key in ("name", "kind", "connection", "platform")})["id"]

    def designer(args, label):
        engine.designer(base, platform, args, root, label, timeout=90)

    source = root / "configuration"
    source.mkdir()
    designer(["/DumpConfigToFiles", source], "empty")
    make_extension(source / "Configuration.xml", root / "extension")
    designer(["/LoadConfigFromFiles", root / "extension", "-Extension", EXTENSION], "build-extension")
    for extension, name in (("", "main"), (EXTENSION, "patch")):
        path = root / name
        path.mkdir()
        profile = dict(path=str(path), extension=extension, user="tester", password="test-local")
        credentials = ["/ConfigurationRepositoryF", path, "/ConfigurationRepositoryN", profile["user"],
                       "/ConfigurationRepositoryP", profile["password"]]
        suffix = ["-Extension", extension] if extension else []
        designer([*credentials, "/ConfigurationRepositoryCreate", *suffix], name+"-create")
        request = dict(base_id=base_id, repository=profile)
        assert desk.post("/api/repositories/check", request)["ok"]
        print(name, "access OK", flush=True)
        try:
            desk.post("/api/repositories/check", dict(request, repository=dict(profile, password="invalid-password")))
        except ValueError as exc:
            assert "invalid-password" not in str(exc)
            print(name, "invalid password rejected", str(exc)[:160], flush=True)
        else:
            raise AssertionError("Invalid repository password accepted")
        assert not desk.post("/api/repositories/locks", request)["objects"]
        designer([*credentials, "/ConfigurationRepositoryLock", *suffix], name+"-capture")
        result = desk.post("/api/repositories/locks", request)["objects"]
        assert result and all(row["captured_at"] and row["name"] for row in result)
        print(name, result, flush=True)


if __name__ == "__main__":
    with tempfile.TemporaryDirectory(prefix="dispatcher-repositories-") as directory:
        run(Path(directory))
