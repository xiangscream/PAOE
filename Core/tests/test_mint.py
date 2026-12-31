"""Explicit business checkpoints: durable one-shot effects through the old transport."""
from datetime import datetime, timedelta, timezone
import json
import os
import subprocess
from pathlib import Path
import sys
import unittest
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'code/paoe/scripts'))
import test_history_archive as fixtures
from paos_mint import MintRunner, arrange, cat_event, ledger
from paos_wake_delivery import deliver as deliver_reminder
from paos_stage import render, deliver
from paos_todo import fingerprint_todo, read_todo, write_todo, TodoProblem


class MintTests(unittest.TestCase):
    def setUp(self):
        self.f = fixtures.HistoryArchiveTests()
        self.f.setUp()
        self.f.root.joinpath('numbers.json').write_text('{}', encoding='utf-8')
        self.addCleanup(self.f.doCleanups)
        self.ident = '3002-s002'
        self.path = self.f.vault / 'Workstations' / self.ident
        self.home = dict(home_kind='project_agent', home_id=self.ident, project_id='3002',
                         home_path=str(self.path), project_root=str(self.f.vault))
        self.now = datetime(2030, 1, 1, tzinfo=timezone.utc)
        self.put([dict(id='RUN', title='Real responsibility', state='doing')])
        self.wake = Mock(return_value={'accepted': True, 'completed': False})

    def put(self, tasks, home=None):
        home = Path(home or self.path)
        doc = read_todo(home / 'TODO.md')
        doc['tasks'] = tasks
        (home / 'TODO.md').write_text(render(doc), encoding='utf-8')

    def point(self, ident='P1', task='RUN', on='manual', at=None):
        return arrange(self.home, task, ident=ident, at=(at or self.now).isoformat(),
                       on=on, source='Works/original.md')

    def runner(self, **kwargs):
        return MintRunner(self.f.install, wake=self.wake, **kwargs)

    def explicit_reminder(self, source, sender):
        target = {"runtime": "codex", "session_id": "session-one"}
        return deliver_reminder(self.f.data, self.ident, source, target, "Fixture reminder", sender=sender)

    def test_due_recovered_after_sleep_and_restart_only_once(self):
        self.point()
        self.assertEqual(self.runner().step(self.now - timedelta(seconds=1)), [])
        result = self.runner().step(self.now + timedelta(hours=3))
        self.assertEqual(result[0]['status'], 'submitted')
        self.assertEqual(self.runner().step(self.now + timedelta(days=3)), [])
        self.wake.assert_called_once()
        self.assertIn('ENTRY.md', self.wake.call_args.args[2])
        self.assertEqual(read_todo(self.path / 'TODO.md')['tasks'][0]['state'], 'doing')

    def test_note_edit_does_not_reopen_timer_or_delivery_after_restart(self):
        self.put([dict(id='RUN', title='Pending', state='doing'),
                  dict(id='FINISH', title='Delivered', state='done',
                       notify_after=[dict(to=self.ident, when='task_done', source_ref='Works/original.md')])])
        self.point()
        self.wake.return_value = {'accepted': None}
        self.assertEqual([r['status'] for r in self.runner().step(self.now)], ['uncertain', 'uncertain'])
        doc = read_todo(self.path / 'TODO.md')
        doc['tasks'][0]['checkpoints'][0].update(note='改过的提醒', guide_ref='TODO-AND-MINT.md#休眠接续')
        doc['tasks'][1]['notify_after'][0].update(note='回读成果', guide_ref='TODO-AND-MINT.md#上游交付')
        self.put(doc['tasks'])
        self.assertEqual(read_todo(self.path / 'TODO.md')['tasks'], doc['tasks'])
        self.assertEqual(self.runner().step(self.now), [])
        self.assertEqual(self.runner().step(self.now, request_id='RECHECK'), [])
        self.wake.assert_called_once()

    def test_utf8_budget_preserves_references_and_defers_unreserved_points(self):
        guide = self.f.root / 'guide.md'
        guide.write_text('## 验收\n备注不可注入\n```paoe-ssot\n实读已完成成果。' + '字' * 900
                         + '。\n```\n', encoding='utf-8')
        for i in range(6):
            arrange(self.home, 'RUN', ident=f'P{i}', at=self.now.isoformat(), source='原件' * 68,
                    guidance={'guide_ref': 'guide.md#验收', 'note': '核对成品'})
        with patch('paos_mint.resolve_guide_ref', return_value=(guide, '验收')):
            batches = [self.runner().step(self.now) for _ in range(6)]
        self.assertLess(len(batches[0]), 6)
        self.assertEqual(sum(map(len, batches)), 6)
        for call in self.wake.call_args_list:
            text = call.args[2]
            self.assertLessEqual(len(text.encode('utf-8')), 1500)
            self.assertIn('guide.md#验收', text)
            self.assertIn('核对成品', text)
            self.assertNotIn('备注不可注入', text)
        self.assertTrue(any(row['receipt']['guidance_expanded'] for batch in batches for row in batch))

    def test_public_mint_and_mail_receipts_keep_plain_current_quiet(self):
        self.put([dict(id='RUN', title='Pending', state='doing', source_refs=['mail:prelinked-mail'])])
        self.f.call('mint', 'arm', self.ident, '--task', 'RUN', '--id', 'ADOPT',
                    '--at', self.now.isoformat(), '--source-ref', 'Works/original.md',
                    '--note', '确认收件', '--guide-ref', 'Guide-Experiment/TODO-AND-MINT.md#休眠接续')
        point = read_todo(self.path / 'TODO.md')['tasks'][0]['checkpoints'][0]
        self.assertEqual(point['note'], '确认收件')
        self.assertTrue(point['guide_ref'].endswith('#休眠接续'))
        for message in ('prelinked-mail', 'first-mail', 'second-mail'):
            self.f.send(message)
        def claim(message):
            return self.f.call('mail', 'claim', '3002', self.ident, message, '--task', 'RUN')[1]
        self.assertEqual(claim('first-mail')['guidance_hint']['task_ids'], ['RUN'])
        self.assertNotIn('guidance_hint', claim('first-mail'))
        self.assertNotIn('guidance_hint', claim('second-mail'))
        current = self.f.call('attention', 'todo-update', '3002', self.ident, '--set', 'doing=回读')[1]
        self.assertNotIn('guidance_hint', current)

    def test_direct_and_mail_start_share_one_hint_in_either_order(self):
        doc = read_todo(self.path / 'TODO.md')
        doc['tasks'].append(dict(id='LATER', title='Existing responsibility', state='todo'))
        self.put(doc['tasks'])
        todo = self.path / 'TODO.md'
        draft = self.f.root / 'candidate.md'

        def write(doc):
            draft.write_text(render(doc), encoding='utf-8')
            return self.f.call('attention', 'todo-write', '3002', self.ident,
                               '--body', '@' + str(draft),
                               '--expected-fingerprint', fingerprint_todo(todo))[1]

        doc['tasks'].append(dict(id='DIRECT', title='New responsibility', state='doing'))
        self.assertEqual(write(doc)['guidance_hint']['task_ids'], ['DIRECT'])
        doc['tasks'][-1]['result'] = 'Progress only'
        self.assertNotIn('guidance_hint', write(doc))
        self.f.send('direct-followup')
        result = self.f.call('mail', 'claim', '3002', self.ident, 'direct-followup', '--task', 'DIRECT')[1]
        self.assertTrue(result['claim_changed'])
        self.assertNotIn('guidance_hint', result)
        self.f.send('first-for-later')
        result = self.f.call('mail', 'claim', '3002', self.ident, 'first-for-later', '--task', 'LATER')[1]
        self.assertEqual(result['guidance_hint']['task_ids'], ['LATER'])
        doc = read_todo(todo)
        next(task for task in doc['tasks'] if task['id'] == 'LATER')['state'] = 'doing'
        self.assertNotIn('guidance_hint', write(doc))

    def test_rooter_full_todo_write_prompts_when_existing_task_starts(self):
        todo = self.f.rooter / 'TODO.md'
        self.put([dict(id='ROOT-1', title='Planned responsibility', state='todo')], home=self.f.rooter)
        doc = read_todo(todo)
        doc['tasks'][0]['state'] = 'doing'
        draft = self.f.root / 'rooter-candidate.md'
        draft.write_text(render(doc), encoding='utf-8')

        def write():
            return self.f.call('attention', 'rooter-todo-write', '--body', '@' + str(draft),
                               '--expected-fingerprint', fingerprint_todo(todo))[1]

        self.assertEqual(write()['guidance_hint']['task_ids'], ['ROOT-1'])
        self.assertNotIn('guidance_hint', write())

    def test_presence_cli_uses_registered_contact_and_rejects_other_session(self):
        from paos_data_paths import contact_store_path
        store = contact_store_path(self.f.install)
        store.parent.mkdir(parents=True, exist_ok=True)
        store.write_text(json.dumps({self.ident: {'runtime': 'codex', 'session_id': 'session-one'}}),
                         encoding='utf-8')
        scripts = Path(__file__).resolve().parents[1] / 'code/paoe/scripts'
        def invoke(*args):
            return subprocess.run([sys.executable, '-B', '-X', 'utf8', str(scripts / 'paos.py'),
                '--installation-file', str(self.f.install), '--json', 'mint', 'presence', self.ident,
                *args], capture_output=True, text=True, encoding='utf-8', timeout=20)
        bad = invoke('--session', 'other', '--state', 'active')
        self.assertNotEqual(bad.returncode, 0)
        wrong = invoke('--session', 'session-one', '--runtime', 'dsh', '--state', 'active')
        self.assertNotEqual(wrong.returncode, 0)
        good = invoke('--session', 'session-one', '--runtime', 'codex', '--state', 'active')
        self.assertEqual(good.returncode, 0, good.stderr)
        active = json.loads(good.stdout)
        self.assertEqual(active['state'], 'active')
        sleeping = invoke('--session', 'session-one', '--state', 'sleeping',
                          '--generation', str(active['generation']))
        self.assertEqual(sleeping.returncode, 0, sleeping.stderr)
        self.assertEqual(json.loads(sleeping.stdout)['state'], 'sleeping')

    def test_sleep_continuation_once_per_actual_node_across_runner_restarts(self):
        from paos_data_paths import contact_store_path
        from paos_presence import report_bound
        store = contact_store_path(self.f.install)
        store.parent.mkdir(parents=True, exist_ok=True)
        store.write_text(json.dumps({self.ident: {'runtime': 'codex', 'session_id': 'session-one'}}),
                         encoding='utf-8')
        active = report_bound(self.f.install, self.f.data, self.home, 'session-one', 'active')
        report_bound(self.f.install, self.f.data, self.home, 'session-one', 'sleeping',
                     generation=active['generation'])
        result = self.runner().step(self.now)
        self.assertEqual(result[0]['status'], 'submitted')
        self.assertEqual(self.runner().step(self.now), [])
        active = report_bound(self.f.install, self.f.data, self.home, 'session-one', 'active')
        report_bound(self.f.install, self.f.data, self.home, 'session-one', 'sleeping',
                     generation=active['generation'])
        self.assertEqual(self.runner().step(self.now), [])
        self.wake.assert_called_once()

    def test_sleep_pause_and_uncertain_are_not_retried(self):
        from paos_data_paths import contact_store_path
        from paos_presence import report_bound
        store = contact_store_path(self.f.install)
        store.parent.mkdir(parents=True, exist_ok=True)
        store.write_text(json.dumps({self.ident: {'runtime': 'codex', 'session_id': 'session-one'}}),
                         encoding='utf-8')
        active = report_bound(self.f.install, self.f.data, self.home, 'session-one', 'active')
        report_bound(self.f.install, self.f.data, self.home, 'session-one', 'sleeping',
                     generation=active['generation'])
        self.assertEqual(self.runner(paused=[self.ident]).step(self.now), [])
        self.wake.assert_not_called()
        self.wake.return_value = {'accepted': None}
        self.assertEqual(self.runner().step(self.now)[0]['status'], 'uncertain')
        self.assertEqual(self.runner().step(self.now, request_id='EXPLICIT'), [])
        self.wake.assert_called_once()

    def test_later_sleep_turn_skips_previous_nodes_without_draining_the_todo(self):
        from paos_content import db_path
        from paos_data_paths import contact_store_path
        from paos_presence import report_bound
        store = contact_store_path(self.f.install)
        store.parent.mkdir(parents=True, exist_ok=True)
        store.write_text(json.dumps({self.ident: {'runtime': 'codex', 'session_id': 'session-one'}}),
                         encoding='utf-8')

        def sleep_next_turn():
            active = report_bound(self.f.install, self.f.data, self.home, 'session-one', 'active')
            report_bound(self.f.install, self.f.data, self.home, 'session-one', 'sleeping',
                         generation=active['generation'])

        first = dict(id='FIRST', title='Already reminded', state='doing')
        self.put([first])
        sleep_next_turn()
        self.wake.return_value = {'accepted': True, 'request_id': 'request-first'}
        self.assertEqual(self.runner().step(self.now)[0]['status'], 'submitted')
        shown = self.f.call('mint', 'presence-status', self.ident)[1]
        self.assertEqual(shown['node']['task_id'], 'FIRST')
        self.assertEqual(shown['attempt']['request_id'], 'request-first')
        self.put([first, dict(id='BLOCKED', title='Await approval', state='doing', waiting='Human'),
                  dict(id='SECOND', title='Independent ready work', state='doing'),
                  dict(id='THIRD', title='Later independent work', state='todo')])
        self.assertEqual(self.runner().step(self.now), [])
        sleep_next_turn()
        before = db_path(self.f.data).read_bytes()
        shown = self.f.call('mint', 'presence-status', self.ident)[1]
        self.assertIsNone(shown['node'])
        self.assertIsNone(shown['attempt'])
        self.assertEqual(db_path(self.f.data).read_bytes(), before)

        def busy(*args):
            self.assertEqual(self.runner().step(self.now), [])
            return {'accepted': False, 'state': 'native_busy', 'request_id': 'request-second'}
        self.wake.side_effect = busy
        self.assertEqual(self.runner().step(self.now)[0]['status'], 'rejected')
        self.assertIn('Task SECOND', self.wake.call_args.args[2])
        shown = self.f.call('mint', 'presence-status', self.ident)[1]
        self.assertEqual(shown['node']['task_id'], 'SECOND')
        self.assertEqual(shown['attempt']['request_id'], 'request-second')
        self.assertEqual(shown['attempt']['status'], 'rejected')
        self.assertEqual(self.runner().step(self.now, request_id='MANUAL-CHECK'), [])
        sleep_next_turn()
        self.wake.side_effect = None
        self.wake.return_value = {'accepted': True}
        self.assertEqual(self.runner().step(self.now, request_id='NEW-TURN')[0]['status'], 'submitted')
        self.assertIn('Task THIRD', self.wake.call_args.args[2])
        self.assertEqual(self.runner().step(self.now), [])
        self.assertEqual(self.wake.call_count, 3)
        self.assertEqual(read_todo(self.path / 'TODO.md')['tasks'][1]['waiting'], 'Human')

    def test_sleep_node_and_explicit_reminder_share_exact_source_in_either_order(self):
        from paos_data_paths import contact_store_path
        from paos_presence import register_node, report_bound
        store = contact_store_path(self.f.install)
        store.parent.mkdir(parents=True, exist_ok=True)
        store.write_text(json.dumps({self.ident: {'runtime': 'codex', 'session_id': 'session-one'}}), encoding='utf-8')
        for index, explicit_first in enumerate((True, False)):
            task_id, source = 'T' + str(index), 'mail:EXACT-' + str(index)
            self.put([dict(id=task_id, title='Work', state='doing', source_refs=[source])])
            task = read_todo(self.path / 'TODO.md')['tasks'][0]
            artifact = self.f.vault / ('result-' + str(index) + '.md')
            artifact.write_text('actual result', encoding='utf-8')
            register_node(self.f.data, self.ident, task, 'N', artifact, source)
            active = report_bound(self.f.install, self.f.data, self.home, 'session-one', 'active')
            report_bound(self.f.install, self.f.data, self.home, 'session-one', 'sleeping', generation=active['generation'])
            explicit = Mock(return_value={'accepted': True})
            before = self.wake.call_count
            if explicit_first:
                self.assertTrue(self.explicit_reminder(source, explicit)['accepted'])
                self.assertEqual(self.runner().step(self.now), [])
            else:
                self.assertEqual(self.runner().step(self.now)[0]['status'], 'submitted')
                self.assertFalse(self.explicit_reminder(source, explicit)['accepted'])
            self.assertEqual(self.wake.call_count - before, 0 if explicit_first else 1)
            self.assertEqual(explicit.call_count, 1 if explicit_first else 0)

    def test_sleep_continuation_new_formal_stage_is_a_new_node(self):
        from paos_data_paths import contact_store_path
        from paos_presence import report_bound
        store = contact_store_path(self.f.install)
        store.parent.mkdir(parents=True, exist_ok=True)
        store.write_text(json.dumps({self.ident: {'runtime': 'codex', 'session_id': 'session-one'}}),
                         encoding='utf-8')
        active = report_bound(self.f.install, self.f.data, self.home, 'session-one', 'active')
        report_bound(self.f.install, self.f.data, self.home, 'session-one', 'sleeping',
                     generation=active['generation'])
        self.assertEqual(self.runner().step(self.now)[0]['status'], 'submitted')
        self.f.vault.joinpath('out.md').write_text('Actual stage result', encoding='utf-8')
        deliver(self.f.data, self.home, task_id='RUN', operation='NEW-STAGE', artifacts=['out.md'],
                intents=['out.md'], result='Actual result', next_action='Continue', waiting='', current=False)
        self.assertEqual(self.runner().step(self.now), [])
        active = report_bound(self.f.install, self.f.data, self.home, 'session-one', 'active')
        report_bound(self.f.install, self.f.data, self.home, 'session-one', 'sleeping',
                     generation=active['generation'])
        self.assertEqual(self.runner().step(self.now)[0]['status'], 'submitted')
        self.assertEqual(self.wake.call_count, 2)

    def test_sleep_time_gate_does_not_override_business_waiting(self):
        from paos_data_paths import contact_store_path
        from paos_presence import report_bound, set_earliest
        store = contact_store_path(self.f.install)
        store.parent.mkdir(parents=True, exist_ok=True)
        store.write_text(json.dumps({self.ident: {'runtime': 'codex', 'session_id': 'session-one'}}), encoding='utf-8')
        self.put([dict(id='WAIT', title='Await approval', state='doing', waiting='Human approval'),
                  dict(id='RUN', title='Only time gate', state='doing')])
        active = report_bound(self.f.install, self.f.data, self.home, 'session-one', 'active')
        report_bound(self.f.install, self.f.data, self.home, 'session-one', 'sleeping',
                     generation=active['generation'])
        set_earliest(self.f.data, self.ident, 'WAIT', self.now.isoformat())
        set_earliest(self.f.data, self.ident, 'RUN', (self.now + timedelta(hours=1)).isoformat())
        self.assertEqual(self.runner().step(self.now), [])
        result = self.runner().step(self.now + timedelta(hours=1))
        self.assertEqual(result[0]['status'], 'submitted')
        self.assertIn('RUN', self.wake.call_args.args[2])
        self.assertNotIn('WAIT', self.wake.call_args.args[2])

    def test_due_timer_waits_for_explicit_earliest_and_then_runs(self):
        from paos_presence import set_earliest
        self.point()
        set_earliest(self.f.data, self.ident, 'RUN', (self.now + timedelta(hours=1)).isoformat())
        runner = self.runner()
        self.assertEqual(runner.step(self.now), [])
        self.wake.assert_not_called()
        self.assertEqual(runner.step(self.now + timedelta(hours=1))[0]['status'], 'submitted')
        self.wake.assert_called_once()

    def test_reminder_view_filters_attempts_even_when_active(self):
        from paos_presence import report_native
        from paos_data_paths import contact_store_path
        store = contact_store_path(self.f.install)
        store.parent.mkdir(parents=True, exist_ok=True)
        store.write_text(json.dumps({self.ident: {'runtime': 'dsh', 'session_id': 'one'}}))

        def ids():
            view = self.f.call('mint', 'presence-status', self.ident, '--reminders')[1]
            return [p['id'] for p in view['tasks'][0]['checkpoints']]

        for name, accepted in [('sent', True), ('unknown', None), ('refused', False)]:
            self.point(name)
            self.wake.return_value = {'accepted': accepted}
            self.runner().step(self.now)
        self.point('paused')
        self.runner(paused=[self.ident]).step(self.now)
        self.point('cancelled')
        arrange(self.home, 'RUN', ident='cancelled', cancel=True)
        report_native(self.f.data, self.ident, 'one', 'one', 'active', 'busy')
        self.point('due')
        self.point('future', at=self.now + timedelta(hours=2))
        self.point('plan', on='stage')
        self.runner().step(self.now)
        path = self.path / 'TODO.md'
        before = path.read_bytes()
        self.assertEqual(ids(), ['future', 'plan'])
        self.assertEqual(path.read_bytes(), before)
        self.assertEqual(self.wake.call_count, 4)

    def test_unbound_reminders_exclude_closed_tasks_and_body(self):
        from paos_content import db_path
        self.put([dict(id='RUN', title='Review', state='waiting', waiting='Reply', body='private draft',
                       source_refs=['mail:private-id','assign:other/T2']),
                  dict(id='OLD', title='Done', state='done', result='finished')])
        self.point()
        path = self.path / 'TODO.md'
        doc = read_todo(path)
        doc['current']['context_refs'] = ['task:RUN']
        write_todo(path, render(doc))
        before = path.read_bytes()
        database = db_path(self.f.data)
        existed = database.exists()
        result = self.f.call('mint', 'presence-status', self.ident, '--reminders')[1]
        self.assertFalse(result['bound'])
        self.assertIsNone(result['presence'])
        self.assertEqual(result['focus'], 'RUN')
        task, = result['tasks']
        self.assertEqual(set(task), {'id','title','state','waiting','source_refs','checkpoints','notify_after'})
        self.assertEqual(task['checkpoints'][0]['id'], 'P1')
        self.assertNotIn('private draft', str(result))
        self.assertEqual(task['source_refs'], ['assign:other/T2'])
        self.assertEqual(result['deferred'], [])
        self.assertEqual(result['sleep_mail_pending'], [])
        self.assertEqual(database.exists(), existed)
        self.assertEqual(path.read_bytes(), before)
        self.f.call('mint', 'presence-status', self.ident, ok=False)

    def test_error_before_delivery_keeps_due_point_for_later_clean_turn(self):
        from paos_data_paths import contact_store_path
        from paos_presence import report_native
        store = contact_store_path(self.f.install)
        store.parent.mkdir(parents=True, exist_ok=True)
        store.write_text(json.dumps({self.ident: {'runtime': 'dsh', 'session_id': 'one'}}))
        args = (self.f.data, self.ident, 'one', 'one')
        self.point()
        report_native(*args, 'active', 'prior')
        report_native(*args, 'sleeping', 'prior')
        runner = self.runner()
        deliver_groups = runner._deliver_groups

        def fail_before_send(*batch):
            report_native(*args, 'active', 'first')
            report_native(*args, 'ended_error', 'first')
            deliver_groups(*batch)

        with patch.object(runner, '_deliver_groups', side_effect=fail_before_send):
            self.assertEqual(runner.step(self.now), [])
        self.assertEqual(runner.step(self.now), [])
        self.assertEqual(self.runner().step(self.now), [])
        self.wake.assert_not_called()
        report_native(*args, 'active', 'next')
        report_native(*args, 'sleeping', 'next')
        rows = runner.step(self.now)
        self.assertTrue(any('P1' in r['checkpoint_id'] and r['status'] == 'submitted' for r in rows))
        self.wake.assert_called_once()

    def test_sleep_reservation_cancelled_before_submit_remains_eligible(self):
        from paos_data_paths import contact_store_path
        import paos_presence
        store = contact_store_path(self.f.install)
        store.parent.mkdir(parents=True, exist_ok=True)
        store.write_text(json.dumps({self.ident: {'runtime': 'codex', 'session_id': 'session-one'}}), encoding='utf-8')
        active = paos_presence.report_bound(self.f.install, self.f.data, self.home, 'session-one', 'active')
        paos_presence.report_bound(self.f.install, self.f.data, self.home, 'session-one', 'sleeping',
                                   generation=active['generation'])
        original = paos_presence.runnable_nodes
        count = 0
        def change_before_send(*args):
            nonlocal count
            count += 1
            if count == 2:
                paos_presence.report_bound(self.f.install, self.f.data, self.home, 'session-one', 'active')
            return original(*args)
        with patch.object(paos_presence, 'runnable_nodes', side_effect=change_before_send):
            result = self.runner().step(self.now)
        self.assertEqual(result[0]['status'], 'suppressed')
        self.wake.assert_not_called()
        current = paos_presence.read(self.f.data, self.ident, 'session-one')
        paos_presence.report_bound(self.f.install, self.f.data, self.home, 'session-one', 'sleeping',
                                   generation=current['generation'])
        self.assertEqual(self.runner().step(self.now)[0]['status'], 'submitted')
        self.wake.assert_called_once()

    def test_ordinary_text_and_future_save_do_not_wake(self):
        self.put([dict(id='RUN', title='Original', state='doing', notify_after=[
            dict(to=self.ident, when='完成后', source_ref='original')])])
        self.point(at=self.now + timedelta(days=1))
        runner = self.runner()
        runner.changed(self.path / 'TODO.md')
        self.assertEqual(runner.step(self.now), [])
        self.wake.assert_not_called()

    def test_waiting_does_not_block_other_eligible_task_or_grouped_due_points(self):
        self.put([dict(id='WAIT', title='Wait', state='waiting', waiting='Owner reply'),
                  dict(id='RUN', title='Run', state='doing')])
        self.point(task='WAIT')
        self.point(task='RUN', ident='P2')
        self.point(task='RUN', ident='P3')
        result = self.runner().step(self.now)
        self.assertEqual([r['status'] for r in result], ['submitted'] * 3)
        self.assertIn('仅核对等待条件', self.wake.call_args.args[2])
        self.wake.assert_called_once()

    def test_cancel_done_and_explicit_pause_suppress(self):
        self.point()
        arrange(self.home, 'RUN', ident='P1', cancel=True)
        self.assertEqual(self.runner().step(self.now)[0]['status'], 'suppressed')
        self.point(ident='P2')
        self.assertEqual(self.runner(paused=[self.ident]).step(self.now)[0]['status'], 'suppressed')
        self.point(ident='P3')
        doc = read_todo(self.path / 'TODO.md')
        doc['tasks'][0]['state'] = 'done'
        (self.path / 'TODO.md').write_text(render(doc), encoding='utf-8')
        self.assertEqual(self.runner().step(self.now)[0]['status'], 'suppressed')
        self.wake.assert_not_called()

    def test_native_rejection_or_unknown_never_automatically_retried(self):
        for ident, accepted in [('REJECT', False), ('UNKNOWN', None)]:
            self.point(ident)
            self.wake.return_value = {'accepted': accepted, 'retry': False}
            result = self.runner().step(self.now)
            self.assertEqual(result[0]['status'], 'rejected' if accepted is False else 'uncertain')
            self.assertEqual(self.runner().step(self.now + timedelta(days=1)), [])
        self.assertEqual(self.wake.call_count, 2)

    def test_recheck_reads_historical_and_projected_rejections(self):
        from paos_mint import finish, reserve
        cases = (
            ({"state": "native_busy"}, False),
            ({"error_code": "native_busy"}, False),
            ({"state": "not_submitted", "reason": "busy"}, False),
            ({"state": "binding_lost", "reason": "session_not_found"}, False),
            ({"state": "binding_lost", "reason": "binding_changed"}, False),
            ({"state": "not_submitted", "reason": "offline"}, True),
            ({"state": "not_submitted", "reason": "rejected"}, True),
        )
        for index, (receipt, eligible) in enumerate(cases):
            with self.subTest(receipt=receipt):
                key = f"checkpoint-{index}"
                self.assertTrue(reserve(self.f.data, self.ident, key, request_id="first"))
                finish(self.f.data, self.ident, key, {"accepted": False, **receipt})
                self.assertFalse(reserve(self.f.data, self.ident, key, request_id="first"))
                self.assertFalse(reserve(self.f.data, self.ident, key))
                self.assertEqual(reserve(self.f.data, self.ident, key, request_id="second"), eligible)

    def test_legacy_manual_receipts_are_definite_rejections(self):
        for state in ("manual_required", "not_configured"):
            self.point(state)
            self.wake.return_value = {"state": state}
            row, = self.runner().step(self.now)
            self.assertEqual(row["status"], "rejected")
            self.assertIs(row["receipt"]["accepted"], False)
            self.assertEqual(row["receipt"]["state"], state)

    def test_interrupted_reservation_stays_unknown_without_resend(self):
        from paos_content import pack
        from paos_mint import reserve
        self.point()
        reserve(self.f.data, self.ident, pack(['at', 'RUN', 'P1']))
        self.assertEqual(self.runner().step(self.now), [])
        self.wake.assert_not_called()

    def test_missing_timezone_and_conflicting_id_rejected(self):
        with self.assertRaises(TodoProblem):
            arrange(self.home, 'RUN', ident='P', at='2030-01-01T00:00:00', source='x')
        self.point()
        with self.assertRaises(ValueError):
            self.point(at=self.now + timedelta(hours=1))

    def test_natural_doing_arms_only_declared_arrangement(self):
        self.put([dict(id='RUN', title='Original', state='todo')])
        self.point(on='doing')
        self.assertEqual(self.runner().step(self.now), [])
        path = self.path / 'TODO.md'
        doc = read_todo(path)
        doc['tasks'][0]['state'] = 'doing'
        write_todo(path, render(doc))
        self.assertTrue(read_todo(path)['tasks'][0]['checkpoints'][0]['armed'])
        self.assertEqual(self.runner().step(self.now)[0]['status'], 'submitted')

    def test_natural_mail_claim_arms_existing_task_plan(self):
        self.point(on='claim')
        self.f.send('claim-point')
        self.f.call('mail', 'claim', '3002', self.ident, 'claim-point', '--task', 'RUN')
        doc = read_todo(self.path / 'TODO.md')
        self.assertTrue(doc['tasks'][0]['checkpoints'][0]['armed'])
        self.assertEqual(self.runner().step(self.now)[0]['status'], 'submitted')

    def test_natural_stage_arms_and_stage_notice_is_exact(self):
        self.point(on='stage')
        self.f.vault.joinpath('out.md').write_text('Actual stage result', encoding='utf-8')
        deliver(self.f.data, self.home, task_id='RUN', operation='STAGE', artifacts=['out.md'],
                intents=['out.md'], result='Done', next_action='Next', waiting='', current=False)
        self.assertTrue(read_todo(self.path / 'TODO.md')['tasks'][0]['checkpoints'][0]['armed'])
        self.assertEqual(self.runner().step(self.now)[0]['status'], 'submitted')

    def notification(self, when, source):
        self.put([dict(id='EVENT', title='Source task', state='done' if when == 'task_done' else 'doing',
                       notify_after=[dict(to=self.ident, when=when, source_ref=source)]),
                  dict(id='RUN', title='Actual target responsibility', state='doing')])

    def test_task_done_notification_keeps_source_and_target_business_state(self):
        self.notification('task_done', 'original')
        self.assertEqual(self.runner().step(self.now)[0]['status'], 'submitted')
        self.assertEqual(self.runner().step(self.now), [])
        self.assertEqual([t['state'] for t in read_todo(self.path / 'TODO.md')['tasks']], ['done', 'doing'])

    def test_cat_only_explicit_matching_room_and_message_deduplicates(self):
        self.notification('cat_checkpoint', 'cat:room-one#ready')
        self.assertEqual(self.runner().step(self.now), [])
        cat_event(self.f.data, 'other-room', 'M1', 'ready')
        self.assertEqual(self.runner().step(self.now), [])
        cat_event(self.f.data, 'room-one', 'M0', 'wrong-event')
        self.assertEqual(self.runner().step(self.now), [])
        cat_event(self.f.data, 'room-one', 'M1', 'ready')
        self.assertEqual(self.runner().step(self.now)[0]['status'], 'submitted')
        cat_event(self.f.data, 'room-one', 'M1', 'ready')
        self.assertEqual(self.runner().step(self.now), [])
        self.wake.assert_called_once()

    def test_original_reminder_and_checkpoint_share_source_in_both_orders(self):
        self.notification('task_done', 'mail:ORIGINAL')
        send = Mock(return_value={'accepted': True})
        self.explicit_reminder('mail:ORIGINAL', send)
        self.assertEqual(self.runner().step(self.now), [])
        self.wake.assert_not_called()
        self.notification('task_done', 'mail:SECOND')
        self.runner().step(self.now)
        self.explicit_reminder('mail:SECOND', send)
        self.assertEqual(send.call_count, 1)
        self.wake.assert_called_once()

    def test_rooter_uses_same_engine_without_cat_or_new_service(self):
        home = self.f.rooter
        self.put([dict(id='RUN', title='Rooter responsibility', state='doing')], home)
        rooter = dict(home_kind='rooter', home_id='rooter-001', project_id='', project_root='', home_path=str(home))
        arrange(rooter, 'RUN', ident='P', at=self.now.isoformat(), source='report.md')
        result = self.runner().step(self.now)
        self.assertEqual(result[0]['home'], 'rooter-001')
        self.wake.assert_called_once()

    def test_edit_refreshes_one_home_without_writing_and_overflow_rescans(self):
        import paos_mint
        from unittest.mock import patch
        runner = self.runner()
        runner.refresh()
        before = set(runner.docs)
        path = self.path / "TODO.md"
        path.write_text(path.read_text(encoding="utf8").replace("Real responsibility", "New wording"), encoding="utf8")
        runner.changed(path)
        with patch.object(paos_mint, "home_todo", wraps=paos_mint.home_todo) as read, \
             patch.object(paos_mint, "ledger", side_effect=AssertionError("unexpected ledger write")):
            runner.refresh()
            read.assert_called_once_with(runner.homes[self.ident])
        self.assertEqual(before, set(runner.docs))
        self.assertEqual(runner.docs[self.ident]["tasks"][0]["title"], "New wording")
        runner.changed(path)
        runner.invalidate()
        runner.changed(path)
        with patch.object(paos_mint, "registered_homes", wraps=paos_mint.registered_homes) as inventory:
            runner.refresh()
            inventory.assert_called_once()
        self.wake.assert_not_called()

    def test_observer_routes_only_registered_todo_and_keeps_content_exclusion(self):
        runner = self.runner()
        runner.refresh()
        runner.changed(self.f.vault / 'Works/ordinary.md')
        self.assertFalse(runner.dirty)
        runner.changed(self.path / 'TODO.md')
        self.assertTrue(runner.dirty)

    def test_explicit_new_check_revisits_rejected_but_never_submitted_or_unknown(self):
        self.point()
        self.wake.return_value = {'accepted': False}
        self.runner().step(self.now)
        self.assertEqual(self.runner().step(self.now), [])
        self.runner().step(self.now, request_id='CHECK1')
        self.assertEqual(self.wake.call_count, 2)
        self.assertEqual(self.runner().step(self.now, request_id='CHECK1'), [])
        self.wake.return_value = {'accepted': True}
        self.runner().step(self.now, request_id='CHECK2')
        self.assertEqual(self.wake.call_count, 3)
        self.assertEqual(self.runner().step(self.now, request_id='CHECK3'), [])

    def test_delivery_wakes_waiting_recipient_without_unblocking_task(self):
        other = self.f.vault / 'Workstations/3002-s001'
        self.put([dict(id='WAIT', title='Wait for delivery', state='waiting', waiting='author result')], other)
        self.put([dict(id='SOURCE', title='Delivery', state='done', notify_after=[
            dict(to='3002-s001', when='task_done', source_ref='actual-result.md')])])
        self.assertEqual(self.runner().step(self.now)[0]['status'], 'submitted')
        self.assertEqual(read_todo(other / 'TODO.md')['tasks'][0]['state'], 'waiting')
        self.wake.assert_called_once()

    def test_stage_event_matches_accurate_operation(self):
        self.notification('stage_delivered', 'stage:READY')
        self.f.vault.joinpath('out.md').write_text('Actual result', encoding='utf-8')
        for operation in ('OTHER', 'READY'):
            deliver(self.f.data, self.home, task_id='EVENT', operation=operation,
                    artifacts=['out.md'], intents=['out.md'], result=operation,
                    next_action='Next', waiting='', current=False)
            result = self.runner().step(self.now)
            self.assertEqual(bool(result), operation == 'READY')
        self.wake.assert_called_once()

    def test_cat_cli_requires_quiet_and_publishes_only_explicit_signal(self):
        import paos
        from paos_cat_cli import execute_cat
        client = Mock()
        client.request.return_value = {'ok': True}
        publish = Mock(return_value={'published': True})
        base = ['cat', 'send', 'room-one', '--from', self.ident, '--body', 'Actual input', '--message-id', 'M1']
        args = paos.build_parser().parse_args(base + ['--checkpoint', 'ready', '--notify'])
        with self.assertRaises(ValueError):
            execute_cat(args, client, lambda value, *a, **kw: value, checkpoint=publish)
        client.request.assert_not_called()
        args = paos.build_parser().parse_args(base + ['--checkpoint', 'ready', '--no-notify'])
        execute_cat(args, client, lambda value, *a, **kw: value, checkpoint=publish)
        publish.assert_called_once_with('room-one', 'M1', 'ready')
        args = paos.build_parser().parse_args(base + ['--no-notify'])
        execute_cat(args, client, lambda value, *a, **kw: value, checkpoint=publish)
        self.assertEqual(publish.call_count, 1)

    def test_unknown_from_submit_stays_durable_and_other_home_input_untouched(self):
        self.point()
        self.wake.side_effect = OSError('receipt lost')
        self.assertEqual(self.runner().step(self.now)[0]['status'], 'uncertain')
        self.assertEqual(self.runner().step(self.now, request_id='NO-RESEND'), [])
        self.wake.assert_called_once()

    def test_claim_without_arrangement_reports_missing_without_inventing_time(self):
        self.f.send('no-arrangement')
        result = self.f.call('mail', 'claim', '3002', self.ident, 'no-arrangement', '--task', 'RUN')[1]
        self.assertEqual(result['checkpoint_schedule']['state'], 'schedule_missing')
        self.assertEqual(read_todo(self.path / 'TODO.md')['tasks'][0]['checkpoints'], [])

    def test_current_waiting_only_blocks_selected_timer(self):
        self.put([dict(id='RUN', title='Focused', state='doing'), dict(id='OTHER', title='Other work', state='doing')])
        self.point()
        self.point(ident='P2', task='OTHER')
        doc = read_todo(self.path / 'TODO.md')
        doc['current'].update(context_refs=['task:RUN'], waiting='Human decision')
        (self.path / 'TODO.md').write_text(render(doc), encoding='utf-8')
        result = self.runner().step(self.now)
        self.assertEqual([r['status'] for r in result], ['suppressed', 'submitted'])
        self.wake.assert_called_once()

    def test_missing_home_is_visible_and_does_not_make_another_home_idle(self):
        other = self.f.vault / 'Workstations/3002-s001/TODO.md'
        other.unlink()
        events = []
        runner = self.runner(emit=events.append)
        self.point()
        self.assertEqual(runner.step(self.now)[0]['status'], 'submitted')
        self.assertTrue(any(e.get('status') == 'unavailable' and e.get('home') == '3002-s001' for e in events))

    def test_persistent_pause_applies_to_new_runner_and_explicit_check(self):
        self.point()
        self.f.call('mint', 'pause', self.ident, '--reason', 'Human paused')
        result = self.runner().step(self.now, request_id='WHILE-PAUSED')
        self.assertEqual(result[0]['status'], 'suppressed')
        self.wake.assert_not_called()
        self.f.call('mint', 'resume', self.ident)
        self.runner().step(self.now, request_id='AFTER-RESUME')
        self.wake.assert_called_once()

    def test_paused_notification_source_slot_can_be_explicitly_rechecked(self):
        self.notification('task_done', 'mail:PAUSED-DELIVERY')
        self.assertEqual(self.runner(paused=[self.ident]).step(self.now)[0]['status'], 'suppressed')
        self.assertEqual(self.runner().step(self.now), [])
        self.assertEqual(self.runner().step(self.now, request_id='OWNER-RESUME')[0]['status'], 'submitted')
        self.wake.assert_called_once()

    def test_ledger_preserves_native_request_id_separately_from_explicit_check(self):
        self.point()
        self.wake.return_value = {'accepted': True, 'request_id': 'native-request-123'}
        result = self.runner().step(self.now, request_id='owner-check-456')
        self.assertEqual(result[0]['receipt']['request_id'], 'native-request-123')
        self.assertEqual(result[0]['receipt']['check_request_id'], 'owner-check-456')

    def test_cat_saved_fact_survives_local_event_publication_error(self):
        import paos
        from paos_cat_cli import execute_cat
        args = paos.build_parser().parse_args(['cat', 'send', 'room-one', '--from', self.ident,
            '--body', 'Original', '--message-id', 'original-id', '--checkpoint', 'ready', '--no-notify'])
        client = Mock()
        client.request.return_value = {'ok': True, 'message_id': 'original-id'}
        publish = Mock(side_effect=OSError('journal unavailable'))
        result = execute_cat(args, client, lambda value, *a, **kw: value, checkpoint=publish)
        self.assertFalse(result['ok'])
        self.assertTrue(result['cat_saved'])
        self.assertEqual(result['message_id'], 'original-id')
        self.assertEqual(client.request.call_count, 1)

    def test_waiting_review_and_sleep_share_one_submission_on_the_independent_task(self):
        """Reproduce the 14:13 wait and 14:30 readback with isolated data and a fake transport."""
        from paos_data_paths import contact_store_path
        from paos_presence import report_bound, set_earliest

        first = datetime.fromisoformat("2026-12-09T14:13:29+08:00")
        due = first.replace(minute=30, second=32)
        self.put([dict(id="MAIN", title="Collect results", state="waiting", waiting="Downstream")])
        self.point("old", task="MAIN", at=first, on="stage")
        doc = read_todo(self.path / 'TODO.md')
        doc['tasks'][0]['checkpoints'][0]['armed'] = True
        write_todo(self.path / 'TODO.md', render(doc))
        blocked, = self.runner().step(first)
        self.assertEqual((blocked["status"], blocked["receipt"]["reason"]),
                         ("suppressed", "no_executable_task"))
        self.wake.assert_not_called()

        arrange(self.home, "MAIN", ident="old", cancel=True)
        self.runner().step(first)
        tasks = read_todo(self.path / "TODO.md")["tasks"]
        tasks.append(dict(id="READ", title="Read originals only", state="doing"))
        self.put(tasks)
        store = contact_store_path(self.f.install)
        store.parent.mkdir(parents=True, exist_ok=True)
        store.write_text(json.dumps({self.ident: {"runtime": "codex", "session_id": "test-session"}}),
                         encoding="utf8")
        turn = report_bound(self.f.install, self.f.data, self.home, "test-session", "active")
        self.point("review", task="READ", at=due)
        set_earliest(self.f.data, self.ident, "READ", due.isoformat())
        report_bound(self.f.install, self.f.data, self.home, "test-session", "sleeping",
                     generation=turn["generation"])
        self.assertEqual(self.runner().step(due - timedelta(seconds=1)), [])
        self.wake.return_value = {"accepted": True, "request_id": "one-review"}
        rows = self.runner().step(due)
        self.assertEqual({json.loads(row["checkpoint_id"])[0] for row in rows}, {"at", "sleep"})
        self.assertEqual([row["receipt"]["request_id"] for row in rows], ["one-review"] * 2)
        self.assertEqual(self.runner().step(due + timedelta(minutes=1)), [])
        self.wake.assert_called_once()
        self.assertEqual(read_todo(self.path / "TODO.md")["tasks"][0]["waiting"], "Downstream")

    def test_due_timer_obeys_the_contact_stop_before_transport(self):
        stop = self.f.root / "STOP"
        stop.touch()
        target = {"runtime": "opencode", "session_id": "test-session", "stop_file": str(stop)}
        self.point()
        with patch("paos_mint.load_native_targets", return_value={self.ident: target}), \
             patch("runtime_transports.opencode.send") as native:
            row, = MintRunner(self.f.install).step(self.now)
        native.assert_not_called()
        self.assertEqual(row["receipt"]["reason"], "stopped")
        self.assertFalse(row["receipt"]["accepted"])

    def test_manual_waiting_review_only_once_without_changing_task(self):
        self.put([dict(id='RUN', title='等待答复', state='waiting', waiting='Human input', plan='批准后执行')])
        self.point()
        path = self.path / 'TODO.md'
        before = path.read_bytes()
        self.assertEqual(self.runner().step(self.now)[0]['status'], 'submitted')
        self.assertEqual(self.runner().step(self.now), [])
        self.wake.assert_called_once()
        self.assertIn('仅核对等待条件', self.wake.call_args.args[2])
        self.assertNotIn('批准后执行', self.wake.call_args.args[2])
        self.assertEqual(path.read_bytes(), before)

    def test_waiting_timer_resumes_on_actual_task_transition_not_ordinary_save(self):
        self.put([dict(id='RUN', title='Wait for decision', state='waiting', waiting='Human input')])
        self.point(on='doing')
        doc = read_todo(self.path / 'TODO.md')
        doc['tasks'][0]['checkpoints'][0]['armed'] = True
        write_todo(self.path / 'TODO.md', render(doc))
        self.assertEqual(self.runner().step(self.now)[0]['status'], 'suppressed')
        self.assertEqual(self.runner().step(self.now), [])
        doc = read_todo(self.path / 'TODO.md')
        doc['tasks'][0].update(state='doing', waiting='')
        write_todo(self.path / 'TODO.md', render(doc))
        self.assertEqual(self.runner().step(self.now)[0]['status'], 'submitted')
        self.assertEqual(self.runner().step(self.now + timedelta(days=1)), [])
        self.wake.assert_called_once()

    def test_new_formal_stage_does_not_resubmit_a_busy_timer(self):
        self.point()
        self.wake.return_value = {'accepted': False, 'state': 'native_busy'}
        self.runner().step(self.now)
        doc = read_todo(self.path / 'TODO.md')
        doc['tasks'][0]['result'] = 'Ordinary edited note'
        write_todo(self.path / 'TODO.md', render(doc))
        self.assertEqual(self.runner().step(self.now), [])
        self.f.vault.joinpath('out.md').write_text('Actual stage result', encoding='utf-8')
        deliver(self.f.data, self.home, task_id='RUN', operation='NEW-STAGE', artifacts=['out.md'],
                intents=['out.md'], result='Actual result', next_action='Continue', waiting='', current=False)
        self.wake.return_value = {'accepted': True}
        self.assertEqual(self.runner().step(self.now), [])
        self.wake.assert_called_once()

    def test_real_responsibility_cycle_is_new_but_unchanged_save_is_not(self):
        self.point()
        self.wake.return_value = {'accepted': False}
        runner = self.runner()
        self.assertEqual(runner.step(self.now)[0]['status'], 'rejected')
        for state, waiting, expected in [('waiting', 'Owner reply', 'suppressed'),
                                         ('doing', '', 'rejected')]:
            doc = read_todo(self.path / 'TODO.md')
            doc['tasks'][0].update(state=state, waiting=waiting)
            write_todo(self.path / 'TODO.md', render(doc))
            runner.changed(self.path / 'TODO.md')
            self.assertEqual(runner.step(self.now)[0]['status'], expected)
        self.assertEqual(self.wake.call_count, 2)
        doc['tasks'][0]['result'] = 'Only an ordinary note'
        write_todo(self.path / 'TODO.md', render(doc))
        runner.changed(self.path / 'TODO.md')
        self.assertEqual(runner.step(self.now), [])
        self.assertEqual(self.runner().step(self.now), [])
        self.assertEqual(self.wake.call_count, 2)

    def test_stage_reference_reordering_is_not_a_new_transition(self):
        self.point()
        self.f.vault.joinpath('out.md').write_text('Actual result', encoding='utf-8')
        for ident in ('FIRST', 'SECOND'):
            deliver(self.f.data, self.home, task_id='RUN', operation=ident, artifacts=['out.md'],
                intents=['out.md'], result='Delivered', next_action='Continue', waiting='', current=False)
        self.wake.return_value = {'accepted': False}
        runner = self.runner()
        self.assertEqual(runner.step(self.now)[0]['status'], 'rejected')
        doc = read_todo(self.path / 'TODO.md')
        doc['tasks'][0]['source_refs'].reverse()
        write_todo(self.path / 'TODO.md', render(doc))
        runner.changed(self.path / 'TODO.md')
        self.assertEqual(runner.step(self.now), [])
        self.assertEqual(self.runner().step(self.now), [])
        self.wake.assert_called_once()
        deliver(self.f.data, self.home, task_id='RUN', operation='THIRD', artifacts=['out.md'],
            intents=['out.md'], result='New delivery', next_action='Continue', waiting='', current=False)
        runner.changed(self.path / 'TODO.md')
        self.assertEqual(runner.step(self.now)[0]['status'], 'rejected')
        self.assertEqual(self.wake.call_count, 2)

    def test_real_cycle_never_replays_submitted_or_unknown(self):
        for accepted in (True, None):
            with self.subTest(accepted=accepted):
                self.point(ident='ACCEPTED' if accepted else 'UNKNOWN')
                self.wake.return_value = {'accepted': accepted}
                runner = self.runner()
                runner.step(self.now)
                before = self.wake.call_count
                for state, waiting in [('waiting', 'Owner'), ('doing', '')]:
                    doc = read_todo(self.path / 'TODO.md')
                    doc['tasks'][0].update(state=state, waiting=waiting)
                    write_todo(self.path / 'TODO.md', render(doc))
                    runner.changed(self.path / 'TODO.md')
                    self.assertEqual(runner.step(self.now), [])
                self.assertEqual(self.runner().step(self.now), [])
                self.assertEqual(self.wake.call_count, before)

    def test_real_cycle_and_unchanged_restart_in_separate_processes(self):
        self.point()
        counter = self.f.root / 'transition-calls.txt'
        program = '''
import sys
from pathlib import Path
from datetime import datetime, timezone
sys.path.insert(0, sys.argv[1])
from paos_mint import MintRunner
def wake(*args):
    with Path(sys.argv[3]).open('a', encoding='utf-8') as stream:
        stream.write('submitted\\n')
    return {'accepted': False}
MintRunner(Path(sys.argv[2]), wake=wake).step(datetime(2030,1,1,tzinfo=timezone.utc))
'''
        scripts = Path(__file__).resolve().parents[1] / 'code/paoe/scripts'
        for state, waiting, count in [('doing', '', 1), ('waiting', 'Owner', 1),
                                      ('doing', '', 2), ('doing', '', 2)]:
            doc = read_todo(self.path / 'TODO.md')
            doc['tasks'][0].update(state=state, waiting=waiting)
            write_todo(self.path / 'TODO.md', render(doc))
            result = subprocess.run([sys.executable, '-B', '-X', 'utf8', '-c', program,
                str(scripts), str(self.f.install), str(counter)], capture_output=True,
                text=True, encoding='utf-8', timeout=20)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(len(counter.read_text(encoding='utf-8').splitlines()), count)

    def test_regression_interleaved_check_ids_remain_deduplicated(self):
        self.point()
        self.wake.return_value = {'accepted': False}
        runner = self.runner()
        runner.step(self.now)
        for request in ('A', 'B', 'A'):
            runner.step(self.now, request_id=request)
        self.assertEqual(self.wake.call_count, 3)
        self.runner().step(self.now, request_id='A')
        self.assertEqual(self.wake.call_count, 3)

    def test_regression_interleaved_checks_across_real_process_restarts(self):
        self.point()
        counter = self.f.root / 'native-calls.txt'
        program = '''
import sys
from pathlib import Path
from datetime import datetime, timezone
sys.path.insert(0, sys.argv[1])
from paos_mint import MintRunner
def wake(*args):
    with Path(sys.argv[3]).open('a', encoding='utf-8') as stream:
        stream.write('submitted\\n')
    return {'accepted': False}
MintRunner(Path(sys.argv[2]), wake=wake).step(datetime(2030,1,1,tzinfo=timezone.utc), request_id=sys.argv[4])
'''
        scripts = Path(__file__).resolve().parents[1] / 'code/paoe/scripts'
        for request in ('', 'A', 'B', 'A'):
            result = subprocess.run([sys.executable, '-B', '-X', 'utf8', '-c', program, str(scripts),
                str(self.f.install), str(counter), request], capture_output=True, text=True, encoding='utf-8', timeout=20)
            self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(len(counter.read_text(encoding='utf-8').splitlines()), 3)

    def test_regression_invalid_notification_does_not_freeze_valid_pending_timer(self):
        self.put([dict(id='RUN', title='Real work', state='doing'),
                  dict(id='BAD', title='Source completed', state='done', notify_after=[
                    dict(to='missing-unregistered', when='task_done', source_ref='result.md')])])
        self.point()
        events = []
        result = self.runner(emit=events.append).step(self.now)
        self.assertEqual(result[0]['status'], 'submitted')
        self.wake.assert_called_once()
        self.assertTrue(any(e.get('target') == 'missing-unregistered' and e.get('status') == 'unavailable' for e in events))
        self.assertEqual(self.runner().step(self.now), [])

    def test_regression_wake_prompt_contains_actual_task_and_cat_event_id(self):
        self.point()
        self.runner().step(self.now)
        self.assertIn('RUN', self.wake.call_args.args[2])
        self.notification('cat_checkpoint', 'cat:room-one#ready')
        cat_event(self.f.data, 'room-one', 'EXACT-MESSAGE-ID', 'ready')
        self.runner().step(self.now)
        self.assertIn('EXACT-MESSAGE-ID', self.wake.call_args.args[2])
        self.assertIn('EVENT', self.wake.call_args.args[2])

    def test_contact_paused_mint_keeps_original_wrapper_available_after_process_restart(self):
        self.notification('task_done', 'mail:PAUSED-DELIVERY')
        self.f.send('PAUSED-DELIVERY')
        self.f.call('mint', 'pause', self.ident, '--reason', 'Pause automation only')
        self.assertEqual(self.runner().step(self.now)[0]['status'], 'suppressed')
        self.f.call('wake', 'bind', '3002', self.ident, '--driver', 'opencode',
                    '--native-session-id', 'fixture-original-session')
        calls = self.f.root / 'explicit-native-calls.txt'
        program = '''
import sys,json
from pathlib import Path
sys.path.insert(0, sys.argv[1])
import paos
from paos_registry import ProjectRegistry
def submit(*args, **kwargs):
    with Path(sys.argv[3]).open('a', encoding='utf-8') as stream:
        stream.write('submitted\\n')
    return {'accepted':True}
import paos_cli_wake
paos_cli_wake.native_inject=submit
installation=Path(sys.argv[2])
project=ProjectRegistry(installation).read('3002')
print(json.dumps(paos._remind_via_native(root=Path(project['root_path']), project=project,
    agent_id='3002-s002', message_id='PAUSED-DELIVERY', sender_id='3002-s001',
    subject='Actual explicit input', installation_path=installation)))
'''
        scripts = Path(__file__).resolve().parents[1] / 'code/paoe/scripts'
        for n in (1, 2):
            result = subprocess.run([sys.executable, '-B', '-X', 'utf8', '-c', program, str(scripts),
                str(self.f.install), str(calls)], capture_output=True, text=True, encoding='utf-8', timeout=20)
            self.assertEqual(result.returncode, 0, result.stderr)
            receipt = json.loads(result.stdout)
            self.assertTrue(receipt['accepted'])
            self.assertEqual(receipt['replayed'], n != 1)
        self.assertEqual(len(calls.read_text(encoding='utf-8').splitlines()), 1)
        self.f.call('mint', 'resume', self.ident)
        self.assertEqual(self.runner().step(self.now, request_id='AFTER-RESUME'), [])
        self.wake.assert_not_called()

    def test_contact_explicit_first_keeps_source_acceptance_when_mint_is_paused(self):
        self.notification('task_done', 'mail:EXPLICIT-FIRST')
        submit = Mock(return_value={'accepted': True})
        self.explicit_reminder('mail:EXPLICIT-FIRST', submit)
        result = self.runner(paused=[self.ident]).step(self.now)
        self.assertEqual(result[0]['status'], 'suppressed')
        self.assertEqual(self.runner().step(self.now, request_id='RESUME'), [])
        submit.assert_called_once()
        self.wake.assert_not_called()

    def test_contact_keeps_a_known_busy_reminder_with_its_original_mint_attempt(self):
        self.notification('task_done', 'mail:KNOWN-REJECTED')
        self.wake.return_value = {'accepted': False, 'state': 'native_busy'}
        self.runner().step(self.now)
        submit = Mock(return_value={'accepted': True})
        result = self.explicit_reminder('mail:KNOWN-REJECTED', submit)
        self.assertFalse(result['accepted'])
        self.assertTrue(result['replayed'])
        submit.assert_not_called()

    def test_contact_unknown_mint_submission_still_blocks_explicit_duplicate(self):
        self.notification('task_done', 'mail:UNKNOWN-SOURCE')
        self.wake.return_value = {'accepted': None}
        self.runner().step(self.now)
        submit = Mock(return_value={'accepted': True})
        result = self.explicit_reminder('mail:UNKNOWN-SOURCE', submit)
        self.assertFalse(result['accepted'])
        submit.assert_not_called()


