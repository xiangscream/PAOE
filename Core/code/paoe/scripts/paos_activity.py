"""Project the last verified input, never infer a turn's task from a previous focus.

Project the existing receiver or context logs. Do not persist session IDs,
prompt text or a second presence ledger. No input is not evidence of idleness.
"""
from __future__ import annotations

import hashlib
import json
import os
from datetime import datetime, timezone
from pathlib import Path
import sys

from paos_directory import active_member
from paos_workstation import WorkstationProblem, posix_windows_drive_locator

TAIL_BYTES = 65536


def paths(target, owner=None, data=None):
    """Allow only existing host log locations for a registered target."""
    if not target or not target.get('session_id'):
        return None
    runtime = target.get('runtime')
    raw = target.get('stop_file')
    stop = Path(posix_windows_drive_locator(raw)) if raw else None
    if (stop is None and runtime != 'opencode') or (stop and not stop.is_absolute()):
        return None
    if runtime == 'codex':
        location = (target.get('extension') or {}).get('receiver_runtime_file')
        if not location:
            return None
        log = Path(posix_windows_drive_locator(location) + '.lifecycle.jsonl')
    elif runtime in ('opencode', 'dsh', 'antigravity') and data and owner:
        if owner in ('.', '..') or Path(owner).name != owner:
            return None
        log = data / 'runtime' / (runtime + '-context') / owner / 'events.jsonl'
    else:
        return None
    return (log, stop) if log.is_absolute() else None


def eligible(owner, project_root, runtime):
    if not project_root:
        return owner == 'rooter-001' and runtime == 'codex'
    return active_member(owner, project_root, runtime)


def _tag(*fields):
    # A rebind may reuse exactly the same file. Never expose the raw session
    # or turn ID in the view, and never inherit activity from another binding.
    return hashlib.blake2s(json.dumps(fields).encode(), digest_size=12).hexdigest()


def _recent(log, *, requests=False):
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
        if b'work_input' not in line and b'work_focus' not in line and not (requests and b'request_checked' in line):
            continue
        try:
            row = json.loads(line)
        except (UnicodeError, ValueError):
            return  # Do not show an older focus past a damaged activity record.
        if isinstance(row, dict):
            if log.name == 'events.jsonl':
                row['event'] = row.get('action')
            yield row


def _append(log, event, **fields):
    with log.open('a', encoding='utf-8') as stream:
        if log.name == 'events.jsonl':
            row = dict(at=datetime.now(timezone.utc).isoformat(), action=event, **fields)
            stream.write(json.dumps(row) + '\n')
        else:
            from wakeup_native.codex_receiver import record_lifecycle
            record_lifecycle(stream, event, **fields)


def input_seen(home, target, turn):
    """Called under the owner's lock. Only a verified input may replace a focus."""
    owner = home['home_id']
    files = paths(target)
    if not files or not eligible(owner, home.get('project_root'), target['runtime']):
        return False
    return _log_input(files, owner, target['session_id'], turn)


def _log_input(files, owner, session, turn):
    log, stop = files
    binding = _tag(owner, session)
    if turn:
        turn = _tag(binding, turn)
        if any(r.get('turn') == turn for r in _recent(log)):
            return False
    if stop and stop.exists():
        return False
    _append(log, 'work_input', binding=binding, turn=turn or None)
    return True


def _checked_turn(rows, binding, target):
    """Only the current model request can confirm a queued input's task.
    The plugin already records its verified input IDs. Read them locally,
    including when an async input callback finished after the model check.
    """
    request = next((r for r in rows if r.get('event') == 'request_checked'), None)
    if not request or request.get('session') != target['session_id']:
        return set()
    ids = [request.get('input')] if target['runtime'] == 'opencode' else request.get('inputIds')
    if not isinstance(ids, list):
        return set()
    return {_tag(binding, mid) for mid in ids if isinstance(mid, str) and mid}


def latest(owner, target, project_root, data=None, *, for_write=False):
    """Show admission immediately, but gate a new focus on the executing input."""
    files = paths(target, owner, data)
    if not files or not eligible(owner, project_root, target['runtime']):
        return None
    # Antigravity confirms input after a response. It cannot attribute a task edit.
    if for_write and target['runtime'] == 'antigravity':
        return None
    log, stop = files
    if stop and stop.exists():
        return None
    binding = _tag(owner, target['session_id'])
    focuses = {}
    try:
        check = for_write and target['runtime'] in ('opencode', 'dsh')
        rows = _recent(log, requests=check)
        if check:
            rows = list(rows)
            turns = _checked_turn(rows, binding, target)
        for row in rows:
            if row.get('event') == 'work_focus':
                focuses.setdefault(row.get('input_at'), row.get('task'))
            elif row.get('event') == 'work_input':
                if row.get('binding') != binding:
                    break
                if check and row.get('turn') not in turns:
                    return None
                at = row.get('at')
                if not isinstance(at, str) or not datetime.fromisoformat(at).tzinfo:
                    break
                return dict(at=at, task=focuses.get(at))
    except (OSError, ValueError, TypeError):
        return dict(at=None, task=None, error='unreadable')
    # A Contact alone cannot prove that an optional plugin is loaded.
    return dict(at=None, task=None) if target['runtime'] == 'codex' else None


