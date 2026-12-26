"""Real CLI + existing Home/Mail/Notice modules, disposable files, no network.

Not mocks of writers or an imported toy CLI. Only explicit native reminder
submission is stubbed: these checks must never call a paid model.
"""
from __future__ import annotations
import contextlib
import hashlib
import io
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
SCRIPTS = ROOT / 'code' / 'personal-agent-os' / 'scripts'
sys.path.insert(0, str(SCRIPTS))
import paos
from paos_installation import write_installation_descriptor
from paos_library import ensure_workflow_library, ensure_skill_library, register_library_roots
from paos_todo import render_todo, parse_todo
from paos_registry import ProjectRegistry, RegistryProblem
import runtime_injection


class HeadlessTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name) / '中文 工作区'
        self.root.mkdir()
        self.root = self.root.resolve()  # Windows TEMP may expose an 8.3 alias
        self.data = self.root / 'data'
        self.records = self.data / 'project-registry' / 'projects'
        self.records.mkdir(parents=True)
        self.vault = self.root / '项目库'
        self.rooter = self.root / 'Rooter' / 'rooter-001'
        self.install = self.root / 'installation.json'
        self.libconfig = self.root / 'library-roots.json'
        # Synthetic slots test mechanics; production prose stays outside Core.
        self.entry_template = self.root / 'ENTRY-template.md'
        self.entry_template.write_text("""# Fixture {{home_id}} · 员工号 {{staff_number}}
## 当前工作与项目
{{project_id}} {{home_path}}
{{project_index_link}} {{project_agents_link}} {{project_team_link}} {{project_history_link}}
{{installation_file}} {{library_roots_config}}
{{cli_block}}
{{guide_index_link}} {{guide_link}} {{ops_link}}
{{workflow_index_link}} {{skill_index_link}} {{tool_index_link}}
""", encoding='utf-8')
        workflow, skill = self.root / 'workflow', self.root / 'skill'
        ensure_workflow_library(workflow)
        ensure_skill_library(skill)
        (workflow / 'Workflows' / 'intake.md').write_text('---\nschema: paos-workflow/v1\nid: daily-intake\ntitle: 每日整理\ndescription: 会议原件和最新口径\nstatus: active\n---\n# 每日整理\n', encoding='utf-8')
        self.tools = self.root / 'tools.md'
        self.tools.write_text('---\nschema: paos-tool-catalog/v1\n---\n# 本机工具\n',encoding='utf-8')
        register_library_roots(self.libconfig, workflow_root=workflow, skill_root=skill,tool_catalog=str(self.tools))
        write_installation_descriptor(self.install, source_root=str(SCRIPTS.parent), data_root=str(self.data),
                                      library_roots_config=str(self.libconfig),rooter_home=str(self.rooter),
                                      agent_numbers_config=str(self.root/'numbers.json'))
        self.project = {'schema':'paos-project-registry/v1','id':'3002',
                        'root_path':str(self.vault),'homes':['3002-s001','3002-s002'],
                        'coordinator_home_id':'3002-s001'}
        self.record = self.records / '3002.json'
        self.save_project()
        for sid in ('3002-s001','3002-s002'):
            self.make_home(self.vault / 'Workstations' / sid,sid,'3002')
        self.make_home(self.rooter,'rooter-001','')
        self.env = patch.dict(os.environ, {'HOME':str(self.root), 'USERPROFILE':str(self.root),
            'PAOS_INSTALLATION_FILE':str(self.root/'wrong-installation.json'),
            'PAOS_LIBRARY_ROOTS_CONFIG':'','PAOS_BASE_URL':'not even a URL',
            'PAOS_WORKBENCH_PROJECTION':'1','PYTHONIOENCODING':'utf-8'})
        self.env.start(); self.addCleanup(self.env.stop)
        self.net = patch('socket.create_connection',side_effect=AssertionError('network forbidden'))
        self.net.start();self.addCleanup(self.net.stop)
        self.http = patch.object(paos,'urlopen',side_effect=AssertionError('Core HTTP forbidden'))
        self.http.start();self.addCleanup(self.http.stop)

    def make_home(self,path,sid,pid):
        (path/'mailbox').mkdir(parents=True)
        (path/'notices').mkdir()
        (path/'ENTRY.md').write_text('# 入口\n参照项目最新口径。\n',encoding='utf-8')
        (path/'TODO.md').write_text(render_todo(home_kind='project_agent' if pid else 'rooter',
            home_id=sid, project_id=pid, objective='归档原件、更新已有口径',next_action='实读新增材料'),encoding='utf-8')

    def save_project(self):
        self.record.write_text(json.dumps(self.project,ensure_ascii=False),encoding='utf-8')

    def call(self,*args,ok=True):
        if args[:2] == ('workstation','init') and '--entry-template' not in args:
            args = (*args, '--entry-template', str(self.entry_template))
        out,err=io.StringIO(),io.StringIO()
        with contextlib.redirect_stdout(out),contextlib.redirect_stderr(err):
            try: code=paos.main(['--installation-file',str(self.install),'--json',*args])
            except SystemExit as exc: code=exc.code
        if ok:self.assertEqual(code,0,err.getvalue()+out.getvalue())
        raw=out.getvalue() or err.getvalue()
        try:value=json.loads(raw)
        except ValueError:value=raw
        return code,value

    def send(self,mid='mail-intake-001',*extras):
        return self.call('agent','send','3002','--to','3002-s002', '--sender-kind','agent',
            '--sender-id','3002-s001','--subject','日会增量','--body','原件已保存；请更新当前口径。',
            '--message-id',mid,*extras)[1]

    def test_orient_read_returns_raw_recovery_sources_and_errors(self):
        project = self.vault
        home = project / 'Workstations' / '3002-s001'
        (project / 'AGENTS.md').write_text('# Project AGENTS\nproject rule', encoding='utf-8')
        (project / 'INDEX.md').write_text('# INDEX\ncurrent entry', encoding='utf-8')
        (home / 'AGENTS.md').write_text('# Home AGENTS\nhome rule', encoding='utf-8')
        (home / 'ENTRY.md').write_text('# ENTRY\nrecover here', encoding='utf-8')
        before_todo = (home / 'TODO.md').read_bytes()
        before_mail = sorted((home / 'mailbox').glob('*'))
        before_notices = sorted((home / 'notices').glob('*'))
        with patch.object(paos, '_read_orient_inputs',
                          side_effect=AssertionError('summary path must not be called')):
            result = self.call('orient', '3002', '3002-s001', '--read')[1]
        documents = {item['key']: item for item in result['recovery']['documents']}
        self.assertEqual(documents['project_agents']['body'], '# Project AGENTS\nproject rule')
        self.assertEqual(documents['home_agents']['body'], '# Home AGENTS\nhome rule')
        self.assertEqual(documents['project_index']['body'], '# INDEX\ncurrent entry')
        self.assertEqual(documents['home_entry']['body'], '# ENTRY\nrecover here')
        self.assertEqual(documents['home_todo']['body'], before_todo.decode('utf-8').replace('\r\n', '\n'))
        self.assertTrue(documents['home_agents']['present'])
        self.assertEqual(before_todo, (home / 'TODO.md').read_bytes())
        self.assertEqual(before_mail, sorted((home / 'mailbox').glob('*')))
        self.assertEqual(before_notices, sorted((home / 'notices').glob('*')))
        default = self.call('orient', '3002', '3002-s001')[1]
        self.assertNotIn('recovery', default)
        (home / 'TODO.md').write_text('broken old todo', encoding='utf-8')
        broken = self.call('orient', '3002', '3002-s001', '--read')[1]
        broken_docs = {item['key']: item for item in broken['recovery']['documents']}
        self.assertEqual(broken_docs['home_todo']['body'], 'broken old todo')
        self.assertEqual(broken_docs['home_agents']['state'], 'present')
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            code = paos.main(['--installation-file', str(self.install), 'orient',
                              '3002', '3002-s001', '--read'])
        self.assertEqual(code, 0)
        self.assertIn('# Home AGENTS\nhome rule', out.getvalue())
        self.assertIn('Project AGENTS', out.getvalue())
        (home / 'AGENTS.md').unlink()
        optional = self.call('orient', '3002', '3002-s001', '--read')[1]
        optional_docs = {item['key']: item for item in optional['recovery']['documents']}
        self.assertEqual(optional_docs['home_agents']['state'], 'optional_missing')
        (project / 'AGENTS.md').unlink()
        code, missing = self.call('orient', '3002', '3002-s001', '--read', ok=False)
        self.assertNotEqual(code, 0)
        self.assertEqual(missing['error_code'], 'orient_read_source_unavailable')
        self.assertIn('project_agents', str(missing.get('details', {})))


    def test_orient_resume_prepares_the_requested_home_and_returns_originals(self):
        import codex_receiver_session_start as receiver

        home = self.vault / 'Workstations/3002-s001'
        (self.vault / 'AGENTS.md').write_text('# Project rules', encoding='utf-8')
        (self.vault / 'INDEX.md').write_text('# Project index', encoding='utf-8')
        with patch.object(receiver, 'prepare_current', return_value='receiver_prepare_started: fixture PID 123') as prepare:
            plain = self.call('orient', '3002', '3002-s001', '--read')[1]
            self.assertNotIn('receiver_preparation', plain)
            prepare.assert_not_called()
            resumed = self.call('orient', '3002', '3002-s001', '--resume')[1]
            self.assertEqual(resumed['recovery'], plain['recovery'])
            self.assertTrue(resumed['receiver_preparation']['ok'])
            prepare.assert_called_once()
            self.assertEqual(prepare.call_args.kwargs['installation_path'].resolve(), self.install.resolve())
            self.assertEqual(Path(prepare.call_args.kwargs['expected_home']['home_path']).resolve(), home.resolve())
        with patch.object(receiver, 'prepare_current', return_value='receiver_prepare_skipped: original_STOP_present'):
            stopped = self.call('orient', '3002', '3002-s001', '--resume')[1]
            self.assertFalse(stopped['receiver_preparation']['ok'])
            self.assertEqual(stopped['recovery'], plain['recovery'])

    def test_orient_read_rejects_unreadable_home_rules(self):
        (self.vault / 'AGENTS.md').write_text('# Project rules', encoding='utf-8')
        (self.vault / 'INDEX.md').write_text('# Project index', encoding='utf-8')
        rules = self.vault / 'Workstations' / '3002-s001' / 'AGENTS.md'
        rules.write_bytes(b'\xff')

        code, result = self.call('orient', '3002', '3002-s001', '--read', ok=False)

        self.assertNotEqual(code, 0)
        self.assertEqual(result['error_code'], 'orient_read_source_unavailable')
        errors = result['details']['documents']
        self.assertEqual(len(errors), 1)
        self.assertEqual(errors[0]['path'], str(rules))
        self.assertEqual(errors[0]['state'], 'unreadable')
        self.assertTrue(errors[0]['error'])
        self.assertEqual(rules.read_bytes(), b'\xff')

    def test_health_is_local_not_runtime_success(self):
        r=self.call('health')[1]
        self.assertEqual(r['backend'],'local_files')
        self.assertFalse(r['runtime_verified']);self.assertFalse(r['http_service_required'])

    def test_project_show_is_exact_registration_without_business_summary(self):
        before=self.record.read_bytes()
        r=self.call('project','show','3002')[1]
        self.assertEqual(r['project'],self.project)
        self.assertEqual(set(r['project']),{'schema','id','root_path','homes','coordinator_home_id'})
        self.assertEqual(before,self.record.read_bytes())

    def test_old_business_summary_fields_are_no_longer_in_registry_contract(self):
        for retired in ('human','generated','next_items','key_files'):
            with self.subTest(retired=retired):
                self.project[retired]='old duplicate state'
                self.save_project();before=self.record.read_bytes()
                rc,r=self.call('project','show','3002',ok=False)
                self.assertNotEqual(rc,0)
                self.assertEqual(r['error_code'],'project_schema_invalid')
                self.assertEqual(before,self.record.read_bytes())
                del self.project[retired]
                self.save_project()

    def test_orient_is_home_not_old_request_lifecycle(self):
        r=self.call('orient','3002','3002-s001')[1]
        self.assertTrue(r['todo']['trusted'])
        self.assertEqual(r['next_action'],'实读新增材料')
        self.assertNotIn('formal_requests',r['communication'])

    def test_status_does_not_probe_http(self):
        r=self.call('status','3002','3002-s001')[1]
        self.assertEqual(r['backend'],'local_files')

    def test_rooter_needs_no_project(self):
        self.record.unlink()
        r=self.call('attention','rooter-show')[1]
        self.assertEqual(r['home']['home_kind'],'rooter')

    def test_rooter_wake_and_reminder_use_identity_not_directory_basename(self):
        rooter=self.root/'中文 Rooter 工位'
        self.rooter.rename(rooter)
        config=json.loads(self.install.read_text(encoding='utf-8'))
        config['rooter_home']=str(rooter)
        self.install.write_text(json.dumps(config),encoding='utf-8')
        self.record.unlink()  # Installation Rooter must not require any Project.
        result=self.call('wake','bind','rooter','rooter-001','--driver','opencode',
                         '--native-session-id','ses_real_local_fixture')[1]
        self.assertEqual(result['store'],str(self.data/'contact/native-targets.json'))
        self.assertFalse((rooter/'private-data/contact/native-targets.json').exists())
        self.assertNotIn('project_id',result['target'])
        self.assertEqual(self.call('wake','status','rooter','rooter-001')[1]['agent_id'],'rooter-001')
        with patch.object(paos,'_inject_from_contact_store',return_value={'accepted':True}) as inject:
            paos._remind_via_native(root=self.vault,project={},agent_id='rooter-001',
                message_id='fixture',sender_id='3002-s001',subject='安装接续',installation_path=self.install)
        self.assertEqual(inject.call_args.args[0],rooter)

    def test_update_uses_existing_writer_and_no_projection(self):
        r=self.call('attention','todo-update','3002','3002-s001','--set','next_action=整理今日原件')[1]
        text=(self.vault/'Workstations/3002-s001/TODO.md').read_text(encoding='utf-8')
        self.assertEqual(parse_todo(text)['current']['next_action'],'整理今日原件')
        self.assertNotIn('projection',r)

    def test_current_doing_survives_mail_claim_full_write_and_explicit_clear(self):
        home_id = '3002-s002'
        attention = ('attention', 'todo-update', '3002', home_id)
        path = self.vault / 'Workstations' / home_id / 'TODO.md'
        self.assertEqual(parse_todo(path.read_text(encoding='utf-8'))['current']['doing'], '')
        current = self.call(*attention, '--set', 'doing=核对当前原件',
                            '--set', 'waiting=另一个任务等回复')[1]['current']
        self.assertEqual(current['doing'], '核对当前原件')
        mid = 'parallel-doing-fixture'
        self.send(mid)
        self.call('mail', 'claim', '3002', home_id, mid)
        self.call('mail', 'result', '3002', home_id, mid, '--result', '另项已办')
        receipt = self.call('attention', 'todo-write', '3002', home_id,
                            '--body', '@' + str(path))[1]
        self.assertEqual(receipt['todo']['current']['doing'], '核对当前原件')
        cleared = self.call(*attention, '--set', 'doing=')[1]['current']
        self.assertEqual(cleared['doing'], '')
        for field in ('objective', 'next_action', 'waiting'):
            self.assertEqual(cleared[field], current[field])
        self.assertNotIn('**Doing:**', path.read_text(encoding='utf-8'))

    def test_rooter_current_doing_round_trips_through_the_same_writer(self):
        update = ('attention', 'rooter-todo-update', '--set')
        self.call(*update, 'doing=核对安装包')
        shown = self.call('attention', 'rooter-show')[1]['todo']['current']
        self.assertEqual(shown['doing'], '核对安装包')
        self.assertEqual(self.call(*update, 'doing=')[1]['current']['doing'], '')

    def test_pinned_and_task_checkboxes_survive_current_update(self):
        from paos_todo import render_todo, parse_todo
        path=self.vault/'Workstations/3002-s001/TODO.md'
        pinned='## 已批准方向\n\n- [[项目最新口径]] 是唯一正文。\n- Human 原话："不用仪式感管理"。'
        original=render_todo(home_kind='project_agent',home_id='3002-s001',project_id='3002',
            pinned=pinned,objective='持续整理',next_action='读新输入',
            context_refs=['[[INDEX]]'],tasks=[dict(id='T-1',title='处理日会',state='waiting',
                waiting='等转写',source_refs=['[[Materials/日会]]'])])
        path.write_text(original,encoding='utf-8')
        self.call('attention','todo-update','3002','3002-s001','--set','next_action=核对决定')
        updated=path.read_text(encoding='utf-8')
        self.assertEqual(updated.split('# Current\n')[0],original.split('# Current\n')[0])
        self.assertEqual(updated.split('# Tasks\n')[1],original.split('# Tasks\n')[1])
        parsed=parse_todo(updated)
        self.assertEqual(parsed['pinned'],pinned)
        self.assertEqual(parsed['tasks'][0]['state'],'waiting')
        self.assertEqual(parsed['current']['next_action'],'核对决定')

    def test_full_todo_write_accepts_checkbox_change_and_rejects_old_schema(self):
        from paos_todo import parse_todo, fingerprint_todo
        path=self.vault/'Workstations/3002-s001/TODO.md'
        old=path.read_text(encoding='utf-8')
        checkbox=old.replace('# Tasks\n', '# Tasks\n\n- [x] **T-004** · 归档完成\n')
        candidate=self.root/'incoming.md';candidate.write_text(checkbox,encoding='utf-8')
        fp=fingerprint_todo(path)
        self.call('attention','todo-write','3002','3002-s001','--body','@'+str(candidate),
                  '--expected-fingerprint',fp)
        self.assertEqual(parse_todo(path.read_text(encoding='utf-8'))['tasks'][0]['state'],'done')
        before=path.read_bytes()
        candidate.write_text(checkbox.replace('paos-todo/v4','paos-todo/v3'),encoding='utf-8')
        code,_=self.call('attention','todo-write','3002','3002-s001','--body','@'+str(candidate),ok=False)
        self.assertNotEqual(code,0)
        self.assertEqual(path.read_bytes(),before)

    def test_bad_fingerprint_does_not_write(self):
        path=self.vault/'Workstations/3002-s001/TODO.md';before=path.read_bytes()
        rc,_=self.call('attention','todo-update','3002','3002-s001','--set','next_action=错误覆盖',
                       '--expected-fingerprint','0'*64,ok=False)
        self.assertNotEqual(rc,0);self.assertEqual(path.read_bytes(),before)

    def test_mail_notice_takeover_handle_loop(self):
        sent=self.send()
        self.assertFalse(sent['runtime_wake_performed'])
        self.assertEqual(self.call('inbox','3002','3002-s002')[1]['durable_mail']['unhandled_count'],1)
        files=list((self.vault/'Workstations/3002-s002/notices').glob('*.md'))
        self.assertEqual(len(files),1)
        nid=files[0].stem
        r=self.call('attention','takeover','3002','3002-s002',nid,'--set','objective=处理日会',
                    '--set','next_action=核对原件')[1]
        self.assertTrue(r['stages']['current'])
        self.assertEqual(self.call('inbox','3002','3002-s002')[1]['durable_mail']['unhandled_count'],1)
        self.call('attention','handle','3002','3002-s002',nid,'--resolution','原件已归档、口径已更新','--action-ref','Works/整理结果.md')
        self.assertEqual(self.call('inbox','3002','3002-s002')[1]['durable_mail']['unhandled_count'],0)

    def test_invalid_current_before_takeover_never_marks_notice_read(self):
        self.send('mail-takeover-invalid')
        home=self.vault/'Workstations/3002-s002'
        path=home/'TODO.md'
        before=path.read_bytes()
        notices=list((home/'notices').glob('notice-*.md'))
        self.assertEqual(len(notices),1)
        code,_=self.call('attention','takeover','3002','3002-s002',notices[0].stem,
                          '--set','next_action=',ok=False)
        self.assertNotEqual(code,0)
        self.assertEqual(path.read_bytes(),before)
        self.assertFalse(list((home/'notices'/'.read').glob('*.json')))

    def test_reminder_replay_never_submits_twice(self):
        with patch.object(paos,'_remind_via_native',return_value={'agent_id':'3002-s002','state':'accepted','accepted':True}) as inject:
            self.send('mail-remind-001','--remind')
            self.send('mail-remind-001','--remind')
            self.assertEqual(inject.call_count,1)

    def test_uncertain_reminder_keeps_mail_and_no_replay(self):
        with patch.object(paos,'_remind_via_native',return_value={'agent_id':'3002-s002','state':'delivery_uncertain','accepted':None,'retry':False}) as inject:
            first=self.send('mail-unknown-001','--remind')
            self.send('mail-unknown-001','--remind')
            self.assertEqual(inject.call_count,1)
        self.assertTrue((self.vault/'Workstations/3002-s002/mailbox/mail-unknown-001.md').exists())
        self.assertIsNone(first['reminders'][0]['accepted'])

    def test_library_init_and_catalog_keep_distinct_receipts_and_authored_files(self):
        """建库报告本次创建的路径。刷新目录不会把作者改过的首页换回模板。"""
        for kind in ('workflow', 'skill'):
            with self.subTest(kind=kind):
                root = self.root / ('新库 ' + kind)
                args = (kind, '--root', str(root))
                first = self.call('library', 'init', *args)[1]
                self.assertEqual(first['schema'], 'paos-library-init/v1')
                self.assertIn(str(root / 'README.md'), first['created_paths'])
                self.assertEqual(first['catalog']['kind'], kind)
                readme = root / 'README.md'
                readme.write_text('我的首页', encoding='utf-8')
                self.assertEqual(self.call('library', 'init', *args)[1]['created_paths'], [])
                catalog = self.call('library', 'catalog', *args)[1]
                saved = json.loads((root / '.paos/catalog.json').read_text(encoding='utf-8'))
                self.assertEqual(catalog, {'ok': True, **saved})
                self.assertEqual(readme.read_text(encoding='utf-8'), '我的首页')

                handwritten = root / 'CATALOG.md'
                handwritten.write_text('手写索引', encoding='utf-8')
                code, error = self.call('library', 'catalog', *args, ok=False)
                self.assertEqual((code, error['error_code']), (1, 'library_catalog_conflict'))
                self.assertEqual(handwritten.read_text(encoding='utf-8'), '手写索引')

    def test_inbox_lists_six_without_marking_read_or_treating_read_as_handled(self):
        """一封已读未办和六封未读都算未办。查看列表不改变任何收件事实。"""
        who = ('3002', '3002-s002')
        for i in range(8):
            self.send(f'inbox-example-{i}')
        def notice(index):
            return self.call('attention', 'source-status', *who, '--source-kind', 'mail',
                             '--source-ref', f'inbox-example-{index}')[1]['notice']
        self.call('attention', 'read', *who, notice(1)['notice_id'])
        self.call('attention', 'handle', *who, notice(7)['notice_id'],
                  '--resolution', '已核', '--action-ref', 'Works/result.md')
        home = self.vault / 'Workstations' / who[1]
        def snapshot():
            return {path: path.read_bytes() for path in home.rglob('*') if path.is_file()}
        before = snapshot()
        mail = self.call('inbox', *who)[1]['durable_mail']
        self.assertEqual(snapshot(), before)
        self.assertEqual((mail['count'], mail['items_shown'], mail['omitted']), (8, 6, 2))
        self.assertEqual((mail['unhandled_count'], mail['unhandled_hidden']), (7, 1))
        self.assertTrue(all(item['input_state'] == 'pending' for item in mail['items']))
        self.assertTrue(notice(1)['read'])
        self.assertFalse(notice(6)['read'])

    def test_inbox_missing_mailbox_is_not_an_empty_mailbox(self):
        """没有来信和读不到信箱，需要调用者采取不同的动作。"""
        who = ('3002', '3002-s002')
        empty = self.call('inbox', *who)[1]['durable_mail']
        self.assertEqual((empty['state'], empty['count']), ('ready', 0))
        mailbox = self.vault / 'Workstations' / who[1] / 'mailbox'
        mailbox.rmdir()
        code, unavailable = self.call('inbox', *who, ok=False)
        self.assertEqual(code, 1)
        self.assertEqual(unavailable['durable_mail']['state'], 'missing')
        self.assertFalse(mailbox.exists())

    def test_library_search_runs_on_existing_filesystem_helper(self):
        r=self.call('library','search','会议')[1]
        self.assertIn('daily-intake',json.dumps(r,ensure_ascii=False))

    def test_library_tools_raw_markdown(self):
        r=self.call('library','tools')[1]
        self.assertEqual(r['raw_markdown'],self.tools.read_text(encoding='utf-8'))

    def test_project_experience_is_ordinary_markdown(self):
        p=self.vault/'Materials'/'TIPS.md';p.parent.mkdir();p.write_text('# 经验\n一次原件，多处引用。',encoding='utf-8')
        self.assertEqual(self.call('project','experience','3002')[1]['raw_markdown'],p.read_text(encoding='utf-8'))

    def test_explicit_installation_is_scoped(self):
        before=os.environ['PAOS_INSTALLATION_FILE']
        self.call('attention','show','3002','3002-s001')
        self.assertEqual(os.environ['PAOS_INSTALLATION_FILE'],before)

    def test_unknown_project_does_not_create_files(self):
        rc,r=self.call('project','show','3003',ok=False)
        self.assertEqual(r['error_code'],'project_not_registered')
        self.assertNotEqual(rc,0);self.assertFalse((self.records/'3003.json').exists())

    def test_corrupt_registry_is_not_empty_success(self):
        self.record.write_text('{bad',encoding='utf-8')
        rc,r=self.call('project','show','3002',ok=False)
        self.assertNotEqual(rc,0);self.assertEqual(r['error_code'],'project_registry_unreadable')

    def test_duplicate_member_is_rejected(self):
        self.project['homes'].append(self.project['homes'][0]);self.save_project()
        self.assertEqual(self.call('project','show','3002',ok=False)[1]['error_code'],'project_members_invalid')

    def test_unknown_home_is_not_guessed(self):
        rc,r=self.call('orient','3002','3002-s099',ok=False)
        self.assertNotEqual(rc,0);self.assertEqual(r['error_code'],'home_agent_unknown')

    def test_obsolete_commands_are_removed(self):
        for args in [('project','progress-update','3002'),('session','show','3002','3002-s001'),('workbench','build'),('tips','search','x')]:
            with self.subTest(args=args):self.assertEqual(self.call(*args,ok=False)[0],2)

    def test_real_cli_subprocess_without_server(self):
        env=dict(os.environ,PAOS_INSTALLATION_FILE=str(self.install),PAOS_BASE_URL='invalid')
        p=subprocess.run([sys.executable,str(SCRIPTS/'paos.py'),'--json','attention','show','3002','3002-s001'],env=env,cwd=self.root,capture_output=True,text=True,encoding='utf-8',timeout=10)
        self.assertEqual(p.returncode,0,p.stderr)
        self.assertEqual(json.loads(p.stdout)['home']['home_id'],'3002-s001')

    def test_cross_project_delivery_honors_explicit_installation(self):
        p2=dict(self.project,id='3003',root_path=str(self.root/'另一项目'),homes=['3003-s001'],coordinator_home_id='3003-s001')
        (self.records/'3003.json').write_text(json.dumps(p2),encoding='utf-8')
        target=Path(p2['root_path'])/'Workstations/3003-s001';self.make_home(target,'3003-s001','3003')
        self.call('agent','send','3002','--to','3003-s001','--subject','跨项目','--body','原件入口','--message-id','cross-test-001')
        self.assertTrue((target/'mailbox/cross-test-001.md').exists())

    def test_cross_project_mail_reminds_registered_antigravity_conversation_once(self):
        project_root = self.root / "另一个项目"
        staff = "S068"
        receiver_home = project_root / "Workstations" / staff
        self.make_home(receiver_home, staff, "3003")
        project = dict(self.project, id="3003", root_path=str(project_root), homes=[staff],
                       coordinator_home_id=staff)
        (self.records / "3003.json").write_text(json.dumps(project), encoding="utf-8")

        conversation = "existing-app-conversation"
        receiver_file = self.root / "wake-receiver.json"
        receiver_file.write_text(json.dumps({
            "endpoint": "http://127.0.0.1:7249", "targets": [conversation], "token": "fixture-only",
        }), encoding="utf-8")
        config_file = self.root / "antigravity-contact.json"
        for invalid in ({}, {"runtime_file": "relative.json"},
                        {"runtime_file": str(receiver_file), "token": "fixture-only"}):
            config_file.write_text(json.dumps(invalid), encoding="utf-8")
            store = self.data / "contact/native-targets.json"
            before = store.read_bytes() if store.exists() else None
            self.call("wake", "bind", "3003", staff, "--driver", "antigravity",
                      "--native-session-id", conversation, "--driver-config", str(config_file), ok=False)
            self.assertEqual(before, store.read_bytes() if store.exists() else None)
        config_file.write_text(json.dumps({"runtime_file": str(receiver_file)}), encoding="utf-8")
        self.call("wake", "bind", "3003", staff, "--driver", "antigravity",
                  "--native-session-id", conversation, "--driver-config", str(config_file))

        message_id = "antigravity-cross-project-001"
        mail = receiver_home / "mailbox" / (message_id + ".md")

        def sidecar(target, origin, method, path, payload, token):
            self.assertTrue(mail.is_file())
            self.assertEqual(target["runtime"], "antigravity")
            self.assertEqual(origin, "http://127.0.0.1:7249")
            self.assertEqual((method, path, payload["session_id"]), ("POST", "/send", conversation))
            self.assertIn(message_id, payload["message"])
            self.assertNotIn("邮件正文标记", payload["message"])
            return {"session_id": conversation, "clientRequestId": payload["clientRequestId"]}, 200

        args = ("agent", "send", "3002", "--to", staff, "--subject", "跨项目提醒",
                "--body", "邮件正文标记", "--message-id", message_id, "--remind")
        with patch.object(runtime_injection, "_request", side_effect=sidecar) as request:
            result = self.call(*args)[1]
            self.call(*args)
        self.assertEqual(request.call_count, 1)
        self.assertEqual(result["reminders"][0]["state"], "submitted")
        self.assertEqual(result["reminders"][0]["request_id"], request.call_args.args[4]["clientRequestId"])
        self.assertEqual(result["reminders"][0]["session_id"], conversation)

    def test_rooter_receives_durable_input_without_project_identity(self):
        self.call('agent','send','3002','--to','rooter-001','--subject','安装接续','--body','原件入口','--message-id','rooter-test-001')
        self.assertTrue((self.rooter/'mailbox/rooter-test-001.md').exists())

    def test_mail_reply_reaches_installation_rooter_and_is_consumable(self):
        self.call('agent','send','3002','--to','3002-s002','--sender-kind','agent',
                  '--sender-id','rooter-001','--subject','安装回告','--body','请回告',
                  '--message-id','rooter-request')
        result=self.call('mail','reply','3002','3002-s002','rooter-request',
                         '--body','真实结果入口','--message-id','rooter-reply')[1]
        self.assertEqual(result['mail']['deliveries'][0]['path'],
                         str(self.rooter/'mailbox/rooter-reply.md'))
        self.assertFalse((self.vault/'Workstations/rooter-001').exists())
        state=self.call('attention','rooter-show')[1]
        notice=next(n for n in state['notices']['items'] if n['source_ref']=='rooter-reply')
        self.assertEqual(notice['activation_requests'],[])
        self.call('attention','rooter-read',notice['notice_id'])
        self.call('attention','rooter-handle',notice['notice_id'],
                  '--resolution','已核结果','--action-ref','Works/验收结果.md')
        state=self.call('attention','rooter-show')[1]
        notice=next(n for n in state['notices']['items'] if n['source_ref']=='rooter-reply')
        self.assertEqual(notice['state'],'handled');self.assertTrue(notice['read'])
        original=self.call('mail','read','3002','3002-s002','rooter-request')[1]
        self.assertEqual(original['notice']['resolution'],'replied')
        self.assertEqual(original['notice']['action_ref'],'rooter-reply')
        followup=self.call('mail','reply','3002','3002-s002','rooter-request',
                           '--body','补充验收入口','--message-id','rooter-reply-followup')[1]
        self.assertTrue((self.rooter/'mailbox/rooter-reply-followup.md').is_file())
        self.assertEqual(followup['handling']['notice']['action_ref'],'rooter-reply')

    def test_tracked_mail_resolves_only_its_own_sender_wait(self):
        sender = '3002-s001'
        receiver = '3002-s002'
        todo = self.vault / 'Workstations' / sender / 'TODO.md'
        todo.write_text(render_todo(
            home_kind='project_agent', home_id=sender, project_id='3002',
            objective='主线', next_action='核对结果', waiting='另等人工判断',
            tasks=[{'id': 'T-existing', 'title': '收两个结果', 'state': 'doing'}],
        ), encoding='utf-8')
        current = parse_todo(todo.read_text(encoding='utf-8'))['current']
        self.send('mail-A')
        self.call('agent', 'send', '3002', '--to', 'rooter-001', '--sender-kind', 'agent',
                  '--sender-id', sender, '--subject', '安装报告', '--body', '请给结果',
                  '--message-id', 'mail-B')
        for mid in ('mail-A', 'mail-B'):
            linked = self.call('mail', 'track', '3002', sender, mid, '--task', 'T-existing')[1]
            self.assertTrue(linked['changed'])
            replay = self.call('mail', 'track', '3002', sender, mid, '--task', 'T-existing')[1]
            self.assertFalse(replay['changed'])
        task_status = ('mail', 'task-status', '3002', sender, 'T-existing')
        self.assertEqual([item['message_id'] for item in self.call(*task_status)[1]['mail_waiting']],
                         ['mail-A', 'mail-B'])

        self.call('mail', 'claim', '3002', receiver, 'mail-A')
        claim = self.call('mail', 'status', '3002', 'mail-A')[1]['deliveries'][0]['handoff']
        self.assertEqual((claim['state'], claim['claimed_by']), ('claimed', receiver))
        self.assertTrue(claim['task_id'])
        progress = self.call('mail', 'reply', '3002', receiver, 'mail-A',
                             '--body', '进展', '--message-id', 'A-progress')[1]
        self.assertEqual(progress['handling']['notice']['state'], 'pending')
        receiver_todo = self.vault / 'Workstations' / receiver / 'TODO.md'
        receiver_before = receiver_todo.read_bytes()
        _, too_long = self.call('mail', 'result', '3002', receiver, 'mail-A',
                                '--result', 'x' * 600, ok=False)
        self.assertEqual(too_long['error_code'], 'notice_field_too_long')
        self.assertEqual(receiver_todo.read_bytes(), receiver_before)
        self.assertEqual(self.call('mail', 'status', '3002', 'mail-A')[1]['deliveries'][0]['handoff']['state'],
                         'claimed')
        before_result = todo.read_bytes()
        self.call('mail', 'result', '3002', receiver, 'mail-A', '--result', '交回 A')
        results = self.call(*task_status)[1]
        self.assertEqual([item['message_id'] for item in results['mail_waiting']], ['mail-B'])
        handoff = self.call('mail', 'status', '3002', 'mail-A')[1]['deliveries'][0]['handoff']
        self.assertEqual((handoff['state'], handoff['result']), ('resolved', '交回 A'))
        self.call('mail', 'rooter-claim', 'mail-B')
        rooter_claim = self.call('mail', 'status', '3002', 'mail-B')[1]['deliveries'][0]['handoff']
        self.assertEqual((rooter_claim['state'], rooter_claim['claimed_by']), ('claimed', 'rooter-001'))
        rooter_todo = self.rooter / 'TODO.md'
        rooter_before = rooter_todo.read_bytes()
        _, too_long = self.call('mail', 'rooter-result', 'mail-B', '--result', 'x' * 600, ok=False)
        self.assertEqual(too_long['error_code'], 'notice_field_too_long')
        self.assertEqual(rooter_todo.read_bytes(), rooter_before)
        self.assertEqual(self.call(*task_status)[1]['mail_waiting'][0]['message_id'], 'mail-B')
        self.call('mail', 'rooter-result', 'mail-B', '--result', '安装报告')
        self.assertEqual(self.call(*task_status)[1]['mail_waiting'], [])
        self.assertEqual(todo.read_bytes(), before_result)
        self.assertEqual(parse_todo(todo.read_text(encoding='utf-8'))['current'], current)

        rooter_todo.write_text(render_todo(
            home_kind='rooter', home_id='rooter-001',
            objective='采用新版', next_action='等项目回告',
            tasks=[{'id': 'R-adopt', 'title': '核对项目采用', 'state': 'doing'}],
        ), encoding='utf-8')
        self.call('agent', 'send', '3002', '--to', receiver, '--sender-kind', 'agent',
                  '--sender-id', 'rooter-001', '--subject', '项目采用', '--body', '请回报',
                  '--message-id', 'mail-C')
        self.call('mail', 'track', '3002', 'rooter-001', 'mail-C', '--task', 'R-adopt')
        rooter_task = ('mail', 'task-status', '3002', 'rooter-001', 'R-adopt')
        self.assertEqual(self.call(*rooter_task)[1]['mail_waiting'][0]['message_id'], 'mail-C')
        self.call('mail', 'claim', '3002', receiver, 'mail-C')
        self.call('mail', 'result', '3002', receiver, 'mail-C', '--result', '项目采用报告')
        self.assertEqual(self.call(*rooter_task)[1]['mail_waiting'], [])

    def test_mail_reply_uses_registered_same_and_cross_project_homes(self):
        p2=dict(self.project,id='3003',root_path=str(self.root/'另一项目'),
                homes=['3003-s001'],coordinator_home_id='3003-s001')
        (self.records/'3003.json').write_text(json.dumps(p2),encoding='utf-8')
        target=Path(p2['root_path'])/'Workstations/3003-s001'
        self.make_home(target,'3003-s001','3003')
        before={p:p.read_bytes() for p in self.records.glob('*.json')}
        for sender,home in [('3002-s001',self.vault/'Workstations/3002-s001'),
                            ('3003-s001',target)]:
            with self.subTest(sender=sender):
                mid='request-'+sender;reply_id='reply-'+sender
                self.call('agent','send','3002','--to','3002-s002','--sender-kind','agent',
                          '--sender-id',sender,'--subject','回告','--body','请回复','--message-id',mid)
                self.call('mail','reply','3002','3002-s002',mid,
                          '--body','结果入口','--message-id',reply_id)
                self.assertTrue((home/'mailbox'/f'{reply_id}.md').is_file())
                reply_bytes=(home/'mailbox'/f'{reply_id}.md').read_bytes()
                self.call('mail','reply','3002','3002-s002',mid,
                          '--body','结果入口','--message-id',reply_id)
                self.assertEqual((home/'mailbox'/f'{reply_id}.md').read_bytes(),reply_bytes)
                self.assertEqual(len(list((home/'notices').glob('notice-*.md'))),1)
        self.assertEqual(before,{p:p.read_bytes() for p in self.records.glob('*.json')})
        self.assertFalse((self.vault/'Workstations/3003-s001').exists())

    def test_mail_reply_needs_a_registered_address_but_not_a_todo(self):
        for failure in ('unregistered','v3'):
            with self.subTest(failure=failure):
                mid='rooter-request-'+failure;reply_id='rooter-reply-'+failure
                self.call('agent','send','3002','--to','3002-s002','--sender-kind','agent',
                          '--sender-id','rooter-001','--subject','回告','--body','请回复',
                          '--message-id',mid)
                config=self.install.read_bytes();todo=(self.rooter/'TODO.md').read_bytes()
                if failure=='unregistered':
                    data=json.loads(config);data['rooter_home']=''
                    self.install.write_text(json.dumps(data),encoding='utf-8')
                else:
                    (self.rooter/'TODO.md').write_bytes(todo.replace(b'paos-todo/v4',b'paos-todo/v3'))
                if failure == 'v3':
                    self.call('mail', 'reply', '3002', '3002-s002', mid,
                              '--body', '已发给原工位', '--message-id', reply_id)
                    self.assertTrue((self.rooter/'mailbox'/f'{reply_id}.md').exists())
                    self.assertIn('已发给原工位', self.call('mail', 'read', 'rooter',
                                  'rooter-001', reply_id)[1]['markdown'])
                    continue
                before={str(p):p.read_bytes() for p in self.vault.rglob('*')
                        if p.is_file() and '.read' not in p.parts}
                rc,result=self.call('mail','reply','3002','3002-s002',mid,
                                    '--body','不可误报已回复','--message-id',reply_id,ok=False)
                self.assertNotEqual(rc,0)
                self.assertEqual(result['error_code'],'attention_recipient_home_not_registered')
                # Reading the source may mark it read; it must stay unhandled with no reply dispatch.
                self.assertFalse((self.rooter/'mailbox'/f'{reply_id}.md').exists())
                self.assertEqual(before,{str(p):p.read_bytes() for p in self.vault.rglob('*')
                                         if p.is_file() and '.read' not in p.parts})
                self.install.write_bytes(config);(self.rooter/'TODO.md').write_bytes(todo)
                original=self.call('mail','read','3002','3002-s002',mid)[1]
                self.assertEqual(original['notice']['state'],'pending')

    def test_rooter_full_todo_write_honors_fingerprint_and_identity(self):
        from paos_todo import fingerprint_todo
        path=self.rooter/'TODO.md';fp=fingerprint_todo(path)
        old=path.read_text(encoding='utf-8')
        candidate=self.root/'rooter-candidate.md'
        text=old.replace('# Tasks\n','# Tasks\n\n- [x] **BASELINE** · 收口验收\n')
        candidate.write_text(text,encoding='utf-8')
        self.call('attention','rooter-todo-write','--body','@'+str(candidate),
                  '--expected-fingerprint',fp)
        self.assertEqual(parse_todo(path.read_text(encoding='utf-8'))['tasks'][0]['state'],'done')
        before=path.read_bytes()
        rc,result=self.call('attention','rooter-todo-write','--body','@'+str(candidate),
                            '--expected-fingerprint',fp,ok=False)
        self.assertNotEqual(rc,0);self.assertEqual(result['error_code'],'todo_fingerprint_conflict')
        self.assertEqual(path.read_bytes(),before)
        candidate.write_text(text.replace('home_id: "rooter-001"','home_id: "rooter-wrong"'),encoding='utf-8')
        rc,_=self.call('attention','rooter-todo-write','--body','@'+str(candidate),
                       '--expected-fingerprint',fingerprint_todo(path),ok=False)
        self.assertNotEqual(rc,0);self.assertEqual(path.read_bytes(),before)

    def test_global_staff_numbers_resolve_across_normal_cli_and_team(self):
        (self.root / 'numbers.json').write_text(json.dumps({
            '3002-s001': 'S032', '3002-s002': 'S029',
            'rooter-001': 'S035', '2002-s001': 'S041',
        }), encoding='utf-8')
        (self.vault / 'TEAM.md').write_text(
            '## 当前成员\n### S032\n- 职责/专长：协调\n- Harness：Codex\n'
            '### S029\n- 职责/专长：审查\n- Harness：OpenCode\n',
            encoding='utf-8')

        team = self.call('team', '3002', 'S032')[1]
        by_id = {row['agent_id']: row for row in team['agents']}
        self.assertEqual(set(by_id), {'3002-s001', '3002-s002'})
        self.assertEqual(by_id['3002-s002']['role_summary'], '审查')
        self.assertEqual(by_id['3002-s002']['staff_number'], 'S029')

        peers = self.call('peers', '3002', 'S032')[1]['peers']
        self.assertEqual([row['agent_id'] for row in peers], ['3002-s002'])

        status = self.call('status', '3002', 'S029')[1]
        self.assertEqual(status['work']['identity']['agent_id'], '3002-s002')
        inbox = self.call('inbox', '3002', 'S029')[1]
        self.assertEqual(inbox['agent_id'], '3002-s002')
        wake = self.call('wake', 'status', '3002', 'S029')[1]
        self.assertEqual(wake['agent_id'], '3002-s002')
        rooter = self.call('wake', 'status', 'rooter', 'S035')[1]
        self.assertEqual(rooter['agent_id'], 'rooter-001')

        sent = self.call('agent', 'send', '3002', '--to', 'S029',
                         '--sender-kind', 'agent', '--sender-id', 'S032',
                         '--subject', '全局号测试', '--body', '读取并继续',
                         '--message-id', 'global-number-mail-001')[1]
        self.assertEqual(sent['mail']['recipients'], ['3002-s002'])
        self.assertTrue((self.vault / 'Workstations/3002-s002/mailbox/global-number-mail-001.md').is_file())

        missing = self.call('status', '3002', 'S999', ok=False)[1]
        self.assertEqual(missing['error_code'], 'staff_number_unknown')
        orphan = self.call('status', '3002', 'S041', ok=False)[1]
        self.assertEqual(orphan['error_code'], 'staff_number_history_unregistered')
        wake_orphan = self.call('wake', 'status', '3002', 'S041', ok=False)[1]
        self.assertEqual(wake_orphan['error_code'], 'staff_number_history_unregistered')
        peers_orphan = self.call('peers', '3002', 'S041', ok=False)[1]
        self.assertEqual(peers_orphan['error_code'], 'staff_number_history_unregistered')
        direct = self.call('peers', '3002', '2002-s001', ok=False)[1]
        self.assertEqual(direct['error_code'], 'home_agent_unknown')

        cat_args = paos.build_parser().parse_args([
            '--installation-file', str(self.install), 'cat', 'join', 'room',
            '--home', 'S041'])
        with self.assertRaises(paos.CliError) as raised:
            paos.execute(cat_args, ProjectRegistry(self.install),
                         installation_path=self.install)
        self.assertEqual(raised.exception.error_code, 'staff_number_history_unregistered')

    def test_peers_and_team_use_local_roster(self):
        for command in ('peers','team'):
            r=self.call(command,'3002','3002-s001')[1]
            self.assertIn('3002-s002',json.dumps(r))

    def test_roster_summary_distinguishes_membership_from_availability(self):
        """在队、暂停和在线是不同的事实。查同事也不能把安装支持算成项目成员。"""
        (self.root / 'numbers.json').write_text(json.dumps({
            '3002-s001': 'S032', '3002-s002': 'S029', 'rooter-001': 'S035',
        }), encoding='utf-8')
        (self.vault / 'TEAM.md').write_text(
            '## 当前成员\n### S032\n- 成员状态：在队\n### S029\n- 成员状态：暂停\n',
            encoding='utf-8')
        flags = ('3002', 'S032', '--summary', '--probe')
        team = self.call('team', *flags)[1]
        peers = self.call('peers', *flags)[1]
        self.assertEqual([row['staff_number'] for row in team['agents']], ['S032', 'S029'])
        self.assertEqual([row['staff_number'] for row in peers['peers']], ['S029'])
        self.assertEqual(team['schema'], 'paos-contact/v2')
        self.assertEqual(peers['schema'], 'paos-peers/v2')
        self.assertIn('meta', team)
        self.assertNotIn('meta', peers)
        self.assertEqual(team['installation_support'], peers['installation_support'])
        support, = peers['installation_support']
        self.assertEqual(support['contact_hint'], 'wake status rooter S035')
        for row in (team['agents'][1], peers['peers'][0]):
            self.assertEqual(row['member_status'], '暂停')
            contact = row['runtime_contact']
            self.assertEqual(contact['state_basis'], 'probe_never_run')
            self.assertIsNone(contact['checked_at'])
            self.assertEqual(contact['online_state'], 'unknown')

    def test_peers_text_keeps_the_caller_label_when_the_caller_is_not_a_row(self):
        """无员工号时不冒用同事的号码，有号码时也不能用历史工位名做标题。"""
        for label in ('员工号未登记', 'S032'):
            if label == 'S032':
                (self.root / 'numbers.json').write_text(
                    json.dumps({'3002-s001': label, '3002-s002': 'S029'}), encoding='utf-8')
            output = io.StringIO()
            with contextlib.redirect_stdout(output):
                code = paos.main(['--installation-file', str(self.install),
                                  'peers', '3002', '3002-s001', '--summary'])
            self.assertEqual(code, 0)
            text = output.getvalue()
            self.assertEqual(text.splitlines()[0], f'PAOS peers — {label} @ 3002')
            self.assertIn('Home 3002-s002', text)
            self.assertNotIn('Home 3002-s001', text)
            self.assertNotIn('Installation locator:', text)

    def test_rooter_can_read_registered_roster_without_joining_or_redirecting_it(self):
        """Rooter 在项目外查同事时，排除本人不应误删项目负责人。"""
        peers = self.call('peers', '3002', 'rooter-001')[1]
        self.assertEqual([row['agent_id'] for row in peers['peers']], self.project['homes'])
        for command in ('team', 'peers'):
            code, refusal = self.call(command, '3002', 'rooter-001', '--root', str(self.rooter), ok=False)
            self.assertEqual(code, 1)
            self.assertEqual(refusal['error_code'], 'project_root_mismatch')

    def test_wake_status_does_not_require_server(self):
        self.assertEqual(self.call('wake','status','3002','3002-s001')[1]['agent_id'],'3002-s001')

    def test_read_commands_do_not_change_files(self):
        def snapshot():
            return {str(p.relative_to(self.root)): hashlib.sha256(p.read_bytes()).hexdigest()
                    for p in self.root.rglob('*') if p.is_file()}
        before=snapshot()
        for args in [('health',),('orient','3002','3002-s001'),('inbox','3002','3002-s001'),
                     ('project','show','3002'),('library','search','会议')]:self.call(*args)
        self.assertEqual(before,snapshot())

    def test_no_inherited_native_binding(self):
        # The new registration cannot carry original-machine Runtime metadata.
        self.project['runtime_session']={'session_id':'old-machine-id'}
        self.save_project()
        self.assertEqual(self.call('project','show','3002',ok=False)[1]['error_code'],'project_schema_invalid')
        del self.project['runtime_session'];self.save_project()
        rc,r=self.call('wake','bind','3002','3002-s001','--driver','codex',ok=False)
        self.assertNotEqual(rc,0);self.assertEqual(r['error_code'],'wake_native_session_missing')

    def test_cat_is_explicit_external_transport(self):
        self.install.unlink()
        with patch.object(paos.RestClient,'request',return_value={'ok':True,'rooms':[]}) as http:
            self.call('cat','list')
            http.assert_called_once_with('GET','/api/rooms')

    def test_registered_staff_first_mail_and_retry(self):
        (self.root / 'numbers.json').write_text('{}', encoding='utf8')
        import paos_inbox as inbox
        self.call('project', 'home-add', '3002', 'S841', '--expected-fingerprint',
                  hashlib.sha256(self.record.read_bytes()).hexdigest())
        home = self.vault / 'Workstations/S841'
        db = self.data / 'mail/project-3002/inbox/S841.sqlite3'
        args = ('workstation', 'init', '3002', 'S841')
        # The first attempt leaves a complete empty store but no published Home.
        with patch('paos_inbox_migrate._atomic_create', side_effect=PermissionError('busy')):
            rc, error = self.call(*args, ok=False)
        self.assertNotEqual(rc, 0)
        self.assertFalse(home.exists())
        self.assertTrue(db.is_file())
        self.call(*args)
        self.assertEqual(inbox.database(home), db)
        self.call('agent', 'send', '3002', '--to', 'S841', '--subject', 'first',
                  '--message-id', 'first-contact', '--body', 'original')
        self.assertFalse(list((home / 'mailbox').glob('*.md')))
        # The System kit adds only its README. Notices still live exclusively in SQLite.
        expected = ['README.md'] if (Path(__file__).resolve().parents[2] / 'Project-Template').is_dir() else []
        self.assertEqual([f.name for f in (home / 'notices').glob('*.md')], expected)
        self.assertIn('original', self.call('mail', 'read', '3002', 'S841', 'first-contact')[1]['markdown'])
        notice = self.call('attention', 'source-status', '3002', 'S841',
                           '--source-kind', 'mail', '--source-ref', 'first-contact')[1]['notice']
        self.assertEqual(notice['source_ref'], 'first-contact')
        (home / 'ENTRY.md').write_text('handwritten', encoding='utf8')
        originals = [home / name for name in ('ENTRY.md', 'TODO.md', inbox.MARKER)] + [db]
        before = [p.read_bytes() for p in originals]
        self.call(*args)
        self.assertEqual(before, [p.read_bytes() for p in originals])

    def test_first_station_in_registered_project_with_reserved_folder(self):
        import paos_inbox as inbox
        (self.root / 'numbers.json').write_text('{}', encoding='utf8')
        vault = self.root / 'second'
        home = vault / 'Workstations/S842'
        home.mkdir(parents=True)
        self.call('project', 'register', '3003', '--root', str(vault), '--coordinator', 'S842')
        self.call('workstation', 'init', '3003', 'S842')
        self.assertEqual(inbox.database(home), self.data / 'mail/project-3003/inbox/S842.sqlite3')
        self.call('agent', 'send', '3003', '--to', 'S842', '--message-id', 'first-in-project',
                  '--subject', 'subject', '--body', 'first')
        self.assertFalse(list((home / 'mailbox').glob('*.md')))
        if (Path(__file__).resolve().parents[2] / 'Project-Template').is_dir():
            for name in ('contact.py', 'STATUS.md', 'CONTACT.md', 'notices/antigravity.py', 'notices/README.md'):
                self.assertTrue((home / name).is_file(), name)
            self.assertIn('ONBOARD', (home / 'TODO.md').read_text(encoding='utf8'))
        self.assertFalse(list((home / 'notices').glob('notice-*.md')))
        self.assertIn('first', self.call('mail', 'read', '3003', 'S842', 'first-in-project')[1]['markdown'])

    def test_init_does_not_switch_legacy_mail(self):
        (self.root / 'numbers.json').write_text('{}', encoding='utf8')
        import paos_inbox as inbox
        home = self.vault / 'Workstations/3002-s001'
        original = home / 'mailbox/existing.md'
        original.write_bytes(b'old mail')
        self.call('workstation', 'init', '3002', '3002-s001')
        self.assertIsNone(inbox.database(home))
        self.assertEqual(original.read_bytes(), b'old mail')

    def test_minimal_registered_home_can_be_initialized(self):
        self.project['homes'].append('3002-s003');self.save_project()
        config=json.loads(self.install.read_text(encoding='utf-8'));config['agent_numbers_config']=''
        self.install.write_text(json.dumps(config),encoding='utf-8')
        self.call('workstation','init','3002','3002-s003','--objective','接续实际工作')
        path=self.vault/'Workstations/3002-s003/TODO.md'
        self.assertEqual(parse_todo(path.read_text(encoding='utf-8'))['schema'],'paos-todo/v4')
        self.call('orient','3002','3002-s003')

    def test_malformed_coordinator_is_explicit_error(self):
        self.project['coordinator_home_id']=[];self.save_project()
        rc,r=self.call('project','show','3002',ok=False)
        self.assertNotEqual(rc,0);self.assertEqual(r['error_code'],'project_coordinator_invalid')


    def test_register_creates_minimal_one_home_without_any_project_report(self):
        self.record.unlink()
        out=self.call('project','register','3002','--root',str(self.vault),
                      '--coordinator','3002-s001')[1]
        self.assertTrue(out['created'])
        stored=json.loads(self.record.read_text(encoding='utf-8'))
        self.assertEqual(stored['homes'],['3002-s001'])
        self.assertEqual(set(stored),{'schema','id','root_path','homes','coordinator_home_id'})
        self.assertEqual(self.call('project','show','3002')[1]['project'],stored)

    def test_register_existing_same_bytes_is_noop_but_conflict_is_not_overwritten(self):
        before=self.record.read_bytes()
        out=self.call('project','register','3002','--root',str(self.vault),
                      '--coordinator','3002-s001','--home','3002-s002')[1]
        self.assertFalse(out['created'])
        self.assertEqual(before,self.record.read_bytes())
        rc,r=self.call('project','register','3002','--root',str(self.vault),
                      '--coordinator','3002-s002',ok=False)
        self.assertNotEqual(rc,0)
        self.assertEqual(r['error_code'],'project_already_registered')
        self.assertEqual(before,self.record.read_bytes())

    def test_add_registered_home_then_init_and_deliver_without_core(self):
        before=self.record.read_bytes()
        result=self.call('project','home-add','3002','3002-s003',
                         '--expected-fingerprint',hashlib.sha256(before).hexdigest())[1]
        self.assertTrue(result['added'])
        self.assertEqual(Path(result['backup']).read_bytes(),before)
        record=self.call('project','show','3002')[1]['project']
        self.assertEqual(set(record),set(self.project))
        self.assertEqual(record['root_path'],self.project['root_path'])
        self.assertEqual(record['coordinator_home_id'],'3002-s001')
        self.assertEqual(record['homes'],['3002-s001','3002-s002','3002-s003'])
        home=self.vault/'Workstations/3002-s003'
        self.assertFalse(home.exists())
        config=json.loads(self.install.read_text(encoding='utf-8'));config['agent_numbers_config']=''
        self.install.write_text(json.dumps(config),encoding='utf-8')
        self.call('workstation','init','3002','3002-s003')
        self.assertEqual(parse_todo((home/'TODO.md').read_text(encoding='utf-8'))['home_id'],'3002-s003')
        self.call('agent','send','3002','--to','3002-s003','--subject','新成员接续',
                  '--body','实读本人Home','--message-id','new-home-intake')
        self.assertFalse((home/'mailbox/new-home-intake.md').exists())
        self.assertFalse(list((home/'notices').glob('notice-*.md')))
        report = self.call('mail', 'read', '3002', '3002-s003', 'new-home-intake')[1]
        self.assertIn('实读本人Home', report['markdown'])
        current=self.record.read_bytes()
        result=self.call('project','home-add','3002','3002-s003',
                         '--expected-fingerprint',hashlib.sha256(current).hexdigest())[1]
        self.assertFalse(result['added']);self.assertEqual(self.record.read_bytes(),current)

    def test_add_home_rejects_stale_fingerprint_and_cross_project_id(self):
        before=self.record.read_bytes()
        for member,fp,error in [('3002-s003','0'*64,'project_fingerprint_conflict'),
                                ('3003-s003',hashlib.sha256(before).hexdigest(),'project_members_invalid')]:
            with self.subTest(member=member):
                rc,result=self.call('project','home-add','3002',member,
                                    '--expected-fingerprint',fp,ok=False)
                self.assertNotEqual(rc,0);self.assertEqual(result['error_code'],error)
                self.assertEqual(self.record.read_bytes(),before)
        self.assertFalse((self.records/'.backups').exists())

    def test_register_refuses_missing_vault_and_does_not_make_registry(self):
        self.record.unlink()
        rc,r=self.call('project','register','3002','--root',str(self.root/'not-existing'),
                       '--coordinator','3002-s001',ok=False)
        self.assertNotEqual(rc,0)
        self.assertEqual(r['error_code'],'project_root_invalid')
        self.assertFalse(self.record.exists())

    def test_register_never_overwrites_original_v3_project_file(self):
        legacy={'schema':'paos-project/v3','id':'3002','human':{'original_requirement':'must retain'}}
        self.record.write_text(json.dumps(legacy),encoding='utf-8')
        before=self.record.read_bytes()
        rc,r=self.call('project','register','3002','--root',str(self.vault),
                       '--coordinator','3002-s001',ok=False)
        self.assertNotEqual(rc,0)
        self.assertEqual(r['error_code'],'project_schema_invalid')
        self.assertEqual(self.record.read_bytes(),before)

    def test_register_rejects_invalid_home_and_duplicate_member(self):
        self.record.unlink()
        for extra in (('3002-s002','3002-s002'),('3003-s001',),('rooter-001',)):
            with self.subTest(extra=extra):
                rc,r=self.call('project','register','3002','--root',str(self.vault),
                               '--coordinator','3002-s001',*sum((['--home',h] for h in extra),[]),ok=False)
                self.assertNotEqual(rc,0)
                self.assertEqual(r['error_code'],'project_members_invalid')
                self.assertFalse(self.record.exists())


if __name__=='__main__':unittest.main()
