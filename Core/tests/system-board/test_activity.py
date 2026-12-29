"""Real CLI and receiver hooks in temporary homes; no live app, network or prompts."""
import json
import os
from pathlib import Path
import sqlite3
import subprocess
from contextlib import closing
import sys
import tempfile
import unittest
from unittest.mock import patch

from vault_fixture import CORE, SOURCE, fixture, save, render_todo
BOARD = Path(os.environ.get('BOARD_PLUGIN',CORE/'obsidian/system-board'))
sys.path.insert(0, str(BOARD))
import codex_receiver_session_start as hook
import paos_activity as activity
from reader import Reader


def workspace(root):
    fixture(root)
    save(root/'operator/TODO.md', render_todo(
        home_kind='rooter', home_id='rooter-001', project_id='', objective='核对原稿',
        next_action='核对', context_refs=[], tasks=[]))
    save(root/'项目 2101/TEAM.md',
         '## 当前成员\n### S901\n- Harness：Codex。\n- 成员状态：在队。\n- 职责：主笔\n'
         '### S902\n- Harness：Antigravity。\n- 成员状态：在队。\n- 职责：校对\n')
    target = dict(runtime='codex', session_id='fixture-thread', stop_file=str(root/'outside/STOP'),
                  extension=dict(receiver_runtime_file=str(root/'outside/r.json'), windows_python=sys.executable))
    save(root/'outside/r.json', {})
    save(root/'data/contact/native-targets.json',
         {'S901':target, 'S902':dict(runtime='antigravity',session_id='fixture-other')})
    return target


def prompt(turn, session='fixture-thread', name='UserPromptSubmit'):
    """Use the actual global receiver entry. Stub only the Desktop connection and child."""
    event = dict(hook_event_name=name, source='resume', session_id=session, turn_id=turn,
                 prompt='confidential prompt')
    with (patch.dict(os.environ, CODEX_APP_TOOLS_PIPE_PATH='fixture-pipe'),
          patch.object(hook, 'publish_current', return_value='fixture-transport'),
          patch.object(hook, 'reusable_owned_runtime', return_value=42)):
        hook.observe_hook_entry(event)
        return hook.prepare(event)


