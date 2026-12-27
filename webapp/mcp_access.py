"""Persistent MCP credentials, per-base grants and audit events."""
from datetime import datetime, timezone
import hashlib
import json
import re
import secrets
import uuid


DATA_READ, DATA_WRITE, CONFIG_READ, CONFIG_WRITE = (
    "data_read", "data_write", "config_read", "config_write"
)
COM_PERMISSIONS = (DATA_READ, DATA_WRITE, CONFIG_READ, CONFIG_WRITE)
JOB_READ, JOB_RUN = "job_read", "job_run"
SCHEDULE_READ, SCHEDULE_WRITE = "schedule_read", "schedule_write"
SETTINGS_READ, SETTINGS_WRITE = "settings_read", "settings_write"
MANAGEMENT_PERMISSIONS = (JOB_READ, JOB_RUN, SCHEDULE_READ, SCHEDULE_WRITE, SETTINGS_READ, SETTINGS_WRITE)
PERMISSIONS = (*COM_PERMISSIONS, *MANAGEMENT_PERMISSIONS)
REGISTRY_TOOL = "list_registered_infobases"


class Denied(ValueError):
    pass


def timestamp():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def token_digest(token):
    return hashlib.sha256(token.encode("ascii")).hexdigest()


def prepare(db):
    db.execute("""CREATE TABLE IF NOT EXISTS mcp_tokens(
        id TEXT PRIMARY KEY, digest TEXT NOT NULL UNIQUE, owner TEXT NOT NULL,
        grants TEXT NOT NULL, created TEXT NOT NULL, revoked TEXT, legacy TEXT)""")
    db.execute("""CREATE TABLE IF NOT EXISTS mcp_journal(
        id INTEGER PRIMARY KEY, started TEXT NOT NULL, finished TEXT,
        token_id TEXT NOT NULL, owner TEXT NOT NULL, action TEXT NOT NULL,
        base_id TEXT NOT NULL, base_name TEXT NOT NULL, status TEXT NOT NULL)""")
    columns = {row[1] for row in db.execute("PRAGMA table_info(mcp_tokens)")}
    for column, definition in (
        ("os_profile", "TEXT NOT NULL DEFAULT ''"),
        ("super_access", "INTEGER NOT NULL DEFAULT 0"),
        ("tools", "TEXT"),
        ("permissions", "TEXT"),
        ("node_peer", "TEXT NOT NULL DEFAULT ''"),
        ("node_grant", "TEXT NOT NULL DEFAULT ''"),
    ):
        if column not in columns:
            db.execute(f"ALTER TABLE mcp_tokens ADD COLUMN {column} {definition}")
    columns = {row[1] for row in db.execute("PRAGMA table_info(mcp_journal)")}
    for column in ("target", "client_name", "client_version"):
        if column not in columns:
            db.execute(f"ALTER TABLE mcp_journal ADD COLUMN {column} TEXT NOT NULL DEFAULT ''")
    db.execute("CREATE INDEX IF NOT EXISTS mcp_running ON mcp_journal(id) WHERE status='running'")
    db.execute("""CREATE TABLE IF NOT EXISTS mcp_clients(
        token_id TEXT NOT NULL, name TEXT NOT NULL, version TEXT NOT NULL,
        UNIQUE(token_id,name,version))""")
    old = db.execute("SELECT value FROM settings WHERE key='mcp_access'").fetchone()
    if old:
        settings = json.loads(old[0])
        designer = settings.get("designer", "")
        grants = legacy_grants(settings["base_ids"], designer)
        db.execute("""INSERT OR IGNORE INTO mcp_tokens(id,digest,owner,grants,created,legacy)
            VALUES(?,?,?,?,?,?)""",
                   (uuid.uuid4().hex, settings["digest"], "CLI", json.dumps(grants), timestamp(), designer))
        db.execute("DELETE FROM settings WHERE key='mcp_access'")


