"""Offline dispatch cutover. Stop senders first. Never remove or overwrite old JSON."""
import argparse
from contextlib import closing
import json
from pathlib import Path
import sqlite3

from paos_mail import DISPATCH_SCHEMA, MailProblem, _DISPATCH_TABLE, _validate_message_id


def verify(database, mid, raw):
    record = json.loads(raw)
    scope = database.parent.name
    expected = scope.removeprefix("project-") if scope.startswith("project-") or scope == "rooter" else None
    if (_validate_message_id(mid) != mid or not isinstance(record, dict)
            or record.get("schema") != DISPATCH_SCHEMA or record.get("message_id") != mid
            or (expected and record.get("project_id") != expected)):
        raise MailProblem("mail_dispatch_invalid", f"发件记录、原号或目标项目不一致：{mid}")


def import_dispatch_files(source, database):
    if not source.is_dir():
        raise FileNotFoundError(source)
    records = []
    for path in source.glob("*.json"):
        raw = path.read_bytes().decode("utf-8")
        verify(database, path.stem, raw)
        records.append((path.stem, raw))
    database.parent.mkdir(parents=True, exist_ok=True)
    with closing(sqlite3.connect(database)) as db, db:
        db.execute("PRAGMA journal_mode=WAL")
        db.execute("BEGIN IMMEDIATE")
        db.execute(_DISPATCH_TABLE)
        db.executemany("INSERT INTO dispatches VALUES(?,?) ON CONFLICT(message_id) DO NOTHING", records)
        for mid, raw in records:
            stored, = db.execute("SELECT record FROM dispatches WHERE message_id=?", (mid,)).fetchone()
            if stored != raw:
                raise MailProblem("mail_dispatch_conflict", f"同号内容不同，整批回滚：{mid}")
        return dict(files=len(records), imported=db.total_changes, existing=len(records) - db.total_changes)


def export_dispatch_files(database, target):
    with closing(sqlite3.connect(database.resolve().as_uri() + "?mode=ro", uri=True)) as db:
        records = db.execute("SELECT message_id,record FROM dispatches").fetchall()
    pending = []
    for mid, raw in records:
        verify(database, mid, raw)
        path = target / (mid + ".json")
        if not path.exists():
            pending.append((path, raw))
        elif path.read_bytes() != raw.encode("utf-8"):
            raise MailProblem("mail_dispatch_conflict", f"回退目标已有不同原件：{path}")
    target.mkdir(parents=True, exist_ok=True)
    for path, raw in pending:
        with path.open("xb") as output:
            output.write(raw.encode("utf-8"))
    return dict(total=len(records), exported=len(pending))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=["import", "export"])
    parser.add_argument("source", type=Path)
    parser.add_argument("destination", type=Path)
    args = parser.parse_args()
    run = import_dispatch_files if args.action == "import" else export_dispatch_files
    print(json.dumps(run(args.source, args.destination)))
