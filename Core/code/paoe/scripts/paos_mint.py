"""Replaceable TODO/CAT checkpoint consumer hosted by the existing observer.

TODO owns definitions. The existing content journal owns explicit CAT events;
mint_runs records attempts, never business completion. Reservation commits
before native submission; an abandoned reservation stays uncertain.
"""
from argparse import Namespace
from contextlib import contextmanager
from datetime import datetime, timezone
from functools import wraps
import hashlib
import json
from pathlib import Path
from typing import Any, Iterator

from paos_content import changes_db, observer_notifications, pack, read_changes_db, record_version
from paos_installation import effective_data_root, load_installation_descriptor
from paos_attention_service import resolve_home_by_registry, AttentionServiceProblem
from paos_home import HomeProblem
from paos_guidance import (
    DELIVERY_GUIDE, PROMPT_BUDGET, RESUME_GUIDE,
    byte_count, guide_excerpt, resolve_guide_ref, whole_sentences,
)
from paos_phase_stop import executable_tasks
from paos_registry import ProjectRegistry, RegistryProblem
from paos_todo import task_snapshot
from paos_todo import GUIDANCE_FIELDS, read_todo, write_todo, TodoProblem
from paos_wake_delivery import deferred_mail, deliver, prior_reminder, target_for_home
from paos_wake_receipt import legacy_wake_receipt, rejection_kind
from paos_contact import load_native_targets


def _quiet_observer(method):
    """Suppress the observer's own signal for Mint's internal journal writes."""
    @wraps(method)
    def wrapped(*args, **kwargs):
        with observer_notifications(False):
            return method(*args, **kwargs)
    return wrapped


def event_fields(item):
    """Keep the exact pre-guidance ledger key and transition signature."""
    return {key: value for key, value in item.items() if key not in GUIDANCE_FIELDS}


def task_plan(doc, task_id):
    task = next((item for item in doc['tasks'] if item['id'] == task_id), None)
    if task and task.get('plan'):
        return task['plan']
    current = doc['current']
    anchors = [ref for ref in current['context_refs'] if ref.startswith('task:')]
    return current['next_action'] if anchors == ['task:' + task_id] else ''


def prompt_prefix(home):
    intro = '业务检查点已到。请从本人固定ENTRY和TODO恢复，实读匹配来源并继续已授权责任。\n'
    entry = str(Path(home['home_path']) / 'ENTRY.md') + '\n'
    return intro + entry if byte_count(entry) < PROMPT_BUDGET // 2 else intro


def prompt_item(label, source, next_action, item):
    ref = resolve_guide_ref(item.get('guide_ref', RESUME_GUIDE))
    locator = f"{ref[0].as_posix()}#{ref[1]}" if ref else ''
    line = f'{label}。下一步：{item.get("note") or next_action or "实读原件后推进"}。'
    if source:
        line += f' 来源：{source}。'
    if locator:
        line += f' 指南：{locator}'
    return line, ref


def fit_item(prefix, earlier, label, source, next_action, item):
    line, ref = prompt_item(label, source, next_action, item)
    if byte_count(prefix + line) > PROMPT_BUDGET:
        # Long TODO fields are still available at their authoritative source.
        link = {k: v for k, v in item.items() if k == 'guide_ref'}
        line, ref = prompt_item(label, source, '打开本项 TODO 读取完整动作', link)
        if byte_count(prefix + line) > PROMPT_BUDGET:
            line, ref = prompt_item(label, '', '打开本项 TODO 读取完整动作与来源', link)
    if byte_count(prefix + line) > PROMPT_BUDGET:
        line = f'{label[:120]}。打开本人 TODO 读取完整动作、来源与指南。'
        ref = None
    return (line, ref) if byte_count(prefix + '\n'.join([*earlier, line])) <= PROMPT_BUDGET else None


@contextmanager
def ledger(data):
    with changes_db(data) as db:
        db.execute('''CREATE TABLE IF NOT EXISTS mint_runs (
            target_home TEXT NOT NULL, checkpoint_id TEXT NOT NULL,
            status TEXT NOT NULL, receipt TEXT NOT NULL,
            PRIMARY KEY(target_home,checkpoint_id))''')
        yield db


def read_checkpoint(data, home, key):
    """An idle poll must not create a ledger or reserve a writer slot."""
    with read_changes_db(data) as db:
        if db is None or not db.execute("SELECT 1 FROM sqlite_master WHERE name='mint_runs'").fetchone():
            return None
        row = db.execute('SELECT receipt FROM mint_runs WHERE target_home=? AND checkpoint_id=?',
                         (home, key)).fetchone()
        return json.loads(row[0]) if row else None


def sleep_turn_key(session, generation):
    return 'sleep-turn:' + pack([session, generation])


def timer_key(task, point):
    return pack(['at', task['id'], point['id']])


def filter_pending_points(db, home, tasks):
    """Read only the exact timer keys in this TODO. Never edit the original points.

    Active Homes leave no attempt until submission. A native busy refusal, in
    contrast, already has a receipt and is not an automatic retry.
    """
    keys = {timer_key(task, p) for task in tasks for p in task['checkpoints'] if not p['cancelled']}
    if keys and db is not None and db.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name='mint_runs'").fetchone():
        for row in db.execute("""SELECT checkpoint_id FROM mint_runs
                                 WHERE target_home=? AND checkpoint_id IN
                                 (SELECT value FROM json_each(?))""", (home, pack(sorted(keys)))):
            keys.remove(row[0])
    for task in tasks:
        task['checkpoints'] = [p for p in task['checkpoints'] if timer_key(task, p) in keys]


def overdue_blocked_by_active(db, who, doc, tasks, presence, *, paused, stopped):
    """A pending appointment that could be reviewed now except for a live turn."""
    if paused or stopped or not presence or presence['state'] != 'active':
        return False
    now = datetime.now(timezone.utc)
    available = {t['id'] for t in executable_tasks(doc)}
    gates = {}
    if db.execute("SELECT 1 FROM sqlite_master WHERE name='mint_time_gates'").fetchone():
        gates = dict(db.execute("SELECT task,earliest FROM mint_time_gates WHERE home=?", (who,)))
    for task in tasks:
        if task['id'] in gates and datetime.fromisoformat(gates[task['id']]) > now:
            continue
        if any(ref.startswith('wait-for:') for ref in task['source_refs']):
            continue
        for point in task['checkpoints']:
            if point['armed'] and datetime.fromisoformat(point['at']) <= now:
                if task['id'] in available or (task['state'] == 'waiting' and point['on'] == 'manual'):
                    return True
    return False


