"""Local originals and versioned changes shared by delivery and the content watcher."""

from __future__ import annotations

import hashlib
import json
import sqlite3
from contextlib import closing, contextmanager
from contextvars import ContextVar
from pathlib import Path

from paos_context import local_source


def scoped_file(root: Path, locator: str, *, source_roots=()) -> Path:
    path = local_source(root, locator)
    roots = (root, *source_roots)
    if path is None or not any(path.is_relative_to(Path(r).resolve()) for r in roots) or not path.is_file():
        raise ValueError(f"所选项目原件不可读：{locator}")
    return path


def original_version(path: Path) -> str:
    with path.open("rb") as stream:
        digest = hashlib.sha256()
        for part in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(part)
    return digest.hexdigest()


def snapshot_original(path: Path):
    """Retain text originals; large media continue to use their existing locator."""
    if path.suffix.casefold() not in {".md", ".txt"}:
        return original_version(path), None
    body = path.read_bytes()
    return hashlib.sha256(body).hexdigest(), body


def db_path(data: Path) -> Path:
    return data / "content" / "events.sqlite3"


class JournalBusy(sqlite3.OperationalError):
    """A competing connection held the content journal beyond its busy timeout."""


_mint_wait = ContextVar("mint_journal_wait", default=None)
_observer_notify = ContextVar("paos_observer_notify", default=True)


@contextmanager
def observer_notifications(enabled: bool):
    """Let the resident observer's own writes omit its external-change signal."""
    token = _observer_notify.set(enabled)
    try:
        yield
    finally:
        _observer_notify.reset(token)


@contextmanager
def mint_journal_wait(wait):
    """Only the resident Mint loop can wait for the writer or a stop signal."""
    token = _mint_wait.set(wait)
    try:
        yield
    finally:
        _mint_wait.reset(token)


class _JournalConnection(sqlite3.Connection):
    """Wait at the blocked SQLite operation, never re-enter a native sender."""

    def _run(self, operation, *args):
        while True:
            try:
                return operation(*args)
            except sqlite3.OperationalError as error:
                if getattr(error, "sqlite_errorcode", None) != sqlite3.SQLITE_BUSY:
                    raise
                wait = _mint_wait.get()
                if wait is None:
                    raise
                if not wait(error):
                    raise JournalBusy(str(error)) from error

    def execute(self, sql, parameters=()):
        return self._run(super().execute, sql, parameters)

    def initialize(self, schema):
        # Only the idempotent schema declarations can be repeated as a script.
        self._run(super().executescript, schema)

    def __exit__(self, kind, value, traceback):
        # SQLite keeps a busy COMMIT open. The default context manager
        # rolls it back, discarding a receipt already returned by the driver.
        if kind is None and self.in_transaction and _mint_wait.get() is not None:
            self._run(self.commit)
        return super().__exit__(kind, value, traceback)


@contextmanager
def read_changes_db(data: Path):
    path = db_path(data)
    if not path.is_file():
        yield None
        return
    with closing(sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True, timeout=5,
                                 factory=_JournalConnection)) as db:
        db.row_factory = sqlite3.Row
        yield db


@contextmanager
def changes_db(data: Path, *, notify: bool = True, timeout: float = 5):
    """Open a journal transaction. Only replayable scans may shorten the wait."""
    path = db_path(data)
    path.parent.mkdir(parents=True, exist_ok=True)
    with closing(sqlite3.connect(path, timeout=timeout, factory=_JournalConnection)) as db:
        db.row_factory = sqlite3.Row
        db.initialize("""
        CREATE TABLE IF NOT EXISTS changes (
          seq INTEGER PRIMARY KEY, locator TEXT NOT NULL, version TEXT NOT NULL,
          kind TEXT NOT NULL, origin TEXT NOT NULL,
          recorded_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
          previous_seq INTEGER
        );
        CREATE TABLE IF NOT EXISTS versions (version TEXT PRIMARY KEY, body BLOB NOT NULL);
        CREATE TABLE IF NOT EXISTS stages (
          home TEXT NOT NULL, operation TEXT NOT NULL, request TEXT NOT NULL,
          sources TEXT NOT NULL, finished INTEGER NOT NULL DEFAULT 0,
          PRIMARY KEY(home,operation)
        );
        CREATE TABLE IF NOT EXISTS stop_events (
          home TEXT NOT NULL, event TEXT NOT NULL, PRIMARY KEY(home,event)
        );
        CREATE TABLE IF NOT EXISTS consumers (
          home TEXT PRIMARY KEY, through_seq INTEGER NOT NULL, result_ref TEXT NOT NULL
        );
        CREATE TABLE IF NOT EXISTS observer_signal (
          id INTEGER PRIMARY KEY CHECK(id=1), seq INTEGER NOT NULL
        );
        """)
        with db:
            db.execute("BEGIN IMMEDIATE")
            if "previous_seq" not in {r[1] for r in db.execute("PRAGMA table_info(changes)")}:
                # Keep existing sequence IDs and consumer receipts; old bytes stay unknown.
                db.execute("ALTER TABLE changes RENAME TO changes_v1")
                db.execute("""CREATE TABLE changes (
                  seq INTEGER PRIMARY KEY, locator TEXT NOT NULL, version TEXT NOT NULL,
                  kind TEXT NOT NULL, origin TEXT NOT NULL,
                  recorded_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP, previous_seq INTEGER)""")
                db.execute("""INSERT INTO changes SELECT seq,locator,version,kind,origin,recorded_at,
                  lag(seq) OVER (PARTITION BY locator ORDER BY seq) FROM changes_v1""")
                db.execute("DROP TABLE changes_v1")
            db.execute("CREATE INDEX IF NOT EXISTS changes_locator_seq ON changes(locator,seq)")
        with db:
            yield db
            if notify and _observer_notify.get():
                # Same transaction as the caller's final commit: the observer
                # can compare this counter without guessing from file mtimes.
                db.execute("INSERT INTO observer_signal(id,seq) VALUES(1,1) "
                           "ON CONFLICT(id) DO UPDATE SET seq=seq+1")


