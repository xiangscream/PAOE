"""File-scoped retry on temporary originals with no real delivery."""
import ctypes
import errno
import os
import unittest
from unittest.mock import Mock, patch

import test_rules_sync as fixtures
from paos_content import list_changes, original_version
from paos_content_watch import ContentWatcher, ContentScope
from paos_content_watch_win32 import api
from paos_mint import MintRunner, arrange
from paos_rules_sync import RulesSync
from paos_todo import render_todo


class BusyOriginalTests(unittest.TestCase):
    def setUp(self):
        f = self.f = fixtures.RulesSyncTests()
        f.setUp()
        self.addCleanup(f.doCleanups)
        self.root = f.projects['3002']
        self.file = self.root / 'locked.zip'
        self.file.write_bytes(b'zip')
        self.watcher = ContentWatcher(ContentScope(f.installation), emit=f.events.append,
                                      settle_seconds=0)

    @unittest.skipUnless(os.name == 'nt', 'Exclusive Windows file handle')
    def test_start(self):
        self.exercise_lock(True)

    @unittest.skipUnless(os.name == 'nt', 'Exclusive Windows file handle')
    def test_increment(self):
        self.exercise_lock(False)

    def exercise_lock(self, startup):
        w, f = self.watcher, self.f
        wake = Mock(return_value={'accepted': True})
        home = self.root / 'Workstations/S034'
        home.mkdir(parents=True)
        (home / 'ENTRY.md').write_text('Entry')
        ref = dict(home_kind='project_agent', home_id='S034', project_id='3002',
                   project_root=str(self.root), home_path=str(home))
        (home / 'TODO.md').write_text(render_todo(home_kind='project_agent', home_id='S034',
            project_id='3002', objective='check', next_action='read',
            tasks=[dict(id='RUN', title='Run', state='doing')]), encoding='utf8')
        w.mint = MintRunner(f.installation, wake=wake)
        w.rules = RulesSync(f.installation)
        self.addCleanup(w.close)
        if not startup:
            w.start()
        self.file.write_bytes(b'final')
        expected = original_version(self.file)
        def recorded():
            return [r for r in list_changes(f.data, 0, 500)['changes'] if r['version'] == expected]
        kernel = api()
        handle = kernel.CreateFileW(str(self.file), 0x80000000, 0, None, 3, 0, None)
        self.assertNotEqual(handle, ctypes.c_void_p(-1).value)
        try:
            with self.assertRaises(PermissionError) as err:
                self.file.open('rb')
            self.assertEqual(err.exception.errno, errno.EACCES)
            if startup:
                w.start()
            other = self.root / 'other.md'
            other.write_text('other')
            f.template('AGENTS.md', 'updated')
            arrange(ref, 'RUN', ident='due', at='2020-01-01T00:00:00Z', source='other.md')
            def continued():
                w.step()
                return (self.file in w.pending and wake.called and
                        f.row('3002', 'AGENTS.md', 'updated') and
                        any(r['locator'] == str(other) for r in list_changes(f.data, 0, 500)['changes']))
            f.wait_for(continued)
            self.assertFalse(recorded())
        finally:
            kernel.CloseHandle(handle)
        def recovered():
            w.step()
            return recorded()
        f.wait_for(recovered)
        self.assertEqual(len(recorded()), 1)
        self.assertNotIn(self.file, w.pending)
        wake.assert_called_once()

    def test_persistent_denial_is_visible_and_bounded(self):
        w = self.watcher
        with patch('paos_content_watch.time.monotonic') as clock, patch(
                'paos_content_watch.snapshot_original', side_effect=PermissionError(errno.EACCES, 'denied')) as read:
            for tick in range(601):
                clock.return_value = tick / 10
                w.reconcile([self.file])
                w.step()
            self.assertLessEqual(read.call_count, 8)
            self.assertGreater(read.call_count, 2)
            self.assertGreater(w.pending[self.file], 60)
            self.assertEqual(self.f.events[0]['path'], str(self.file))
            self.assertEqual(self.f.events[0]['errno'], errno.EACCES)
            self.assertLessEqual(len(self.f.events), read.call_count)

    def test_metadata_failure_is_per_file_on_scan_and_event(self):
        from pathlib import Path
        w = self.watcher
        good = self.root / 'B.md'
        good.write_text('readable')
        stream = Mock()
        stream.poll.return_value = [self.file, good]
        w.streams[self.root] = stream
        w.identities[self.root] = self.root.stat().st_ino
        def recorded():
            return [r['locator'] for r in list_changes(self.f.data, 0, 500)['changes']]
        for method, mode in [('lstat', 'event'), ('lstat', 'scan'), ('stat', 'increment')]:
            if mode != 'event':
                self.file = self.root / (mode + '.webp')
                self.file.write_bytes(b'new')
            original = getattr(Path, method)
            def denied(path, *args, **kwargs):
                if path == self.file:
                    raise PermissionError(errno.EACCES, 'metadata denied', str(path))
                return original(path, *args, **kwargs)
            with patch.object(Path, method, denied):
                if mode == 'event':
                    w.step()
                    self.assertIn(self.root, w.streams)
                    stream.poll.return_value = []
                else:
                    w.reconcile([self.root] if mode == 'scan' else [self.file, good])
                self.assertIn(str(good), recorded())
                self.assertNotIn(str(self.file), recorded())
                self.assertIn(self.file, w.pending)
                self.assertNotIn(self.root, w.retry_at)
            w.pending[self.file] = 0
            w.step()
            self.assertNotIn(self.file, w.pending)
            self.assertEqual(recorded().count(str(self.file)), 1)

    def test_unrelated_errors_propagate(self):
        with patch('paos_content_watch.snapshot_original', side_effect=OSError(errno.EIO, 'disk')):
            with self.assertRaisesRegex(OSError, 'disk'):
                self.watcher.reconcile([self.file])
        with patch('paos_content_watch.changes_db', side_effect=PermissionError('database')):
            with self.assertRaisesRegex(PermissionError, 'database'):
                self.watcher.reconcile([self.file])
