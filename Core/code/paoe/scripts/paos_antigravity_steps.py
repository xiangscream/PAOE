"""Read a bounded 2.41.1 App step suffix, never a message or model payload.

The packaged interpreter has no protobuf runtime. Read only the scalar fields
used by this adapter. Other wire fields are skipped without decoding them.
"""
from contextlib import closing
from dataclasses import dataclass
from pathlib import Path
import sqlite3
from time import monotonic
from uuid import UUID


class Unknown(ValueError):
    """No input evidence. A schema or metadata change requires a new review."""


def _number(data, pos):
    n = 0
    for shift in range(0, 70, 7):
        if pos == len(data):
            break
        byte = data[pos]
        pos += 1
        n |= (byte & 127) << shift
        if byte < 128:
            return n, pos
    raise Unknown("invalid_varint")


def _fields(data, wanted):
    pos = 0
    while pos < len(data):
        tag, pos = _number(data, pos)
        key, wire = divmod(tag, 8)
        if not key or (key in wanted and wanted[key] != wire):
            raise Unknown("metadata_wire")
        if wire == 0:
            value, pos = _number(data, pos)
        elif wire == 2:
            length, pos = _number(data, pos)
            if key in wanted:
                value = data[pos:pos + length]
            pos += length
        elif wire in (1, 5):
            pos += 8 if wire == 1 else 4
        else:
            raise Unknown("metadata_wire")
        if pos > len(data):
            raise Unknown("truncated_metadata")
        if key in wanted:
            yield key, value


@dataclass(frozen=True)
class Step:
    index: int
    kind: int
    status: int
    source: int
    run: bytes
    content: bytes
    transitions: tuple
    local: bool


def _step(row, trajectory, session):
    index, kind, status, fmt, raw = row
    if fmt != 0:
        raise Unknown("step_format")
    # Other actions are barriers, including tools. Do not fetch their metadata.
    if kind not in (14, 15, 17, 101):
        return Step(index, kind, status, 0, b'', b'', (), False)
    if not isinstance(raw, bytes) or not raw:
        raise Unknown("metadata_missing")
    meta = dict(_fields(raw, {3: 0, 12: 2, 20: 2, 26: 2, 35: 2}))
    origin = dict(_fields(meta.get(20, b''), {1: 2, 2: 0, 4: 2}))
    local = (origin.get(1), origin.get(4), origin.get(2, 0)) == (trajectory, session, index)
    changes = tuple(dict(_fields(item, {1: 0})).get(1)
                    for _, item in _fields(meta.get(26, b''), {1: 2}))
    return Step(index, kind, status, meta.get(3, 0), meta.get(12, b''),
                meta.get(35, b''), changes, local)


def read_tail(session):
    """Take one short consistent read. A busy writer always wins. No scanning."""
    if str(UUID(session)) != session:
        raise Unknown("session")
    path = Path.home()/'.gemini'/'antigravity'/'conversations'/(session + '.db')
    start = monotonic()
    try:
        with closing(sqlite3.connect(path.as_uri() + '?mode=ro', uri=True, timeout=0)) as db:
            db.set_progress_handler(lambda: monotonic() - start > .12, 200)
            db.execute('PRAGMA query_only=ON')
            db.execute('BEGIN')
            if db.execute('PRAGMA user_version').fetchone() != (1,):
                raise Unknown("version")
            head = db.execute('SELECT trajectory_id,cascade_id FROM trajectory_meta LIMIT 2').fetchall()
            if len(head) != 1 or head[0][1] != session or not head[0][0]:
                raise Unknown("binding")
            rows = db.execute('''SELECT idx,step_type,status,step_format,
                CASE WHEN step_type IN (14,15,17,101) AND length(metadata)<=4096 THEN metadata END
                FROM steps ORDER BY idx DESC LIMIT 32''').fetchall()
    except sqlite3.Error as exc:
        code = getattr(exc, 'sqlite_errorcode', 0) & 255
        reason = {sqlite3.SQLITE_BUSY: 'db_locked', sqlite3.SQLITE_LOCKED: 'db_locked',
                  sqlite3.SQLITE_INTERRUPT: 'timeout', sqlite3.SQLITE_CANTOPEN: 'unavailable',
                  sqlite3.SQLITE_SCHEMA: 'schema', sqlite3.SQLITE_ERROR: 'schema'}
        raise Unknown(reason.get(code, 'sqlite_' + str(code))) from exc
    # Parsing, identity checks and PAOE writes happen after releasing the DB.
    trajectory = head[0][0]
    if not isinstance(trajectory, str) or not trajectory.isascii():
        raise Unknown("trajectory")
    steps = [_step(row, trajectory.encode(), session.encode()) for row in reversed(rows)]
    if steps and (type(steps[-1].index) is not int or steps[-1].index < 0 or
                  (len(steps) < 32 and steps[0].index != 0) or
                  any(step.index != steps[-1].index - i for i, step in enumerate(reversed(steps)))):
        raise Unknown("step_index")
    return trajectory, steps