def legacy_grants(base_ids, designer):
    rights = [DATA_READ, CONFIG_READ]
    if designer == "admin":
        rights.extend((DATA_WRITE, CONFIG_WRITE))
    return dict.fromkeys(base_ids, rights)


def lookup(db, digest):
    row = db.execute("""SELECT id,digest,owner,grants,legacy,os_profile,super_access,tools,permissions,node_peer,node_grant FROM mcp_tokens
        WHERE digest=? AND revoked IS NULL""", (digest,)).fetchone()
    if row:
        access = privileges(row)
        access["base_kinds"] = {r[0]:r[1] for r in db.execute(
            "SELECT id,kind FROM bases WHERE id IN (SELECT key FROM json_each(?))",(row["grants"],))}
        return access


def privileges(row):
    return {**dict(row), "grants": json.loads(row["grants"]), "super_access": bool(row["super_access"]),
            "permissions": json.loads(row["permissions"]) if row["permissions"] is not None else None,
            "tools": json.loads(row["tools"]) if row["tools"] is not None else None}


def tool_enabled(access, name, *, explicit=False):
    if access.get("super_access"):
        return True
    tools = access.get("tools")
    return not explicit and name != REGISTRY_TOOL if tools is None else name in tools


def issue(db, owner, grants, *, legacy=None, os_profile="", super_access=False, tools=None, permissions=None):
    if (not isinstance(owner, str) or not 1 <= len(owner.strip()) <= 120
            or any(ord(char) < 32 or ord(char) == 127 for char in owner)):
        raise ValueError("Укажите владельца токена. Допустимо до 120 символов.")
    if not isinstance(grants, dict) or len(grants) > 500:
        raise ValueError("Укажите права для не более чем 500 баз.")
    if not (grants or os_profile or super_access or tools):
        raise ValueError("Назначьте права доступа для токена.")
    for base_id, rights in grants.items():
        base = db.execute("SELECT kind FROM bases WHERE id=?", (base_id,)).fetchone()
        if (not base or not isinstance(rights, list) or not rights or any(right not in PERMISSIONS for right in rights)
                or (base["kind"] not in ("file", "server") and any(right in COM_PERMISSIONS for right in rights))):
            raise ValueError("Проверьте базы и права доступа к ним.")
    grants = {base: [right for right in PERMISSIONS if right in rights] for base, rights in grants.items()}
    token = secrets.token_urlsafe(32)
    access = dict(id=uuid.uuid4().hex, owner=owner.strip())
    db.execute("""INSERT INTO mcp_tokens(id,digest,owner,grants,created,legacy,os_profile,super_access,tools,permissions)
        VALUES(?,?,?,?,?,?,?,?,?,?)""",
               (access["id"], token_digest(token), access["owner"], json.dumps(grants), timestamp(),
                legacy, os_profile, super_access, json.dumps(tools) if tools is not None else None,
                json.dumps(permissions) if permissions is not None else None))
    event = start_event(db, access, "token_issued")
    finish_event(db, event, "success")
    return {**access, "token": token}


def remove_base_grants(db, base_id, global_tools=()):
    for row in db.execute("""SELECT id,owner,grants,os_profile,super_access,tools,permissions FROM mcp_tokens
                             WHERE revoked IS NULL""").fetchall():
        access = privileges(row)
        grants = access["grants"]
        if base_id not in grants:
            continue
        del grants[base_id]
        permissions = access["permissions"]
        if permissions is not None:
            permissions["bases"].pop(base_id, None)
            db.execute("UPDATE mcp_tokens SET permissions=? WHERE id=?", (json.dumps(permissions), row["id"]))
        if (grants or (permissions and permissions["common"]) or access["os_profile"] or tool_enabled(access, REGISTRY_TOOL)
                or any(tool_enabled(access, name, explicit=True) for name in global_tools)):
            db.execute("UPDATE mcp_tokens SET grants=? WHERE id=?",(json.dumps(grants),row["id"]))
        else:
            db.execute("UPDATE mcp_tokens SET grants='{}',revoked=? WHERE id=?",(timestamp(),row["id"]))
        event=start_event(db,row,"base_grant_removed",base_id)
        finish_event(db,event,"success")


