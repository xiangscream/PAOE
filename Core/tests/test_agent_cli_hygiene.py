"""File-backed CLI regressions. All recipients and workspaces are disposable."""
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import unittest
from datetime import datetime, timedelta, timezone

import test_content_watch as content
import test_mail_claim as mail
from paos_content import changes_db, record_version
from paos_registry import ProjectRegistry
from paos_setup import write_launcher
from paos_todo import render_todo


def cli(install, *args, success=True):
    result = subprocess.run([sys.executable, '-B', '-X', 'utf8', str(content.SCRIPTS/'paos.py'),
                             '--installation-file', str(install), '--json', *args],
                            capture_output=True, encoding='utf8', timeout=20)
    if success:
        assert result.returncode == 0, result.stderr
        return json.loads(result.stdout)
    assert result.returncode != 0, result.stdout
    return result.stderr


def snapshot(root):
    return {p.relative_to(root): (p.stat().st_mtime_ns, p.stat().st_size) for p in root.rglob('*')}


class DigestTests(unittest.TestCase):
    def setUp(self):
        self.f = f = content.ContentWatchTests()
        f.setUp()
        self.addCleanup(f.doCleanups)
        self.i = f.install

    def test_task_assets_match_only_owned_tags_and_filenames_without_writes(self):
        root = self.f.project
        for name, text in {
            'one.md': '---\ntags: [task, "S009-T3", other]\n---\n',
            'two.md': '\ufeff---\ntags:\n  - S009-T3 # work\n---\n',
            'S009-T3_body.md': 'S009-T3',
            'other.md': '---\ntags: [S009-T30]\nref: S009-T3\n---\n',
            'draft.md': '---\ntags: S009-T3\n',
            'S009-T3_截图.png': '', '20270102_S009-T3_模型.step': '',
            'S009-T30_截图.png': '', 'unrelated.txt': 'S009-T3',
        }.items():
            (root / name).write_text(text, encoding='utf-8')
        (self.f.data / 'S009-T3_private.db').touch()
        before = snapshot(self.f.root)
        for scope in ((), ('--project', '3002'), ('--root', str(root))):
            result = cli(self.i, 'task', 'assets', 'S009-T3', *scope)
            self.assertEqual(result['count'], 4)
            self.assertEqual({Path(x).name for x in result['paths']},
                             {'one.md', 'two.md', 'S009-T3_截图.png', '20270102_S009-T3_模型.step'})
        cli(self.i, 'task', 'assets', 'S009-T.*', success=False)
        self.assertEqual(snapshot(self.f.root), before)

    def test_verifier_legacy_flag_uses_a_real_discovery_root(self):
        from unittest.mock import patch
        import verify
        with patch.object(verify, 'run', return_value=True) as run:
            self.assertEqual(verify.main([]), 0)
            self.assertFalse(any('tests/legacy' in call.args[1] for call in run.call_args_list))
            run.reset_mock()
            self.assertEqual(verify.main(['--include-legacy']), 0)
            legacy, = [call.args[1] for call in run.call_args_list if 'tests/legacy' in call.args[1]]
        folder = verify.PACKAGE / legacy[legacy.index('-s') + 1]
        self.assertTrue(any(folder.glob('test_*.py')))

    def test_changes_pages_and_missing_db(self):
        before = snapshot(self.f.root)
        empty = cli(self.i, 'content', 'changes', '--after', '4')
        self.assertEqual((empty['cursor'], empty['has_more'], empty['next_after']), (4, False, 4))
        self.assertEqual(cli(self.i, 'task', 'digest', '--since', '2h')['members'], [])
        self.assertEqual(snapshot(self.f.root), before)
        with changes_db(self.f.data) as db:
            for n in range(51):
                record_version(db, str(self.f.project/'Works/test.md'), str(n), 'original', 'watcher')
        first = cli(self.i, 'content', 'changes')
        self.assertEqual((len(first['changes']), first['cursor'], first['next_after'], first['has_more']),
                         (50, 50, 50, True))
        last = cli(self.i, 'content', 'changes', '--after', '50', '--limit', '1')
        self.assertEqual((last['changes'][0]['seq'], last['next_after'], last['has_more']), (51, 51, False))

    def test_scoped_readonly_digest(self):
        f = self.f
        other = f.root/'other'
        other.mkdir()
        ProjectRegistry(self.i).register('3003', root_path=str(other), homes=['S099'], coordinator_home_id='S099')
        now = datetime.now(timezone.utc).astimezone().replace(microsecond=0)
        old = (now-timedelta(days=2)).isoformat()
        text = render_todo(home_kind='project_agent', home_id='S031', project_id='3002',
                           pinned='SECRET_PIN', objective='交付', next_action='验证', tasks=[
            dict(id='T1', state='doing', title='Task', body=(
                f'### {old} · 旧\nSECRET_OLD\n\n^old\n\n### {now.isoformat()} · 新\n窗口记录\n\n^new\nSECRET_LATER'),
                 source_refs=['SECRET_REF'])])
        todo = f.write('Workstations/S031/TODO.md', text)
        secret = f.write('Workstations/S031/CONTACT.md', 'SECRET_CONTACT')
        wrong = f.write('Workstations/S099/TODO.md', text)
        with changes_db(f.data) as db:
            record_version(db,str(todo),'old','original','watcher')
            db.execute("UPDATE changes SET recorded_at=datetime('now','-1 day')")
            for loc in (todo, secret, wrong, other/'Works/SECRET_OTHER.md', f.project/'Works/report.md'):
                body = b'SECRET_SNAPSHOT'
                record_version(db,str(loc),hashlib.sha256(body).hexdigest(),'original','watcher',body=body)
        before = snapshot(f.root)
        for window in (['--since','2h'],['--after-seq','1']):
            result = cli(self.i, 'task','digest','--project','3002', *window)
            self.assertEqual([m['home'] for m in result['members']], ['S031'])
            self.assertEqual(result['members'][0]['current']['next_action'], '验证')
            self.assertEqual(len(result['artifacts']), 1)
            self.assertIn('report.md',result['artifacts'][0]['path'])
            self.assertIn('窗口记录',str(result))
            self.assertNotIn('SECRET',str(result))
            self.assertFalse(result['truncated'])
        self.assertEqual(snapshot(f.root), before)

    def test_shared_assistance_only_with_explicit_anchor_and_one_result_line(self):
        at = datetime.now(timezone.utc).replace(microsecond=0)
        stamp = at.isoformat()
        before = (at - timedelta(hours=3)).isoformat()
        later = (at + timedelta(hours=1)).isoformat()
        title = f'### {stamp} · 临时协助'
        block = f'{title}\n已交演示稿 Works/demo.html\n\n^visible-one'
        pinned = '\n\n'.join([
            'SECRET_PIN', block, 'SECRET_AFTER',
            f'{title}\nSECRET_PRIVATE\n\n^private',
            f'### {stamp} · 私人\nSECRET_OTHER\n\n^visible-other',
            f'{title}\n说明\nSECRET_EXTRA\n\n^visible-extra',
            f'{title}\nSECRET_NO_ANCHOR',
            f'~~~md\n{title}\nSECRET_CODE\n\n^visible-code\n~~~',
            f'<!--\n{title}\nSECRET_COMMENT\n\n^visible-comment\n-->',
            f'%%\n{title}\nSECRET_OBSIDIAN\n\n^visible-hidden\n%%',
            f'{title}\n交付 <!--SECRET_INLINE-->\n\n^visible-inline',
            f'{title}\n交付 %%SECRET_INLINE%%\n\n^visible-hidden-inline',
            f'### 2027-02-31T10:00:00Z · 临时协助\nSECRET_INVALID\n\n^visible-bad',
            f'### {before} · 临时协助\nSECRET_OLD\n\n^visible-old',
            f'### {later} · 临时协助\nSECRET_FUTURE\n\n^visible-future',
        ])
        todo = self.f.write('Workstations/S031/TODO.md', render_todo(
            home_kind='project_agent', home_id='S031', project_id='3002', pinned=pinned,
            objective='本人主线', next_action='继续主线', tasks=[]))
        with changes_db(self.f.data) as db:
            record_version(db, str(todo), 'one', 'original', 'watcher')
            db.execute('UPDATE changes SET recorded_at=?', (at.strftime('%Y-%m-%d %H:%M:%S'),))
            record_version(db, str(todo), 'two', 'original', 'watcher')
        initial = snapshot(self.f.root)
        for window in (['--since','2h'], ['--after-seq','1']):
            result = cli(self.i,'task','digest','--project','3002',*window)
            member, = result['members']
            self.assertEqual(member['blocks'], [{'task': None, 'kind':'assistance', 'text':block}])
            self.assertEqual(member['current']['objective'], '本人主线')
            self.assertFalse(result['truncated'])
            self.assertNotIn('SECRET', str(result))
        self.assertEqual(snapshot(self.f.root),initial)

    def test_assistance_and_task_entries_share_order_and_budget(self):
        now = datetime.now(timezone.utc).replace(microsecond=0)
        old = (now-timedelta(minutes=30)).isoformat()
        entry = f'### {now.isoformat()} · 临时协助\n\n交付 Works/result.md ' + '长'*850 + '\n\n^visible-report'
        todo = self.f.write('Workstations/S031/TODO.md', render_todo(
            home_kind='project_agent',home_id='S031',project_id='3002',pinned=entry,
            objective='主线',next_action='验证',tasks=[
                dict(id='T1',state='doing',title='主线',body=f'### {old} · 进展\n原记录\n\n^main')]))
        with changes_db(self.f.data) as db:
            record_version(db,str(todo),'one','original','watcher')
        result = cli(self.i,'task','digest')
        self.assertEqual([b['task'] for b in result['members'][0]['blocks']], [None,'T1'])
        short = cli(self.i,'task','digest','--max-chars','800')
        self.assertTrue(short['truncated'])
        self.assertIn('Works/result.md', str(short))
        self.assertLessEqual(len(json.dumps(short,ensure_ascii=False,indent=2)),800)

    def test_rooter_identity_long_log_and_same_second_boundary(self):
        f = self.f
        at = datetime.now(timezone.utc).replace(microsecond=0)
        path = f.rooter/'TODO.md'
        path.write_text(render_todo(home_kind='rooter', home_id='rooter-001', project_id='',
            objective='核对', next_action='复验', tasks=[
                dict(id='R1', title='rooter', state='doing',
                     body=f'### {at.isoformat()} · 处理\n' + '正文 "引号"\n'*500)]),encoding='utf8')
        wrong = f.write('Workstations/S031/TODO.md', render_todo(home_kind='project_agent',
            home_id='S099',project_id='3002',objective='SECRET_WRONG',next_action='不能外露'))
        with changes_db(f.data) as db:
            for loc in (f.project/'before.md',path,wrong,path):
                record_version(db,str(loc),str(loc),'original','watcher')
            db.execute('UPDATE changes SET recorded_at=?',(at.strftime('%Y-%m-%d %H:%M:%S'),))
        data = cli(self.i, 'task','digest','--after-seq','1','--max-chars','1000')
        self.assertLessEqual(len(json.dumps(data,ensure_ascii=False,indent=2)),1000)
        self.assertTrue(data['truncated'])
        self.assertEqual(data['artifacts'],[])
        self.assertEqual(data['member_count'],2)
        members = {m['home']:m for m in data['members']}
        self.assertEqual(members['S031']['error'],'todo_identity_mismatch')
        self.assertNotIn('SECRET',str(data))
        self.assertIn('正文',members['rooter-001']['blocks'][0]['text'])
        self.assertNotIn('rooter-001',str(cli(self.i,'task','digest','--project','3002')))

    def test_max_chars_and_invalid_options(self):
        with changes_db(self.f.data) as db:
            for n in range(24):
                record_version(db,str(self.f.project/f'Works/art-{n}.md'),str(n),'original','watcher')
        result=cli(self.i,'task','digest','--since','1h','--max-chars','512')
        self.assertTrue(result['truncated'])
        self.assertLessEqual(len(json.dumps(result,ensure_ascii=False,indent=2)),512)
        for bad in (['--since','0h'],['--since','1h','--after-seq','0'],['--after-seq','-1']):
            cli(self.i,'task','digest',*bad,success=False)


