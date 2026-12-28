"""Measure real terminal calls, including the installed staff/registry lookup."""
from pathlib import Path
import json
import os
import subprocess
import sys
import tempfile
import unittest

SCRIPTS = Path(__file__).resolve().parents[1] / 'Core/code/paoe/scripts'


class CommandBudget(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.install = self.root / 'profile.json'
        self.env = dict(os.environ, PAOS_INSTALLATION_FILE=str(self.install))
        self.call('install', 'workspace', self.root / 'workspace')
        project = self.root / 'project'
        project.mkdir()
        self.call('project', 'register', '3002', '--root', project, '--coordinator', 'S010')
        self.call('workstation', 'init', '3002', 'S010', '--prepare-project')
        self.call('task', 'new', 'S010', '--title', 'First', '--next', 'Read original')

    def call(self, *args, budget=None):
        command = [sys.executable, '-B', '-X', 'utf8']
        if budget is not None:
            command.extend(['-X', 'importtime'])
        proc = subprocess.run([*command, SCRIPTS / 'paos.py', '--json', *args],
                              cwd=self.root, env=self.env, capture_output=True, encoding='utf-8')
        self.assertEqual(proc.returncode, 0, proc.stderr)
        if budget is not None:
            modules = {line.rsplit('|', 1)[-1].strip() for line in proc.stderr.splitlines()
                       if line.startswith('import time:')}
            private = sorted(m for m in modules if m.startswith(('paos', 'runtime_', 'wakeup_native')))
            self.assertIn('paos_cli_parser', private)
            self.assertLessEqual(len(private), budget, private)
            self.assertFalse(any(m.startswith(('runtime_', 'paos_team_plan', 'paos_mail', 'paos_notice'))
                                 for m in private), private)
        return proc.stdout if '-h' in args else json.loads(proc.stdout)

    def test_help_resume_week_are_local_reads(self):
        self.assertIn('task', self.call('-h', budget=4))
        self.assertEqual(self.call('task', 'resume', 'S010', budget=12)['plan'], 'Read original')
        self.assertEqual(self.call('task', 'week', budget=12)['count'], 0)
        self.assertEqual(self.call('task', 'week', 'S010', budget=12)['count'], 0)

    def test_overdue_is_not_a_restart_request(self):
        from datetime import datetime, timedelta, timezone
        self.call('wake', 'bind', '3002', 'S010', '--driver', 'opencode', '--native-session-id', 'fixture')
        args = ('mint', 'presence', 'S010', '--session', 'fixture', '--turn-id', 'one')
        self.call(*args, '--state', 'active')
        status = ('mint', 'presence-status', 'S010')
        key = 'overdue_blocked_by_active'
        self.assertFalse(self.call(*status, '--reminders')[key])
        self.call('mint', 'arm', 'S010', '--task', 'T1', '--id', 'P1', '--source-ref', 'task:T1',
                  '--at', (datetime.now(timezone.utc) - timedelta(minutes=1)).isoformat())
        self.assertFalse(self.call(*status, '--reminders')[key])
        self.assertFalse(self.call(*status)[key])
        self.call('mint', 'earliest', 'S010', '--task', 'T1',
                  '--at', (datetime.now(timezone.utc) + timedelta(hours=1)).isoformat())
        self.assertFalse(self.call(*status)[key])
        self.call('mint', 'earliest-clear', 'S010', '--task', 'T1')
        self.assertFalse(self.call(*status)[key])
        todo = self.root / 'project/Workstations/S010/TODO.md'
        original = todo.read_bytes()
        todo.write_bytes(b'not a todo')
        state = self.call(*status)
        self.assertFalse(state[key])
        self.assertNotIn('overdue_error', state)
        self.assertEqual(state['presence']['state'], 'active')
        todo.write_bytes(original)
        self.call('mint', 'pause', 'S010', '--reason', 'Test')
        self.assertFalse(self.call(*status, '--reminders')[key])
        self.call('mint', 'resume', 'S010')
        self.call(*args, '--state', 'ended_error')
        self.assertFalse(self.call(*status, '--reminders')[key])
        self.assertEqual(self.call(*status)['presence']['state'], 'ended_error')
