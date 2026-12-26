"""One silent delivery on an observed turn. Only pending rows retain text.

The existing content DB serializes cancellation and turn reports. The Mail
dispatch reserves the same ID against ordinary sends and owns all retries.
"""
import sqlite3
from functools import partial
from pathlib import Path

from paos_attention_service import (AttentionServiceProblem, read_source_status,
                                    resolve_home_by_registry, send_mail_source)
from paos_content import changes_db, pack, read_changes_db
from paos_home import HomeProblem
from paos_installation import effective_data_root, load_installation_descriptor
from paos_mail import MailProblem, dispatch_status, send_mail
from paos_presence import bound_target, read_record, sleeping_generation
from paos_registry import ProjectRegistry, RegistryProblem
from paos_workstation import posix_windows_drive_locator


def decision(row, target, presence, paused):
    """A later turn cannot inherit permission from an earlier sleep."""
    if (target['session_id'] != row['session'] or target['runtime'] != row['runtime']
            or not presence or presence['generation'] != row['generation']):
        return 'expired'
    if paused:
        return 'paused'
    return 'ready' if sleeping_generation(presence) == row['generation'] else 'waiting'


def _blocked(data, home, target):
    stop = target.get('stop_file')
    return ((data / 'mint-paused' / home).is_file()
            or bool(stop and Path(posix_windows_drive_locator(stop)).exists()))


def _exists(db):
    return db is not None and db.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name='sleep_mail'").fetchone()


def waiting_for(db, recipient):
    """Exclude in-flight sends. Their delivery may already have taken effect."""
    if not _exists(db):
        return []
    return [dict(row) for row in db.execute(
        """SELECT sender, mid, generation FROM sleep_mail
           WHERE recipient=? AND state='waiting' ORDER BY rowid""", (recipient,))]


def _row(db, key):
    if _exists(db):
        return db.execute('SELECT * FROM sleep_mail WHERE project=? AND mid=?', key).fetchone()


def _view(row):
    return dict(ok=True, message_id=row['mid'], sender=row['sender'], home=row['recipient'],
                generation=row['generation'], state=row['state'])


def _state(db, key, state):
    # Terminal receipts retain the key and binding, not another Mail archive.
    db.execute("UPDATE sleep_mail SET state=?, body=NULL WHERE project=? AND mid=?", (state, *key))
    return _view(_row(db, key))


def _envelope(installation, project, row):
    return dict(root=Path(posix_windows_drive_locator(project['root_path'])).expanduser(), project=project, sender_kind='agent',
                sender_id=row['sender'], recipients=[row['recipient']], message_id=row['mid'],
                subject=row['subject'], body=row['body'], installation_path=installation,
                sleep_turn=pack([row['runtime'], row['session'], row['generation']]))


def command(args, installation):
    """Register once or read/cancel the original sender's existing request."""
    data = effective_data_root(load_installation_descriptor(installation))
    lookup = partial(resolve_home_by_registry, installation_file=str(installation))
    project = ProjectRegistry(installation).read(args.project)
    sender = lookup(args.sender)
    if sender['home_kind'] != 'rooter' and sender['project_id'] != args.project:
        raise ValueError('发件人不属于本项目')
    if args.mid != args.mid.strip() or not args.mid:
        raise ValueError('请提供原消息号，不含首尾空格')
    key = (args.project, args.mid)
    status = args.mint_command == 'sleep-mail-status'
    with (read_changes_db(data) if status else changes_db(data)) as db:
        if not status:
            db.execute('BEGIN IMMEDIATE')
        row = _row(db, key)
        if row and row['sender'] != sender['home_id']:
            raise ValueError('仅原发件人可操作同号登记')
        if args.mint_command != 'sleep-mail':
            if not row:
                raise ValueError('未登记该消息号')
            if not status:
                if row['state'] == 'waiting':
                    return _state(db, key, 'cancelled')
                if row['state'] != 'cancelled':
                    raise ValueError('已进入提交或终态，不能取消')
            return _view(row)
        recipient = lookup(args.to)
        who = recipient['home_id']
        if not row:
            target = bound_target(installation, recipient)
            turn = read_record(db, who, target['session_id'])
            if not turn or _blocked(data, who, target):
                raise ValueError('收件人未登记本轮状态或已暂停')
            db.execute('''CREATE TABLE IF NOT EXISTS sleep_mail (
                project TEXT, mid TEXT, sender TEXT, recipient TEXT, runtime TEXT,
                session TEXT, generation INTEGER, subject TEXT, body TEXT, state TEXT,
                PRIMARY KEY(project,mid))''')
            db.execute("INSERT INTO sleep_mail VALUES(?,?,?,?,?,?,?,?,?,'waiting')",
                       (*key, sender['home_id'], who, target['runtime'], turn['session'],
                        turn['generation'], args.subject, args.body))
            row = _row(db, key)
        # Validate repeat registrations against the immutable original even
        # after its staging text was discarded. Never retarget a cancelled ID.
        envelope = _envelope(installation, project, row)
        envelope.update(subject=args.subject, body=args.body, recipients=[who])
        send_mail(**envelope, registry_lookup=lookup, reserve_only=True)
        return _view(row)