class MailTests(unittest.TestCase):
    def setUp(self):
        self.f = f = mail.MailClaimTests()
        f.setUp()
        self.addCleanup(f.doCleanups)
        self.i = f.install

    def test_filter_handling_and_limit(self):
        args = ('mail','list','1001','S032')
        original = cli(self.i,*args)
        notice = original['items'][0]['notice_id']
        cli(self.i,'attention','read','1001','S032',notice)
        self.assertEqual(cli(self.i,*args,'--pending')['count'],1)
        cli(self.i,'attention','handle','1001','S032',notice,'--resolution','已核','--action-ref','fixture')
        for mid in ('test-1','test-2'):
            cli(self.i,'agent','send','1001','--silent','--subject','新','--message-id',mid,
                '--to','S032','--body','完整')
        all_rows=cli(self.i,*args)
        self.assertEqual(all_rows,cli(self.i,*args,'--state','all'))
        before=snapshot(self.f.base)
        pending=cli(self.i,*args,'--pending','--limit','1')
        self.assertEqual((pending['total_count'],pending['pending_count'],pending['count']),(3,2,1))
        self.assertEqual(pending['items'][0]['input_state'],'pending')
        done=cli(self.i,*args,'--state','handled')
        self.assertEqual([r['message_id'] for r in done['items']],['claim-source-001'])
        cli(self.i,*args,'--limit','0',success=False)
        self.assertEqual(snapshot(self.f.base),before)

    def test_conflict_points_to_original_project_and_reminder(self):
        other = self.f.base/'other'
        other.mkdir()
        self.f.registry.register('1002',root_path=str(other),homes=['S099'],coordinator_home_id='S099')
        args = ('--silent','--to','S032','--subject','example','--message-id','stable-id','--body','原文')
        cli(self.i,'agent','send','1001',*args)
        error = cli(self.i,'agent','send','1002',*args,success=False)
        self.assertIn('project_id',error)
        self.assertIn('paos wake trigger',error)
        self.assertEqual(cli(self.i,'mail','list','1001','S032')['total_count'],2)

    @unittest.skipUnless(os.name=='nt' and shutil.which('powershell.exe'),'Windows PowerShell')
    def test_windows_multiline_body_delivery(self):
        cmd = write_launcher(self.i)
        script = "$ErrorActionPreference='Stop'; $body=$env:TEST_LETTER; " + (
            "& $env:LAUNCH --json agent send 1001 --silent --to S032 --subject example "
            "--message-id $env:MID --body $body;exit $LASTEXITCODE")
        src = self.f.base/'两行 正文.md'
        expected = '第一行 "quoted" 你好🎋\n第二行'
        src.write_text(expected,encoding='utf8')
        for mode in ('cmd','ps1','file','stdin','ps1stdin'):
            mid='line-'+mode
            call=script
            if mode=='file':
                call=call.replace('--body $body','--body ("@"+$env:SOURCE)')
            if mode in ('stdin','ps1stdin'):
                call=("$OutputEncoding=[Text.UTF8Encoding]::new($false);"+
                      call.replace('& $env:LAUNCH','$body | & $env:LAUNCH').replace('--body $body','--body -'))
            launcher=cmd.with_suffix('.ps1') if mode.startswith('ps1') else cmd
            res=subprocess.run(['powershell.exe','-NoProfile','-NonInteractive','-Command',call],
                               env=dict(os.environ,LAUNCH=str(launcher),MID=mid,SOURCE=str(src),TEST_LETTER=expected),
                               capture_output=True,timeout=20)
            if mode=='cmd':
                self.assertNotEqual(res.returncode,0)
                self.assertIn(b'@FILE',res.stderr)
                self.assertNotIn(mid,str(cli(self.i,'mail','list','1001','S032')))
            else:
                self.assertEqual(res.returncode,0,res.stderr)
                self.assertIn(expected,cli(self.i,'mail','read','1001','S032',mid)['markdown'])