@unittest.skipUnless(os.name == 'nt', 'Actual Windows observer subscriptions')
class MintObserverTests(unittest.TestCase):
    def start_observer(self):
        import test_content_watch as fixtures_watch
        from paos_content_watch import ContentWatcher
        from paos_installation import write_installation_descriptor
        from paos_todo import render_todo
        f = fixtures_watch.ContentWatchTests()
        f.setUp()
        self.addCleanup(f.doCleanups)
        numbers = f.root / 'numbers.json'
        numbers.write_text('{}', encoding='utf-8')
        write_installation_descriptor(f.install, source_root=str(Path(__file__).resolve().parents[1] / 'code/paoe'),
            data_root=str(f.data), library_roots_config=str(f.root / 'libraries.json'),
            rooter_home=str(f.rooter), agent_numbers_config=str(numbers))
        project_home = f.project / 'Workstations/S031'
        project_home.mkdir(parents=True)
        for home, kind, ident, project in ((project_home, 'project_agent', 'S031', '3002'),
                                           (f.rooter, 'rooter', 'rooter-001', '')):
            home.joinpath('TODO.md').write_text(render_todo(home_kind=kind, home_id=ident, project_id=project,
                objective='Actual responsibility', next_action='Continue original',
                tasks=[dict(id='RUN', title='Run', state='doing')]), encoding='utf-8')
            home.joinpath('ENTRY.md').write_text('Original entry', encoding='utf-8')
        wake = Mock(return_value={'accepted': True})
        mint = MintRunner(f.install, wake=wake)
        watcher = ContentWatcher(f.scope, mint=mint, settle_seconds=0)
        watcher.start()
        self.addCleanup(watcher.close)
        self.assertIn(f.rooter, watcher.streams)
        return f, project_home, wake, watcher

    def test_sleeping_registered_session_is_consumed_by_existing_observer(self):
        from paos_data_paths import contact_store_path
        from paos_presence import report_bound
        f, home, wake, watcher = self.start_observer()
        store = contact_store_path(f.install)
        store.parent.mkdir(parents=True, exist_ok=True)
        store.write_text(json.dumps({'S031': {'runtime': 'codex', 'session_id': 'original-session'}}), encoding='utf-8')
        ref = dict(home_kind='project_agent', home_id='S031', project_id='3002',
                   home_path=str(home), project_root=str(f.project))
        turn = report_bound(f.install, f.data, ref, 'original-session', 'active')
        report_bound(f.install, f.data, ref, 'original-session', 'sleeping', generation=turn['generation'])
        f.wait_for(lambda: wake.call_count == 1, watcher)
        for _ in range(3):
            watcher.step()
        self.assertEqual(wake.call_count, 1)
        self.assertIn('RUN', wake.call_args.args[2])

    def test_same_observer_honors_pause_timer_and_sleeping(self):
        from types import SimpleNamespace
        from paos_content import pack
        from paos_data_paths import contact_store_path
        from paos_mint import execute
        from paos_presence import report_bound

        f, home, wake, watcher = self.start_observer()
        store = contact_store_path(f.install)
        store.parent.mkdir(parents=True, exist_ok=True)
        store.write_text(json.dumps({'S031': {'runtime': 'codex', 'session_id': 'original-session'}}), encoding='utf-8')
        ref = dict(home_kind='project_agent', home_id='S031', project_id='3002',
                   home_path=str(home), project_root=str(f.project))
        turn = report_bound(f.install, f.data, ref, 'original-session', 'active')
        execute(SimpleNamespace(mint_command='pause', home='S031', reason='Hold automation'), f.install)
        arrange(ref, 'RUN', ident='PAUSED', at='2020-01-01T00:00:00+00:00', source='original.md')

        def paused():
            with ledger(f.data) as db:
                row = db.execute('SELECT status FROM mint_runs WHERE target_home=? AND checkpoint_id=?',
                                 ('S031', pack(['at', 'RUN', 'PAUSED']))).fetchone()
            return row and row['status'] == 'suppressed'

        f.wait_for(paused, watcher)
        wake.assert_not_called()
        execute(SimpleNamespace(mint_command='resume', home='S031'), f.install)
        at = datetime.now(timezone.utc) + timedelta(seconds=1)
        arrange(ref, 'RUN', ident='TIMER', at=at.isoformat(), source='original.md',
                guidance={'note': 'Read the timed original'})
        f.wait_for(lambda: wake.call_count == 1, watcher)
        self.assertGreaterEqual(datetime.now(timezone.utc), at)
        self.assertIn('Read the timed original', wake.call_args.args[2])
        self.assertNotIn('，休眠接续。', wake.call_args.args[2])
        report_bound(f.install, f.data, ref, 'original-session', 'sleeping', generation=turn['generation'])
        f.wait_for(lambda: wake.call_count == 2, watcher)
        self.assertIn('，休眠接续。', wake.call_args.args[2])
        self.assertNotIn('Read the timed original', wake.call_args.args[2])
        watcher.step()
        self.assertEqual(wake.call_count, 2)

    def test_project_and_rooter_todo_atomic_save_use_existing_observer_only(self):
        from paos_content import list_changes, original_version, read_change
        f, project_home, wake, watcher = self.start_observer()
        todos = [project_home / 'TODO.md', f.rooter / 'TODO.md']
        expected = [(str(path), original_version(path)) for path in todos]
        for home, kind, ident, project in ((project_home, 'project_agent', 'S031', '3002'),
                                           (f.rooter, 'rooter', 'rooter-001', '')):
            ref = dict(home_kind=kind, home_id=ident, project_id=project,
                       home_path=str(home), project_root=str(f.project) if project else '')
            arrange(ref, 'RUN', ident='AFTER-START', at='2020-01-01T00:00:00+00:00', source='original.md')
        expected.extend((str(path), original_version(path)) for path in todos)

        def todo_changes():
            return [r for r in list_changes(f.data, 0, 500)['changes'] if Path(r['locator']).name == 'TODO.md']

        # Two starting versions and two edits, but only the two due checkpoints wake.
        f.wait_for(lambda: wake.call_count == 2 and len(todo_changes()) >= len(expected), watcher)
        for _ in range(3):
            watcher.step()
        self.assertEqual(wake.call_count, 2)
        rows = todo_changes()
        self.assertCountEqual([(r['locator'], r['version']) for r in rows], expected)
        for row in rows:
            self.assertEqual(read_change(f.data, row['seq'])['after']['state'], 'not_captured')

    def test_invalid_target_keeps_observer_and_other_due_work_running(self):
        from paos_content import list_changes
        f, home, wake, watcher = self.start_observer()
        doc = read_todo(home / 'TODO.md')
        doc['tasks'].append(dict(id='BAD', title='Invalid notification', state='done', notify_after=[
            dict(to='missing-unregistered', when='task_done', source_ref='original.md')]))
        write_todo(home / 'TODO.md', render(doc))
        ref = dict(home_kind='project_agent', home_id='S031', project_id='3002',
                   home_path=str(home), project_root=str(f.project))
        for n in (1, 2):
            arrange(ref, 'RUN', ident='VALID-' + str(n), at='2020-01-01T00:00:00+00:00', source='original.md')
            f.wait_for(lambda: wake.call_count == n, watcher)
        with ledger(f.data) as db:
            self.assertFalse(db.execute("SELECT 1 FROM mint_runs WHERE status='uncertain'").fetchone())
        actual = f.write('Works/after-invalid-target.md', 'Real content update')
        f.wait_for(lambda: any(r['locator'] == str(actual) for r in list_changes(f.data, 0, 500)['changes']), watcher)
        self.assertTrue(watcher.streams)


if __name__ == '__main__':
    unittest.main()
