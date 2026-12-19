"""Per-Home native-session presence with explicit turn ordering."""
from pathlib import Path
from datetime import datetime
import json

from paos_content import changes_db, pack, read_changes_db
from paos_phase_stop import executable_tasks


def bound_target(installation, home):
    """Resolve the same registered Contact used by native reminders."""
    from paos_contact import load_native_targets
    from paos_wake_delivery import target_for_home
    targets = load_native_targets(Path(home['project_root'] or home['home_path']),
                                  installation_path=installation) or {}
    target = target_for_home(targets, home['home_id'], installation)
    if not isinstance(target, dict) or not target.get('session_id'):
        raise ValueError('本人原生会话尚未绑定')
    return target


def report_bound(installation, data, home, session, state, *, generation=None):
    target = bound_target(installation, home)
    return report(data, home['home_id'], target['session_id'], session, state, generation=generation)


def report(data, home, bound_session, session, state, *, generation=None):
    if not home or not session or session != bound_session:
        raise ValueError('原会话与本人绑定不一致')
    if state not in {'active', 'sleeping'}:
        raise ValueError('会话状态仅支持 active 或 sleeping')
    with changes_db(data) as db:
        db.execute('''CREATE TABLE IF NOT EXISTS session_presence (
            home TEXT PRIMARY KEY, session TEXT NOT NULL,
            generation INTEGER NOT NULL, state TEXT NOT NULL)''')
        db.execute('BEGIN IMMEDIATE')
        row = db.execute('SELECT session,generation,state FROM session_presence WHERE home=?',
                         (home,)).fetchone()
        if state == 'active':
            if generation is not None:
                raise ValueError('active 由入口生成新的回合序号')
            seq = row['generation'] + 1 if row else 1
            db.execute('INSERT OR REPLACE INTO session_presence VALUES(?,?,?,?)',
                       (home, session, seq, state))
        else:
            if type(generation) is not int or not row or row['session'] != session or row['generation'] != generation:
                raise ValueError('休眠报告不属于当前回合')
            seq = generation
            db.execute('UPDATE session_presence SET state=? WHERE home=?', (state, home))
    return {'home': home, 'session': session, 'generation': seq, 'state': state}


def read_record(db, home, bound_session):
    if db is None:
        return None
    exists = db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='session_presence'").fetchone()
    row = db.execute('SELECT * FROM session_presence WHERE home=?', (home,)).fetchone() if exists else None
    return dict(row) if row and row['session'] == bound_session else None


def read(data, home, bound_session):
    with read_changes_db(data) as db:
        return read_record(db, home, bound_session)


def set_earliest(data, home, task, at):
    """Set an explicit time gate; no inference from ordinary waiting text."""
    value = datetime.fromisoformat(at)
    if value.tzinfo is None or value.utcoffset() is None:
        raise ValueError('最早执行时间必须含时区')
    with changes_db(data) as db:
        db.execute('''CREATE TABLE IF NOT EXISTS mint_time_gates (
            home TEXT NOT NULL, task TEXT NOT NULL, earliest TEXT NOT NULL,
            PRIMARY KEY(home,task))''')
        db.execute('INSERT OR REPLACE INTO mint_time_gates VALUES(?,?,?)', (home, task, at))


def time_eligible(data, home, task, now):
    with read_changes_db(data) as db:
        if db is None:
            return True
        exists = db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='mint_time_gates'").fetchone()
        row = db.execute('SELECT earliest FROM mint_time_gates WHERE home=? AND task=?',
                         (home, task)).fetchone() if exists else None
    return not row or datetime.fromisoformat(row['earliest']) <= now


def clear_earliest(data, home, task):
    with changes_db(data) as db:
        exists = db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='mint_time_gates'").fetchone()
        if exists:
            db.execute('DELETE FROM mint_time_gates WHERE home=? AND task=?', (home, task))


def latest_stage(db, home, task):
    refs = {r[6:] for r in task['source_refs'] if r.startswith('stage:')}
    stages = db.execute('SELECT operation,request FROM stages WHERE home=? AND finished=1 ORDER BY rowid DESC',
                        (home,)).fetchall()
    return next((r['operation'] for r in stages if r['operation'] in refs
                 and json.loads(r['request'])['task'] == task['id']), '')