class RuleTests(unittest.TestCase):
    def test_three_recording_rules_reconcile_once_and_preserve_local_sections(self):
        import test_rules_sync as sync
        fixture = sync.RulesSyncTests()
        fixture.setUp()
        self.addCleanup(fixture.doCleanups)
        source = content.SCRIPTS.parents[3]
        template = source/'Project-Template/AGENTS.md'
        guide = (source/'Guide/TODO-AND-MINT.md').read_text(encoding='utf8')
        rules = [s for s in template.read_text(encoding='utf8').splitlines()
                 if s.startswith(('- 用户原话和同事来信','- 边界变化','- 临时协助'))]
        self.assertEqual(len(rules),3)
        self.assertTrue(all(rule in guide for rule in rules))
        shutil.copyfile(template, fixture.templates/'AGENTS.md')
        engine = sync.RulesSync(fixture.installation)
        engine.refresh()
        result, _ = engine.reconcile(apply=True)
        self.assertTrue(result['ok'],result)
        for folder in (*fixture.projects.values(),fixture.rooter):
            text = (folder/'AGENTS.md').read_text(encoding='utf8')
            self.assertTrue(all(text.count(rule)==1 for rule in rules))
            self.assertIn('项目人工补充',text)
        before = snapshot(fixture.home)
        result, _ = engine.reconcile(apply=True)
        self.assertTrue(all(t['status']=='in-sync' for t in result['targets']))
        self.assertEqual(snapshot(fixture.home),before)