def observer_seq(data: Path) -> int:
    """Read the external-write counter; missing/legacy stores start at zero."""
    with read_changes_db(data) as db:
        if db is None:
            return 0
        if not db.execute("SELECT 1 FROM sqlite_master WHERE type='table' "
                          "AND name='observer_signal'").fetchone():
            return 0
        row = db.execute('SELECT seq FROM observer_signal WHERE id=1').fetchone()
        return int(row[0]) if row else 0


def save_snapshot(db, version, body):
    if body is not None:
        if hashlib.sha256(body).hexdigest() != version:
            raise ValueError("原件正文与登记版本不一致")
        db.execute("INSERT OR IGNORE INTO versions VALUES(?,?)", (version, body))


def record_version(db, locator, version, kind, origin, *, body=None):
    save_snapshot(db, version, body)
    prior = db.execute(
        "SELECT seq,version FROM changes WHERE locator=? ORDER BY seq DESC LIMIT 1", (locator,)
    ).fetchone()
    if prior and prior[1] == version:
        return prior[0]
    return db.execute(
        "INSERT INTO changes(locator,version,kind,origin,previous_seq) VALUES(?,?,?,?,?)",
        (locator, version, kind, origin, prior[0] if prior else None),
    ).lastrowid


def list_changes(data, after, limit):
    if after < 0 or not 1 <= limit <= 500:
        raise ValueError("游标须非负，limit 范围为 1 至 500")
    # Read one extra row in the same snapshot. Never advance past a row we didn't return.
    with read_changes_db(data) as db:
        rows = [] if db is None else db.execute(
            "SELECT * FROM changes WHERE seq>? ORDER BY seq LIMIT ?", (after, limit + 1)
        ).fetchall()
    page = [dict(row) for row in rows[:limit]]
    cursor = page[-1]["seq"] if page else after
    return {"ok": True, "changes": page, "cursor": cursor,
            "has_more": len(rows) > limit, "next_after": cursor}


def read_change(data, seq):
    if seq < 1 or not db_path(data).exists():
        raise ValueError("变化序号不存在")
    with closing(sqlite3.connect(db_path(data).as_uri() + "?mode=ro", uri=True)) as db:
        db.row_factory = sqlite3.Row
        row = db.execute("SELECT * FROM changes WHERE seq=?", (seq,)).fetchone()
        if row is None:
            raise ValueError("变化序号不存在")
        prior = db.execute(
            "SELECT * FROM changes WHERE locator=? AND seq<? ORDER BY seq DESC LIMIT 1",
            (row["locator"], seq),
        ).fetchone()
        has_versions = db.execute("SELECT 1 FROM sqlite_master WHERE name='versions'").fetchone()

        def original(change):
            if change is None:
                return {"state": "baseline", "version": None, "body": None}
            saved = db.execute("SELECT body FROM versions WHERE version=?", (change["version"],)).fetchone() if has_versions else None
            return {"state": "captured" if saved else "not_captured",
                    "version": change["version"],
                    "body": bytes(saved[0]).decode("utf-8-sig") if saved else None}

        return {"ok": True, "change": dict(row), "before": original(prior), "after": original(row)}