def _submit(installation, data, paused, key):
    lookup = partial(resolve_home_by_registry, installation_file=str(installation))
    with changes_db(data) as db:
        # Only one writer can take a waiting row. A cancelled row never sends.
        db.execute('BEGIN IMMEDIATE')
        row = _row(db, key)
        if row['state'] not in ('waiting', 'sending'):
            return
        who = row['recipient']
        home = lookup(who)
        project = ProjectRegistry(installation).read(row['project'])
        sender = lookup(row['sender'])
        if (sender['home_id'] != row['sender'] or home['home_id'] != who or
                (sender['home_kind'] != 'rooter' and sender['project_id'] != row['project'])):
            return _state(db, key, 'expired')
        target = bound_target(installation, home)
        turn = read_record(db, who, row['session'])
        gate = decision(row, target, turn, who in paused or _blocked(data, who, target))
        if row['state'] == 'sending':
            # Crash after Mail but before the receipt: reconcile even if the
            # target has already started another turn. Never infer delivery.
            delivery = dispatch_status(Path(posix_windows_drive_locator(project['root_path'])).expanduser(), row['mid'],
                project_id=row['project'], installation_path=installation, registry_lookup=lookup)
            state = delivery['deliveries'][0]['state']
            if state in ('deleted', 'archived'):
                return _state(db, key, 'delivered')
            if state == 'delivered':
                try:
                    read_source_status(home_ref=home, source_kind='mail', source_ref=row['mid'],
                                       installation_file=str(installation))
                except AttentionServiceProblem as exc:
                    if exc.code != 'notice_missing':
                        raise
                    if gate != 'ready':
                        return _state(db, key, 'notice_incomplete')
                else:
                    return _state(db, key, 'delivered')
            elif state != 'missing':
                raise ValueError('原号收件状态异常：' + state)
        if gate == 'expired':
            return _state(db, key, gate)
        if gate != 'ready':
            return
        if row['state'] == 'waiting':
            db.execute("UPDATE sleep_mail SET state='sending' WHERE project=? AND mid=?", key)
            # Commit this reservation before touching the independent inbox.
            # The caller rechecks the turn under a fresh presence writer lock.
            return _view(_row(db, key))
        receipt = send_mail_source(**_envelope(installation, project, row), request_activation=False)
        if receipt['mail']['deliveries'][0]['state'] not in ('delivered', 'already_delivered'):
            raise ValueError('静默入箱未完成')
        return _state(db, key, 'delivered')


def run_pending(installation, data, paused, only_home=None):
    """Scan only pending requests, independent of the TODO wake candidate set."""
    with read_changes_db(data) as db:
        if not _exists(db):
            return
        rows = db.execute("SELECT project,mid,recipient FROM sleep_mail WHERE body IS NOT NULL").fetchall()
    for project, mid, home in rows:
        if only_home is not None and only_home != home:
            continue
        try:
            result = _submit(installation, data, paused, (project, mid))
            if result and result['state'] == 'sending':
                result = _submit(installation, data, paused, (project, mid))
        except (ValueError, OSError, sqlite3.Error, AttentionServiceProblem,
                HomeProblem, RegistryProblem, MailProblem) as exc:
            yield dict(home=home, message_id=mid, status='sleep_mail_error', error=str(exc))
        else:
            if result:
                yield dict(**result, status='sleep_mail_' + result['state'])
