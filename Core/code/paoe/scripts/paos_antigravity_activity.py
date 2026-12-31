"""Confirm explicit Antigravity App inputs after their first model response.

An opt-in Hook uses one replaceable cursor beside the standard activity file.
It contains only a binding tag, high-water index and at most one pending input
tag. First observation or switched trajectory establishes a baseline only.
"""
import json
import re
import sys

from paos_activity import _log_input, _tag, context_home, eligible, paths
from paos_antigravity_steps import read_tail, Unknown
from paos_local_writer import edit_file


def _ticket(step):
    return [step.index, _tag(step.run.hex(), step.content.hex())]


def _explicit(step):
    return (step.local and step.kind == 14 and step.source == 4 and step.status == 3
            and step.transitions == (3,) and re.fullmatch(rb'[a-f0-9]{32}', step.content)
            and re.fullmatch(rb'[a-f0-9]{8}(?:-[a-f0-9]{4}){3}-[a-f0-9]{12}', step.run))


def _response(steps, user):
    # A real transport retry can add system errors before a successful response.
    # A delayed PostInvocation may see later tool steps. Stop at the first model
    # response, never look across a new input, a foreign run or cancellation.
    for step in steps:
        if not step.local or step.run != user.run or step.status != 3:
            return False
        if step.kind == 15:
            return step.source == 2 and step.transitions == (8, 3)
        if (step.kind, step.source) not in ((101, 6), (17, 5)) or step.transitions != (3,):
            return False
    return False


def advance(previous, binding, steps, event):
    """Return the new cursor and an optional content id. No filesystem access."""
    end = steps[-1].index + 1 if steps else 0
    state = dict(binding=binding, end=end, pending=None)
    if not isinstance(previous, dict) or previous.get('binding') != binding:
        return state, None
    start = previous['end']
    if type(start) is not int or start < 0:
        raise Unknown('cursor')
    if end < start or (steps and steps[0].index > start):
        return state, None
    pending = previous['pending']
    if event == 'PreInvocation':
        if end == start:
            return previous, None  # Duplicate pre must preserve the original reservation.
        tail = steps[-1]
        if (tail.kind, tail.source) == (101, 6) and len(steps) > 1:
            tail = steps[-2]
        if (tail.index >= start and _explicit(tail)
                and not any(s.index < tail.index and (s.content == tail.content or s.run == tail.run)
                            for s in steps)):
            state['pending'] = _ticket(tail)
    elif event == 'PostInvocation' and pending:
        for i, user in enumerate(steps):
            if (_explicit(user) and _ticket(user) == pending and _response(steps[i+1:], user)
                    and not any(s.kind == 14 for s in steps[i+1:])):
                return state, user.content.decode('ascii')
    return state, None


def confirm(installation, data, owner, target, event):
    """Never let an unavailable host DB prevent the ordinary L1 Hook."""
    session = target['session_id']
    files = paths(target, owner, data)
    if not files:
        return
    log, stop = files
    cursor = log.with_name('input-cursor.json')
    try:
        with edit_file(log, timeout=.15):
            current = context_home(installation, 'antigravity', session)
            if not current or current[0]['home_id'] != owner or current[1] != target:
                return
            home = current[0]
            if (home['project_id'] != target.get('project_id') or stop.exists()
                    or not eligible(owner, home['project_root'], 'antigravity')):
                return
            try:
                previous = json.loads(cursor.read_bytes()) if cursor.exists() else None
                trajectory, steps = read_tail(session)
                state, mid = advance(previous, _tag(owner, session, trajectory), steps, event)
            except (ValueError, TypeError, KeyError) as error:
                # Discard stale reservations when a callback could not be observed.
                cursor.unlink(missing_ok=True)
                reason = str(error) if isinstance(error, Unknown) else type(error).__name__
                print('Antigravity input unknown: ' + reason, file=sys.stderr)
                return
            if mid:
                _log_input(files, owner, session, mid)
            if state != previous:
                tmp = cursor.with_suffix('.tmp')
                tmp.write_text(json.dumps(state), encoding='utf-8')
                tmp.replace(cursor)
    except (OSError, RuntimeError, ValueError) as error:
        print('Antigravity input unavailable: ' + type(error).__name__, file=sys.stderr)
