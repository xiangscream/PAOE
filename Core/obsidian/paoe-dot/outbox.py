"""本机发件箱。对端只认同一条消息的编号，等候和交稿可以是两封不同的信。"""

from __future__ import annotations

from contextlib import closing
from hashlib import sha256
import json
import sqlite3
import sys
from urllib.error import HTTPError

from outbox_event import outbox_event, signal


def prepare_queue(db):
    """Preserve historical IDs. Only the wake adapter adds new mail."""
    db.execute("""CREATE TABLE IF NOT EXISTS outbox(
        id TEXT PRIMARY KEY, sender TEXT, project TEXT, task TEXT, body TEXT,
        fingerprint TEXT NOT NULL, phase TEXT NOT NULL)""")


def enqueue(state, mid, sender, project, task, body):
    """Queue one addressed reminder from the PAOE wake driver."""
    payload = (sender, project, task, body)
    # Retain no second copy of the message after notification. The digest still
    # lets us reject an ID reused with a different sender, title or body.
    fingerprint = sha256(json.dumps(payload, ensure_ascii=False).encode()).hexdigest()
    state.mkdir(parents=True, exist_ok=True)
    with closing(sqlite3.connect(state / "relay.sqlite")) as db, db:
        prepare_queue(db)
        if (
            db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='work'").fetchone()
            and db.execute("SELECT 1 FROM work WHERE id=?", (mid,)).fetchone()
        ):
            raise ValueError("已有旧协议原件，不能用同号再发另一封信")
        insert = db.execute(
            """INSERT INTO outbox(id,sender,project,task,body,fingerprint,phase)
                      VALUES(?,?,?,?,?,?,'queued')
                      ON CONFLICT(id) DO NOTHING""",
            (mid, *payload, fingerprint),
        )
        row = db.execute("SELECT fingerprint,phase FROM outbox WHERE id=?", (mid,)).fetchone()
        if not row or row[0] != fingerprint:
            raise ValueError("Message ID already used by another message or legacy request: " + mid)
        added = insert.rowcount == 1
    # Commit before signalling. A stopped relay recovers from SQLite at startup.
    if added:
        with outbox_event(state) as handle:
            signal(handle)
    return {"id": mid, "phase": row[1]}


def receipt_for(state, mid):
    """Read one local receipt without resubmitting a message or opening Site credentials."""
    path = (state / "relay.sqlite").resolve()
    if path.is_file():
        with closing(sqlite3.connect(path.as_uri() + "?mode=ro", uri=True)) as db:
            if db.execute(
                "SELECT 1 FROM sqlite_master WHERE type='table' AND name='outbox'"
            ).fetchone():
                row = db.execute("SELECT phase FROM outbox WHERE id=?", (mid,)).fetchone()
                if row:
                    return {"id": mid, "phase": row[0]}
    raise ValueError("No local message with ID: " + mid)


class MessageReceiptError(ValueError):
    """A receipt cannot be matched to the message. Keep its original ID pending."""


def send_pending(db, api) -> bool:
    """Keep the same ID across restarts and unknown responses. Never claim a task."""
    retry = False
    rows = db.execute(
        "SELECT id,sender,project,task,body FROM outbox WHERE phase='queued' ORDER BY rowid"
    ).fetchall()
    for mid, sender, project, task, body in rows:
        try:
            result = api(
                "/relay/sync", dict(id=mid, sender=sender, project=project, task=task, body=body)
            )
        except HTTPError as exc:
            if exc.code != 409:
                raise
            # The site explicitly refused this input. Do not retry a conflict
            # forever or stop unrelated messages waiting behind it.
            with db:
                db.execute("UPDATE outbox SET phase='rejected' WHERE id=?", (mid,))
            print(mid, "rejected HTTP 409", file=sys.stderr, flush=True)
            continue
        phase = result.get("phase") if isinstance(result, dict) else None
        if phase == "waiting_for_subscription" and "id" not in result:
            retry = True
            continue
        if (
            phase not in ("queued", "waiting_for_subscription", "notified", "claimed")
            or result.get("id") != mid
        ):
            raise MessageReceiptError("Unexpected message receipt for " + mid)
        if phase in ("notified", "claimed"):
            with db:
                db.execute(
                    "UPDATE outbox SET phase=?,body=NULL,task=NULL,sender=NULL,project=NULL WHERE id=?",
                    (phase, mid),
                )
        else:
            retry = True
    return retry
