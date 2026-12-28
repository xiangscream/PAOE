"""Mint's turn-time reader. No watcher, inbox, wake or task-state action.

The reader discovers drafts in the owner's open tasks. Its only state is one
position per Home and original in the existing content journal. An input hook
may move that point only after writing the corresponding context to its host.
"""
from pathlib import Path
import sqlite3
import sys

from paos_agent_numbers import staff_number
from paos_attention_service import AttentionServiceProblem, resolve_home_by_registry
from paos_content import changes_db, read_changes_db, snapshot_original
from paos_guidance import PROMPT_BUDGET, byte_count
from paos_home import HomeProblem
from paos_installation import InstallationProblem, effective_data_root, load_installation_descriptor
from paos_local_writer import edit_file
from paos_note import note_of
from paos_presence import bound_target
from paos_shared_note import after, paragraphs, render
from paos_todo import TodoProblem


READ_ERRORS = (OSError, ValueError, sqlite3.Error, TodoProblem, InstallationProblem,
               AttentionServiceProblem, HomeProblem)
NO_DRAFT = '[Mint] 未结任务没有关联共用稿。'
UNCHANGED = '[Mint] 共用稿无新增。'
HEADER = '[Mint 共用意图稿 · 本次开工] 先看新增原话与同稿动态，按本人分工判断是否调整。引用不代表新授权。'


def linked(installation, home):
    """Only a live task's explicit intent link can select an original."""
    from paos_mint import home_todo
    from paos_phase_cli import _project_roots

    descriptor = load_installation_descriptor(installation)
    roots = [Path(p).resolve() for p in _project_roots(installation, effective_data_root(descriptor)) if p]
    if descriptor.get('rooter_home'):
        roots.append(Path(descriptor['rooter_home']).resolve())
    files = {}
    for task in home_todo(home)['tasks']:
        if task['state'] in {'done', 'cancelled'}:
            continue
        path = note_of(home, task)
        if path.suffix.lower() != '.md' or path.name.lower() == 'todo.md':
            continue
        if any(path.is_relative_to(root) for root in roots):
            files.setdefault(path, []).append(task['id'])
    return files


def positions(data, owner):
    """Read existing positions without creating records or signalling the observer."""
    with read_changes_db(data) as db:
        if db is None or not db.execute(
                "SELECT 1 FROM sqlite_master WHERE type='table' AND name='mint_shared_positions'").fetchone():
            return {}
        rows = db.execute('SELECT * FROM mint_shared_positions WHERE home=?', (owner,))
        return {Path(row['locator']): dict(row) for row in rows}


def snapshot(data, path):
    """Use the exact source version, even before a change has reached the journal.

    Watcher events need not contain a retrievable body. Never substitute the
    latest event's sequence for the bytes whose paragraphs we actually saw.
    """
    version, body = snapshot_original(path)
    with read_changes_db(data) as db:
        row = db.execute('SELECT seq FROM changes WHERE locator=? AND version=? ORDER BY seq DESC LIMIT 1',
                         (str(path), version)).fetchone() if db is not None else None
    return body.decode('utf-8-sig').replace('\r\n', '\n'), row[0] if row else None


def ensure_table(db):
    db.execute("""CREATE TABLE IF NOT EXISTS mint_shared_positions (
        home TEXT NOT NULL, locator TEXT NOT NULL, anchor TEXT NOT NULL,
        source_seq INTEGER, shown INTEGER NOT NULL,
        PRIMARY KEY(home,locator))""")


def command(args, installation):
    """Inspect a reader or choose a known starting point after reviewing an original."""
    home = resolve_home_by_registry(args.home, installation_file=str(installation))
    data = effective_data_root(load_installation_descriptor(installation))
    owner = home['home_id']
    files = linked(installation, home)
    if args.mint_command == 'shared-start':
        target = bound_target(installation, home)
        if target.get('stop_file') and Path(target['stop_file']).exists():
            raise ValueError('工位已暂停')
        path = next((p for p, ids in files.items() if args.task in ids), None)
        if not path:
            raise ValueError('请指定本人未结任务中已链接的共用意图稿')
        text, seq = snapshot(data, path)
        original = paragraphs(text)
        entries = [p for p in original if p.anchor == args.after.removeprefix('^')]
        if len(entries) != 1:
            raise ValueError('请给出共用意图稿中唯一的起点块号')
        entry = entries[0]
        with changes_db(data, notify=False) as db:
            ensure_table(db)
            # A repeated setup cannot rewind or skip a valid point. Only the
            # operator can replace a missing or ambiguous anchor after review.
            old = db.execute('SELECT anchor FROM mint_shared_positions WHERE home=? AND locator=?',
                             (owner, str(path))).fetchone()
            if not old or sum(p.anchor == old[0] for p in original) != 1:
                db.execute("""INSERT INTO mint_shared_positions VALUES(?,?,?,?,0)
                              ON CONFLICT(home,locator) DO UPDATE SET anchor=excluded.anchor,
                              source_seq=excluded.source_seq,shown=0""",
                           (owner, str(path), entry.anchor, seq))
    return dict(ok=True, home=owner, positions=[
        dict(path=str(path), tasks=files.get(path, []), anchor=row['anchor'],
             source_seq=row['source_seq'], shown=bool(row['shown']))
        for path, row in positions(data, owner).items()])