def _open_appointments(doc):
    """Copy fields used for the pending list; do not change the owner's TODO."""
    fields = ('id', 'title', 'state', 'waiting', 'checkpoints', 'notify_after')
    tasks = []
    for task in doc['tasks']:
        if task['state'] in {'done', 'cancelled'}:
            continue
        # Send only explicit dependencies. Years of mail references are not
        # needed to choose a task or decide whether a reminder is still due.
        item = {field: task[field] for field in fields}
        item['source_refs'] = [ref for ref in task['source_refs'] if ref.startswith(('wait-for:', 'assign:'))]
        tasks.append(item)
    ids = [ref[5:] for ref in doc['current']['context_refs'] if ref.startswith('task:')]
    focus = next((task['id'] for task in tasks if ids == [task['id']]), '')
    return tasks, focus


def reminder_status(installation, data, home, *, reminders):
    """Read one generation and its pending timers in a single journal snapshot.

    For a plain presence query only a running turn can be blocking a timer.
    Leave both delivery queues alone unless the caller asks for them.
    """
    from paos_presence import read_record, registered_target, bound_target
    from paos_sleep_mail import waiting_for
    from paos_wake_delivery import deferred_ids
    from paos_workstation import posix_windows_drive_locator

    who = home['home_id']
    target = (registered_target if reminders else bound_target)(installation, home) or {}
    session = target.get('session_id')
    with read_changes_db(data) as db:
        if db is not None:
            db.execute('BEGIN')
        presence = read_record(db, who, session) if session else None
        if not reminders:
            result = dict(ok=True, home=who, **_sleep_status(db, who, session, presence),
                          overdue_blocked_by_active=False)
            if not presence or presence['state'] != 'active':
                return result

        stop = target.get('stop_file')
        stopped = bool(session and stop and Path(posix_windows_drive_locator(stop)).exists())
        try:
            reason = (data / 'mint-paused' / who).read_text(encoding='utf-8')
        except FileNotFoundError:
            reason = None
        try:
            doc = home_todo(home)
        except (OSError, TodoProblem, ValueError) as exc:
            if reminders:
                raise
            # Losing a readable task list does not erase a recorded native turn.
            return dict(result, overdue_blocked_by_active=None, overdue_error=str(exc))
        tasks, focus = _open_appointments(doc)
        filter_pending_points(db, who, tasks)
        overdue = overdue_blocked_by_active(db, who, doc, tasks, presence,
                                            paused=reason is not None, stopped=stopped)
        if not reminders:
            return dict(result, overdue_blocked_by_active=overdue)
        return dict(ok=True, home=who, focus=focus, tasks=tasks, bound=bool(session),
                    presence=presence, overdue_blocked_by_active=overdue,
                    mint_paused=reason, stopped=stopped,
                    deferred=deferred_ids(db, who), sleep_mail_pending=waiting_for(db, who))