def revoke(db, token_id):
    row = db.execute("SELECT id,owner FROM mcp_tokens WHERE id=? AND revoked IS NULL", (token_id,)).fetchone()
    if row is None:
        raise ValueError("Действующий токен не найден.")
    db.execute("UPDATE mcp_tokens SET revoked=? WHERE id=?", (timestamp(), token_id))
    event = start_event(db, row, "token_revoked")
    finish_event(db, event, "success")


def replace_cli_token(db, base_ids, designer, revoke_only):
    for row in list(db.execute("SELECT id FROM mcp_tokens WHERE legacy IS NOT NULL AND revoked IS NULL")):
        revoke(db, row[0])
    if revoke_only:
        return {"revoked": True}
    issued = issue(db, "CLI", legacy_grants(base_ids, designer), legacy=designer)
    return dict(token=issued["token"], base_ids=base_ids, **({"designer": designer} if designer else {}))


def remember_client(db, token_id, client):
    # Bounded list for the token card only. Never infer the client of a call from this list.
    db.execute("INSERT OR REPLACE INTO mcp_clients(token_id,name,version) VALUES(?,?,?)",
               (token_id, *client))
    db.execute("""DELETE FROM mcp_clients WHERE rowid IN (
        SELECT rowid FROM mcp_clients WHERE token_id=? ORDER BY rowid DESC LIMIT -1 OFFSET 10)""",
               (token_id,))


def start_event(db, access, action, base_id="", *, target="", client=("", "")):
    base = db.execute("SELECT name FROM bases WHERE id=?", (base_id,)).fetchone() if base_id else None
    if client[0]:
        remember_client(db, access["id"], client)
    return db.execute("""INSERT INTO mcp_journal(
        started,token_id,owner,action,base_id,base_name,status,target,client_name,client_version)
        VALUES(?,?,?,?,?,?,'running',?,?,?)""",
                      (timestamp(), access["id"], access["owner"], action, base_id,
                       base[0] if base else "", target, *client)).lastrowid


def finish_event(db, event, status):
    db.execute("UPDATE mcp_journal SET finished=?,status=? WHERE id=?", (timestamp(), status, event))


def activity(db):
    # Read all outstanding tool calls, independently of the 50-row journal cursor.
    calls = [dict(row) for row in db.execute("""
        SELECT id,started,substr(token_id,1,8) AS token_id,owner,client_name,client_version,
               action AS tool,base_id,base_name
        FROM mcp_journal WHERE status='running' AND token_id<>'web'
        ORDER BY id""")]
    return dict(calls=calls, sampled_at=datetime.now().astimezone().isoformat(timespec="seconds"))


def snapshot(db, before=None):
    if before is not None and (not re.fullmatch(r"[1-9][0-9]{0,18}", before) or int(before) > 2**63 - 1):
        raise ValueError("Некорректная позиция в журнале MCP.")
    tokens = [privileges(row) for row in db.execute(
        """SELECT id,owner,grants,created,legacy,os_profile,super_access,tools,permissions FROM mcp_tokens
           WHERE revoked IS NULL ORDER BY created DESC,id""")]
    by_token = {token["id"]: token for token in tokens}
    for row in db.execute("""SELECT c.token_id,c.name,c.version FROM mcp_clients c
            JOIN mcp_tokens t ON t.id=c.token_id WHERE t.revoked IS NULL ORDER BY c.rowid DESC"""):
        if row["token_id"] in by_token:
            by_token[row["token_id"]].setdefault("clients", []).append(dict(name=row["name"], version=row["version"]))
    events = [dict(row) for row in db.execute(
        "SELECT * FROM mcp_journal WHERE (? IS NULL OR id<?) ORDER BY id DESC LIMIT 51",
        (before, before))]
    return dict(tokens=tokens, events=events[:50], next_before=events[49]["id"] if len(events) > 50 else None)