def register_node(data, home, task, ident, artifact, source=''):
    """Register an explicit business checkpoint backed by an existing artifact."""
    if not ident or not Path(artifact).is_file():
        raise ValueError('业务节点需要唯一身份与现有成果文件')
    if source and (not source.startswith(('mail:', 'cat:')) or source not in task['source_refs']):
        raise ValueError('去重来源必须是该Task明确关联的原Mail或CAT事件')
    with changes_db(data) as db:
        db.execute('''CREATE TABLE IF NOT EXISTS mint_business_nodes (
            home TEXT NOT NULL, task TEXT NOT NULL, ident TEXT NOT NULL,
            artifact TEXT NOT NULL, stage TEXT NOT NULL, source TEXT NOT NULL,
            PRIMARY KEY(home,task,ident))''')
        stage = latest_stage(db, home, task)
        old = db.execute('SELECT artifact,stage,source FROM mint_business_nodes WHERE home=? AND task=? AND ident=?',
                         (home, task['id'], ident)).fetchone()
        if old:
            if old['artifact'] != str(artifact) or old['stage'] != stage or old['source'] != source:
                raise ValueError('业务节点身份已用于其他成果或阶段')
            return
        db.execute('INSERT INTO mint_business_nodes VALUES(?,?,?,?,?,?)',
                   (home, task['id'], ident, str(artifact), stage, source))


def sleeping_generation(presence):
    """The reported event has no inherent action or TODO eligibility."""
    return presence['generation'] if presence and presence['state'] == 'sleeping' else None


def runnable_nodes(data, home, session, todo, now):
    """Yield the runnable responsibilities in the current reported sleep turn."""
    with read_changes_db(data) as db:
        presence = read_record(db, home, session)
        if sleeping_generation(presence) is None:
            return
        exists = db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='mint_business_nodes'").fetchone()
        for task in executable_tasks(todo):
            if not time_eligible(data, home, task['id'], now):
                continue
            stage = latest_stage(db, home, task)
            node = db.execute('SELECT ident,source FROM mint_business_nodes WHERE home=? AND task=? AND stage=? ORDER BY rowid DESC LIMIT 1',
                              (home, task['id'], stage)).fetchone() if exists else None
            yield {'task_id': task['id'],
                   'key': pack(['sleep', session, task['id'], stage, node['ident'] if node else '']),
                   'source': node['source'] if node else '', 'generation': presence['generation']}


def runnable_node(data, home, session, todo, now):
    return next(runnable_nodes(data, home, session, todo, now), None)


def register_reload(data, home, session, ident, sources):
    """Persist a one-shot explicit reread; registration never sends a message."""
    if not ident or not session or not sources or any(not isinstance(p, str) or not p.strip() for p in sources):
        raise ValueError('重读接续需要身份、原会话与原件')
    payload = pack(sources)
    with changes_db(data) as db:
        db.execute('''CREATE TABLE IF NOT EXISTS mint_reload (
            home TEXT NOT NULL, ident TEXT NOT NULL, session TEXT NOT NULL,
            sources TEXT NOT NULL, state TEXT NOT NULL,
            PRIMARY KEY(home,ident))''')
        old = db.execute('SELECT session,sources,state FROM mint_reload WHERE home=? AND ident=?',
                         (home, ident)).fetchone()
        if old:
            if old['session'] != session or old['sources'] != payload:
                raise ValueError('重读接续身份已用于其他原件')
            return old['state']
        db.execute('INSERT INTO mint_reload VALUES(?,?,?,?,?)', (home, ident, session, payload, 'pending'))
    return 'pending'


def acknowledge_reload(data, home, session, ident, sources):
    """Acknowledge only the registered original list after explicit reread."""
    with changes_db(data) as db:
        db.execute('BEGIN IMMEDIATE')
        row = db.execute('SELECT session,sources,state FROM mint_reload WHERE home=? AND ident=?',
                         (home, ident)).fetchone()
        if not row or row['session'] != session or row['sources'] != pack(sources):
            raise ValueError('重读核销与原登记不一致')
        db.execute("UPDATE mint_reload SET state='read' WHERE home=? AND ident=?", (home, ident))
    return 'read'


def pending_reload(data, home, session):
    with changes_db(data) as db:
        exists = db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='mint_reload'").fetchone()
        rows = db.execute("SELECT ident,sources FROM mint_reload WHERE home=? AND session=? AND state='pending' ORDER BY rowid",
                          (home, session)).fetchall() if exists else []
    return [{'id': row['ident'], 'sources': json.loads(row['sources'])} for row in rows]
