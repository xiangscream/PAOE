"""Presence sequencing independent of native transport."""
import sys
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'code/paoe/scripts'))
from paos_presence import (acknowledge_reload, pending_reload, read, register_node, register_reload, report,
                           runnable_node, set_earliest, time_eligible)
from paos_todo import parse_todo, render_todo


class PresenceTests(unittest.TestCase):
    def test_native_error_does_not_grant_sleep_or_replace_a_later_turn(self):
        from paos_presence import report_native
        with tempfile.TemporaryDirectory() as directory:
            args = (Path(directory), 'S010', 'orig', 'orig')
            report_native(*args, 'active', 'a')
            failed = report_native(*args, 'ended_error', 'a')
            self.assertEqual(report_native(*args, 'ended_error', 'a'), failed)
            with self.assertRaises(ValueError):
                report_native(*args, 'sleeping', 'a')
            with self.assertRaises(ValueError):
                report(*args, 'sleeping', generation=failed['generation'])
            with self.assertRaises(ValueError):
                report(*args, 'ended_error', generation=failed['generation'])
            fresh = report_native(*args, 'active', 'b')
            with self.assertRaises(ValueError):
                report_native(*args, 'ended_error', 'a')
            self.assertEqual(read(*args[:3]), fresh)
            report_native(*args, 'sleeping', 'b')
            with self.assertRaises(ValueError):
                report_native(*args, 'ended_error', 'b')

    def test_native_turn_survives_manual_reporting_and_stale_end(self):
        from paos_presence import report_native
        with tempfile.TemporaryDirectory() as directory:
            args = (Path(directory), 'S010', 'session', 'session')
            first = report_native(*args, 'active', 'one')
            self.assertEqual(report_native(*args, 'active', 'one'), first)
            self.assertEqual(report(*args, 'active')['generation'], first['generation'])
            self.assertEqual(report(*args, 'sleeping', generation=first['generation'])['state'], 'active')
            second = report_native(*args, 'active', 'two')
            self.assertGreater(second['generation'], first['generation'])
            with self.assertRaises(ValueError):
                report_native(*args, 'sleeping', 'one')
            done = report_native(*args, 'sleeping', 'two')
            self.assertEqual(done['state'], 'sleeping')
            self.assertEqual(report_native(*args, 'active', 'two'), done)
            self.assertEqual(report_native(*args, 'sleeping', 'two'), done)
            self.assertGreater(report(*args, 'active')['generation'], second['generation'])

    def test_explicit_node_requires_existing_artifact_and_is_idempotent(self):
        with tempfile.TemporaryDirectory() as directory:
            data = Path(directory)
            doc = parse_todo(render_todo(home_kind='project_agent', home_id='S010', project_id='3002',
                objective='work', next_action='next', tasks=[dict(id='A', title='work', state='doing')]))
            turn = report(data, 'S010', 'session', 'session', 'active')
            report(data, 'S010', 'session', 'session', 'sleeping', generation=turn['generation'])
            now = datetime(2030, 1, 1, tzinfo=timezone.utc)
            original = runnable_node(data, 'S010', 'session', doc, now)
            artifact = data / 'result.md'
            with self.assertRaises(ValueError):
                register_node(data, 'S010', doc['tasks'][0], 'N1', artifact)
            artifact.write_text('actual result', encoding='utf-8')
            register_node(data, 'S010', doc['tasks'][0], 'N1', artifact)
            node = runnable_node(data, 'S010', 'session', doc, now)
            self.assertNotEqual(original, node)
            register_node(data, 'S010', doc['tasks'][0], 'N1', artifact)
            self.assertEqual(node, runnable_node(data, 'S010', 'session', doc, now))
            other = data / 'other.md'
            other.write_text('other', encoding='utf-8')
            with self.assertRaises(ValueError):
                register_node(data, 'S010', doc['tasks'][0], 'N1', other)

    def test_reload_registration_never_implies_read_and_reentry_is_stable(self):
        with tempfile.TemporaryDirectory() as directory:
            data = Path(directory)
            sources = ['ENTRY.md', 'TODO.md', 'result.md']
            self.assertEqual(register_reload(data, 'S010', 'session', 'R1', sources), 'pending')
            self.assertEqual(pending_reload(data, 'S010', 'session'), [{'id': 'R1', 'sources': sources}])
            self.assertEqual(pending_reload(data, 'S010', 'other'), [])
            with self.assertRaises(ValueError):
                acknowledge_reload(data, 'S010', 'session', 'R1', ['ENTRY.md'])
            self.assertEqual(acknowledge_reload(data, 'S010', 'session', 'R1', sources), 'read')
            self.assertEqual(pending_reload(data, 'S010', 'session'), [])
            self.assertEqual(register_reload(data, 'S010', 'session', 'R1', sources), 'read')
            with self.assertRaises(ValueError):
                register_reload(data, 'S010', 'session', 'R1', ['other'])

    def test_runnable_ignores_ordinary_save_and_honors_wait_and_gate(self):
        with tempfile.TemporaryDirectory() as directory:
            data = Path(directory)
            now = datetime(2030, 1, 1, 8, tzinfo=timezone.utc)
            doc = parse_todo(render_todo(home_kind='project_agent', home_id='S010', project_id='3002',
                objective='work', next_action='next', waiting='approval', context_refs=['task:A'],
                tasks=[dict(id='A', title='waiting', state='doing'),
                       dict(id='B', title='runnable', state='todo')]))
            first = report(data, 'S010', 'session', 'session', 'active')
            report(data, 'S010', 'session', 'session', 'sleeping', generation=first['generation'])
            self.assertEqual(runnable_node(data, 'S010', 'session', doc, now)['task_id'], 'B')
            node = runnable_node(data, 'S010', 'session', doc, now)
            doc['current']['next_action'] = 'different wording'
            self.assertEqual(runnable_node(data, 'S010', 'session', doc, now), node)
            set_earliest(data, 'S010', 'B', '2030-01-01T09:00:00+00:00')
            self.assertIsNone(runnable_node(data, 'S010', 'session', doc, now))
            self.assertEqual(runnable_node(data, 'S010', 'session', doc,
                datetime(2030, 1, 1, 9, tzinfo=timezone.utc))['task_id'], 'B')

    def test_earliest_time_is_explicit_and_timezone_aware(self):
        with tempfile.TemporaryDirectory() as directory:
            data = Path(directory)
            with self.assertRaises(ValueError):
                set_earliest(data, 'S010', 'T1', '2030-01-01T09:00:00')
            set_earliest(data, 'S010', 'T1', '2030-01-01T09:00:00+00:00')
            self.assertFalse(time_eligible(data, 'S010', 'T1', datetime(2030, 1, 1, 8, tzinfo=timezone.utc)))
            self.assertTrue(time_eligible(data, 'S010', 'T1', datetime(2030, 1, 1, 9, tzinfo=timezone.utc)))
            self.assertTrue(time_eligible(data, 'S010', 'T2', datetime(2030, 1, 1, 8, tzinfo=timezone.utc)))

    def test_late_sleep_does_not_replace_new_turn(self):
        with tempfile.TemporaryDirectory() as directory:
            data = Path(directory)
            first = report(data, 'S010', 'session', 'session', 'active')
            second = report(data, 'S010', 'session', 'session', 'active')
            with self.assertRaises(ValueError):
                report(data, 'S010', 'session', 'session', 'sleeping', generation=first['generation'])
            self.assertEqual(read(data, 'S010', 'session'), second)
            self.assertEqual(report(data, 'S010', 'session', 'session', 'sleeping',
                                    generation=second['generation'])['state'], 'sleeping')

    def test_rebinding_never_adopts_old_presence(self):
        with tempfile.TemporaryDirectory() as directory:
            data = Path(directory)
            report(data, 'S010', 'old', 'old', 'active')
            self.assertIsNone(read(data, 'S010', 'new'))
            with self.assertRaises(ValueError):
                report(data, 'S010', 'new', 'old', 'sleeping', generation=1)
            report(data, 'S010', 'new', 'new', 'active')
            back = report(data, 'S010', 'old', 'old', 'active')
            with self.assertRaises(ValueError):
                report(data, 'S010', 'old', 'old', 'sleeping', generation=1)
            self.assertEqual(back['generation'], 3)


if __name__ == '__main__':
    unittest.main()
