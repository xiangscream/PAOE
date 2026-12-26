"""The normal observer and real local mail writers in disposable Homes."""
import json
import unittest
from unittest.mock import Mock, patch

import test_history_archive as fixture
import paos_sleep_mail as sleep
from paos_data_paths import contact_store_path
from paos_inbox_migrate import migrate
from paos_inbox import children
from paos_mint import MintRunner
from paos_notice import list_notices
from paos_presence import report


class SleepMailTests(unittest.TestCase):
    def setUp(self):
        self.f = fixture.HistoryArchiveTests()
        self.f.setUp()
        self.addCleanup(self.f.doCleanups)
        self.f.root.joinpath('numbers.json').write_text('{}')
        self.a, self.b = '3002-s002', 'rooter-001'
        self.store = contact_store_path(self.f.install)
        self.store.parent.mkdir(parents=True, exist_ok=True)
        self.stop = self.f.root / 'STOP'
        self.targets = {h:dict(runtime='codex', session_id=h+'-session', stop_file=str(self.stop))
                        for h in (self.a, self.b)}
        self.bind()
        self.wake = Mock()
        self.homes = {self.a:self.f.vault/'Workstations'/self.a, self.b:self.f.rooter}
        for key, home in self.homes.items():
            migrate(home, self.f.data/(key+'.sqlite3'), 'apply')
            self.report(key, 'active')

    def bind(self):
        self.store.write_text(json.dumps(self.targets), 'utf8')

    def report(self, home, state, seq=None):
        sid = self.targets[home]['session_id']
        return report(self.f.data, home, sid, sid, state, generation=seq)

    def register(self, sender=None, recipient=None, mid='deferred', text='正文', ok=True):
        return self.f.call('mint','sleep-mail','3002',sender or self.a,mid,
                           '--to',recipient or self.b,'--subject','主题','--body',text,ok=ok)[1]

    def status(self, suffix='status', ok=True):
        return self.f.call('mint','sleep-mail-'+suffix,'3002',self.a,'deferred',ok=ok)[1]

    def step(self, **kwargs):
        rows = MintRunner(self.f.install, wake=self.wake, **kwargs).step()
        self.wake.assert_not_called()
        return rows

    def test_reminders_read_only_the_selected_incoming_queue(self):
        def view(who):
            return self.f.call('mint', 'presence-status', who, '--reminders')[1]

        self.register(text='private text')
        self.register(self.b, self.a, 'reverse')
        self.f.call('mint', 'pause', self.b, '--reason', 'maintenance')
        self.stop.touch()
        result = view(self.b)
        self.assertEqual(result['sleep_mail_pending'], [dict(sender=self.a, mid='deferred', generation=1)])
        self.assertTrue(result['bound'])
        self.assertTrue(result['stopped'])
        self.assertEqual(result['mint_paused'], 'maintenance')
        self.assertNotIn('private text', json.dumps(result))
        self.assertEqual(view(self.b), result)
        self.assertIsNone(view(self.a)['mint_paused'])
        self.assertEqual(view(self.a)['sleep_mail_pending'][0]['mid'], 'reverse')
        self.status('cancel')
        self.assertEqual(view(self.b)['sleep_mail_pending'], [])
        with sleep.changes_db(self.f.data) as db:
            db.execute("UPDATE sleep_mail SET state='sending' WHERE mid='reverse'")
        self.assertEqual(view(self.a)['sleep_mail_pending'], [])

    def test_native_model_error_is_not_permission_to_send(self):
        session = self.targets[self.b]['session_id']

        def presence(state):
            return self.f.call('mint', 'presence', self.b, '--runtime', 'codex',
                               '--session', session, '--turn-id', 'original', '--state', state)[1]

        presence('active')
        self.assertEqual(self.register()['state'], 'waiting')
        self.assertEqual(presence('ended_error')['state'], 'ended_error')
        self.assertFalse(self.step())
        self.assertEqual(self.status()['state'], 'waiting')

    def test_both_directions_without_todo_or_wake(self):
        for sender, recipient, mid in [(self.a,self.b,'deferred'), (self.b,self.a,'reverse')]:
            self.assertEqual(self.register(sender,recipient,mid)['state'],'waiting')
            self.assertFalse(self.step())
            self.assertEqual(children(self.homes[recipient]/'mailbox', '*.md'), [])
            self.assertEqual(list_notices(self.homes[recipient])['count'],0)
            self.report(recipient,'sleeping',1)
            self.assertEqual(self.step()[0]['status'],'sleep_mail_delivered')
            self.assertEqual(self.register(sender,recipient,mid)['state'],'delivered')
            self.assertFalse(self.step())
            self.assertEqual(len(children(self.homes[recipient]/'mailbox', '*.md')), 1)
            notice, = list_notices(self.homes[recipient])['items']
            self.assertEqual(notice['source_ref'],mid)
            self.assertFalse(notice['activation_requests'])

    def test_cancel_conflict_and_immediate_collision(self):
        self.register()
        self.assertFalse(self.register(text='改变',ok=False)['ok'])
        code, _ = self.f.call('agent','send','3002','--sender-kind','agent','--sender-id',self.a,
                    '--to',self.b,'--message-id','deferred','--subject','主题','--body','正文',ok=False)
        self.assertNotEqual(code, 0)
        self.assertNotEqual(self.f.call('mint','sleep-mail-cancel','3002',self.b,'deferred',ok=False)[0], 0)
        self.report(self.b,'sleeping',1)
        self.assertEqual(self.status('cancel')['state'],'cancelled')
        self.assertFalse(self.step())
        self.assertEqual(self.register()['state'],'cancelled')
        self.assertEqual(list_notices(self.f.rooter)['count'],0)

    def test_same_sleep_can_resume_work_and_receive_without_extra_wake(self):
        todo = self.homes[self.a] / 'TODO.md'
        todo.write_text(todo.read_text('utf8').rstrip() + '\n\n- [/] **T1** · 继续原任务\n', 'utf8')
        self.register(self.b, self.a)
        self.report(self.a, 'sleeping', 1)
        self.wake.return_value = {'accepted': True, 'completed': False}
        rows = MintRunner(self.f.install, wake=self.wake).step()
        self.assertCountEqual([r['status'] for r in rows], ['sleep_mail_delivered', 'submitted'])
        self.assertEqual(MintRunner(self.f.install, wake=self.wake).step(), [])
        self.wake.assert_called_once()
        notice, = list_notices(self.homes[self.a])['items']
        self.assertEqual(notice['source_ref'], 'deferred')
        self.assertFalse(notice['activation_requests'])

    def test_late_report_and_reactivation(self):
        self.register()
        self.report(self.b,'sleeping',1)
        self.report(self.b,'active')
        with self.assertRaises(ValueError):
            self.report(self.b,'sleeping',1)
        self.report(self.b,'sleeping',2)
        self.assertEqual(self.step()[0]['state'],'expired')
        self.assertEqual(list_notices(self.f.rooter)['count'],0)

    def test_pause_stop_and_rebind(self):
        self.register()
        self.report(self.b,'sleeping',1)
        self.assertFalse(self.step(paused=[self.b]))
        self.stop.touch()
        self.assertFalse(self.step())
        self.stop.unlink()
        self.targets[self.b]['session_id']='other-session'
        self.bind()
        self.assertEqual(self.step()[0]['state'],'expired')

    def test_interrupted_after_write_reconciles_after_reactivation(self):
        self.register()
        self.report(self.b,'sleeping',1)
        send = sleep.send_mail_source
        def interrupt(**kw):
            send(**kw)
            raise OSError('after commit')
        with patch.object(sleep,'send_mail_source',side_effect=interrupt):
            self.assertEqual(self.step()[0]['status'],'sleep_mail_error')
        self.assertFalse(self.status('cancel',ok=False)['ok'])
        self.report(self.b,'active')
        with patch.object(sleep,'send_mail_source',side_effect=AssertionError):
            self.assertEqual(self.step()[0]['state'],'delivered')
        self.assertEqual(list_notices(self.f.rooter)['count'],1)

    def test_interrupted_before_write_rechecks_stop(self):
        self.register()
        self.report(self.b,'sleeping',1)
        with patch.object(sleep,'send_mail_source',side_effect=OSError('before commit')):
            self.assertEqual(self.step()[0]['status'],'sleep_mail_error')
        self.assertEqual(self.status()['state'],'sending')
        self.stop.touch()
        self.assertFalse(self.step())
        self.stop.unlink()
        self.assertEqual(self.step()[0]['state'],'delivered')
        self.assertFalse(self.step())

    def test_cancellation_races_reservation(self):
        from concurrent.futures import ThreadPoolExecutor
        from threading import Barrier
        from types import SimpleNamespace
        self.register()
        self.report(self.b,'sleeping',1)
        barrier = Barrier(2)
        def cancel():
            barrier.wait()
            try:
                return sleep.command(SimpleNamespace(project='3002', sender=self.a,
                    mid='deferred', mint_command='sleep-mail-cancel'), self.f.install)['state']
            except ValueError as error:
                self.assertIn('不能取消', str(error))
                return 'delivered'
        with ThreadPoolExecutor() as pool:
            future = pool.submit(cancel)
            barrier.wait()
            self.step()
            outcome = future.result()
        self.assertEqual(self.status()['state'],outcome)
        self.assertEqual(list_notices(self.f.rooter)['count'],int(outcome=='delivered'))

    def test_reactivation_between_reservation_and_submission(self):
        self.register()
        self.report(self.b,'sleeping',1)
        key = ('3002','deferred')
        self.assertEqual(sleep._submit(self.f.install,self.f.data,set(),key)['state'],'sending')
        self.report(self.b,'active')
        self.assertEqual(self.step()[0]['state'],'expired')
        self.assertEqual(list_notices(self.f.rooter)['count'],0)
