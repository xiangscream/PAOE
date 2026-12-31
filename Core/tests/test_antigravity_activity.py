"""Exercise Antigravity callbacks on generated, body-free SQLite fixtures."""
import json
from pathlib import Path
import sqlite3
import unittest
from unittest.mock import patch

import test_codex_context_hook as fixture
import paos_activity as activity
from paos_antigravity_steps import read_tail, Unknown
from paos_native_presence_hook import observe
from paos_presence import read

SESSION = '00000000-1111-2222-3333-444444444444'
RUN = b'aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee'
OTHER = b'ffffffff-bbbb-cccc-dddd-eeeeeeeeeeee'


def field(number, value):
    def varint(n):
        return bytes([n]) if n < 128 else bytes([128 | (n & 127)]) + varint(n >> 7)
    if isinstance(value, int):
        return varint(number << 3) + varint(value)
    return varint((number << 3) + 2) + varint(len(value)) + value


class Admission(unittest.TestCase):
    def setUp(self):
        f = self.f = fixture.CodexContextHookTests()
        f.setUp()
        self.addCleanup(f.doCleanups)
        self.enterContext(patch.object(Path, 'home', return_value=f.root))
        self.host = f.root/'.gemini/antigravity/conversations'/(SESSION+'.db')
        self.host.parent.mkdir(parents=True)
        self.target = dict(project_id='3002', runtime='antigravity', session_id=SESSION,
                           stop_file=str(f.stop))
        f.contact.write_text(json.dumps({'S010': self.target}))
        self.team = f.project/'TEAM.md'
        self.team.write_text('## 当前成员\n### S010\n- Harness：Antigravity App。\n- 成员状态：在队。\n',
                             encoding='utf-8')
        self.log, _ = activity.paths(self.target, 'S010', f.data)
        self.cursor = self.log.with_name('input-cursor.json')
        self.db = sqlite3.connect(self.host, isolation_level=None)
        self.addCleanup(self.db.close)
        self.db.executescript("""
            PRAGMA user_version=1;
            CREATE TABLE trajectory_meta (trajectory_id TEXT,cascade_id TEXT);
            CREATE TABLE steps(idx INTEGER PRIMARY KEY,step_type INTEGER,status INTEGER,
                               step_format INTEGER,metadata BLOB);
        """)
        self.db.execute("INSERT INTO trajectory_meta VALUES('t',?)", (SESSION,))
        self.hook('Stop', fullyIdle=True)

    def add(self, kind=14, source=4, run=RUN, state=3, mid=b'a'*32, origin=b't'):
        idx = self.db.execute("SELECT count(*) FROM steps").fetchone()[0]
        link = field(1, origin) + field(2, idx) + field(4, SESSION.encode())
        states = (8, state) if kind == 15 else (state,)
        changes = b''.join(field(1,field(1,v)) for v in states)
        data = (field(3,source)+field(12,run)+field(20,link)+field(26,changes)+field(35,mid)
                +field(31,b'ignored metadata')+field(40,b'z'*141))
        self.db.execute("INSERT INTO steps VALUES(?,?,?,0,?)", (idx, kind, state, data))

    def model(self, run=RUN, state=3):
        self.add(15, 2, run, state, mid=b'model')

    def hook(self, name, *, enabled=True, **extra):
        event = dict(hookEventName=name, invocationNum=0, conversationId=SESSION,
                     lastUserInput='never persist this test prompt')
        return observe(dict(event, **extra),self.f.install,'antigravity',confirm_input=enabled)

    def pre(self):
        return self.hook('PreInvocation')

    def post(self):
        return self.hook('PostInvocation')

    def count(self):
        return len(self.log.read_text().splitlines()) if self.log.exists() else 0

    def test_duplicate_pre_and_post_preserve_one_confirmed_input(self):
        self.add()
        self.assertEqual(self.pre(), 'S010')
        self.pre()
        self.assertEqual(self.count(),0)
        self.model()
        before = read(self.f.data, 'S010', SESSION)
        self.assertIsNone(self.post())
        self.post()
        self.assertEqual(self.count(),1)
        self.assertEqual(before, read(self.f.data, 'S010', SESSION))
        line = json.loads(self.log.read_bytes())
        self.assertEqual(set(line), {'at','action','binding','turn'})
        self.assertEqual(line['action'],'work_input')
        self.assertEqual(activity.latest('S010',self.target,self.f.project,self.f.data),
                         dict(at=line['at'],task=None))
        self.assertIsNone(activity.latest('S010',self.target,self.f.project,self.f.data,for_write=True))
        for private in (SESSION, RUN.decode(), 'a'*32, 'ignored metadata', 'test prompt'):
            self.assertNotIn(private,self.log.read_text()+self.cursor.read_text())

    def test_post_late_one_tool_step(self):
        self.add()
        self.pre()
        self.model()
        self.add(132,2)
        self.post()
        self.assertEqual(self.count(),1)

    def test_post_after_another_user_does_not_mark_old_work_as_new(self):
        self.add()
        self.pre()
        self.model()
        self.add(run=OTHER,mid=b'b'*32)
        self.post()
        self.assertEqual(self.count(),0)

    def test_wrong_execution_error_cannot_bridge_two_generations(self):
        self.add()
        self.pre()
        self.add(17,5,run=OTHER)
        self.model()
        self.post()
        self.assertEqual(self.count(),0)

    def test_sdk_prelude_then_first_response(self):
        self.add()
        self.pre()
        self.add(101,6,mid=b'sdk')
        self.model()
        self.post()
        self.assertEqual(self.count(),1)

    def test_automatic_network_retry_errors_then_response(self):
        self.add()
        self.pre()
        for _ in range(3):
            self.add(17,5,mid=b'error')
        self.model()
        self.post()
        self.assertEqual(self.count(),1)

    def test_terminal_error_or_cancel_never_consumes_future_reply(self):
        self.add()
        self.pre()
        self.add(17,5)
        self.hook('Stop',fullyIdle=True)
        self.post()
        self.model()
        self.post()
        self.assertEqual(self.count(),0)
        self.add(run=OTHER,mid=b'b'*32)
        self.pre()
        self.model(run=OTHER,state=6)
        self.post()
        self.assertEqual(self.count(),0)

    def test_sdk_user_and_busy_sidecar_are_not_explicit_inputs(self):
        self.add()
        self.pre()
        self.model()
        self.post()
        for kind,source in [(14,6),(101,5)]:
            self.add(kind,source,mid=b'b'*32)
            self.pre()
            self.model()
            self.post()
        self.assertEqual(self.count(),1)

    def test_changed_run_or_intervening_user_blocks_confirmation(self):
        self.add()
        self.pre()
        self.model(run=OTHER)
        self.post()
        self.assertEqual(self.count(),0)
        fresh=b'99999999-1111-2222-3333-444444444444'
        self.add(run=fresh,mid=b'b'*32)
        self.pre()
        self.add(run=fresh,mid=b'c'*32)
        self.model(run=fresh)
        self.post()
        self.assertEqual(self.count(),0)

    def test_missing_baseline_and_changed_trajectory(self):
        self.cursor.unlink()
        self.add()
        self.pre()
        self.model()
        self.post()
        self.assertEqual(self.count(),0)
        self.add(run=OTHER,mid=b'b'*32)
        self.pre()
        self.db.execute("UPDATE trajectory_meta SET trajectory_id='new'")
        self.model(run=OTHER)
        self.post()
        self.assertEqual(self.count(),0)

    def test_stopped_rebound_inactive_or_unselected(self):
        self.add()
        self.pre()
        self.model()
        self.f.stop.touch()
        self.post()
        self.f.stop.unlink()
        self.hook('PostInvocation', enabled=False)
        self.hook('PostInvocation', conversationId='wrong')
        self.hook('PostInvocation', invocationNum=1)
        self.f.contact.write_text(json.dumps({'S010':self.target,'S011':self.target}))
        self.post()
        self.f.contact.write_text(json.dumps({'S010':self.target}))
        self.team.write_text('## 已交接成员\n### S010\n- Harness：Antigravity App。\n',encoding='utf8')
        self.post()
        self.assertEqual(self.count(),0)

    def test_drift_and_lock_drop_pending_without_poisoning_presence(self):
        self.add()
        self.pre()
        self.db.execute("BEGIN EXCLUSIVE")
        with self.assertRaisesRegex(Unknown,'db_locked'):
            read_tail(SESSION)
        self.post()
        self.assertFalse(self.cursor.exists())
        self.db.execute("ROLLBACK")
        self.model()
        self.post()
        self.assertEqual(self.count(),0)
        self.db.execute("ALTER TABLE steps RENAME COLUMN metadata TO renamed")
        with self.assertRaisesRegex(Unknown,'schema'):
            read_tail(SESSION)
        self.assertEqual(self.pre(),'S010')
        self.assertFalse(self.cursor.exists())

    def test_input_replay_in_new_execution_not_written(self):
        self.add()
        self.pre()
        self.model()
        self.post()
        self.add(run=OTHER)
        self.pre()
        self.model(run=OTHER)
        self.post()
        self.assertEqual(self.count(),1)

    def test_truncated_metadata_is_unknown(self):
        self.add()
        self.db.execute("UPDATE steps SET metadata=x'1208'")
        with self.assertRaisesRegex(Unknown,'truncated_metadata'):
            read_tail(SESSION)

    def test_history_fork_has_foreign_origin(self):
        self.add(origin=b"parent")
        self.pre()
        self.model()
        self.post()
        self.assertEqual(self.count(),0)
