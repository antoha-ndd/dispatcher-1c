"""Presentation groups and ordering for the database registry."""
import uuid


def prepare(db):
    db.execute("""CREATE TABLE IF NOT EXISTS registry_groups(
        id TEXT PRIMARY KEY, name TEXT NOT NULL, position INTEGER NOT NULL, collapsed INTEGER NOT NULL DEFAULT 0)""")
    db.execute("""CREATE TABLE IF NOT EXISTS registry_bases(
        base_id TEXT PRIMARY KEY, group_id TEXT NOT NULL, position INTEGER NOT NULL)""")
    db.execute("CREATE INDEX IF NOT EXISTS registry_bases_order ON registry_bases(group_id,position)")
    db.execute("""INSERT INTO registry_bases
        SELECT b.id,'',ROW_NUMBER() OVER (ORDER BY b.name COLLATE NOCASE,b.rowid)
            + COALESCE((SELECT MAX(position) FROM registry_bases WHERE group_id=''),0)
        FROM bases b LEFT JOIN registry_bases r ON r.base_id=b.id WHERE r.base_id IS NULL
          AND NOT EXISTS (SELECT 1 FROM archived_bases a WHERE a.id=b.id)""")


def groups(db):
    return [dict(row) for row in db.execute("SELECT id,name,collapsed FROM registry_groups ORDER BY position,id")]


def require_group(db, group_id):
    if not db.execute("SELECT 1 FROM registry_groups WHERE id=?",(group_id,)).fetchone():
        raise ValueError("Группа реестра не найдена.")


def assign(db, base_ids, group_id):
    if group_id:
        require_group(db,group_id)
    if (not isinstance(base_ids,list) or not 1<=len(base_ids)<=500 or
        any(not isinstance(item,str) or len(item)>64 for item in base_ids)):
        raise ValueError("Выберите от одной до 500 баз.")
    for base_id in dict.fromkeys(base_ids):
        if not db.execute("""SELECT 1 FROM bases b WHERE b.id=?
                             AND NOT EXISTS (SELECT 1 FROM archived_bases a WHERE a.id=b.id)""",(base_id,)).fetchone():
            raise ValueError("Одна из выбранных баз отсутствует в реестре.")
        append_base(db,base_id,group_id)


def append_base(db, base_id, group_id):
    db.execute("""INSERT INTO registry_bases VALUES (?,?,(
        SELECT COALESCE(MAX(position),0)+1 FROM registry_bases WHERE group_id=?))
        ON CONFLICT(base_id) DO UPDATE SET group_id=excluded.group_id,position=excluded.position
        WHERE registry_bases.group_id<>excluded.group_id""",(base_id,group_id,group_id))


def save_group(db, name, group_id=""):
    if not name:
        raise ValueError("Укажите название группы.")
    for row in db.execute("SELECT id,name FROM registry_groups"):
        if row["id"]!=group_id and row["name"].casefold()==name.casefold():
            raise ValueError("Группа с таким названием уже есть.")
    if group_id:
        require_group(db,group_id)
        db.execute("UPDATE registry_groups SET name=? WHERE id=?",(name,group_id))
    else:
        group_id=uuid.uuid4().hex
        db.execute("""INSERT INTO registry_groups(id,name,position)
            VALUES (?,?,(SELECT COALESCE(MAX(position),0)+1 FROM registry_groups))""",(group_id,name))
    return group_id


def remove_group(db, group_id):
    require_group(db,group_id)
    for row in db.execute("SELECT base_id FROM registry_bases WHERE group_id=? ORDER BY position,base_id",(group_id,)).fetchall():
        append_base(db,row["base_id"],"")
    db.execute("DELETE FROM registry_groups WHERE id=?",(group_id,))


def collapse_group(db, group_id, collapsed):
    require_group(db,group_id)
    if type(collapsed) is not bool:
        raise ValueError("Укажите состояние группы.")
    db.execute("UPDATE registry_groups SET collapsed=? WHERE id=?",(int(collapsed),group_id))


def move(db, kind, item_id, direction):
    if direction not in ("up","down"):
        raise ValueError("Выберите направление перемещения.")
    if kind=="group":
        rows=db.execute("SELECT id,position FROM registry_groups ORDER BY position,id").fetchall()
        statement="UPDATE registry_groups SET position=? WHERE id=?"
    elif kind=="base":
        rows=db.execute("""SELECT base_id id,position FROM registry_bases
            WHERE group_id=(SELECT group_id FROM registry_bases WHERE base_id=?) ORDER BY position,base_id""",(item_id,)).fetchall()
        statement="UPDATE registry_bases SET position=? WHERE base_id=?"
    else:
        raise ValueError("Выберите базу или группу.")
    index=next((i for i,row in enumerate(rows) if row["id"]==item_id),None)
    if index is None:
        raise ValueError("Элемент реестра не найден.")
    neighbor=index+(-1 if direction=="up" else 1)
    if 0<=neighbor<len(rows):
        item,other=rows[index],rows[neighbor]
        db.executemany(statement,((other["position"],item["id"]),(item["position"],other["id"])))


def sort(db, direction):
    if direction not in ("asc","desc"):
        raise ValueError("Выберите порядок сортировки.")

    def ranks(rows):
        ordered=sorted(rows,key=lambda row:row["name"].casefold().replace("ё","е"),reverse=direction=="desc")
        return [(index,row["id"]) for index,row in enumerate(ordered,1)]

    db.executemany("UPDATE registry_groups SET position=? WHERE id=?",
                   ranks(db.execute("SELECT id,name FROM registry_groups ORDER BY position,id")))
    bases={}
    for row in db.execute("""SELECT b.id,b.name,r.group_id FROM registry_bases r JOIN bases b ON b.id=r.base_id
        ORDER BY r.position,r.base_id"""):
        bases.setdefault(row["group_id"],[]).append(row)
    for siblings in bases.values():
        db.executemany("UPDATE registry_bases SET position=? WHERE base_id=?",ranks(siblings))