def consumer_progress(data, home_id):
    result = {"ok": True, "home_id": home_id, "cursor": 0, "result_ref": "",
              "latest_seq": 0, "pending_count": 0}
    if not db_path(data).exists():
        return result
    with closing(sqlite3.connect(db_path(data).as_uri() + "?mode=ro", uri=True)) as db:
        prior = db.execute("SELECT through_seq,result_ref FROM consumers WHERE home=?", (home_id,)).fetchone()
        if prior:
            result.update(cursor=prior[0], result_ref=prior[1])
        result["latest_seq"] = db.execute("SELECT coalesce(max(seq),0) FROM changes").fetchone()[0]
        result["pending_count"] = db.execute("SELECT count(*) FROM changes WHERE seq>?", (result["cursor"],)).fetchone()[0]
    return result


def consume(data, home, through, result_ref, *, source_roots=()):
    root = Path(home["project_root"] or home["home_path"])
    output = scoped_file(root, result_ref, source_roots=source_roots)
    with changes_db(data) as db:
        if not db.execute("SELECT 1 FROM changes WHERE seq=?", (through,)).fetchone():
            raise ValueError("through 必须指向实际存在的变化")
        prior = db.execute(
            "SELECT through_seq,result_ref FROM consumers WHERE home=?", (home["home_id"],)
        ).fetchone()
        if prior and (through < prior[0] or through == prior[0] and str(output) != prior[1]):
            raise ValueError("消费游标已前进或同一游标的成果不一致")
        db.execute(
            "INSERT OR REPLACE INTO consumers(home,through_seq,result_ref) VALUES(?,?,?)",
            (home["home_id"], through, str(output)),
        )
    return {"ok": True, "home_id": home["home_id"], "cursor": through, "result_ref": str(output)}


def pack(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def prune_versions(data: Path, *, dry_run: bool, vacuum: bool) -> dict:
    """Discard ordinary saved text, never change an event, reader cursor or delivery.

    A stage reserves its sources before it can publish a change. A source may
    also reuse a pre-existing version with no new change row. Use both records
    in one transaction, including unfinished deliveries. Do not request the
    normal schema initializer, which would create files or notify an observer.
    """
    path = db_path(data)
    size = path.stat().st_size if path.is_file() else 0
    result = dict(ok=True, dry_run=dry_run, before_bytes=size, after_bytes=size,
                  would_remove=0, removed=0, payload_bytes=0, kept=0, vacuumed=False)
    if not size:
        return result
    mode = 'ro' if dry_run else 'rw'
    with closing(sqlite3.connect(path.resolve().as_uri() + '?mode=' + mode, uri=True)) as db:
        with db:
            db.execute('BEGIN' if dry_run else 'BEGIN IMMEDIATE')
            tables = {row[0] for row in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
            if 'versions' not in tables:
                return result
            if not {'changes', 'stages'} <= tables:
                raise ValueError('变化或交付索引不完整，未清理历史正文')
            keep = {row[0] for row in db.execute(
                "SELECT DISTINCT version FROM changes WHERE origin='stage' OR kind != 'original'")}
            for (raw,) in db.execute('SELECT sources FROM stages'):
                sources = json.loads(raw)
                if not isinstance(sources, dict):
                    raise ValueError('交付来源不可识别，未清理历史正文')
                for entry in sources.values():
                    if not isinstance(entry, dict) or not isinstance(entry.get('version'), str) or not entry['version']:
                        raise ValueError('交付来源缺少版本，未清理历史正文')
                    keep.add(entry['version'])
            # json_each avoids a host-variable limit even for thousands of stages.
            where = 'version NOT IN (SELECT value FROM json_each(?))'
            params = (pack(sorted(keep)),)
            total = db.execute('SELECT count(*) FROM versions').fetchone()[0]
            count, length = db.execute(
                'SELECT count(*), coalesce(sum(length(body)),0) FROM versions WHERE ' + where, params
            ).fetchone()
            result.update(would_remove=count, payload_bytes=length, kept=total - count)
            if not dry_run and count:
                result['removed'] = db.execute('DELETE FROM versions WHERE ' + where, params).rowcount
        if vacuum and not dry_run:
            # VACUUM cannot run in the deletion transaction. Report an already
            # committed deletion if compaction alone fails (disk full, busy).
            try:
                db.execute('VACUUM')
            except sqlite3.Error as exc:
                return dict(result, ok=False, error_code='vacuum_failed', after_bytes=path.stat().st_size,
                            error=f"已清理 {result['removed']} 条，压缩失败：{exc}")
            result['vacuumed'] = True
    result['after_bytes'] = path.stat().st_size
    return result
