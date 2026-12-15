"""Shared responsibility eligibility and the retired native-stop entry."""


def on_stop(data, home, *, staff, event, task_id, interrupted, reentry, waiting_human,
            client=None, presence_only=False):
    if not event.strip():
        raise ValueError("停止事件需要原宿主事件 ID")
    return {
        "ok": True,
        "schema": "paoe-context-stop/v1",
        "event": event,
        "action": "stop",
        "reason": "automatic_continuation_retired",
        "rooms_offline": [],
        "presence_checked": False,
    }


def executable_tasks(todo, task_id=''):
    """Shared business eligibility, independent of native Stop or busy state."""
    current = todo['current']
    active = [r.removeprefix('task:') for r in current['context_refs'] if r.startswith('task:')]
    focused = task_id or (active[0] if len(active) == 1 else '')
    available = [t for t in todo['tasks'] if t['state'] in {'doing', 'todo'}
                 and not t['waiting'] and not (t['id'] == focused and current['waiting'])
                 and not any(r.startswith('wait-for:') for r in t.get('source_refs', []))]
    available.sort(key=lambda t: (t['state'] != 'doing', t['id'] != focused))
    return available
