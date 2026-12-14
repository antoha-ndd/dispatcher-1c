"""Calculate effective recurring plans and the next server-local run."""
from datetime import datetime, timedelta
import json


def storage_changed(db, plan):
    if "send_archives" not in plan.get("actions", ()):
        return False
    return not db.execute("SELECT 1 FROM archive_storages WHERE id=? AND revision=?",
                          (plan.get("storage_id"), plan.get("storage_revision"))).fetchone()


def describe(db, item, current=None):
    now = current or datetime.now().astimezone()
    changed = storage_changed(db, item)
    item.update(destination_changed=changed, next_run=None)
    if changed or not item["enabled"]:
        return item
    days = item.get("days", range(7))
    for delta in range(8):
        day = now.date() + timedelta(days=delta)
        if day.weekday() not in days or day.isoformat() == item.get("last_day"):
            continue
        moment = datetime.fromisoformat(day.isoformat()+"T"+item["time"])
        item["next_run"] = max(moment, now.replace(tzinfo=None)).astimezone().isoformat(timespec="seconds")
        break
    return item


def saved(db, identifier):
    row = db.execute("SELECT * FROM group_schedules WHERE id=?", (identifier,)).fetchone()
    item = describe(db, dict(row) | json.loads(row["plan"]))
    first = item["next_run"]
    text = "Расписание сохранено."
    if first:
        text += " Следующий запуск по серверу — "+datetime.fromisoformat(first).strftime("%d.%m.%Y в %H:%M")+"."
    else:
        text += " Расписание на паузе."
    return dict(id=identifier, next_run=first, message=text)
