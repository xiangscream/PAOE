"""两次真实登记，沿恢复与同事查询核对项目原件。"""
import json
import unittest
from pathlib import Path

import test_workspace as local
from paos_agents_common import inspect_target, source_block
from paos_todo import parse_todo


class PrepareProject(unittest.TestCase):
    def setUp(self):
        f = local.Workspace()
        f.setUp()
        self.addCleanup(f.doCleanups)
        self.cli = f.cli
        self.project = f.root / '空项目 甲'
        self.project.mkdir()
        self.system = f.system
        self.cli('install', 'workspace', f.workspace)
        self.install = f.install
        self.config = json.loads(f.install.read_bytes())
        self.cli('project', 'register', '3003', '--root', self.project, '--coordinator', 'S842')

    def init(self, staff, *args):
        return self.cli('workstation', 'init', '3003', staff, '--prepare-project', *args)

    def test_two_real_homes_read_each_other_without_extra_work(self):
        self.init('S842')
        self.cli('project', 'home-add', '3003', 'S843')
        self.init('S843', '--role', '校对原文')
        self.assertEqual({p.name for p in self.project.iterdir()},
                         {'INDEX.md', 'AGENTS.md', 'TEAM.md', 'HISTORY.md', 'Workstations'})
        agents = self.project / 'AGENTS.md'
        source = source_block(self.system / 'Project-Template/AGENTS.md')
        self.assertEqual(inspect_target('3003', agents, source).status, 'in-sync')
        text = agents.read_text('utf8')
        self.assertIn('Workflow Catalog', text)
        self.assertIn('内容首页', text)
        self.assertNotIn('[共同背景]', text)
        for staff, peer, duty in [('S842', 'S843', '校对原文'), ('S843', 'S842', 'Coordinator')]:
            home = self.project / 'Workstations' / staff
            tasks = parse_todo((home / 'TODO.md').read_text('utf8'))['tasks']
            self.assertEqual([task['id'] for task in tasks], ['ONBOARD'])
            self.assertTrue(Path(tasks[0]['source_refs'][0].split('#')[0]).is_file())
            self.cli('orient', '3003', staff, '--read')
            ctx = self.cli('context', 'read', staff, '--reason', 'resume')
            self.assertEqual(ctx['missing'], [])
            self.assertTrue({'guide', 'role', 'project', 'entry', 'current'} <= {d['kind'] for d in ctx['documents']})
            peers = self.cli('peers', '3003', staff)['peers']
            self.assertEqual([(p['agent_id'], p['role_summary']) for p in peers], [(peer, duty)])

    def test_repeat_preserves_notes_and_completes_only_missing_member_links(self):
        for name in ('AGENTS.md', 'INDEX.md', 'HISTORY.md'):
            (self.project / name).write_bytes(b'# Owner\r\n')
        team = self.project / 'TEAM.md'
        team.write_text('# 原有\n## 当前成员\n### S842\n- 职责：手工分工\n'
                        '## 其他\n手写保留\n', encoding='utf8')
        self.init('S842', '--role', '不得替换原分工')
        before = {p: p.read_bytes() for p in self.project.rglob('*.md')}
        self.init('S842', '--role', '不得新增另一行')
        self.assertEqual(before, {p: p.read_bytes() for p in self.project.rglob('*.md')})
        text = team.read_text('utf8')
        self.assertIn('职责：手工分工', text)
        self.assertNotIn('不得', text)
        self.assertTrue(text.endswith('## 其他\n手写保留\n'))
        for key in ('### S842', 'Workstations/S842/ENTRY.md', 'Workstations/S842/TODO.md'):
            self.assertEqual(text.count(key), 1)
        for name in ('AGENTS.md', 'INDEX.md', 'HISTORY.md'):
            self.assertEqual((self.project / name).read_bytes(), b'# Owner\r\n')

    def test_unregistered_resources_have_no_dead_links(self):
        self.config.pop('experience_root')
        self.config['library_roots_config'] = str(self.project.parent / 'not-configured.json')
        self.install.write_text(json.dumps(self.config), encoding='utf8')
        self.init('S842')
        text = (self.project / 'AGENTS.md').read_text('utf8')
        self.assertNotIn('[共同背景]', text)
        self.assertNotIn('[Workflow Catalog]', text)
        self.assertEqual(self.cli('context', 'read', 'S842', '--reason', 'resume')['missing'], [])

    def test_registered_background_is_read_and_missing_original_still_fails(self):
        original = Path(self.config['experience_root']) / 'Background/共同背景.md'
        original.write_text('已核原文', encoding='utf8')
        self.init('S842')
        result = self.cli('context', 'read', 'S842', '--reason', 'resume')
        self.assertEqual([d['body'] for d in result['documents'] if d['kind'] == 'background'], ['已核原文'])
        original.unlink()
        from paos_context import read_context
        from paos_attention_home import resolve_home_by_registry
        home = resolve_home_by_registry('S842', installation_file=str(self.install))
        got = read_context(home, staff_number='S842')
        self.assertIn('background', [row['kind'] for row in got['missing']])