@unittest.skipUnless(os.name == 'nt','Windows Codex receiver')
class Activity(unittest.TestCase):
    def setUp(self):
        self.enterContext(patch.dict(os.environ, CODEX_THREAD_ID='fixture-thread'))
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.target = workspace(self.root)
        self.install = self.root/'.paos/installation.json'
        self.log, self.stop = activity.paths(self.target)
        self.reader = Reader(self.install, readonly=True)

    def cli(self,*args):
        proc = subprocess.run([sys.executable,'-B','-X','utf8',str(SOURCE/'scripts/paos.py'),
                               '--installation-file',str(self.install),'--json','task',*args],
                              capture_output=True,encoding='utf8',timeout=15)
        self.assertEqual(proc.returncode,0,proc.stdout+proc.stderr)
        return json.loads(proc.stdout)

    def member(self):
        return next(p for p in self.reader.snapshot()['people'] if p['id']=='S901')['activity']

    def test_focus_only_on_explicit_write_replay_and_privacy(self):
        before = {p:p.read_bytes() for p in self.root.rglob('*') if p.is_file()}
        self.assertIn('reused',prompt('first'))
        first = self.member()
        self.assertIsNone(first['task'])
        self.assertTrue(first['at'])
        prompt('first')
        self.assertEqual(first,self.member())
        self.assertEqual(self.log.read_text().count('"work_input"'),1)
        self.assertEqual(before,{p:p.read_bytes() for p in self.root.rglob('*') if p.is_file() and p!=self.log})
        self.cli('update','S901','copy','--plan','不等于本轮确认')
        self.assertEqual(first,self.member())
        self.cli('update','S901','other','--focus','--plan','显式选择')
        current=self.member()
        self.assertEqual(current['at'],first['at'])
        self.assertEqual(current['task'],'other')
        summary=self.cli('activity','--project','2101')
        members={p['home']:p['activity'] for p in summary['members']}
        self.assertEqual(members,{'S901':current,'S902':None})
        for secret in ['fixture-thread','fixture-pipe','confidential prompt','显式选择','fixture-other']:
            self.assertNotIn(secret,json.dumps(summary,ensure_ascii=False)+self.log.read_text())
        ticket=activity.focus_ticket(self.install)
        prompt('second')
        activity.focus_saved(ticket,dict(ok=True,home='S901',task_id='other'))
        self.assertIsNone(self.member()['task'])
        self.cli('log','S901','other','--body','明确本轮动作','--next','最新一步')
        self.assertEqual(self.member()['task'],'other')
        self.assertFalse(list(self.root.rglob('*.sqlite3')))

    def test_existing_store_locked_no_write_or_new_presence(self):
        from paos_content import db_path
        from paos_presence import report
        data = self.root/'data'
        report(data,'S901','fixture-thread','fixture-thread','active')
        with closing(sqlite3.connect(db_path(data))) as watch:
            def version():
                return watch.execute('PRAGMA data_version').fetchone()[0]
            before = version()
            watch.execute('BEGIN IMMEDIATE')
            # Another writer would time out. The new projection never needs one.
            prompt('already-active')
            view = self.reader.snapshot()
            seat = next(p for p in view['people'] if p['id']=='S901')
            self.assertEqual(seat['presence'],'active')
            self.assertTrue(seat['activity']['at'])
            summary=self.cli('activity','--summary','--project','2101')['members'][0]
            self.assertEqual(summary['state'],'active')
            self.assertEqual(summary['last_input_at'],seat['activity']['at'])
            self.assertIsNone(summary['confirmed_task'])
            self.assertEqual(seat['activity'],self.cli('activity')['members'][0]['activity'])
            watch.rollback()
            self.assertEqual(version(),before)
            self.assertEqual(watch.execute('SELECT generation,state FROM session_presence').fetchall(),[(1,'active')])

    def test_guards_and_binding_changes(self):
        self.assertIn('skipped',prompt('bad',session='other'))
        prompt('startup',name='SessionStart')
        self.stop.touch()
        self.assertIn('STOP',prompt('stop'))
        self.assertIsNone(self.member())
        self.stop.unlink()
        self.assertFalse(self.member()['at'])
        team=self.root/'项目 2101/TEAM.md'
        old=team.read_text('utf8')
        team.write_text(old.replace('在队','已交接'),encoding='utf8')
        prompt('transferred')
        self.assertIsNone(self.member())
        for state in ('已停用','人工联系','暂停','已退役'):
            team.write_text(old.replace('在队',state),encoding='utf8')
            prompt(state)
            self.assertIsNone(self.member())
        team.write_text(old,encoding='utf8')
        self.assertFalse(self.member()['at'])
        prompt('valid')
        self.assertTrue(self.member()['at'])
        save(self.root/'data/contact/native-targets.json',{'S901':dict(self.target,session_id='new')})
        self.assertIsNone(self.member()['at'])

    def test_explicit_new_and_late_or_missing_turn(self):
        prompt('one')
        created=self.cli('new','S901','--title','本次输入','--next','核对')
        self.assertEqual(self.member()['task'],created['task_id'])
        prompt('two')
        prompt('one')
        self.assertIsNone(self.member()['task'])
        prompt(None)
        prompt(None)
        self.assertEqual(self.log.read_text().count('"work_input"'),4)
        self.assertIsNone(self.member()['task'])
        self.assertEqual(self.cli('activity')['members'][0]['staff'],'S901')

    def test_watch_and_reopen_local_reader(self):
        """Use the real plugin worker and Python reader. No Obsidian vault is opened."""
        prompt('one')
        self.cli('update','S901','copy','--focus','--plan','本次动作')
        script = r"""
          const fs=require('fs'), assert=require('assert/strict'), path=require('path')
          const board=process.argv[1]
          const worker=require(path.join(board,'worker.js'))
          const reader=worker(path.join(board,'reader.py'),{python:process.argv[2],installation:process.argv[3]})
          const fail=err=>{throw Error(err)}
          const timer=setTimeout(()=>fail('missing activity update'),8000)
          const seat=snap=>snap.people.find(p=>p.id==='S901').activity
          async function run(){
            let snap=await reader.ask('snapshot',null)
            assert.equal(seat(snap).task,'copy')
            const [log,stop]=snap.activityFiles.S901
            const initial=fs.readFileSync(log,'utf8').trim().split('\n').map(JSON.parse).find(x=>x.event==='work_input')
            const later=at=>fs.appendFileSync(log,JSON.stringify({...initial,at,turn:null})+'\n')
            function once(){
              return new Promise(resolve=>{
                const off=worker.watch(snap,process.cwd(),keys=>{off();resolve(keys)},fail,fail)
              })
            }
            let changed=once()
            const next='2030-01-02T03:04:05+00:00'
            later(next)
            assert.deepEqual(await changed,['S901'])
            const result=await reader.ask('snapshot',['S901'])
            assert.deepEqual(result.reads,['S901'])
            assert.deepEqual(seat(result),{at:next,task:null})
            later('2030-01-02T03:04:06+00:00')
            snap=await reader.ask('snapshot',null)
            assert.equal(seat(snap).at,'2030-01-02T03:04:06+00:00')
            changed=once()
            fs.writeFileSync(stop,'')
            assert.deepEqual(await changed,['S901'])
            assert.equal(seat(await reader.ask('snapshot',['S901'])),null)
            fs.unlinkSync(stop)
            changed=once()
            const store=JSON.parse(fs.readFileSync(snap.contacts,'utf8'))
            store.S901.session_id='replacement'
            fs.writeFileSync(snap.contacts,JSON.stringify(store))
            assert.equal(await changed,null)
            assert.equal(seat(await reader.ask('snapshot',null)).at,null)
            // An optional adapter can be enabled while the panel is already open.
            const cold=path.resolve('first-use','runtime','dsh-context','S900','events.jsonl')
            snap={...snap,activityFiles:{S900:[cold]}}
            changed=once()
            fs.mkdirSync(path.dirname(cold),{recursive:true})
            fs.writeFileSync(cold,'{}')
            assert.deepEqual(await changed,['S900'])
            changed=once()
            fs.appendFileSync(cold,'{}')
            assert.deepEqual(await changed,['S900'])
          }
          run().catch(e=>{console.error(e);process.exitCode=1}).finally(()=>{clearTimeout(timer);reader.close()})
        """
        subprocess.run(['node','-e',script,str(BOARD.resolve()),sys.executable,
                        str(self.install)],cwd=self.root,check=True,timeout=14)

    def native(self, runtime='opencode', stop=None):
        target=dict(runtime=runtime,session_id='fixture-host',stop_file=str(stop) if stop else None)
        who='OpenCode' if runtime=='opencode' else 'DeepSeek Harness'
        save(self.root/'项目 2101/TEAM.md','## 当前成员\n### S901\n- Harness：'+who+'。\n- 成员状态：在队。\n')
        save(self.root/'data/contact/native-targets.json',{'S901':target})
        return dict(home='S901',project='2101',runtime=runtime,session='fixture-host',input='input-one')

    def test_insufficient_or_ambiguous_context_never_claims_activity(self):
        event=self.native()
        self.assertIsNone(self.member())
        for field,value in [('home','S902'),('project','2102'),('session','other'),('runtime','dsh'),
                            ('input',''),('runtime','antigravity')]:
            self.assertFalse(activity.context_input(self.install,dict(event,**{field:value})))
        store=self.root/'data/contact/native-targets.json'
        target=json.loads(store.read_text('utf8'))['S901']
        save(store,{'S901':target,'S902':target})
        self.assertFalse(activity.context_input(self.install,event))
        self.assertFalse((self.root/'data/runtime/opencode-context').exists())
        dsh=self.native('dsh')
        self.assertFalse(activity.context_input(self.install,dsh))
        self.assertFalse((self.root/'data/runtime/dsh-context').exists())

    def test_cross_host_fresh_inputs_and_explicit_focus(self):
        for rt,var in [('opencode','OPENCODE_SESSION_ID'),('dsh','DSH_SESSION_ID')]:
            with self.subTest(rt=rt), patch.dict(os.environ,{var:'fixture-host'}):
                event=self.native(rt,self.stop)
                self.assertTrue(activity.context_input(self.install,event))
                self.assertFalse(activity.context_input(self.install,event))
                original=self.member()
                self.assertIsNone(original['task'])
                self.assertIsNone(activity.focus_ticket(self.install))  # two different host markers
                del os.environ['CODEX_THREAD_ID']
                # A previous execution may still be writing its own TODO.
                log=self.root/'data/runtime'/(rt+'-context')/'S901/events.jsonl'
                self.assertIsNone(activity.focus_ticket(self.install))
                def checked(mid):
                    fields={'input':mid} if rt=='opencode' else {'inputIds':[mid]}
                    activity._append(log,'request_checked',session=event['session'],**fields)
                checked('earlier')
                self.assertIsNone(activity.focus_ticket(self.install))
                checked(event['input'])
                self.cli('update','S901','copy','--focus','--plan','writing '+rt)
                self.assertEqual(self.member()['task'],'copy')
                view=self.cli('activity','--summary','--project','2101')['members'][0]
                self.assertEqual((view['confirmed_task'],view['last_input_at'],view['state']),
                                 ('copy',original['at'],'unknown'))
                self.assertTrue(activity.context_input(self.install,dict(event,input='second')))
                self.cli('update','S901','copy','--focus','--plan','still previous')
                self.assertIsNone(self.member()['task'])
                checked('second')
                self.assertIsNotNone(activity.focus_ticket(self.install))
                self.assertIsNone(self.member()['task'])
                self.stop.touch()
                self.assertFalse(activity.context_input(self.install,dict(event,input='third')))
                self.assertIsNone(self.member())
                self.stop.unlink()
                save(self.root/'data/contact/native-targets.json',{'S901':dict(runtime=rt,
                     session_id='rebound',stop_file=str(self.stop))})
                self.assertIsNone(self.member())
                self.assertFalse(activity.context_input(self.install,event))
                raw=''.join(line for line in log.read_text('utf8').splitlines()
                            if json.loads(line)['action'].startswith('work_'))
                for secret in ('fixture-host','input-one','writing '+rt):
                    self.assertNotIn(secret,raw)
                self.assertFalse(list(self.root.rglob('*.sqlite3')))

    def test_context_does_not_count_and_tail_is_bounded(self):
        event=dict(hook_event_name='UserPromptSubmit',session_id='fixture-thread')
        with (patch.dict(os.environ,CODEX_APP_TOOLS_PIPE_PATH='fixture-pipe'),
              patch.object(hook,'publish_current',return_value='fixture'),
              patch.object(hook,'reusable_owned_runtime',return_value=42)):
            home=hook.observe_hook_entry(event,entrypoint='context')
            hook.prepare_current(event=event,expected_home=home)
        self.assertFalse(self.member()['at'])
        prompt('one')
        with self.log.open('ab') as stream:
            stream.write(b'{"partial":')
        self.assertTrue(self.member()['at'])
        with self.log.open('ab') as stream:
            stream.write(b'1}\n'+b'{}\n'*25000)
        self.assertFalse(self.member()['at'])
        prompt('two')
        self.assertTrue(self.member()['at'])


if __name__ == '__main__':
    unittest.main()
