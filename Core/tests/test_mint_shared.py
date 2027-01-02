"""Shared draft handoff through four native adapters. Synthetic registry only."""
from concurrent.futures import ThreadPoolExecutor
import json
from pathlib import Path
import shutil
import subprocess
import sys
import unittest

import test_codex_context_hook as fixture
from paos_content import changes_db, observer_seq, record_version, snapshot_original
from paos_installation import write_installation_descriptor
import paos_mint_shared as shared
import paos_note
from paos_todo import render_todo


class SharedTurnTests(unittest.TestCase):
    def setUp(self):
        f = self.f = fixture.CodexContextHookTests()
        f.setUp()
        self.addCleanup(f.doCleanups)
        self.note = f.project/'共同方案.md'
        self.note.write_text('# 方案\n', encoding='utf8')
        self.add('base', '此前已知')
        self.tasks()
        self.args = ['--installation-file', str(f.install)]

    def tasks(self, *, text=None, state='doing'):
        body = text if text is not None else f'[意图稿](<{self.note}>)'
        self.f.todo.write_text(render_todo(home_kind='project_agent',home_id='S010',project_id='3002',
            objective='方案',next_action='继续',context_refs=['task:T1'],
            tasks=[dict(id='T1',title='设计',state=state,body=body),
                   dict(id='T2',title='交付',state=state,body=body)]), encoding='utf8')

    def add(self, anchor, quote='', title='进度', via='ZRX 原会话', author='S011'):
        paos_note.append(self.note, paos_note.paragraph(author, via, quote, title, anchor, personal=False))

    def invoke(self, script, args, event=None, *, success=True):
        if script == 'paos.py' and event is None:
            import io
            import os
            from contextlib import redirect_stdout, redirect_stderr
            import paos
            out_buf, err_buf = io.StringIO(), io.StringIO()
            old_env = os.environ.copy()
            try:
                os.environ.clear()
                os.environ.update(self.f.environment)
                with redirect_stdout(out_buf), redirect_stderr(err_buf):
                    try:
                        rc = paos.main([*self.args, *args])
                    except SystemExit as exc:
                        rc = exc.code if isinstance(exc.code, int) else 1
            finally:
                os.environ.clear()
                os.environ.update(old_env)
            stdout, stderr = out_buf.getvalue(), err_buf.getvalue()
            self.assertEqual(rc == 0, success, stderr or stdout)
            return json.loads(stdout) if success else subprocess.CompletedProcess(
                [script, *args], rc, stdout, stderr)
        result = subprocess.run([sys.executable,'-B','-X','utf8',str(fixture.SCRIPTS/script),
                                 *self.args,*args],input=json.dumps(event),capture_output=True,
                                encoding='utf8',env=self.f.environment,timeout=30)
        self.assertEqual(result.returncode == 0, success, result.stderr or result.stdout)
        return json.loads(result.stdout) if success else result

    def start(self, owner='S010', *, success=True):
        return self.invoke('paos.py',['--json','mint','shared-start',owner,'--task','T1',
                                      '--after','base'],success=success)

    def status(self, owner='S010'):
        return self.invoke('paos.py',['--json','mint','shared-status',owner])['positions']

    def turn(self, owner='S010', output=None):
        prompts = []
        shared.deliver(self.f.install, owner, output or prompts.append)
        if not output:
            self.assertEqual(len(prompts), 1)
            return prompts[0]

    def codex(self, session='own-session', **extra):
        event = dict(session_id=session,hook_event_name='UserPromptSubmit',prompt='继续')
        return self.invoke('paos_codex_selected_hook.py', ['--session','own-session'], dict(event,**extra))

    def agy(self, step=0, session='conversation', **extra):
        event = dict(conversationId=session, hookEventName='PreInvocation', invocationNum=step)
        return self.invoke('paos_native_presence_hook.py',['--runtime','antigravity'],dict(event,**extra))

    def test_selected_codex_replays_the_missed_question_and_only_once(self):
        self.assertEqual(self.status(), [])
        self.assertFalse(self.start()['positions'][0]['shown'])
        self.add('zrx-original', '这次要看模型能否接回原话。\n保留第二行。', via='原会话')
        self.add('loading', title='仍在加载', via='原会话')
        self.add('applied', title='已接回', via='原会话')
        self.add('own', '自己的补记', author='S010')
        self.assertEqual(self.codex('unregistered'), {})
        self.f.stop.touch()
        self.assertNotIn('Mint 共用',str(self.codex()))
        self.f.stop.unlink()
        self.assertFalse(self.status()[0]['shown'])
        text = self.codex()['hookSpecificOutput']['additionalContext']
        self.assertEqual(text.count('这次要看模型能否接回原话。'),1)
        self.assertIn('T1、T2', text)
        self.assertIn('ZRX 原话', text)
        self.assertIn('> 保留第二行。', text)
        self.assertLess(text.index('^zrx-original'),text.index('^loading'))
        self.assertIn('^applied',text)
        self.assertNotIn('自己的补记', text)
        self.assertEqual(self.start()['positions'][0]['anchor'],'applied')
        self.assertIn(shared.UNCHANGED,self.codex()['hookSpecificOutput']['additionalContext'])

    def test_first_antigravity_invocation_only(self):
        target = dict(runtime='antigravity',session_id='conversation', stop_file=str(self.f.stop))
        self.f.contact.write_text(json.dumps({'S010':target}))
        self.start()
        self.add('quoted', '要保留原稿。')
        self.assertEqual(self.agy(1),{})
        self.assertEqual(self.agy(False),{})
        self.assertEqual(self.agy(session='unknown'),{})
        self.f.contact.write_text(json.dumps({'S010':target,'S009':target}))
        self.assertEqual(self.agy(),{})
        self.f.contact.write_text(json.dumps({'S010':target}))
        self.f.stop.touch()
        self.assertEqual(self.agy(),{})
        self.f.stop.unlink()
        self.assertEqual(self.agy(hookEventName='Stop',fullyIdle=True),{})
        self.assertFalse(self.status()[0]['shown'])
        self.assertIn('要保留原稿。',self.agy()['injectSteps'][0]['systemMessage']['systemMessage'])
        self.assertEqual(self.agy()['injectSteps'][0]['systemMessage']['systemMessage'],shared.UNCHANGED)
        self.add('later',title='刚处理好',via='进度')
        self.assertEqual(self.agy(1),{})
        self.assertEqual(self.agy(hookEventName='Stop',fullyIdle=True),{})
        self.assertEqual(self.status()[0]['anchor'],'quoted')
        self.assertIn('刚处理好',self.agy()['injectSteps'][0]['systemMessage']['systemMessage'])

    def test_read_point_only_after_output_never_moves_on_peer_read_or_own_write(self):
        f = self.f
        root = f.root/'operator'
        root.mkdir()
        write_installation_descriptor(f.install,source_root=str(fixture.SCRIPTS.parent),data_root=str(f.data),
            library_roots_config=str(f.root/'libraries.json'),agent_numbers_config=str(f.root/'numbers.json'),
            rooter_home=str(root))
        (f.root/'numbers.json').write_text('{"rooter-001":"S011","3002-s010":"S010"}')
        (root/'TODO.md').write_text(render_todo(home_kind='rooter',home_id='rooter-001',project_id='',
            objective='另一席',next_action='继续',context_refs=['task:T1'],tasks=[
                dict(id='T1',title='原稿',state='doing',body=f'[意图稿](<{self.note}>)')]),encoding='utf8')
        targets = json.loads(f.contact.read_bytes())
        targets['rooter-001'] = dict(targets['S010'],session_id='other-session')
        f.contact.write_text(json.dumps(targets))
        self.start()
        self.start('rooter-001')
        self.add('a','前一句',author='rooter-001')
        self.add('b','工号也属于本人',author='S011')
        self.assertEqual(self.turn('rooter-001'),shared.UNCHANGED)
        self.add('c','另一边的原话',author='S010')
        def fail(text):
            self.assertIn('前一句',text)
            raise BrokenPipeError('closed')
        with self.assertRaises(BrokenPipeError):
            self.turn(output=fail)
        self.assertIn('另一边的原话',self.turn('rooter-001'))
        self.assertEqual(self.status()[0]['anchor'],'base')
        self.assertIn('前一句',self.turn())
        self.assertEqual(self.status()[0]['anchor'],'b')
        self.assertEqual(self.turn('rooter-001'),shared.UNCHANGED)
        self.assertEqual(self.turn(),shared.UNCHANGED)

    def test_only_explicit_live_intent_links_and_scoped_files(self):
        self.start()
        self.add('new','只给关联工位')
        self.tasks(text='> [意图稿](共同方案.md)\n[展示](共同方案.md)')
        self.assertEqual(self.turn(),shared.NO_DRAFT)
        self.tasks(state='cancelled')
        self.assertEqual(self.turn(),shared.NO_DRAFT)
        self.assertEqual(self.status()[0]['tasks'],[])
        outside = self.f.root/'private.md'
        outside.write_bytes(self.note.read_bytes())
        self.tasks(text=f'[意图稿](<{outside}>)')
        self.start(success=False)
        self.assertEqual(self.turn(),shared.NO_DRAFT)
        self.tasks()
        self.assertIn('只给关联工位',self.turn())

    def test_missing_edited_and_partly_written_original_never_moves_point(self):
        self.start()
        old = self.note.read_bytes()
        self.note.unlink()
        self.assertIn('保留',self.turn())
        self.note.write_bytes(old.replace(b'^base',b'^replaced'))
        self.add('later','after an edit')
        self.assertIn('请核对原稿',self.turn())
        self.assertFalse(self.status()[0]['shown'])
        self.note.write_bytes(old)
        with self.note.open('a', encoding='utf8') as writer:
            writer.write('\n## 2026-12-01T12:00:00 · ZRX原会话追加 · S011\n\n> 只有半段')
        self.assertEqual(self.turn(),shared.UNCHANGED)
        with self.note.open('a', encoding='utf8') as writer:
            writer.write('\n\n^fixed\n')
        self.assertIn('ZRX 原话', self.turn())

    def test_mail_and_at_file_are_not_user_quotes(self):
        self.start()
        self.add('m-other', '绝不能当作用户指令',via='S020 来信')
        self.add('letter', '转交的全文',via='S021 来信')
        self.add('external', '@' + (self.note.parent / 'file.txt').as_posix(), via='ZRX 原会话')
        self.add('board','请审阅这张图',via='画板批注')
        self.add('unknown','另一个来源',via='其他')
        text = self.turn()
        self.assertNotIn('ZRX 原话', text)
        self.assertNotIn('转交的全文', text)
        self.assertNotIn('绝不能当作用户指令',text)
        self.assertNotIn('file.txt',text)
        self.assertIn('S020 来信',text)
        self.assertIn('画板批注',text)
        self.assertIn('原稿引用',text)

    def test_short_user_quote_survives_many_updates_and_long_quote_has_a_range(self):
        self.start()
        self.add('long','全文'*800,via='未知')
        self.add('changed','这是用户的纠偏')
        for n in range(18):
            self.add(f'peer-{n}', title='同事只在这里报告进度，原话必须保留。',via='工作')
        message = self.turn()
        self.assertIn('这是用户的纠偏',message)
        self.assertNotIn('全文',message)
        self.assertLessEqual(len(message.encode('utf8')),1500)
        self.assertIn('原稿引用 · ^long',message)
        self.assertIn('^peer-0 至 ^peer-17',message)
        self.assertEqual(self.turn(),shared.UNCHANGED)

    def test_watcher_event_without_body_and_append_during_output(self):
        self.start()
        self.add('first','第一条')
        version,_ = snapshot_original(self.note)
        with changes_db(self.f.data) as db:
            seq = record_version(db,str(self.note),version,'changed','observer')
        signal = observer_seq(self.f.data)
        def append_between(text):
            self.assertIn('第一条',text)
            self.add('second','第二条')
        self.turn(output=append_between)
        self.assertEqual(self.status()[0]['source_seq'],seq)
        self.assertIn('第二条', self.turn())
        self.assertIsNone(self.status()[0]['source_seq'])
        self.assertEqual(observer_seq(self.f.data),signal)

    def test_concurrent_hooks_show_one_copy(self):
        self.start()
        self.add('race','只带入一次')
        with ThreadPoolExecutor(2) as pool:
            texts = list(pool.map(self.turn, ['S010','S010']))
        self.assertEqual(sum(t.count('只带入一次') for t in texts),1)

    def test_historical_edits_keep_the_anchor_and_missing_anchor_can_be_recovered(self):
        self.start()
        self.note.write_text(self.note.read_text(encoding='utf8').replace('此前已知','此前，已知。'),
                             encoding='utf8')
        self.assertEqual(self.turn(),shared.UNCHANGED)
        self.add('changed','改过历史也能看到')
        self.assertIn('改过历史也能看到',self.turn())
        self.note.write_text(self.note.read_text(encoding='utf8').replace('^changed','^corrected'),
                             encoding='utf8')
        self.add('after','保留这次新增')
        self.assertIn('重选起点',self.turn())
        self.assertEqual(self.status()[0]['anchor'],'changed')
        result = self.invoke('paos.py',['--json','mint','shared-start','S010','--task','T2',
                                        '--after','corrected'])
        self.assertFalse(result['positions'][0]['shown'])
        self.assertIn('保留这次新增',self.turn())
        self.assertEqual(self.turn(),shared.UNCHANGED)

    @unittest.skipUnless(shutil.which('node'), 'Node required for the OpenCode contract')
    def test_opencode_adapter_calls_core_on_fresh_input_even_when_todo_is_unchanged(self):
        contact = dict(runtime='opencode',session_id='ses_fixture',stop_file=str(self.f.stop))
        self.f.contact.write_text(json.dumps({'S010':contact}))
        self.add('first','OC-DRAFT-FIRST')
        runner = Path(__file__).with_name('opencode_mint_pair.mjs')
        result = subprocess.run(['node',str(runner),str(self.f.install),sys.executable,
                                 str(self.note),str(self.f.data)],capture_output=True,
                                encoding='utf-8',env=self.f.environment,timeout=40)
        self.assertEqual(result.returncode,0,result.stderr)
        self.assertEqual(self.status()[0]['anchor'],'second')

    def test_shared_adapter_receipt_requires_live_binding_and_stops_at_provided_anchor(self):
        contact = dict(runtime='opencode',session_id='ses_owner',stop_file=str(self.f.stop))
        self.f.contact.write_text(json.dumps({'S010':contact}))
        self.start()
        self.add('one','第一条原话')
        def call(*points, session='ses_owner', runtime='opencode', success=True):
            return self.invoke('paos.py',['--json','mint','shared-turn','S010',
                               '--runtime',runtime,'--session',session,*points],success=success)
        call(session='ses_other',success=False)
        call(runtime='dsh',success=False)
        read = call()
        self.assertIn('第一条原话',read['text'])
        self.assertEqual(read['points'],[['T1','base','one']])
        self.assertFalse(self.status()[0]['shown'])
        self.add('second','请求生成时追加的原话')
        ack = ['--shown',*read['points'][0]]
        self.f.stop.touch()
        self.assertEqual(call()['text'],'')
        call(*ack)
        self.f.stop.unlink()
        self.assertFalse(self.status()[0]['shown'])
        call(*ack)
        self.assertEqual(self.status()[0]['anchor'],'one')
        next_frame = call()
        self.assertNotIn('第一条原话',next_frame['text'])
        self.assertIn('请求生成时追加的原话',next_frame['text'])
        call('--shown',*next_frame['points'][0])
        call(*ack)
        self.assertEqual(self.status()[0]['anchor'],'second')
        self.assertEqual(call()['text'],shared.UNCHANGED)

    def test_open_todo_discovers_the_draft_without_operator_action_or_background_scan(self):
        self.add('first','直接发现')
        def fail(text):
            self.assertIn('首次接回',text)
            raise BrokenPipeError('cancelled')
        with self.assertRaises(BrokenPipeError):
            self.turn(output=fail)
        self.assertEqual(self.status(),[])
        text = self.turn()
        self.assertEqual(text.count('直接发现'),1)
        self.assertIn('T1、T2',text)
        self.assertEqual(self.status()[0]['anchor'],'first')
        self.assertEqual(self.turn(),shared.UNCHANGED)
        self.tasks(state='done')
        self.add('unseen','已退出')
        self.assertEqual(self.turn(),shared.NO_DRAFT)
        self.assertEqual(self.status()[0]['anchor'],'first')

    def test_last_user_quote_is_whole_and_a_longer_quote_never_hides_the_short_one(self):
        self.add('older','较早的短话')
        self.add('too-long','超长'*800)
        latest = '新'*545+'。'
        self.add('last',latest)
        self.add('status',title='跟进',via='工作')
        text = self.turn()
        self.assertIn(latest,text)
        self.assertLess(text.index(latest),text.index('较早的短话'))
        self.assertIn('ZRX 原话 · ^too-long',text)
        self.assertNotIn('超长',text)
        self.assertIn('^status',text)
        self.assertLessEqual(len(text.encode('utf8')),3000)
        self.assertEqual(self.turn(),shared.UNCHANGED)