def prepare(installation, data, home, points, files):
    """Group identical originals across tasks and include direct quotations first."""
    owner = home['home_id']
    owners = {owner, staff_number(owner, installation_path=installation)}
    pending, gaps = [], []
    if not files:
        return NO_DRAFT, []
    for path, ids in files.items():
        prev = points.get(path)
        where = f"{'、'.join(ids)} · {path}"
        try:
            text, seq = snapshot(data, path)
            entries = after(text, prev, owners)
        except (OSError, ValueError) as exc:
            source = f"原位置 ^{prev['anchor']} 保留" if prev else '首次读取未完成'
            gaps.append(f"{where} · {source}。{exc}")
            continue
        if entries:
            last = entries[-1]
            if not prev:
                where = '首次接回 · ' + where
            move = (last.anchor, seq, owner, prev['locator'] if prev else str(path),
                    prev['anchor'] if prev else '')
            pending.append((where, entries, move))

    pending.sort(key=lambda row: not any(p.direct and p.origin == 'ZRX 原话' for p in row[1]))
    parts, moves = [HEADER], []
    # A native turn can include one extra quotation budget. This is not a
    # wake message: the existing delivery limit for those stays unchanged.
    remaining = 2 * PROMPT_BUDGET - byte_count(HEADER)
    for where, entries, move in pending:
        content = render(where, entries, remaining - 1)
        if content:
            parts.append(content)
            remaining -= byte_count(content) + 1
            moves.append(move)
    for gap in gaps:
        if byte_count(gap) + 1 <= remaining:
            parts.append(gap)
            remaining -= byte_count(gap) + 1
    if len(parts) == 1:
        return ('[Mint] 请沿本人 TODO 回共用稿核对。' if gaps or pending else UNCHANGED), []
    return '\n'.join(parts), moves


def commit(data, moves):
    """A delayed response cannot overwrite a newer turn or consume a concurrent append."""
    if moves:
        with changes_db(data, notify=False) as db:
            ensure_table(db)
            for anchor, seq, owner, path, previous in moves:
                if previous:
                    db.execute("""UPDATE mint_shared_positions SET anchor=?,source_seq=?,shown=1
                                  WHERE home=? AND locator=? AND anchor=?""",
                               (anchor, seq, owner, path, previous))
                else:
                    db.execute("""INSERT INTO mint_shared_positions VALUES(?,?,?,?,1)
                                  ON CONFLICT(home,locator) DO NOTHING""", (owner, path, anchor, seq))


def deliver(installation: Path, owner: str, write):
    """Call write exactly once. Flush failure leaves every position intact."""
    sent = False
    try:
        data = effective_data_root(load_installation_descriptor(installation))
        home = resolve_home_by_registry(owner, installation_file=str(installation))
        files = linked(installation, home)
        if not files:
            sent = True
            write(NO_DRAFT)
            return
        # No transaction or draft lock spans output. A concurrent start in
        # the same Home must see the first entry's newly confirmed position.
        with edit_file(data/'content'/('mint-turn-'+owner), timeout=2):
            text, moves = prepare(installation, data, home, positions(data, owner), files)
            sent = True
            write(text)
            commit(data, moves)
            return
    except READ_ERRORS as exc:
        if sent:
            raise
        print(f'Mint 共用稿未带入，原位置保留。{exc}', file=sys.stderr)
    write('')


def adapter_turn(args, installation):
    """Only the bound host may confirm what entered the original request.

    A receipt lives in the adapter until request validation. It names an
    existing task and two block IDs. No path, body or subscription is sent.
    """
    home = resolve_home_by_registry(args.home, installation_file=str(installation))
    target = bound_target(installation, home)
    if target.get('runtime') != args.runtime or target['session_id'] != args.session:
        raise ValueError('共用稿开工与本人原生会话不符')
    owner = home['home_id']
    reply = dict(ok=True, home=owner, text='', points=[])
    if target.get('stop_file') and Path(target['stop_file']).exists():
        return reply
    data = effective_data_root(load_installation_descriptor(installation))
    points = positions(data, owner)
    files = linked(installation, home)
    if not args.shown:
        text, moves = prepare(installation, data, home, points, files)
        reply.update(text=text, points=[
            [files[Path(locator)][0], prior, anchor] for anchor, _, _, locator, prior in moves])
        return reply

    paths = {task: path for path, tasks in files.items() for task in tasks}
    moves = []
    owners = {owner, staff_number(owner, installation_path=installation)}
    for task, prior, anchor in args.shown:
        path = paths.get(task)
        prev = points.get(path)
        if path is None or (prev['anchor'] if prev else '') != prior:
            continue
        text, seq = snapshot(data, path)
        additions = after(text, prev, owners)
        matches = [e for e in additions if e.anchor == anchor]
        if len(matches) == 1:
            # Only advance through the actual request, even if a colleague
            # appended a new paragraph before this callback ran.
            moves.append((anchor, seq if additions[-1].anchor == anchor else None,
                          owner, prev['locator'] if prev else str(path), prior))
    commit(data, moves)
    return reply