def confirmed(activity, focus, tasks):
    """Only show an open, explicitly selected task still in the current TODO."""
    if not activity or not activity.get('task'):
        return activity
    task = next((t for t in tasks if t['id'] == focus == activity['task']
                 and t['state'] not in ('done', 'cancelled')), None)
    if task is None:
        return dict(at=activity['at'], task=None)
    return dict(at=activity['at'], task=focus, title=task['title'])


def context_home(installation, runtime, session):
    """Match an adapter session to one registered owner. An alias is not a second seat."""
    from paos_attention_home import resolve_home_by_registry
    from paos_contact import load_native_targets
    targets = load_native_targets(Path(installation).parent, installation_path=installation) or {}
    matches = [(key, target) for key, target in targets.items()
               if target.get('runtime') == runtime and target.get('session_id') == session]
    if len(matches) != 1:
        return None
    owner, target = matches[0]
    home = resolve_home_by_registry(owner, installation_file=str(installation))
    return home, target


def context_input(installation, event):
    """Receive only IDs from a selected plugin. Verify Contact and TEAM before appending.
    A replay, stopped or non-matching Home records nothing. Never call Mint or Web APIs.
    """
    from paos_installation import effective_data_root, load_installation_descriptor
    from paos_local_writer import edit_file
    runtime, session, mid = event['runtime'], event['session'], event['input']
    if runtime not in ('opencode', 'dsh') or not all(isinstance(v, str) and v for v in (mid, session)):
        return False
    match = context_home(installation, runtime, session)
    if match is None:
        return False
    home, target = match
    owner = home['home_id']
    if (owner, home['project_id']) != (event['home'], event['project']):
        return False
    data = effective_data_root(load_installation_descriptor(installation))
    files = paths(target, owner, data)
    if not files or (files[1] and files[1].exists()) or not eligible(owner, home['project_root'], runtime):
        return False
    with edit_file(files[0]):
        return _log_input(files, owner, session, mid)


SESSION_KEYS = (('codex', 'CODEX_THREAD_ID'), ('opencode', 'OPENCODE_SESSION_ID'), ('dsh', 'DSH_SESSION_ID'))


def child_environment(runtime=None, *, source=None):
    """A background worker has no interactive identity. A host retains only its own."""
    env = dict(os.environ if source is None else source)
    for host, key in SESSION_KEYS:
        if host != runtime:
            env.pop(key, None)
    if runtime != 'codex':
        env.pop('CODEX_APP_TOOLS_PIPE_PATH', None)
    return env


def focus_ticket(installation):
    """Pin the input before a task edit; a delayed finish cannot claim new input."""
    from paos_installation import load_installation_descriptor, effective_data_root
    signals = [(host, os.environ[key]) for host, key in SESSION_KEYS
        if os.environ.get(key)]
    if len(signals) != 1:
        return None
    try:
        runtime, session = signals[0]
        cfg = load_installation_descriptor(installation)
        data = effective_data_root(cfg)
        if runtime == 'codex':
            from codex_receiver_session_start import registered_target
            home, target = registered_target(session, cfg)
        else:
            pair = context_home(installation, runtime, session)
            if not pair:
                return None
            home, target = pair
        owner = home['home_id']
        item = latest(owner, target, home.get('project_root'), data, for_write=True)
        if item and item['at']:
            return owner, paths(target, owner, data), item['at']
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
        if log.is_file() and not (stop and stop.exists()):
            _append(log, 'work_focus', input_at=at, task=result['task_id'])
    except OSError as exc:
        print(f'activity unavailable: {type(exc).__name__}', file=sys.stderr)


def summary(installation, project=None, *, compact=False):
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
        item = latest(owner, targets.get(owner), root, data)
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
    if compact:
        from paos_content import read_changes_db
        from paos_presence import session_states
        sessions = {k: v.get('session_id') for k, v in targets.items() if v.get('session_id')}
        with read_changes_db(data) as db:
            states = session_states(db, sessions)
        for row in rows:
            item = row.pop('activity')
            row.update(last_input_at=(item or {}).get('at'), confirmed_task=(item or {}).get('task'),
                       state=states.get(row['home'], 'unknown'))
            if item is None:
                row['input_status'] = 'unavailable'
            elif item.get('error'):
                row['input_status'] = item['error']
    return dict(ok=True, members=rows)


if __name__ == '__main__':
    # The two plugin adapters send a small envelope on stdin, never the native event.
    recorded = context_input(Path(sys.argv[1]), json.load(sys.stdin.buffer))
    print(json.dumps(dict(ok=True, recorded=recorded)))
