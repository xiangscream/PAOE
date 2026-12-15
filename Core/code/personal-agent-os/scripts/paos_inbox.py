"""Recipient communication facts. Legacy locators remain usable by old TODOs.

An activated Home owns one SQLite file outside its vault. Logical addresses
are the original relative input keys, not files to be created in the vault.
Immutable input and each independent transition use insert-if-absent. Nothing
in the read path creates a database, changes the selected store or sends mail.
"""
from __future__ import annotations

import paos_inbox as inbox
import json
import sqlite3
import time
from contextlib import closing, contextmanager
from pathlib import Path

MARKER = ".paos-inbox.json"
SCHEMA = "paos-inbox/v1"
TABLES = """
CREATE TABLE owner (home TEXT PRIMARY KEY, schema TEXT NOT NULL);
CREATE TABLE facts (
    locator TEXT PRIMARY KEY, content BLOB NOT NULL, modified INTEGER NOT NULL
) WITHOUT ROWID;
"""


def database(home: Path) -> Path | None:
    marker = home / MARKER
    try:
        config = json.loads(marker.read_text(encoding="utf8"))
    except FileNotFoundError:
        return None
    if config["schema"] != SCHEMA:
        raise ValueError(f"Unknown inbox descriptor: {marker}")
    return (home / config["database"]).resolve()


def address(path: Path):
    """Only exact recipient input namespaces can select a store."""
    for parent in path.parents[:3]:
        if parent.name in ("mailbox", "notices"):
            home = parent.parent
            db = database(home)
            if db is not None:
                return home, db, path.relative_to(home).as_posix()
            break
    return None


@contextmanager
def connect(home: Path, db: Path, *, write=False):
    uri = db.as_uri() + ("?mode=rw" if write else "?mode=ro")
    with closing(sqlite3.connect(uri, uri=True)) as conn:
        if conn.execute("SELECT home,schema FROM owner").fetchall() != [(str(home.resolve()), SCHEMA)]:
            raise ValueError(f"Inbox belongs to another Home: {home}")
        with conn:
            yield conn


def put(path: Path, text: str, *, replace=False) -> bool | None:
    """None selects the existing file writer. False means already recorded."""
    target = address(path)
    if target is None:
        return None
    home, db, key = target
    statement = "INSERT INTO facts VALUES(?,?,?) ON CONFLICT(locator) DO "
    statement += ("UPDATE SET content=excluded.content,modified=excluded.modified"
                  if replace else "NOTHING")
    with connect(home, db, write=True) as conn:
        return conn.execute(statement, (key, text.encode("utf8"), time.time_ns())).rowcount == 1


def exists(path: Path) -> bool:
    target = address(path)
    if target is None:
        return path.is_file()
    home, db, key = target
    with connect(home, db) as conn:
        return conn.execute("SELECT 1 FROM facts WHERE locator=?", (key,)).fetchone() is not None


def read(path: Path) -> tuple[bytes, int]:
    target = address(path)
    if target is None:
        return path.read_bytes(), path.stat().st_mtime_ns
    home, db, key = target
    with connect(home, db) as conn:
        row = conn.execute("SELECT content,modified FROM facts WHERE locator=?", (key,)).fetchone()
    if row is None:
        raise FileNotFoundError(path)
    return row


def text(path: Path) -> str:
    return read(path)[0].decode("utf8").replace("\r\n", "\n")


def remove(path: Path, *, missing_ok=False):
    target = address(path)
    if target is None:
        return path.unlink(missing_ok=missing_ok)
    home, db, key = target
    with connect(home, db, write=True) as conn:
        if not conn.execute("DELETE FROM facts WHERE locator=?", (key,)).rowcount and not missing_ok:
            raise FileNotFoundError(path)


def children(directory: Path, pattern: str) -> list[Path]:
    target = address(directory / "item")
    if target is None:
        return list(directory.glob(pattern))
    home, db, key = target
    prefix = key.removesuffix("item")
    with connect(home, db) as conn:
        rows = conn.execute("SELECT locator FROM facts WHERE locator GLOB ?", (prefix + pattern,))
        return [home / name for name, in rows if "/" not in name[len(prefix):]]


def latest_mail(home: Path, limit: int):
    """Return the count and requested previews without reading every body."""
    db = database(home)
    if db is None:
        files = sorted((home / "mailbox").glob("*.md"), key=lambda p: p.stat().st_mtime_ns, reverse=True)
        return len(files), [(p.name, text(p)) for p in files[:limit]]
    with connect(home, db) as conn:
        rows = conn.execute("SELECT locator,content,count(*) OVER () FROM facts "
                            "WHERE locator GLOB 'mailbox/*.md' ORDER BY modified DESC LIMIT ?", (limit,)).fetchall()
    return (rows[0][2] if rows else 0), [(Path(k).name, raw.decode("utf8")) for k, raw, _ in rows]


def notice_snapshot(home: Path):
    """Read the entire set once, including status changes, in a single snapshot."""
    db = database(home)
    if db is None:
        return None
    with connect(home, db) as conn:
        rows = conn.execute("SELECT locator,content,modified FROM facts "
                            "WHERE locator GLOB 'notices/*' ORDER BY locator")
        return {name.removeprefix("notices/"): (raw, stamp) for name, raw, stamp in rows}
