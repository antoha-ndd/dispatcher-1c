"""Stable fingerprint of shipped application code and complete MCP catalogue."""
from hashlib import sha256
import json
from pathlib import Path


def describe(catalog, root=Path(__file__).resolve().parent):
    tools = json.dumps(sorted(catalog, key=lambda x:x["name"]), sort_keys=True,
                       ensure_ascii=False, separators=(",", ":")).encode()
    digest = sha256(tools)
    files = [p for p in root.iterdir() if p.suffix in (".py", ".ps1")
             and not p.name.startswith("test_") and p.name != "build_release.py"]
    files.extend(p for p in (root/"OnecDebugAdapter.exe", root/"debug-notices.txt") if p.is_file())
    files.extend(p for p in (root/"static").iterdir() if p.is_file())
    for path in sorted(files, key=lambda p:p.name):
        digest.update(path.relative_to(root).as_posix().encode())
        digest.update(sha256(path.read_bytes()).digest())
    return dict(id=digest.hexdigest(), catalog_sha256=sha256(tools).hexdigest(),
                catalog_count=len(catalog))
