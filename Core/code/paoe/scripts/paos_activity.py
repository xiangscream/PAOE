"""Project the last verified input, never infer a turn's task from a previous focus.

Use only the registered Codex lifecycle file. No SQL, business text, prompt or
session identifier is written here. A missing event is not evidence of idleness.
"""
from __future__ import annotations

import hashlib
import json
import os
from datetime import datetime
from pathlib import Path
import sys

from paos_directory import active_codex_member
from paos_workstation import WorkstationProblem, posix_windows_drive_locator

TAIL_BYTES = 65536


def paths(target):
    """Resolve paths from Contact only, never from a request or a log record."""
    if not target or target.get('runtime') != 'codex' or not target.get('session_id'):
        return None
    runtime = (target.get('extension') or {}).get('receiver_runtime_file')
    if not runtime or not target.get('stop_file'):
        return None
    log = Path(posix_windows_drive_locator(runtime) + '.lifecycle.jsonl')
    stop = Path(posix_windows_drive_locator(target['stop_file']))
    return (log, stop) if log.is_absolute() and stop.is_absolute() else None


def eligible(owner, project_root):
    if not project_root:
        return owner == 'rooter-001'
    return active_codex_member(owner, project_root)


def _tag(*fields):
    # A rebind may reuse exactly the same file. Never expose the raw session
    # or turn ID in the view, and never inherit activity from another binding.
    return hashlib.blake2s(json.dumps(fields).encode(), digest_size=12).hexdigest()


def _recent(log):
    """Read a bounded suffix. Discard a partial first line and an unflushed tail."""
    try:
        with log.open('rb') as stream:
            start = max(0, stream.seek(0, 2) - TAIL_BYTES)
            stream.seek(start)
            if start:
                stream.readline(TAIL_BYTES)
            lines = stream.read(TAIL_BYTES).split(b'\n')[:-1]
    except FileNotFoundError:
        return
    for line in reversed(lines):
        if b'work_input' not in line and b'work_focus' not in line:
            continue
        try:
            row = json.loads(line)
        except (UnicodeError, ValueError):
            return  # Do not show an older focus past a damaged activity record.
        if isinstance(row, dict):
            yield row


def _append(log, event, **fields):
    from wakeup_native.codex_receiver import record_lifecycle
    with log.open('a', encoding='utf-8') as stream:
        record_lifecycle(stream, event, **fields)


def input_seen(home, target, turn):
    """Called under the receiver prepare lock, after identity and STOP checks."""
    owner = home['home_id']
    files = paths(target)
    if not files or not eligible(owner, home.get('project_root')):
        return
    log, stop = files
    binding = _tag(owner, target['session_id'])
    if turn:
        turn = _tag(binding, turn)
        if any(r.get('turn') == turn for r in _recent(log)):
            return
    if not stop.exists():
        _append(log, 'work_input', binding=binding, turn=turn or None)


def latest(owner, target, project_root):
    """Return only a timestamp and a candidate focus; the TODO must confirm it."""
    files = paths(target)
    if not files or not eligible(owner, project_root):
        return None
    log, stop = files
    if stop.exists():
        return None
    binding = _tag(owner, target['session_id'])
    focuses = {}
    try:
        for row in _recent(log):
            if row.get('event') == 'work_focus':
                focuses.setdefault(row.get('input_at'), row.get('task'))
            elif row.get('event') == 'work_input':
                if row.get('binding') != binding:
                    break
                at = row.get('at')
                if not isinstance(at, str) or not datetime.fromisoformat(at).tzinfo:
                    break
                return dict(at=at, task=focuses.get(at))
    except (OSError, ValueError, TypeError):
        return dict(at=None, task=None, error='unreadable')
    return dict(at=None, task=None)


def confirmed(activity, focus, tasks):
    """Only show an open, explicitly selected task still in the current TODO."""
    if not activity or not activity.get('task'):
        return activity
    task = next((t for t in tasks if t['id'] == focus == activity['task']
                 and t['state'] not in ('done', 'cancelled')), None)
    if task is None:
        return dict(at=activity['at'], task=None)
    return dict(at=activity['at'], task=focus, title=task['title'])


def focus_ticket(installation):
    """Pin the input before a task edit; a delayed finish cannot claim new input."""
    from codex_receiver_session_start import registered_target
    from paos_installation import load_installation_descriptor
    session = os.environ.get('CODEX_THREAD_ID')
    if not session:
        return None
    try:
        home, target = registered_target(session, load_installation_descriptor(installation))
        owner = home['home_id']
        item = latest(owner, target, home.get('project_root'))
        if item and item['at']:
            return owner, paths(target), item['at']
    except (OSError, ValueError, RuntimeError, KeyError, WorkstationProblem) as exc:
        print(f'activity unavailable: {type(exc).__name__}', file=sys.stderr)
    return None


def focus_saved(ticket, result):
    if not ticket or not result.get('ok') or result.get('replayed'):
        return
    owner, (log, stop), at = ticket
    if owner != result.get('home') or not result.get('task_id'):
        return
    try:
        if log.is_file() and not stop.exists():
            _append(log, 'work_focus', input_at=at, task=result['task_id'])
    except OSError as exc:
        print(f'activity unavailable: {type(exc).__name__}', file=sys.stderr)


def summary(installation, project=None):
    """Read the roster once. Only a matching focus needs a TODO read."""
    from paos_agent_numbers import load_numbers, resolve_numbers_path
    from paos_contact import load_native_targets
    from paos_installation import load_installation_descriptor, effective_data_root
    from paos_registry import ProjectRegistry
    from paos_todo import parse_home_task, TodoProblem

    cfg = load_installation_descriptor(installation)
    data = effective_data_root(cfg)
    targets = load_native_targets(data, installation_path=installation) or {}
    registry = ProjectRegistry(installation)
    names = load_numbers(resolve_numbers_path(None, installation, cfg))
    directory = data / 'project-registry/projects'
    projects = [project] if project else sorted(p.stem for p in directory.glob('*.json') if p.stem.isdigit())
    rows = []

    def add(owner, pid, root, folder):
        item = latest(owner, targets.get(owner), root)
        if item and item.get('task'):
            try:
                raw = (folder / 'TODO.md').read_bytes()
                home = dict(home_id=owner, project_id=pid, home_kind='project_agent' if pid else 'rooter')
                doc, task = parse_home_task(home, item['task'], raw)
                refs = [s[5:] for s in doc['current']['context_refs'] if s.startswith('task:')]
                item = confirmed(item, refs[0] if len(refs) == 1 else None, [task])
            except (OSError, ValueError, TodoProblem):
                item = dict(at=item['at'], task=None, error='todo_unavailable')
        rows.append(dict(home=owner, staff=names.get(owner, owner), project=pid, activity=item))

    for pid in projects:
        record = registry.read_record(pid)
        if record.get('root_path'):
            root = Path(posix_windows_drive_locator(record['root_path']))
            for owner in record['homes']:
                add(owner, pid, root, root / 'Workstations' / owner)
    if not project and cfg.get('rooter_home'):
        add('rooter-001', '', None, Path(posix_windows_drive_locator(cfg['rooter_home'])))
    return dict(ok=True, members=rows)
