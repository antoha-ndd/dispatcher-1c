"""Keep empty restore targets reusable without removing a folder or losing history."""
import json
from pathlib import Path


def prepare(db):
    db.execute("""CREATE TABLE IF NOT EXISTS restore_targets(
        base_id TEXT PRIMARY KEY, job_id TEXT NOT NULL, connection TEXT NOT NULL)""")
    db.execute("""INSERT OR IGNORE INTO restore_targets
        SELECT b.id,j.id,b.connection FROM bases b JOIN jobs j ON j.base_id=b.id
        WHERE j.action='restore' AND j.status IN ('error','cancelled','interrupted','reviewed')
        AND json_extract(j.args,'$.new_target') AND json_extract(j.args,'$.remote_archive') IS NOT NULL
        AND j.rowid=(SELECT MAX(rowid) FROM jobs x WHERE x.base_id=b.id)
        AND json_extract(j.args,'$.target_generation')=COALESCE(
            (SELECT generation FROM target_generations WHERE base_id=b.id),'')""")


def track(db, base, job_id):
    db.execute("INSERT OR REPLACE INTO restore_targets VALUES (?,?,?)",
               (base["id"],job_id,base["connection"]))


def empty_target(db, path):
    row = db.execute("""SELECT b.* FROM restore_targets t JOIN bases b ON b.id=t.base_id
        JOIN jobs j ON t.job_id=j.id WHERE b.kind='file' AND b.connection=? AND b.connection=t.connection
        AND j.status IN ('error','cancelled','interrupted','reviewed')
        AND NOT EXISTS (SELECT 1 FROM jobs x WHERE x.base_id=b.id AND x.status IN ('running','queued'))""",
        (str(path),)).fetchone()
    if row and not Path(path).exists() and Path(path).parent.is_dir():
        return row


def retry(desk, db, job):
    args = json.loads(job["args"])
    item = args.get("remote_archive")
    target = db.execute("SELECT connection FROM restore_targets WHERE job_id=?", (job["id"],)).fetchone()
    base = target and empty_target(db, target["connection"])
    if not (item and args.get("new_target") and base and job["base_id"] == base["id"]
            and args["target_generation"] == desk.target_generation(db,base["id"])):
        raise ValueError("Назначение изменилось или папка уже существует. Проверьте карточку базы.")
    import archive_storage
    archive_storage.send_profile(db,item)
    job_id = desk.enqueue(db,base,"restore",dict(args,trigger="retry",retry_of=job["id"]))
    track(db,base,job_id)
    return job_id