def _sleep_status(db, home, session, presence):
    node = attempt = None
    if (presence and presence['state'] == 'sleeping'
            and db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='mint_runs'").fetchone()):
        turn = sleep_turn_key(session, presence['generation'])
        claim = db.execute('SELECT receipt FROM mint_runs WHERE target_home=? AND checkpoint_id=?',
                           (home, turn)).fetchone()
        if claim:
            reserved = json.loads(claim['receipt'])
            key = reserved['node']
            node = {'key': key, 'task_id': json.loads(key)[2], 'source': reserved.get('source', ''),
                    'generation': presence['generation']}
            row = db.execute('SELECT status,receipt FROM mint_runs WHERE target_home=? AND checkpoint_id=?',
                             (home, key)).fetchone()
            if row:
                attempt = dict(row)
                attempt['request_id'] = json.loads(row['receipt']).get('request_id')
    return {'presence': presence, 'node': node, 'attempt': attempt}


def handoff_seen(db, home, key):
    """Match the original event across subscriptions, including pre-link receipts."""
    if not key.startswith("["):
        return False
    fields = json.loads(key)
    if len(fields) != 4 or not isinstance(fields[2], dict):
        return False
    when = fields[2].get("when")
    if when not in {"task_done", "task_cancelled", "stage_delivered"}:
        return False
    prefix = pack(fields[:2])[:-1] + ","
    rows = db.execute("SELECT checkpoint_id FROM mint_runs WHERE target_home=? "
                      "AND status IN ('submitted','uncertain') AND substr(checkpoint_id,1,?)=?",
                      (home, len(prefix), prefix))
    for row in rows:
        prior = json.loads(row[0])
        if (len(prior) == 4 and isinstance(prior[2], dict)
                and prior[2].get("when") == when and prior[3] == fields[3]):
            return True
    return False


def reserve(data, home, key, source='', request_id='', *, sleep_turn=''):
    """在同一写事务中占用检查点及其共享来源。返回 True 才能继续本次处理。

    request_id 标识本次检查，和投递账里的原生请求号分开。先记结果未知再提交，
    这样即使进程在发送后退出，同一来源也不会因缺少成功记录被再次唤醒。
    """
    with ledger(data) as db:
        db.execute('BEGIN IMMEDIATE')
        if sleep_turn and db.execute('SELECT 1 FROM mint_runs WHERE target_home=? AND checkpoint_id=?',
                                     (home, sleep_turn)).fetchone():
            return False
        if handoff_seen(db, home, key) or prior_reminder(db, home, source) is not None:
            return False
        keys = [key] + (['source:' + source] if source else [])
        attempt = 'check:' + pack([key, request_id]) if request_id else ''
        if attempt and db.execute('SELECT 1 FROM mint_runs WHERE target_home=? AND checkpoint_id=?',
                                  (home, attempt)).fetchone():
            return False
        previous = [db.execute('SELECT * FROM mint_runs WHERE target_home=? AND checkpoint_id=?',
                               (home, k)).fetchone() for k in keys]
        if any(previous):
            outcomes = [json.loads(row['receipt']) for row in previous if row and row['status'] == 'rejected']
            # 新检查号可以复核一般拒绝。宿主已报忙或原绑定失效时，仍保留原次记录。
            if any(rejection_kind(outcome) in {'busy', 'binding_lost'} for outcome in outcomes):
                return False
            auto_recheck = (not request_id and previous[0] and not any(previous[1:])
                            and previous[0]['status'] == 'suppressed'
                            and json.loads(previous[0]['receipt']).get('reason') == 'responsibility_changed_before_submit')
            # A new explicit check can revisit a rejection, never a submitted
            # or unknown call. Replaying the same explicit request is inert.
            if not auto_recheck and (not request_id or any(r and (r['status'] not in {'rejected', 'suppressed'}
                or json.loads(r['receipt']).get('check_request_id') == request_id) for r in previous)):
                return False
        for k in keys:
            db.execute('INSERT OR REPLACE INTO mint_runs VALUES(?,?,?,?)',
                       (home, k, 'uncertain', pack({'reason': 'reserved_before_submit',
                                                  'retry': False, 'check_request_id': request_id,
                                                  'attempt_key': attempt})))
        if attempt:
            db.execute('INSERT INTO mint_runs VALUES(?,?,?,?)',
                       (home, attempt, 'uncertain', pack({'check_request_id': request_id})))
        if sleep_turn:
            db.execute('INSERT INTO mint_runs VALUES(?,?,?,?)',
                       (home, sleep_turn, 'claimed', pack({'node': key, 'source': source})))
    return True


def defer_batch(data, home, points, sleep_node, observed):
    """Return only this unsent batch to the scheduler after a presence change.

    A timer also reserves its transition ID. Keeping that ID (even as
    suppressed) would silently consume the timer until the task changes.
    """
    with ledger(data) as db:
        db.execute('BEGIN IMMEDIATE')
        for key, _, shared, _ in points:
            row = db.execute("SELECT receipt FROM mint_runs WHERE target_home=? AND checkpoint_id=?",
                             (home, key)).fetchone()
            reservation = json.loads(row[0])
            if reservation.get('reason') != 'reserved_before_submit':
                raise ValueError('检查点已不属于本次未发送批次')
            keys = [key, reservation['attempt_key'], 'source:' + shared if shared else '']
            db.executemany("DELETE FROM mint_runs WHERE target_home=? AND checkpoint_id=? AND status='uncertain'",
                           ((home, k) for k in keys if k))
            observed.discard((home, key, reservation['check_request_id']))
            if sleep_node and key == sleep_node[0]['key']:
                db.execute("DELETE FROM mint_runs WHERE target_home=? AND checkpoint_id=? AND status='claimed'",
                           (home, sleep_node[1]))


def finish(data, home, key, receipt, *, release=()):
    accepted = receipt.get('accepted')
    state = ('suppressed' if receipt.get('suppressed') else
             'submitted' if accepted is True else 'rejected' if accepted is False else 'uncertain')
    with ledger(data) as db:
        prior = db.execute('SELECT receipt FROM mint_runs WHERE target_home=? AND checkpoint_id=?',
                           (home, key)).fetchone()
        reservation = json.loads(prior[0])
        receipt = {**receipt, 'check_request_id': reservation.get('check_request_id', ''),
                   'attempt_key': reservation.get('attempt_key', '')}
        business_receipt = receipt
        if receipt.get('reminder_key'):
            business_receipt = {key: receipt[key] for key in (
                'request_id', 'state', 'reason', 'error_code', 'check_request_id', 'attempt_key') if key in receipt}
        db.execute('UPDATE mint_runs SET status=?,receipt=? WHERE target_home=? AND checkpoint_id=?',
                   (state, pack(business_receipt), home, key))
        if receipt['attempt_key']:
            db.execute('UPDATE mint_runs SET status=?,receipt=? WHERE target_home=? AND checkpoint_id=?',
                       (state, pack(business_receipt), home, receipt['attempt_key']))
        db.executemany('DELETE FROM mint_runs WHERE target_home=? AND checkpoint_id=? AND status=?',
                       ((home, key, status) for key, status in release))
    return {'home': home, 'checkpoint_id': key, 'status': state, 'receipt': receipt}


def observe_transition(data, home, key, signature):
    """Identify observed transitions, including A→B→A, across host restarts."""
    observation = 'observed:' + key
    seen = read_checkpoint(data, home, observation)
    if seen and seen['signature'] == signature:
        return pack(['todo-transition', seen['generation']])
    # Only a transition needs a write. Recheck after acquiring the lock.
    with ledger(data) as db:
        db.execute('BEGIN IMMEDIATE')
        row = db.execute('SELECT receipt FROM mint_runs WHERE target_home=? AND checkpoint_id=?',
                         (home, observation)).fetchone()
        previous = json.loads(row[0]) if row else None
        if previous and previous['signature'] == signature:
            return pack(['todo-transition', previous['generation']])
        generation = previous['generation'] + 1 if previous else 1
        db.execute('INSERT OR REPLACE INTO mint_runs VALUES(?,?,?,?)',
                   (home, observation, 'observed', pack(dict(signature=signature, generation=generation))))
    return pack(['todo-transition', generation])


def cat_event(data, room, message_id, name):
    event = dict(room=room, message_id=message_id, name=name)
    body = pack(event).encode('utf-8')
    with changes_db(data) as db:
        record_version(db, 'mint-cat:' + pack([room, message_id, name]),
                       hashlib.sha256(body).hexdigest(), 'mint_cat', 'cat', body=body)
    return event


def registered_homes(installation, emit=lambda event: None):
    descriptor = load_installation_descriptor(installation)
    data = effective_data_root(descriptor)
    registry = ProjectRegistry(installation)
    result = {}
    def include(ident):
        try:
            ref = resolve_home_by_registry(ident, installation_file=str(installation))
        except (HomeProblem, AttentionServiceProblem, RegistryProblem, OSError) as error:
            emit({'status': 'unavailable', 'home': ident, 'error': str(error)})
            return
        result[ref['home_id']] = ref
    for file in sorted((data / 'project-registry/projects').glob('*.json')):
        try:
            record = registry.read_record(file.stem)
        except RegistryProblem as error:
            emit({'status': 'unavailable', 'registry': str(file), 'error': str(error)})
            continue
        for ident in record['homes']:
            include(ident)
    if descriptor.get('rooter_home'):
        # Use the normal registry resolver rather than inventing a Rooter identity.
        include('rooter-001')
    return result


def arrange(home: dict, task_id: str, *, ident: str, at: str = '', on: str = 'manual',
            source: str = '', cancel: bool = False, guidance: dict[str, str] | None = None) -> dict[str, Any]:
    """在指定任务上写入或撤销预约。返回检查点编号，不代表到点时一定可以执行。"""
    path, before, doc, task = task_snapshot(home, task_id)
    point = next((p for p in task['checkpoints'] if p['id'] == ident), None)
    if cancel:
        if point is None:
            raise ValueError('检查点不存在')
        point['cancelled'] = True
    else:
        proposed = dict(id=ident, on=on, at=at, source_ref=source,
                        armed=on == 'manual', cancelled=False, **(guidance or {}))
        if point is not None:
            if event_fields(point) != event_fields(proposed):
                raise ValueError('检查点ID已存在；改期请取消原点并使用新ID')
            point.update(guidance or {})
        else:
            if task['state'] in {'done', 'cancelled'}:
                raise ValueError('已结束Task不能登记新的续工检查点')
            task['checkpoints'].append(proposed)
    write_todo(path, doc, expected_fingerprint=before)
    return {'ok': True, 'task_id': task_id, 'checkpoint_id': ident}


def home_todo(home):
    doc = read_todo(Path(home['home_path']) / 'TODO.md')
    if (doc['home_kind'], doc['home_id'], doc['project_id']) != (
            home['home_kind'], home['home_id'], home['project_id']):
        raise ValueError('TODO身份与登记Home不一致：' + home['home_id'])
    return doc


PromptPoint = tuple[str, str, str, tuple[str, Any]]
PointGroups = dict[str, list[PromptPoint]]


class MintRunner:
    def __init__(self, installation, *, wake=None, paused=(), emit=lambda event: None):
        self.installation = Path(installation)
        self.data = effective_data_root(load_installation_descriptor(installation))
        self.wake = wake
        self.emit = lambda event: emit({'event': 'mint', **event})
        self.paused = {resolve_home_by_registry(p, installation_file=str(installation))['home_id'] for p in paused}
        self.homes, self.docs = {}, {}
        self.changed_homes = set()
        self.dirty = True
        self.todo_owners = {}
        self.next_tick: float | None = 0
        self.observed = set()

    def invalidate(self):
        """Lost notifications or changed registration require a fresh inventory."""
        self.changed_homes.clear()
        self.dirty = True

    def changed(self, path):
        path = Path(path)
        if path.parent == self.data / 'project-registry/projects':
            self.invalidate()
        elif path in self.todo_owners and (not self.dirty or self.changed_homes):
            # A full refresh already queued must dominate later individual edits.
            self.changed_homes.add(self.todo_owners[path])
            self.dirty = True

    def directories(self):
        return {Path(h['home_path']) for h in self.homes.values()} | {self.data / 'project-registry/projects'}

    def event_directories(self):
        """Runtime locations whose commits can change pending Mint work."""
        directories = {self.data / 'content', self.data / 'contact', self.data / 'mint-paused'}
        if (self.data / 'mail').is_dir():
            directories.add(self.data / 'mail')
        return {directory for directory in directories if directory.is_dir()}

    @_quiet_observer
    def refresh(self):
        from paos_mint_closeout import observer_snapshot

        if not self.changed_homes:
            self.homes = registered_homes(self.installation, self.emit)
            self.todo_owners = {Path(home['home_path']) / 'TODO.md': key
                                for key, home in self.homes.items()}
            self.docs = {}
        # Keep unchanged receivers in the dependency graph. Delivery eligibility
        # still comes from the live source and recipient immediately before send.
        for ident in self.changed_homes or self.homes:
            home = self.homes[ident]
            try:
                doc = observer_snapshot(self.data, home, previous=self.docs.get(ident))
            except (OSError, ValueError, TodoProblem) as error:
                self.emit({'home': ident, 'status': 'unavailable', 'error': str(error)})
                self.docs.pop(ident, None)
                continue
            self.docs[ident] = doc
        self.changed_homes.clear()
        self.dirty = False
        # A refreshed document may have a new timer; ask the resident observer
        # to evaluate it once. step() replaces this with the actual deadline.
        self.next_tick = 0

    def candidates(self, now: datetime) -> Iterator[tuple[str, str, str, str, bool, str]]:
        """列出已到点或有交付事件的候选。此处不登记尝试，也不调用唤醒器。"""
        events, stages = [], {}
        with read_changes_db(self.data) as db:
            if db is not None:
                events = [json.loads(bytes(r[0]).decode('utf-8')) for r in db.execute(
                    "SELECT v.body FROM changes c JOIN versions v ON v.version=c.version WHERE c.kind='mint_cat'")]
                stages = {(r['home'], r['operation']): json.loads(r['request'])
                          for r in db.execute('SELECT * FROM stages WHERE finished=1 ORDER BY rowid')}
        self.stages = stages
        explicit = set()
        for owner, doc in self.docs.items():
            for task in doc['tasks']:
                for p in task['checkpoints']:
                    if p['armed'] and datetime.fromisoformat(p['at']) <= now:
                        yield owner, timer_key(task, p), p['source_ref'], task['id'], p['cancelled'], ''
                for item in task['notify_after']:
                    when, source = item['when'], item['source_ref']
                    matched = []
                    if when == 'task_done' and task['state'] == 'done':
                        matched = [('done', source)]
                    elif when == 'stage_delivered':
                        for ref in task['source_refs']:
                            req = stages.get((owner, ref.removeprefix('stage:'))) if ref.startswith('stage:') else None
                            if req and req['task'] == task['id'] and (not source or source in [ref, *req['artifacts'], *req['intents']]):
                                matched.append((ref, source))
                    elif when == 'cat_checkpoint' and task['state'] not in {'done', 'cancelled'}:
                        matched = [(pack(e), 'cat:' + e['room'] + ':' + e['message_id']) for e in events
                                   if source == 'cat:' + e['room'] + '#' + e['name']]
                    if matched:
                        try:
                            target = resolve_home_by_registry(item['to'], installation_file=str(self.installation))
                        except (HomeProblem, AttentionServiceProblem, RegistryProblem, OSError) as error:
                            self.emit({'status': 'unavailable', 'target': item['to'], 'source_home': owner,
                                       'task_id': task['id'], 'error': str(error)})
                            continue
                        for event, request_source in matched:
                            explicit.add((owner, task['id'], target['home_id'], event))
                            yield target['home_id'], pack([owner, task['id'], event_fields(item), event]), source, '', False, request_source
        from paos_task_links import wait_event
        for recipient, doc in self.docs.items():
            for task in doc['tasks']:
                try:
                    for owner, ident, when, event in wait_event(task, self.docs, stages):
                        if (owner, ident, recipient, event) in explicit:
                            continue
                        item = {'when': when, 'wait_task': task['id']}
                        key = pack([owner, ident, item, event])
                        yield recipient, key, owner + '/' + ident, '', False, ''
                except ValueError as error:
                    self.emit({'home': recipient, 'status': 'invalid_wait', 'error': str(error)})

    def next_deadline(self, now: datetime) -> float | None:
        """Seconds until the nearest future checkpoint or time gate, else None.

        Event-shaped work (mail, sleep, TODO/registry/contact edits, CAT, stage
        delivery) wakes the observer directly. Only real timers become waits.
        """
        if not self.docs:
            return None
        gates = {}
        with read_changes_db(self.data) as db:
            if db is not None and db.execute(
                    "SELECT 1 FROM sqlite_master WHERE type='table' AND name='mint_time_gates'").fetchone():
                for row in db.execute('SELECT home,task,earliest FROM mint_time_gates'):
                    try:
                        gates[(row['home'], row['task'])] = datetime.fromisoformat(row['earliest'])
                    except (TypeError, ValueError):
                        continue
        nearest = None
        for owner, doc in self.docs.items():
            for task in doc['tasks']:
                if task['state'] in {'done', 'cancelled'}:
                    continue
                gate = gates.get((owner, task['id']))
                if gate is not None and gate > now:
                    nearest = gate if nearest is None or gate < nearest else nearest
                for point in task.get('checkpoints', []):
                    if not point.get('armed') or point.get('cancelled'):
                        continue
                    try:
                        due = datetime.fromisoformat(point['at'])
                    except (TypeError, ValueError):
                        continue
                    if gate is not None and gate > due:
                        due = gate
                    if due > now:
                        nearest = due if nearest is None or due < nearest else nearest
        return None if nearest is None else (nearest - now).total_seconds()

    def _is_paused(self, target: str, cache: dict[str, bool] | None = None) -> bool:
        if cache is not None:
            if target not in cache:
                cache[target] = self._is_paused(target)
            return cache[target]
        return target in self.paused or (self.data / 'mint-paused' / target).is_file()

    def _todo_snapshot(
        self, home: dict[str, Any],
        cache: dict[str, tuple[dict[str, Any] | None, Exception | None]],
    ) -> tuple[dict[str, Any] | None, Exception | None]:
        path = str(Path(home['home_path']) / 'TODO.md')
        if path not in cache:
            try:
                cache[path] = (home_todo(home), None)
            except (OSError, ValueError, TodoProblem) as error:
                cache[path] = (None, error)
        return cache[path]

    def _record_without_submit(self, rows: list[dict[str, Any]], target: str, key: str,
                               trigger: str, observed: tuple[str, str, str],
                               receipt: dict[str, Any]) -> None:
        # An automation pause/ineligible point is not a transport attempt and
        # must not claim the shared explicit-contact slot.
        if reserve(self.data, target, key, request_id=trigger):
            row = finish(self.data, target, key, receipt)
            rows.append(row)
            self.emit(row)
        self.observed.add(observed)

    def _collect_due(self, now: datetime, request_id: str, only_home: str | None,
                     groups: PointGroups, targets: dict[str, dict[str, Any]],
                     rows: list[dict[str, Any]]) -> None:
        from paos_presence import bound_target, read as read_presence, time_eligible

        # One synchronous pass only writes receipts; cache these source reads
        # so multiple due points for one Home do not hit disk again.
        homes: dict[str, dict[str, Any]] = {}
        todos: dict[str, tuple[dict[str, Any] | None, Exception | None]] = {}
        presences: dict[str, tuple[dict[str, Any] | None, dict[str, Any] | None]] = {}
        paused: dict[str, bool] = {}
        active_homes: set[str] = set()
        for target, key, source, task_id, cancelled, request_source in self.candidates(now):
            if only_home is not None and target != only_home:
                continue
            parts = json.loads(key)
            # A Mail event's original reminder shares this exact source lock.
            shared = request_source if request_source.startswith(('mail:', 'cat:')) else ''
            trigger = request_id
            if task_id:
                doc = self.docs[target]
                task = next(t for t in doc['tasks'] if t['id'] == task_id)
                point = next(p for p in task['checkpoints'] if p['id'] == parts[2])
                # Only an actual responsibility/arrangement transition or a
                # new formal stage is a new trigger, never an arbitrary save.
                signature = pack(['todo', task_id, task['state'], task['waiting'], event_fields(point),
                    sorted({r for r in task['source_refs'] if r.startswith('stage:')}),
                    doc['current']['waiting'] if 'task:' + task_id in doc['current']['context_refs'] else ''])
                if any(r.startswith('wait-for:') for r in task['source_refs']):
                    continue
                transition = observe_transition(self.data, target, key, signature)
                trigger = trigger or transition
            observed = (target, key, trigger)
            if not request_id and observed in self.observed:
                continue
            home = homes.get(target)
            if home is None:
                home = resolve_home_by_registry(target, installation_file=str(self.installation))
                homes[target] = home
            is_paused = self._is_paused(target, paused)
            # 活跃或异常结束时保留检查点，等后续正常休眠。宿主实际拒绝 busy 才会留下拒绝回执。
            if not (is_paused or cancelled):
                if target in active_homes:
                    continue
                if target not in presences:
                    try:
                        binding = bound_target(self.installation, home)
                    except (ValueError, OSError, HomeProblem, AttentionServiceProblem, RegistryProblem):
                        binding = None  # The existing delivery path reports unbound targets.
                    presence = read_presence(self.data, target, binding['session_id']) if binding else None
                    presences[target] = (binding, presence)
                _, presence = presences[target]
                if presence and presence['state'] in {'active', 'ended_error'}:
                    active_homes.add(target)
                    continue
            targets[target] = home
            fresh, error = self._todo_snapshot(home, todos)
            if error is not None:
                self._record_without_submit(rows, target, key, trigger, observed,
                    dict(accepted=False, state='home_unavailable', error=str(error)))
                continue
            assert fresh is not None
            available = executable_tasks(fresh)
            # A timer resumes an executable responsibility. A new explicit
            # delivery is input even when its recipient is waiting for it.
            if task_id and not time_eligible(self.data, target, task_id, now):
                continue
            eligible = any(t['id'] == task_id for t in available) if task_id else True
            if task_id:
                p_id = parts[2]
                owner_task = next((t for t in fresh['tasks'] if t['id'] == task_id), None)
                live = next((p for p in owner_task['checkpoints'] if p['id'] == p_id), None) if owner_task else None
                cancelled = (cancelled or live is None or live['cancelled'] or not live['armed']
                             or datetime.fromisoformat(live['at']) > now)
                label = f'本人Task {task_id}，检查点 {p_id}'
                next_action = task_plan(fresh, task_id)
                # An explicit appointment permits a review, not execution.
                # A transition to waiting must not resurrect an old attempt.
                if (not cancelled and owner_task['state'] == 'waiting' and live['on'] == 'manual'
                        and not any(r.startswith('wait-for:') for r in owner_task['source_refs'])
                        and read_checkpoint(self.data, target, key) is None):
                    eligible = True
                    label = f'仅核对等待条件，不自动解除等待。{label}'
                    next_action = '查看回件或原等待依据'
            else:
                owner, source_task, item, event = parts
                source_doc, source_error = self._todo_snapshot(self.homes[owner], todos)
                if source_error is not None:
                    self._record_without_submit(rows, target, key, trigger, observed,
                        dict(accepted=False, state='source_unavailable', error=str(source_error)))
                    continue
                assert source_doc is not None
                live_source = next((t for t in source_doc['tasks'] if t['id'] == source_task), None)
                if 'wait_task' in item:
                    from paos_task_links import wait_event, task_by_id
                    waiting = task_by_id(fresh, item['wait_task'])
                    try:
                        matched = waiting and (owner, source_task, item['when'], event) in wait_event(
                            waiting, {owner: source_doc}, self.stages)
                    except ValueError as error:
                        self.emit({'home': target, 'status': 'invalid_wait', 'error': str(error)})
                        continue
                    if not matched:
                        continue
                    live = item
                else:
                    live = next((value for value in live_source['notify_after'] if event_fields(value) == item),
                                None) if live_source else None
                cancelled = (live is None
                             or (item['when'] == 'task_done' and live_source['state'] != 'done')
                             or (item['when'] == 'cat_checkpoint' and live_source['state'] in {'done', 'cancelled'}))
                label = f"来源工位 {owner} / Task {source_task}，{item['when']}"
                next_action = '实读上游交付，核对原等待条件'
                if item['when'] == 'task_cancelled':
                    label = '等待的上游已取消'
                    next_action = '核对取消原因，调整等待或改派'
            is_paused = self._is_paused(target, paused)
            if cancelled or is_paused or not eligible:
                self._record_without_submit(rows, target, key, trigger, observed,
                    dict(suppressed=True, accepted=False,
                         reason='cancelled' if cancelled else 'paused' if is_paused else 'no_executable_task'))
                continue
            guidance = live if task_id else {'guide_ref': DELIVERY_GUIDE, **live}
            if not task_id and 'wait_task' in item:
                guidance = {'guide_ref': ''}
            rendered = fit_item(prompt_prefix(home), [p[3][0] for p in groups.get(target, [])],
                                label, request_source or source, next_action, guidance)
            if rendered is None:
                continue  # Leave room for the next scan before reserving an attempt.
            if not reserve(self.data, target, key, shared, trigger):
                self.observed.add(observed)
                continue
            self.observed.add(observed)
            groups.setdefault(target, []).append((key, source, shared, rendered))

    def _collect_sleep(self, now: datetime, request_id: str, only_home: str | None,
                       groups: PointGroups, targets: dict[str, dict[str, Any]]
                       ) -> dict[str, tuple[dict[str, Any], str]]:
        from paos_presence import bound_target, runnable_nodes

        sleep_nodes: dict[str, tuple[dict[str, Any], str]] = {}
        # Sleeping opens eligibility; it does not itself constitute progress.
        for target, doc in self.docs.items():
            if only_home is not None and target != only_home:
                continue
            home = self.homes[target]
            if self._is_paused(target):
                continue
            try:
                binding = bound_target(self.installation, home)
            except (ValueError, OSError, HomeProblem, AttentionServiceProblem, RegistryProblem):
                continue
            session = binding['session_id']
            turn = ''
            for node in runnable_nodes(self.data, target, session, doc, now):
                if not turn:
                    turn = sleep_turn_key(session, node['generation'])
                    if read_checkpoint(self.data, target, turn) is not None:
                        break
                label = f"本人Task {node['task_id']}，休眠接续"
                next_action = task_plan(doc, node['task_id'])
                rendered = fit_item(prompt_prefix(home), [p[3][0] for p in groups.get(target, [])],
                                    label, node['source'], next_action, {})
                if rendered is None or not reserve(self.data, target, node['key'], node['source'],
                                                   request_id=request_id, sleep_turn=turn):
                    continue
                targets[target] = home
                sleep_nodes[target] = (node, turn)
                groups.setdefault(target, []).append((node['key'], node['task_id'], node['source'], rendered))
                break
        return sleep_nodes

    def _prompt_for(self, home: dict[str, Any], points: list[PromptPoint]) -> tuple[str, dict[str, bool]]:
        prompt = prompt_prefix(home) + '\n'.join(rendered[0] for _, _, _, rendered in points)
        excerpts: dict[str, bool] = {}
        included: set[str] = set()
        for key, _, _, (_, reference) in points:
            if reference and reference not in included:
                snippet = whole_sentences(guide_excerpt(reference), PROMPT_BUDGET - byte_count(prompt) - 1)
                if snippet:
                    prompt += '\n' + snippet
                    included.add(reference)
            excerpts[key] = reference in included
        return prompt, excerpts

    def _deliver_prompt(self, home: dict[str, Any], target: str, prompt: str,
                        points: list[PromptPoint]) -> dict[str, Any]:
        try:
            if self.wake is None:
                root = Path(home['project_root'] or home['home_path'])
                bindings = load_native_targets(root, installation_path=self.installation) or {}
                bound = target_for_home(bindings, target, self.installation)
                reminder_key = 'mint:' + pack(sorted(p[0] for p in points))
                refs = dict.fromkeys(p[2] or p[1] for p in points if p[2] or p[1])
                source_keys = dict.fromkeys(p[2] for p in points if p[2])
                receipt = deliver(self.data, target, reminder_key, bound, prompt,
                                  source_refs=refs, source_keys=source_keys)
            else:
                receipt = self.wake(self.installation, home, prompt)
        except (OSError, ValueError) as error:
            receipt = {'accepted': None, 'state': 'uncertain', 'error': str(error), 'retry': False}
        return legacy_wake_receipt(receipt)

    def _deliver_groups(self, now: datetime, groups: PointGroups,
                        targets: dict[str, dict[str, Any]],
                        sleep_nodes: dict[str, tuple[dict[str, Any], str]],
                        rows: list[dict[str, Any]]) -> None:
        from paos_presence import bound_target, read as read_presence, runnable_nodes

        for target, points in groups.items():
            home = targets[target]
            # Recheck after collection. Even a timer grouped with a sleep
            # reminder must wait if a new turn has started or failed.
            try:
                binding = bound_target(self.installation, home)
            except (ValueError, OSError, HomeProblem, AttentionServiceProblem, RegistryProblem):
                binding = None  # Delivery reports a missing binding as before.
            if binding:
                presence = read_presence(self.data, target, binding['session_id'])
                if presence and presence['state'] in {'active', 'ended_error'}:
                    defer_batch(self.data, target, points, sleep_nodes.get(target), self.observed)
                    continue
            if target in sleep_nodes:
                node, turn = sleep_nodes[target]
                # Recheck responsibility and pause immediately before submit;
                # a sleeping reservation must not outlive a changed Home.
                try:
                    fresh = home_todo(home)
                    eligible = binding and node in runnable_nodes(self.data, target, binding['session_id'], fresh, now)
                except (OSError, ValueError, TodoProblem, HomeProblem, AttentionServiceProblem, RegistryProblem):
                    eligible = False
                if self._is_paused(target) or not eligible:
                    release = [(turn, 'claimed')]
                    if node['source']:
                        release.append(('source:' + node['source'], 'uncertain'))
                    row = finish(self.data, target, node['key'],
                                 {'accepted': False, 'suppressed': True,
                                  'reason': 'responsibility_changed_before_submit'},
                                 release=release)
                    self.emit(row)
                    rows.append(row)
                    points = [p for p in points if p[0] != node['key']]
                    if not points:
                        continue
            prompt, excerpts = self._prompt_for(home, points)
            receipt = self._deliver_prompt(home, target, prompt, points)
            for key, _, shared, _ in points:
                row = finish(self.data, target, key, {**receipt, 'prompt_bytes': byte_count(prompt),
                                                       'guidance_expanded': excerpts[key]})
                if shared:
                    finish(self.data, target, 'source:' + shared, receipt)
                self.emit(row)
                rows.append(row)

    def _wake_closeouts(self, only_home: str | None,
                        groups: PointGroups,
                        rows: list[dict[str, Any]]) -> None:
        from paos_mint_closeout import pending_homes, wake_pending
        for target in pending_homes(self.data):
            if ((only_home is not None and target != only_home) or target not in self.docs
                    or target in groups or self._is_paused(target)):
                continue
            row = wake_pending(self.data, self.installation, self.homes[target], self.wake)
            if row is not None:
                self.emit(row)
                rows.append(row)

    @_quiet_observer
    def step(self, now: datetime | None = None, monotonic: float | None = None, *,
             request_id: str = '', only_home: str | None = None) -> list[dict]:
        """检查最新责任和会话状态，按收件工位合并提醒，返回本次处理的回执。

        活跃时正常预约留待后续扫描。暂停或任务不可执行时记录抑制原因。
        投递前先占用本次尝试，中断后不能把结果未知当成未发送。
        """
        now = now or datetime.now(timezone.utc)
        if self.dirty:
            self.refresh()
        rows: list[dict[str, Any]] = []
        from paos_sleep_mail import run_pending
        for item in run_pending(self.installation, self.data, self.paused, only_home):
            self.emit(item)
            rows.append(item)
        if self.wake is None:
            for item in deferred_mail(self.data, self.installation, self.homes, self.paused, only_home):
                self.emit(item)
                rows.append(item)
        groups: PointGroups = {}
        targets: dict[str, dict[str, Any]] = {}
        self._collect_due(now, request_id, only_home, groups, targets, rows)
        sleep_nodes = self._collect_sleep(now, request_id, only_home, groups, targets)
        self._deliver_groups(now, groups, targets, sleep_nodes, rows)
        self._wake_closeouts(only_home, groups, rows)
        wait = self.next_deadline(now)
        if monotonic is not None:
            self.next_tick = None if wait is None else monotonic + wait
        else:
            self.next_tick = 0 if wait is not None else None
        return rows


def add_parser(sub):
    parser = sub.add_parser('mint', help='Explicit TODO/CAT checkpoints through the existing wake channel')
    commands = parser.add_subparsers(dest='mint_command', required=True)
    frame = commands.add_parser('shared-turn', help='原生适配器在开工时读共用稿，核对请求后确认本次位置')
    frame.add_argument('home')
    frame.add_argument('--runtime', choices=('opencode', 'dsh'), required=True)
    frame.add_argument('--session', required=True)
    frame.add_argument('--shown', nargs=3, action='append',
                       metavar=('TASK', 'PREVIOUS', 'ANCHOR'))
    for name in ('shared-start', 'shared-status'):
        cmd = commands.add_parser(name, help='核对共用意图稿起点或只读查看本人位置')
        cmd.add_argument('home')
        if name == 'shared-start':
            cmd.add_argument('--task', required=True, help='本人未结任务号')
            cmd.add_argument('--after', required=True, help='从原稿中这个块号之后开始，不替本人确认已读')
    for name in ('sleep-mail', 'sleep-mail-status', 'sleep-mail-cancel'):
        cmd = commands.add_parser(name, help='One silent Mail on the current bound turn, keyed by project and MID')
        cmd.add_argument('project')
        cmd.add_argument('sender', help='Registered sender Home, including rooter-001')
        cmd.add_argument('mid', help='Stable Mail message ID')
        if name == 'sleep-mail':
            cmd.add_argument('--to', required=True, help='One bound Home with a reported turn')
            cmd.add_argument('--subject', required=True)
            cmd.add_argument('--body', required=True, help='Text, @UTF-8-file or - for stdin')
    for name in ('arm', 'plan', 'cancel'):
        cmd = commands.add_parser(name, description=(
            '预约一次回看。等待中的任务只提醒核对等待条件，不会自动解除等待。'
            if name == 'arm' else None))
        cmd.add_argument('home')
        cmd.add_argument('--task', required=True)
        cmd.add_argument('--id', required=True)
        if name != 'cancel':
            cmd.add_argument('--at', required=True, help='Explicit ISO time with timezone; no invented interval')
            cmd.add_argument('--source-ref', required=True)
            cmd.add_argument('--guide-ref', help='Trusted Markdown section for the reminder')
            cmd.add_argument('--note', help='One-line action for the reminder')
        if name == 'plan':
            cmd.add_argument('--on', choices=['claim', 'doing', 'stage'], required=True)
    check = commands.add_parser('check')
    check.add_argument('home')
    check.add_argument('--request-id', required=True, help='New explicit check identity; replay never resends')
    check.add_argument('--paused-home', action='append', default=[])
    for name in ('pause', 'resume'):
        cmd = commands.add_parser(name)
        cmd.add_argument('home')
        if name == 'pause':
            cmd.add_argument('--reason', required=True)
    presence = commands.add_parser('presence', help='Report the bound original session state')
    presence.add_argument('home')
    presence.add_argument('--session', required=True)
    presence.add_argument('--state', choices=['active', 'sleeping', 'ended_error'], required=True)
    presence.add_argument('--generation', type=int)
    presence.add_argument('--turn-id', help='Stable native turn ID shared by start and end hooks')
    presence.add_argument('--runtime', help='Native hook runtime, checked against the current Contact')
    earliest = commands.add_parser('earliest', help='Set an explicit earliest executable time')
    earliest.add_argument('home')
    earliest.add_argument('--task', required=True)
    earliest.add_argument('--at', required=True)
    clear_gate = commands.add_parser('earliest-clear', help='Remove an explicit earliest executable time')
    clear_gate.add_argument('home')
    clear_gate.add_argument('--task', required=True)
    presence_status = commands.add_parser('presence-status', help='Read the bound session state and last automatic attempt')
    presence_status.add_argument('home')
    presence_status.add_argument('--reminders', action='store_true',
                                 help='只读本工位在办任务、预约与待收编号，无需绑定会话')
    closeout_status = commands.add_parser('closeout-status', help='Read persisted TODO closeout events and delivery outcomes')
    closeout_status.add_argument('home')
    node = commands.add_parser('node-register', help='Register an explicit business checkpoint')
    node.add_argument('home')
    node.add_argument('--task', required=True)
    node.add_argument('--id', required=True)
    node.add_argument('--artifact', required=True)
    node.add_argument('--source-ref', default='', help='Exact Task Mail or CAT event shared with explicit contact')
    for action in ('reload-register', 'reload-read'):
        reload_cmd = commands.add_parser(action, help='Register or acknowledge explicit original reread')
        reload_cmd.add_argument('home')
        reload_cmd.add_argument('--session', required=True)
        reload_cmd.add_argument('--id', required=True)
        reload_cmd.add_argument('--source', action='append', required=True)
    reload_list = commands.add_parser('reload-list', help='Show pending explicit rereads for the bound session')
    reload_list.add_argument('home')
    reload_list.add_argument('--session', required=True)


def execute(args: Namespace, installation: Path) -> dict[str, Any]:
    """按工位执行登记或查询。check 会实际评估并可能投递，不能拿来只读查状态。"""
    if args.mint_command == 'shared-turn':
        from paos_mint_shared import adapter_turn
        return adapter_turn(args, installation)
    if args.mint_command in ('shared-start', 'shared-status'):
        from paos_mint_shared import command
        return command(args, installation)
    if args.mint_command.startswith('sleep-mail'):
        from paos_sleep_mail import command
        return command(args, installation)
    if args.mint_command == 'closeout-status':
        from paos_mint_closeout import read_events
        home = resolve_home_by_registry(args.home, installation_file=str(installation))
        data = effective_data_root(load_installation_descriptor(installation))
        return {'ok': True, 'home': home['home_id'], 'events': read_events(data, home['home_id'])}
    if args.mint_command == 'reload-list':
        from paos_presence import bound_target, pending_reload
        home = resolve_home_by_registry(args.home, installation_file=str(installation))
        if bound_target(installation, home)['session_id'] != args.session:
            raise ValueError('原会话与本人绑定不一致')
        data = effective_data_root(load_installation_descriptor(installation))
        return {'ok': True, 'home': home['home_id'], 'pending': pending_reload(data, home['home_id'], args.session)}
    if args.mint_command == 'node-register':
        from paos_presence import register_node
        home = resolve_home_by_registry(args.home, installation_file=str(installation))
        _, _, _, task = task_snapshot(home, args.task)
        if task['state'] in {'done', 'cancelled'}:
            raise ValueError('已结束Task不能登记业务节点')
        artifact = Path(args.artifact)
        if not artifact.is_absolute():
            artifact = Path(home['project_root'] or home['home_path']) / artifact
        data = effective_data_root(load_installation_descriptor(installation))
        register_node(data, home['home_id'], task, args.id, artifact.resolve(), args.source_ref)
        return {'ok': True, 'home': home['home_id'], 'task': args.task, 'id': args.id}
    if args.mint_command == 'earliest-clear':
        from paos_presence import clear_earliest
        home = resolve_home_by_registry(args.home, installation_file=str(installation))
        task_snapshot(home, args.task)
        data = effective_data_root(load_installation_descriptor(installation))
        clear_earliest(data, home['home_id'], args.task)
        return {'ok': True, 'home': home['home_id'], 'task': args.task, 'earliest': None}
    if args.mint_command == 'presence-status':
        home = resolve_home_by_registry(args.home, installation_file=str(installation))
        data = effective_data_root(load_installation_descriptor(installation))
        return reminder_status(installation, data, home, reminders=args.reminders)
    if args.mint_command in {'reload-register', 'reload-read'}:
        from paos_presence import acknowledge_reload, bound_target, register_reload
        home = resolve_home_by_registry(args.home, installation_file=str(installation))
        if bound_target(installation, home)['session_id'] != args.session:
            raise ValueError('原会话与本人绑定不一致')
        data = effective_data_root(load_installation_descriptor(installation))
        operation = register_reload if args.mint_command == 'reload-register' else acknowledge_reload
        state = operation(data, home['home_id'], args.session, args.id, args.source)
        return {'ok': True, 'home': home['home_id'], 'id': args.id, 'state': state}
    if args.mint_command == 'earliest':
        from paos_presence import set_earliest
        home = resolve_home_by_registry(args.home, installation_file=str(installation))
        _, _, _, task = task_snapshot(home, args.task)
        if task['state'] in {'done', 'cancelled'}:
            raise ValueError('已结束Task不能登记最早执行时间')
        data = effective_data_root(load_installation_descriptor(installation))
        set_earliest(data, home['home_id'], args.task, args.at)
        return {'ok': True, 'home': home['home_id'], 'task': args.task, 'earliest': args.at}
    if args.mint_command == 'presence':
        from paos_presence import report_bound
        home = resolve_home_by_registry(args.home, installation_file=str(installation))
        data = effective_data_root(load_installation_descriptor(installation))
        return {'ok': True, **report_bound(installation, data, home, args.session,
                                           args.state, generation=args.generation, runtime=args.runtime,
                                           turn_id=args.turn_id)}
    if args.mint_command in {'pause', 'resume'}:
        home = resolve_home_by_registry(args.home, installation_file=str(installation))
        data = effective_data_root(load_installation_descriptor(installation))
        path = data / 'mint-paused' / home['home_id']
        if args.mint_command == 'pause':
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(args.reason, encoding='utf-8')
        else:
            path.unlink(missing_ok=True)
        return {'ok': True, 'home': home['home_id'], 'paused': path.is_file()}
    if args.mint_command == 'check':
        home = resolve_home_by_registry(args.home, installation_file=str(installation))
        return {'ok': True, 'runs': MintRunner(installation, paused=args.paused_home).step(
            request_id=args.request_id, only_home=home['home_id'])}
    home = resolve_home_by_registry(args.home, installation_file=str(installation))
    return arrange(home, args.task, ident=args.id, at=getattr(args, 'at', ''),
        source=getattr(args, 'source_ref', ''), on=getattr(args, 'on', 'manual'),
        cancel=args.mint_command == 'cancel',
        guidance={key: value for key in GUIDANCE_FIELDS if (value := getattr(args, key, None)) is not None})
