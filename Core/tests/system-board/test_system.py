"""Exercise the public reader with six disposable vaults. Never open a native app."""
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path

CORE=Path(__file__).resolve().parents[2]
from vault_fixture import fixture
sys.path.insert(0,str(CORE/'obsidian/system-board'))


class SystemBoard(unittest.TestCase):
    def setUp(self):
        from unittest.mock import patch
        environment=patch.dict(os.environ)
        environment.start()
        self.addCleanup(environment.stop)
        temp=tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root=fixture(Path(temp.name))
        from reader import Reader
        self.reader=Reader(self.root/'.paos/installation.json')
        self.a=self.root/'项目 2101'
        self.b=self.root/'项目 2102'
        self.c=self.root/'项目 2103'

    def test_worker_uses_only_selected_installation_without_path(self):
        """A and B have identical project IDs. A owns the host environment."""
        import shutil
        import subprocess
        a = self.root / '.paos/installation.json'
        b = fixture(self.root / '乙 库') / '.paos/installation.json'
        plugin = Path(os.environ.get('BOARD_PLUGIN', CORE/'obsidian/system-board'))
        node = shutil.which('node')
        self.assertIsNotNone(node)
        code = """
          const path=require('node:path')
          const [plugin,python,...installs]=process.argv.slice(1)
          const start=require(path.join(plugin,'worker.js'))
          async function probe(installation,index){
            const reader=start(path.join(plugin,'reader.py'),{python,installation})
            try {
              const snap=await reader.ask('snapshot',null)
              await reader.ask('measure',[{id:'S901',x:index,y:0,width:400,height:214,label:'S901',links:[]}])
              await reader.ask('place',{id:'S901',x:200+index,y:300})
              return snap.roots['2101']
            }
            finally {reader.close()}
          }
          Promise.all(installs.map(probe)).then(roots=>console.log(JSON.stringify(roots)))
        """
        python = os.environ.get('BOARD_PYTHON',sys.executable)
        result = subprocess.check_output([node,'-e',code,str(plugin.resolve()),python,str(a),str(b)],
            env={**os.environ,'PATH':'','PAOS_INSTALLATION_FILE':str(a)},encoding='utf8',timeout=30)
        self.assertEqual(json.loads(result), [str(self.a),str(b.parents[1]/'项目 2101')])
        for index,install in enumerate((a,b)):
            state = install.parents[1]/'data/runtime/system-board/layout.json'
            self.assertEqual(json.loads(state.read_text('utf8'))['S901']['x'], 200+index)

    def test_host_events_refresh_the_original_session_without_touching_tasks(self):
        """Reading a new turn must not write a log entry or lose the work graph."""
        import reader
        from unittest.mock import patch
        from paos_presence import report
        r = self.reader
        targets = {'S901': dict(session_id='first')}
        with patch.object(reader, 'load_native_targets', return_value=targets):
            r.snapshot()
            original = r.people['S901']['tasks']
            with patch.object(r, 'refresh', side_effect=AssertionError('unexpected TODO read')), \
                 patch.object(r.signals, 'observe', side_effect=AssertionError('unexpected log write')):
                report(r.data, 'S901', 'first', 'first', 'active')
                self.assertEqual(r.request('presence', False), {'S901': 'active'})
                # A new generation showing the same label causes no repaint.
                turn = report(r.data, 'S901', 'first', 'first', 'active')
                self.assertEqual(r.request('presence', False), {})
                report(r.data, 'S901', 'first', 'first', 'sleeping', generation=turn['generation'])
                self.assertEqual(r.request('presence', False), {'S901': 'sleeping'})
                targets['S901']['session_id'] = 'other'
                self.assertEqual(r.request('presence', True), {'S901': 'unknown'})
                self.assertIs(original, r.people['S901']['tasks'])
                self.assertEqual(r.reads, [])

    def test_file_notifications_follow_the_journal_and_rebind_even_without_a_todo(self):
        """Use the actual directory subscriber, in a temporary vault, including WAL mode."""
        import subprocess
        plugin = Path(os.environ.get('BOARD_PLUGIN', CORE/'obsidian/system-board'))
        code = """
          const fs = require('node:fs'), path = require('node:path'), assert = require('node:assert/strict')
          const {watch} = require(path.join(process.argv[1], 'worker.js'))
          const journal = path.resolve('events.sqlite3')
          const contacts = path.resolve('contact/native-targets.json')
          const snap = {journal, contacts, registration:process.cwd(), roots:{}, watch:{}}
          const events = []
          const timeout = setTimeout(()=>{throw Error('no final result: '+events)},5000)
          const close = watch(snap,process.cwd(),
            ()=>{throw Error('unrelated snapshot requested')},
            rebound=>{
              events.push(rebound)
              if(events.length===1){
                fs.mkdirSync('contact')
                fs.writeFileSync(contacts,'{}')
              }else{
                assert.deepEqual(events,[false,true])
                clearTimeout(timeout)
                close()
              }
            },message=>{throw Error(message)})
          fs.writeFileSync(journal+'-wal','changed')
        """
        subprocess.run(['node', '-e', code, str(plugin.resolve())], check=True, timeout=12,
                       cwd=self.root)

    def test_partial_refresh_reads_only_changed_home_and_changed_binding(self):
        from unittest.mock import patch
        import reader
        from paos_presence import report
        r=self.reader
        targets={who:dict(session_id=who) for who in ('S901','S902','S911')}
        for who in targets:
            report(r.data,who,who,who,'active')
        with patch.object(reader,'load_native_targets',return_value=targets), \
             patch.object(reader,'read_record',wraps=reader.read_record) as read:
            r.snapshot()
            read.reset_mock()
            r.snapshot(['S901','S901'])
            self.assertEqual([c.args[1] for c in read.call_args_list],['S901'])
            self.assertEqual(r.people['S911']['presence'],'active')
            targets['S902']['session_id']='replacement'
            del targets['S911']
            read.reset_mock()
            r.snapshot(['S901'])
            self.assertCountEqual([c.args[1] for c in read.call_args_list],['S901','S902'])
            self.assertEqual(r.reads,['S901'])
            self.assertEqual(r.people['S902']['presence'],'unknown')
            self.assertEqual(r.people['S911']['presence'],'unknown')

    def test_disabled_vault_and_incremental(self):
        path=self.a/'Workstations/S901/TODO.md'
        path.write_text(path.read_text('utf8').replace('assign:S902/copy','assign:S911/copy'),encoding='utf8')
        self.c.rename(self.root/'offline')
        reader=self.reader
        first=reader.snapshot()
        self.assertIn('2103',first['errors'])
        self.assertEqual(len([v for v in reader.reads if v!='rooter-001']),10)
        task=reader.people['S901']['tasks'][0]
        self.assertEqual(task['links'][0]['home'],'S911')
        path.write_text(path.read_text('utf8').replace('检查原稿','重读改稿'),encoding='utf8')
        reader.snapshot(['S901','S901'])
        self.assertEqual(reader.reads,['S901'])
        self.assertEqual(reader.people['S901']['tasks'][0]['plan'],'重读改稿')
        self.assertEqual(reader.people['S902']['tasks'][0]['plan'],'检查标点')
        (self.root/'offline').rename(self.c)
        self.assertNotIn('2103',reader.snapshot()['errors'])
        (self.c/'Workstations/S921/TODO.md').write_text('invalid',encoding='utf8')
        reader.snapshot(['S921'])
        self.assertTrue(reader.people['S921']['error'])
        self.assertFalse(reader.people['S922']['error'])

    def test_intent_versions_belong_to_one_author_task_and_work(self):
        from paos_todo import update_task
        from paos_stage import deliver
        r=self.reader
        home=dict(home_id="S901",home_kind="project_agent",project_id="2101",
                  project_root=str(self.a),home_path=str(self.a/"Workstations/S901"))
        update_task(home,'copy',present='Works/topic.md')
        draft=self.a/"Works/intent.md"
        for i in [1,2]:
            draft.write_text("原话"+str(i),encoding="utf8")
            deliver(r.data,home,task_id="copy",operation=f"review-{i}",artifacts=["Works/topic.md"],
                    intents=["Works/intent.md"],result=f"第{i}轮",next_action="继续",waiting="",current=False)
        draft.write_text("最新稿",encoding="utf8")
        r.snapshot()
        work="2101/Works/topic.md"
        authors=r.request("intent",dict(work=work))
        a=next(x for x in authors if x["staff"]=="S901")
        self.assertEqual([e["result"] for e in a["stages"]],["第1轮","第2轮"])
        self.assertEqual(len(a["drafts"]),1)
        self.assertEqual(r.preview(dict(pid="2101",ref=a["drafts"][0]["url"]))["text"],"最新稿")
        for i,item in enumerate(a["stages"],1):
            key=item["snapshot"]
            self.assertEqual(r.intent(dict(work=work,snapshot=key))["text"],"原话"+str(i))
            with self.assertRaises(ValueError):
                r.intent(dict(work="2102/Works/topic.md",snapshot=key))
        update_task(home,'copy',present="Works/elsewhere.md")
        self.assertEqual(r.intent(dict(task="S901/copy",snapshot=key))["text"],"原话2")
        self.assertEqual(len(r.intent(dict(task="S901/copy"))[0]["stages"]),2)
        with self.assertRaises(ValueError):
            r.intent(dict(work=work,snapshot=key))

    def test_intent_without_present_or_stage(self):
        path=self.a/'Workstations/S901/TODO.md'
        draft=self.a/'Works/first.md'
        draft.write_text("修改以前的原话",encoding="utf8")
        lines=path.read_text(encoding="utf8").splitlines()
        index=next(i for i,line in enumerate(lines) if '**copy**' in line)
        lines.insert(index+1,'[意图稿](Works/first.md)')
        lines=[line for line in lines if '**Present:**' not in line]
        path.write_text(chr(10).join(lines)+chr(10),encoding="utf8")
        r=self.reader
        r.snapshot()
        result,=r.intent(dict(task='S901/copy'))
        self.assertEqual(result['drafts'][0]['name'],'Works/first.md')
        self.assertEqual(result['staff'],'S901')
        self.assertEqual(r.intent(dict(work=None)),[])
        self.assertEqual(r.intent(dict(task='S901/other'))[0]['drafts'],[])
        self.assertEqual(r.intent(dict(task='S901/missing')),[])
        path.write_text(path.read_text(encoding="utf8").replace('Works/first.md','../../Works/first.md'),encoding="utf8")
        self.assertEqual(r.intent(dict(task='S901/copy'))[0]['drafts'],result['drafts'])
        path.write_text(path.read_text(encoding="utf8").replace('Works/first.md','../TEAM.md'),encoding="utf8")
        self.assertFalse(r.intent(dict(task='S901/copy'))[0]['drafts'])

    def test_installed_author_intent_uses_work_library(self):
        from feedback import append
        from paos_todo import render_todo
        r = self.reader
        draft = self.a / 'Works' / 'draft.md'
        draft.write_text('安装级作者当前原稿', encoding='utf8')
        plain = self.a / 'Works' / 'plain-intent.md'
        plain.write_text('无作品任务原稿', encoding='utf8')
        gone = self.a / 'Works' / 'gone-intent.md'
        gone.write_text('旧项目缺失仍读原稿', encoding='utf8')
        work = '2101/Works/topic.md'
        tasks = [
            dict(id='R-copy', title='本周小修', state='doing',
                 body=f'原意图：[意图稿]({draft.as_posix()})',
                 present='project:' + work),
            dict(id='plain', title='普通任务', state='doing',
                 body=f'普通：[意图稿]({plain.as_posix()})'),
            dict(id='gone', title='缺旧项目', state='doing',
                 body=f'旧项：[意图稿]({gone.as_posix()})',
                 present='project:3103/Works/gone.md'),
        ]
        rooter_home = self.root / 'operator'
        rooter_home.mkdir()
        (rooter_home / 'TODO.md').write_text(render_todo(
            home_kind='rooter', home_id='rooter-001', objective='当前目标',
            next_action='推进意图稿', tasks=tasks), encoding='utf8')
        append(self.a / 'Works' / '作品意图.md', dict(
            id='old-note', work=work, anchor='', tasks=['rooter-001/R-copy'],
            kind='意见', to=[], notify=[], text='旧批注原话', version='v1',
            target={'ref': 'Works/topic.md'}, at='2026-12-20T10:00:00+00:00', previous=''))
        append(self.a / 'Works' / '作品批注.md', dict(
            id='work-note', work=work, anchor='', tasks=[],
            kind='意见', to=[], notify=[], text='按作品匹配的批注', version='v1',
            target={'ref': 'Works/topic.md'}, at='2026-12-21T10:00:00+00:00', previous=''))
        r.snapshot()
        authored = next(t for t in r.people['rooter-001']['tasks'] if t['id'] == 'R-copy')
        self.assertEqual(authored['work'], work)
        for req in ({'work': work}, {'task': 'rooter-001/R-copy'}):
            authors = r.intent(req)
            owner = next(a for a in authors if a['staff'] == 'rooter-001')
            self.assertEqual([d['name'] for d in owner['drafts']], ['Works/draft.md'])
            self.assertEqual([c['text'] for c in owner['comments']], ['旧批注原话', '按作品匹配的批注'])
        from unittest.mock import patch
        with patch.object(r.feedback, 'records', side_effect=PermissionError('access denied')):
            owner, = r.intent({'task': 'rooter-001/R-copy'})
            self.assertEqual([d['name'] for d in owner['drafts']], ['Works/draft.md'])
            self.assertEqual(owner['unreadable_projects'], ['2101'])
        plain_authors = r.intent({'task': 'rooter-001/plain'})
        self.assertEqual([d['name'] for d in plain_authors[0]['drafts']], ['Works/plain-intent.md'])
        self.assertEqual(plain_authors[0]['comments'], [])
        gone_authors = r.intent({'task': 'rooter-001/gone'})
        self.assertEqual([d['name'] for d in gone_authors[0]['drafts']], ['Works/gone-intent.md'])
        self.assertEqual(gone_authors[0]['comments'], [])

    def test_shared_work_reads_work_and_old_project_notes(self):
        from feedback import append
        from paos_todo import update_task
        for pid, who in [('2101', 'S902'), ('2102', 'S911')]:
            home = dict(home_id=who, home_kind='project_agent', project_id=pid,
                        home_path=str(self.root / ('项目 ' + pid) / 'Workstations' / who))
            update_task(home, 'copy', present='project:2101/Works/topic.md')
        work = '2101/Works/topic.md'
        append(self.a / 'Works' / '作品批注.md', dict(
            id='a-note', work=work, anchor='', tasks=['S901/copy'], kind='意见', to=[], notify=[],
            text='作品库给发起人', version='v1', target={'ref': 'Works/topic.md'},
            at='2026-12-20T10:00:00+00:00', previous=''))
        append(self.a / 'Works' / '作品批注.md', dict(
            id='b-note', work=work, anchor='', tasks=['S911/copy'], kind='意见', to=[], notify=[],
            text='作品库给跨库作者', version='v1', target={'ref': 'Works/topic.md'},
            at='2026-12-20T11:00:00+00:00', previous=''))
        append(self.b / 'Works' / '作品意图.md', dict(
            id='old-b-note', work=work, anchor='', tasks=['S911/copy'], kind='意见', to=[], notify=[],
            text='旧项目旧批注', version='v1', target={'ref': 'Works/topic.md'},
            at='2026-12-19T10:00:00+00:00', previous=''))
        r = self.reader
        r.snapshot()
        authors = {a['staff']: a for a in r.intent({'work': work})}
        self.assertEqual([c['text'] for c in authors['S901']['comments']], ['作品库给发起人'])
        self.assertEqual([c['text'] for c in authors['S911']['comments']], ['旧项目旧批注', '作品库给跨库作者'])
        self.assertEqual(authors['S902']['comments'], [])

    def test_documents(self):
        r=self.reader
        r.snapshot()
        source=self.b/'Works/topic.md'
        original=source.read_bytes()
        (self.c/'Works/预览.mp4').write_bytes(b'fixture')
        self.assertEqual(r.preview(dict(pid='2101',ref='project:2102/Works/topic.md#第四章'))['anchor'],'第四章')
        self.assertEqual(r.preview(dict(pid='2102',base='Works/topic.md',ref='shot.png'))['pid'],'2102')
        self.assertEqual(r.preview(dict(pid='2101',ref=(self.c/'Works/预览.mp4').as_uri()))['kind'],'mp4')
        for ref in ('Works/../TEAM.md','Works/%2e%2e/TEAM.md','javascript:hello','file://remote/share/x','Works/lost.md'):
            with self.assertRaises(ValueError):
                r.preview(dict(pid='2101',ref=ref))
        self.assertIn('第四章',r.request('member','S901'))
        self.assertEqual(source.read_bytes(),original)

    def test_moved_original_is_exact_and_open_only(self):
        import reader
        from unittest.mock import patch
        r=self.reader
        r.snapshot()
        old='Works/old.html'
        new=self.root/'original.html'
        new.write_text('first draft',encoding='utf8')
        links=self.root/'legacy-links.json'
        links.write_text(json.dumps({'2101/'+old:str(new)}),encoding='utf8')
        with patch.object(reader,'RELOCATED',links):
            item=r.preview(dict(pid='2101',ref=old+'#chapter'))
            self.assertEqual(item['kind'],'relocated')
            self.assertEqual(item['url'],new.as_uri()+'#chapter')
            for pid,ref in [('2101',new.as_uri()),('2102',old)]:
                with self.assertRaises(ValueError):
                    r.preview(dict(pid=pid,ref=ref))

    def test_layout(self):
        import layout
        path=self.root/'layout.json'
        rows=[dict(id=n,x=i*450,y=0,width=400,height=214,label=n,links=[]) for i,n in enumerate(('a','b'))]
        layout.patch(measured=rows,path=path)
        layout.patch(move=('a',-10,57),path=path)
        layout.patch(measured=rows,path=path)
        state=layout.layout(path)
        self.assertEqual(state['a']['x'],-10)
        self.assertEqual(state['b']['x'],450)
        self.assertTrue(state['a']['fixed'])
        self.assertIn('b',layout.near(state,'a'))

    def test_return_to_shelf_releases_only_the_dragged_work(self):
        ask=self.reader.request
        rows=[dict(id=key,x=0,y=i*240,width=400,height=90,label=key,links=[])
              for i,key in enumerate(['S901','work:first','work:second'])]
        ask('measure',rows)
        for row in rows:
            before=ask('place',dict(id=row['id'],x=10,y=row['y']))
        ask('place',dict(id='work:first',x=10,y=214,dock=True))
        after=ask('measure',rows)
        self.assertEqual(after['work:first'],dict(before['work:first'],y=214,fixed=False))
        for key in ('S901','work:second'):
            self.assertEqual(after[key],before[key])
        self.reader.readonly=True
        with self.assertRaises(PermissionError):
            ask('place',dict(id='work:second',x=10,y=304,dock=True))
        self.assertEqual(ask('layout',None),after)


    def test_feedback(self):
        from paos_todo import update_task
        for pid,who in [('2101','S902'),('2102','S911')]:
            home=dict(home_id=who,home_kind='project_agent',project_id=pid,
                      home_path=str(self.root/('项目 '+pid)/'Workstations'/who))
            update_task(home,'copy',present='project:2101/Works/topic.md')
        r=self.reader
        r.snapshot()
        self.assertEqual(len([p for p in r.people.values() for t in p['tasks'] if t.get('work')=='2101/Works/topic.md']),3)
        task_files={f:f.read_bytes() for f in r.files.values() if f.exists()}
        target=dict(pid='2101',ref='Works/topic.md')
        op=dict(pid='2101',id='board-'+'1'*32,work='2101/Works/topic.md',note='Works/作品意图.md',
                anchor='00:08',version=r.preview(target)['version'],kind='意见',tasks=['S901/copy'],
                text='保留转弯\n不要提前切镜',to=[],notify=[],target=target)
        kept=r.request('feedback',op)
        author,=r.intent(dict(task='S901/copy'))
        self.assertEqual([c['text'] for c in author['comments']],[op['text']])
        other,=r.intent(dict(task='S911/copy'))
        self.assertEqual(other['comments'],[])
        self.assertFalse(kept['deliveries'])
        self.assertFalse(list(self.root.glob('项目 */Workstations/*/mailbox/*.md')))
        sent=dict(op,id='board-'+'2'*32,to=['S902','S911'],notify=['S911'])
        result=r.request('feedback',sent)
        # S902 has no mailbox yet. Keep S911's first delivery and repair only S902.
        self.assertEqual([a['state'] for a in result['deliveries']],['missing','delivered'])
        original=self.b/'Workstations/S911/mailbox'/(sent['id']+'.md')
        before=(original.read_bytes(),original.stat().st_mtime_ns)
        (self.a/'Workstations/S902/mailbox').mkdir()
        repair=r.request('resend',sent)
        self.assertEqual([a['state'] for a in repair['deliveries']],['delivered','delivered'])
        self.assertFalse(repair['alerts'])
        self.assertEqual(before,(original.read_bytes(),original.stat().st_mtime_ns))
        self.assertEqual([a['agent_id'] for a in result['alerts']],['S911'])
        self.assertEqual(len(r.request('history',op)),2)
        with self.assertRaises(ValueError):r.request('feedback',sent)
        with self.assertRaises(ValueError):r.request('resend',sent)
        self.assertEqual(len(list(self.root.glob('项目 */Workstations/*/mailbox/*.md'))),2)
        approve=dict(op,kind='通过此版',id='board-'+'4'*32,tasks=['S902/copy'],
                     to=['S902'],seen=r.preview(target)['seen'])
        r.request('feedback',approve)
        decision=r.request('history',op)[-1]
        self.assertEqual(decision['approved'],approve['seen'])
        withdraw=dict(op,kind='撤回意见',id='board-'+'5'*32,previous=approve['id'],
                      tasks=['S902/copy'],text='暂缓通过，保留开场')
        r.request('feedback',withdraw)
        self.assertEqual(r.request('history',op)[-1]['previous'],approve['id'])
        doc=self.a/'Works/topic.md'
        stat=doc.stat()
        doc.write_bytes(b'x'*stat.st_size)
        os.utime(doc,ns=(stat.st_atime_ns,stat.st_mtime_ns))
        with self.assertRaisesRegex(ValueError,'所见内容'):
            r.request('feedback',dict(approve,id='board-'+'6'*32))
        doc.write_text('新版',encoding='utf8')
        with self.assertRaises(ValueError):
            r.request('feedback',dict(sent,kind='通过此版',id='board-'+'3'*32))
        self.assertEqual(len(r.request('history',op)),4)
        self.assertEqual({f:f.read_bytes() for f in task_files},task_files)

        update_task(home,'copy',present='Works/topic.md')
        r.snapshot(['S911'])
        self.assertNotEqual(r.people['S911']['tasks'][0]['work'],op['work'])
        self.assertEqual(len(r.request('history',op)),4)
        # A recipient who moved on to another task can still receive a correction.
        corrected=dict(sent,id='board-'+'7'*32,kind='请修改',to=['S911'],tasks=[],
                       note='专项内容稿.md',text='原话，只改开头')
        self.assertEqual(r.request('feedback',corrected)['deliveries'][0]['state'],'delivered')
        self.assertIn('专项内容稿.md',r.request('history',op)[-1]['anchor'])
        self.assertFalse((self.a/'专项内容稿.md').exists())
        self.assertFalse((self.a/'Works/作品意图.md').exists())

    def test_contact(self):
        r=self.reader
        r.snapshot()
        (self.a/'Workstations/S902/mailbox').mkdir()
        request=dict(pid='2101',id='board-'+'c'*32,kind='留言',lead='S902',
                     to=['S902'],notify=[],anchor='S902/copy',text='问题已记下')
        result=r.request('contact',request)
        self.assertEqual(result['alerts'],[])
        self.assertEqual(r.request('contact_status',request)[0]['state'],'delivered')

    def test_distinct_works_and_legacy(self):
        from feedback import append
        from paos_todo import update_task
        r=self.reader
        (self.a/'Works/chapter.md#part.md').write_text('file',encoding='utf8')
        (self.a/'Works/chapter.md').write_text('section',encoding='utf8')
        for pid,who,ref in [('2101','S902','Works/chapter.md%23part.md'),
                            ('2102','S911','project:2101/Works/chapter.md#part.md')]:
            home=dict(home_id=who,home_kind='project_agent',project_id=pid,
                      home_path=str(self.root/('项目 '+pid)/'Workstations'/who))
            update_task(home,'copy',present=ref)
        r.snapshot()
        a,b=[r.people[id]['tasks'][0]['work'] for id in ('S902','S911')]
        self.assertNotEqual(a,b)
        self.assertEqual(b,'2101/Works/chapter.md#part.md')
        self.assertNotEqual(r.work_id('2101','Works/test%2523.md'),r.work_id('2101','Works/test%23.md'))
        self.assertNotEqual(r.work_id('2101','Works/test%3Fcut.md'),r.work_id('2101','Works/test?cut.md'))
        op=dict(pid='2101',id='board-'+'a'*32,work=a,kind='意见',note='Works/作品意图.md',
                target=dict(pid='2101',ref='Works/chapter.md%23part.md'),text='first',
                anchor='start',version='v1',tasks=['S902/copy'],to=['S911'],notify=[])
        with self.assertRaisesRegex(ValueError,'收件人'):
            r.request('feedback',dict(op,to=['unknown']))
        self.assertFalse(list(self.root.glob('项目 */Workstations/*/mailbox/*.md')))
        append(self.a/op['note'],dict(op,at='before',work=b,to=[]))
        self.assertEqual(r.request('history',op)[0]['text'],'first')
        self.assertEqual(r.request('history',dict(op,work=b)),[])

    def test_interrupted_before_mail_and_before_reminder(self):
        from unittest.mock import patch
        import feedback
        r=self.reader
        r.snapshot()
        (self.a/'Workstations/S901/mailbox').mkdir()
        op=dict(pid='2101',id='board-'+'a'*32,work='2101/Works/topic.md',kind='意见',
                note='Works/作品意图.md',target=dict(pid='2101',ref='Works/topic.md'),
                text='first',anchor='01',version='v1',tasks=['S901/copy'],to=['S901'],notify=['S901'])
        with patch.object(feedback,'send_mail_source',side_effect=OSError('before mail')):
            with self.assertRaises(OSError):r.request('feedback',op)
        self.assertEqual(r.request('receipt',op)['deliveries'][0]['state'],'missing')
        self.assertEqual(r.request('resend',op)['deliveries'][0]['alert'],'registered')
        op.update(id='board-'+'b'*32)
        with patch.object(feedback,'request_mail_activation',side_effect=OSError('before notify')):
            with self.assertRaises(OSError):r.request('feedback',op)
        self.assertEqual(r.request('receipt',op)['deliveries'][0]['alert'],'missing')
        with patch.object(feedback,'send_mail_source',side_effect=AssertionError('duplicate mail')):
            self.assertEqual(r.request('remind',op)['deliveries'][0]['alert'],'registered')
            self.assertEqual(r.request('receipt',op)['deliveries'][0]['alert'],'registered')
            with self.assertRaises(ValueError):r.request('remind',op)
        with patch.object(feedback,'handoff_status',side_effect=feedback.MailProblem('mail_dispatch_missing','lost')):
            self.assertEqual(r.request('receipt',op)['deliveries'][0]['state'],'unknown')
            for command in ['resend','remind']:
                with self.assertRaises(ValueError):r.request(command,op)
        self.assertEqual(len(r.request('history',op)),2)

    def test_selected_opinion_wakes_once_and_unknown_never_replays(self):
        from unittest.mock import patch
        from paos_todo import update_task
        update_task(dict(home_id='S902',home_kind='project_agent',project_id='2101',
                         home_path=str(self.a/'Workstations/S902')),'copy',present='project:2101/Works/topic.md')
        r=self.reader
        r.snapshot()
        for name in ('S901','S902'):
            (self.a/'Workstations'/name/'mailbox').mkdir()
        op=dict(pid='2101',id='board-'+'7'*32,work='2101/Works/topic.md',kind='意见',
                note='Works/作品意图.md',target=dict(pid='2101',ref='Works/topic.md'),
                text='first',anchor='01',version='v1',tasks=['S901/copy'],to=['S901','S902'],notify=['S901'])
        target={'runtime':'codex','session_id':'fixture'}
        with (
              patch('paos_contact.load_native_targets',return_value={'S901':target,'S902':target}),
              patch('paos_wake_delivery.inject',side_effect=[{'accepted':True},TimeoutError()]) as send):
            rows=r.request('feedback',op)['deliveries']
            self.assertEqual([x.get('wake') for x in rows],['submitted',None])
            send.assert_called_once()
            self.assertIn(op['id'],send.call_args.kwargs['message'])
            op.update(id='board-'+'8'*32,previous=op['id'],kind='撤回意见')
            self.assertEqual(r.request('feedback',op)['deliveries'][0]['wake'],'uncertain')
            self.assertEqual(r.request('receipt',op)['deliveries'][0]['wake'],'uncertain')
            with self.assertRaises(ValueError):r.request('remind',op)
            self.assertEqual(send.call_count,2)

    def test_registered_only_repair_then_sleep(self):
        from unittest.mock import patch
        from paos_presence import report
        from paos_wake_delivery import deferred_mail
        from paos_attention_service import resolve_home_by_registry
        r=self.reader
        r.snapshot()
        (self.a/'Workstations/S901/mailbox').mkdir()
        op=dict(pid='2101',id='board-'+'9'*32,kind='留言',lead='S901',
                to=['S901'],notify=['S901'],anchor='',text='请核对')
        target={'runtime':'codex','session_id':'fixture'}
        homes={'S901':resolve_home_by_registry('S901',installation_file=str(r.install))}
        with patch('feedback.remind_mail',side_effect=OSError('after registration')):
            with self.assertRaises(OSError):r.request('contact',op)
        with (patch('paos_contact.load_native_targets',return_value={'S901':target}),
              patch('paos_presence.bound_target',return_value=target),
              patch('paos_wake_delivery.inject',return_value={'accepted':True}) as send):
            self.assertEqual(r.request('contact_status',op)[0]['wake'],'missing')
            turn=report(r.data,'S901','fixture','fixture','active')
            with patch('feedback.send_mail_source',side_effect=AssertionError('duplicate')):
                self.assertEqual(r.request('contact_remind',op)['deliveries'][0]['wake'],'deferred')
            self.assertFalse(list(deferred_mail(r.data,r.install,homes,set())))
            send.assert_not_called()
            report(r.data,'S901','fixture','fixture','sleeping',generation=turn['generation'])
            self.assertEqual(len(list(deferred_mail(r.data,r.install,homes,set()))),1)
            self.assertEqual(r.request('contact_status',op)[0]['wake'],'submitted')
            with self.assertRaises(ValueError):r.request('contact_remind',op)
            send.assert_called_once()

    def test_invitation_repair(self):
        r=self.reader
        r.snapshot()
        (self.a/'Workstations/S901/mailbox').mkdir()
        request=dict(pid='2101',id='board-'+'e'*32,kind='加入协作',lead='S901',
                     to=['S901','S902'],notify=['S902'],anchor='S901/copy',text='一起核稿')
        result=r.request('contact',request)
        self.assertEqual([d['state'] for d in result['deliveries']],['delivered','missing'])
        other=self.a/'Workstations/S901/mailbox'/(request['id']+'.md')
        initial=other.stat().st_mtime_ns
        (self.a/'Workstations/S902/mailbox').mkdir()
        fixed=r.request('contact_repair',request)
        self.assertEqual([a['agent_id'] for a in fixed['alerts']],['S902'])
        self.assertEqual(other.stat().st_mtime_ns,initial)
        with self.assertRaises(ValueError):r.request('contact_repair',request)

    def test_cat_post_only_explicit(self):
        from unittest.mock import patch
        from subprocess import CompletedProcess
        with patch('reader.subprocess.run',return_value=CompletedProcess([],0,'{"ok":true}')) as call:
            url='http://127.0.0.1:19701'
            with self.assertRaisesRegex(ValueError,'未启用'):
                self.reader.request('cat',dict(room='',url=None))
            call.assert_not_called()
            self.reader.request('cat',dict(room='',url=url))
            self.assertEqual(call.call_args.args[0][-4:],['cat','--url',url,'list'])
            self.reader.request('cat_post',dict(room='room-test',body='@local\n中文',id='board-test',reply='msg',url=url))
            args=call.call_args.args[0]
            self.assertEqual(args[args.index('--url')+1],url)
            self.assertEqual(args[-10:],['room-test','--from','human','--body','-','--message-id','board-test','--no-notify','--reply-to','msg'][-10:])
            self.assertEqual(call.call_args.kwargs['input'],'@local\n中文')
            self.reader.request('cat_post',dict(room='room-test',body='请接续',id='board-opt-in',notify=True,url=url))
            self.assertEqual(call.call_args.args[0][-1],'--notify')
            self.assertEqual(call.call_args.kwargs['input'],'请接续')

if __name__=='__main__':
    unittest.main()
