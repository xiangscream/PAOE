"""Independent processes edit the same registered document. No live Home or UI."""
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

CORE = Path(__file__).resolve().parents[1] / 'Core'
SCRIPTS = CORE / 'code/paoe/scripts'
sys.path[:0] = [str(SCRIPTS), str(CORE / 'tests/system-board'), str(CORE / 'obsidian/system-board')]
from vault_fixture import fixture
from paos_data_paths import contact_store_path
from paos_presence import report_native
from paos_todo_format import TodoProblem
from paos_work_guard import before_write, check, save, snapshot
from reader import Reader


class WorkEdit(unittest.TestCase):
    def setUp(self):
        env = patch.dict(os.environ)
        env.start()
        self.addCleanup(env.stop)
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = fixture(Path(tmp.name))
        self.install = self.root / '.paos/installation.json'
        self.file = self.root / '项目 2101/Works/topic.md'
        self.args = self.install, '2101', 'Works/topic.md'
        self.base = snapshot(self.file)['sha256']

    def test_competing_processes_only_one_can_replace(self):
        commands = [sys.executable, '-B', '-X', 'utf8', SCRIPTS / 'paos.py',
                    '--installation-file', self.install, '--json', 'work']
        check_run = subprocess.run([*commands, 'check', *self.args[1:]], capture_output=True, check=True)
        self.assertEqual(json.loads(check_run.stdout)['sha256'], self.base)
        procs = [subprocess.Popen([*commands, 'save', *self.args[1:], '--content', '-',
                                   '--base-sha256', self.base], stdin=subprocess.PIPE,
                                  stdout=subprocess.PIPE, stderr=subprocess.PIPE) for _ in range(4)]
        drafts = [f'第 {i} 份{os.linesep}' + str(i) * 30000 for i in range(len(procs))]
        for p, body in zip(procs, drafts):
            p.stdin.write(body.encode())
            p.stdin.close()
            p.stdin = None
        results = []
        for p in procs:
            out, err = p.communicate(timeout=25)
            self.assertTrue(out, err)
            results.append(json.loads(out))
        self.assertEqual(sorted(p.returncode for p in procs), [0, 1, 1, 1])
        winner, = [i for i, row in enumerate(results) if row['ok']]
        self.assertEqual(self.file.read_bytes(), drafts[winner].encode())
        for row in results:
            if not row['ok']:
                self.assertEqual(row['error'], 'conflict')
                self.assertEqual(row['current_text'], drafts[winner])
                self.assertEqual(row['current_sha256'], results[winner]['sha256'])
        self.assertFalse(list(self.file.parent.glob('.paoe-*')))

    def test_prewrite_does_not_guess_or_block_append(self):
        store = contact_store_path(self.install)
        store.parent.mkdir(exist_ok=True, parents=True)
        store.write_text(json.dumps({'S901': dict(runtime='codex', session_id='first')}))
        report_native(self.root / 'data', 'S901', 'first', 'first', 'active', 'one')
        view = Reader(self.install, readonly=True)
        view.snapshot()
        preview = view.preview(dict(pid='2101', ref='Works/topic.md'))
        self.assertEqual(preview['sha256'], self.base)
        self.assertEqual(preview['mtime_ns'], self.file.stat().st_mtime_ns)
        self.assertEqual(preview['active_collaborators'], ['S901'])
        self.assertTrue(check(*self.args, owner='S901')['ok'])
        req = dict(path=str(self.file), operation='overwrite')
        self.assertEqual(before_write(self.install, req)['error'], 'active_collaborators')
        relative = dict(cwd=str(self.file.parents[1]), tool_input=dict(file_path='Works/topic.md'))
        self.assertEqual(before_write(self.install, relative)['error'], 'active_collaborators')
        probe = subprocess.run([sys.executable, '-B', '-X', 'utf8', SCRIPTS / 'paos_work_guard.py',
                                '--installation-file', self.install], input=json.dumps(relative).encode(),
                               capture_output=True)
        self.assertEqual((probe.returncode, json.loads(probe.stdout)['decision']), (2, 'block'))
        self.assertTrue(before_write(self.install, dict(req, operation='append'))['ok'])
        self.assertTrue(before_write(self.install, dict(req, base_sha256=self.base))['ok'])
        from paos_note import append
        append(self.file, '追加保留')
        self.assertEqual(before_write(self.install, dict(req, base_sha256=self.base))['error'], 'conflict')
        self.assertEqual(save(*self.args, 'stale', self.base)['error'], 'conflict')
        self.assertIn('追加保留', self.file.read_text('utf8'))
        report_native(self.root / 'data', 'S901', 'first', 'first', 'ended_error', 'one')
        self.assertTrue(before_write(self.install, req)['ok'])

    def test_signature_newlines_and_failure_cleanup(self):
        self.file.write_bytes(b'\xef\xbb\xbfabc\r\n')
        original = snapshot(self.file)
        with patch('paos_work_guard.os.replace', side_effect=PermissionError('busy')):
            with self.assertRaises(PermissionError):
                save(*self.args, 'other', original['sha256'])
        self.assertEqual(snapshot(self.file), original)
        self.assertFalse(list(self.file.parent.glob('.paoe-*')))
        changed = save(*self.args, '新稿\n', original['sha256'])
        self.assertEqual(self.file.read_bytes(), '新稿\r\n'.encode('utf-8-sig'))
        self.assertEqual(changed['sha256'], hashlib.sha256(self.file.read_bytes()).hexdigest())

    def test_never_creates_or_writes_outside_works(self):
        for ref in ['Works/../TEAM.md', 'Works/%2e%2e/TEAM.md', 'Works/.private.md', 'Works/shot.png',
                    'Works/topic.md:stream.txt', 'missing.md', 'Works/missing.md', 'https://example.org/']:
            with self.subTest(ref=ref), self.assertRaises((TodoProblem, ValueError, FileNotFoundError)):
                save(self.install, '2101', ref, 'wrong', self.base)
        self.assertFalse((self.file.parent/'missing.md').exists())
        self.assertEqual(snapshot(self.file)['sha256'], self.base)
