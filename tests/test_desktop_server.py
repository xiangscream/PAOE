"""Offline HTTP contract tests. No registered machine, active app or public URL."""
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from hashlib import sha256
from http.client import HTTPConnection
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
from threading import Thread
import unittest
from unittest.mock import patch
from urllib.parse import urlencode, quote, urlsplit

CORE = Path(__file__).resolve().parents[1] / 'Core'
SCRIPTS = CORE / 'code/paoe/scripts'
sys.path.insert(0, str(SCRIPTS))
if os.name == 'nt':
    from paos_desktop_server import create_server
    from paos_presence import report


def tree(root):
    return {p.relative_to(root): p.read_bytes() if p.is_file() else None
            for p in root.rglob('*')}


@unittest.skipUnless(os.name == 'nt', 'Windows desktop and native file events')
class DesktopTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.base = Path(temporary.name).resolve()
        self.install = self.base / '中文 路径/installation.json'
        profile = self.base / 'isolated'
        profile.mkdir()
        env = patch.dict(os.environ, {
            'PAOS_INSTALLATION_FILE': str(profile / 'not-selected.json'),
            'USERPROFILE': str(profile), 'HOME': str(profile), 'XDG_STATE_HOME': str(profile),
            'CODEX_HOME': str(profile / 'codex'), 'DSH_HOME': str(profile / 'dsh'),
            'APPDATA': str(profile), 'LOCALAPPDATA': str(profile)})
        env.start()
        self.addCleanup(env.stop)
        self.folder = self.base / '工作区'
        self.data = self.folder / 'Data'
        self.project = self.base / '真实 空格'
        self.file = self.project / 'Works/一份 #原稿.md'
        self.ref = dict(pid='1001', ref=quote('Works/' + self.file.name))
        self.ui = self.base / 'static'
        (self.ui / 'desktop').mkdir(parents=True)
        (self.ui / 'desktop/index.html').write_bytes(b'<!doctype html>desktop')
        (self.ui / 'desktop/app.mjs').write_bytes(b'export default 1')
        (self.ui / 'reader.py').write_bytes(b'raise AssertionError("untrusted")')
        (self.ui / 'private.json').write_text('{}')
        skin = self.ui / 'skins/swiss-light'
        skin.mkdir(parents=True)
        (skin / 'skin.json').write_text('{"id":"swiss-light"}')
        (skin / 'tokens.css').write_text(':root{}')
        self.start()
        self.addCleanup(self.finish)

    def start(self, readonly=False):
        self.server = create_server(installation_file=self.install, board_root=self.ui,
                                    runtime_dir=self.base / 'runtime', readonly=readonly)
        self.thread = Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()

    def finish(self):
        if self.thread.is_alive():
            self.server.shutdown()
        self.thread.join(3)
        self.server.server_close()
        self.assertFalse(self.thread.is_alive())
        self.assertFalse(self.server.app.events.thread.is_alive())

    def request(self, path, body=None, *, method=None, headers=None, auth=True):
        conn = HTTPConnection('127.0.0.1', self.server.server_port, timeout=12)
        fields = {'Content-Type': 'application/json'}
        if auth:
            fields['X-PAOE-Token'] = self.server.token
        fields.update(headers or {})
        raw = json.dumps(body, ensure_ascii=False).encode() if body is not None else None
        try:
            conn.request(method or ('GET' if body is None else 'POST'), path, raw, headers=fields)
            response = conn.getresponse()
            return response.status, response.headers, response.read()
        finally:
            conn.close()

    def api(self, path, body=None, *, status=200, **args):
        code, _, data = self.request('/api/' + path, body, **args)
        self.assertEqual(code, status, (path, data.decode('utf8')[:300]))
        return json.loads(data)

    def rpc(self, op, value=None):
        return self.api('rpc', dict(op=op, value=value))['value']

    def init(self, **updates):
        params = dict(system_root=str(self.folder), projects=[dict(path=str(self.project))])
        return self.api('setup/init', {**params, **updates})['state']

    def test_checklist_locates_only_registered_works(self):
        self.init()
        self.file.write_text("work", encoding="utf8")
        self.assertEqual(self.rpc("preview",self.ref)["path"],str(self.file))
        outside = self.base/"Development/Checks/S070.md"
        outside.parent.mkdir(parents=True)
        outside.write_text("private",encoding="utf8")
        for ref, message in [(str(outside), "复制原位置"), (outside.as_uri(),"复制原位置"),
                             ("Works/moved.md", "移走"), ("../Checks/test.txt","Works")]:
            reply = self.api("rpc", dict(op="preview",value=dict(pid="1001",ref=ref)),status=400)
            self.assertIn(message,reply["error"])
            self.assertNotIn("private",str(reply))

    def test_auth_session_one_use_origin_host_and_unauthenticated_reads(self):
        self.assertEqual(self.server.server_address[0], '127.0.0.1')
        health = self.api('health', auth=False)
        self.assertEqual(set(health), {'ok', 'version', 'mode', 'pid', 'initialized', 'readonly'})
        self.assertFalse(health['initialized'])
        for method in ['GET', 'POST', 'DELETE', 'PUT']:
            denied = self.api('setup/state', method=method, auth=False, status=401)
            self.assertEqual(denied, dict(ok=False, error='unauthorized'))
        ticket = dict(token=self.server.issue_token())
        for bad in [{'Host': 'foreign.invalid'}, {'Origin': 'https://other.invalid'},
                    {'Origin': 'http://127.0.0.1:1'}, {'Origin': 'null'},
                    {'Sec-Fetch-Site': 'cross-site'}]:
            self.api('auth/session', ticket, headers=bad, status=401)
            self.api('setup/init', {}, headers=bad, status=401)
        code, headers, _ = self.request('/api/auth/session', ticket, auth=False,
                                        headers={'Origin': self.server.origin})
        self.assertEqual(code, 200)
        cookie = headers['Set-Cookie']
        for part in ['HttpOnly', 'Path=/', 'SameSite=Strict']:
            self.assertIn(part, cookie)
        self.assertNotIn(ticket['token'], cookie)
        self.api('auth/session', ticket, status=401)
        self.api('setup/state', headers={'Cookie': cookie.split(';')[0]}, auth=False)
        self.api('setup/state', headers={'X-PAOE-Token': ticket['token']}, status=401)
        self.assertFalse(self.install.exists())

    def test_static_assets_not_code_or_private_files(self):
        code, headers, raw = self.request('/', auth=False)
        self.assertEqual((code, raw), (200, b'<!doctype html>desktop'))
        self.assertIn("connect-src 'self'", headers['Content-Security-Policy'])
        self.assertEqual(self.request('/desktop/app.mjs')[1]['Content-Type'], 'text/javascript')
        for path in ['/private.json', '/reader.py', '/desktop/%2e%2e/private.json',
                     '/host/%5c../private.json', '/desktop/index.html%3ax.js']:
            self.assertEqual(self.request(path)[0], 404, path)
        self.assertEqual(self.api('skins')['active'], 'swiss-light')
        self.api('skins/active', dict(id='../private'), status=400)

    def test_html_response_is_opaque_and_scoped_to_the_opened_works_version(self):
        self.init()
        original = self.project/'Works/原件 #动画.html'
        html = '<!doctype html><p id="a">正文</p><script>document.title="已动"</script>'
        original.write_text(html, encoding='utf-8-sig')
        doc = self.rpc('preview', dict(pid='1001', ref='Works/' + quote(original.name) + '#a'))
        query = dict(pid=doc['pid'], ref=doc['url'], version=doc['version'])
        endpoint = '/api/preview/html?'
        path = endpoint + urlencode(query)
        self.assertEqual(self.request(path, auth=False)[0], 401)
        self.assertEqual(self.request(path, headers={'Origin': 'null'})[0], 401)
        self.assertEqual(self.request(path, headers={'Origin': 'https://example.invalid'})[0], 401)
        code, headers, data = self.request(path)
        self.assertEqual((code, data), (200, html.encode()))
        self.assertEqual(headers['Content-Type'], 'text/html; charset=utf-8')
        policy = headers['Content-Security-Policy'].split('; ')
        self.assertIn('sandbox allow-scripts', policy)
        self.assertIn("default-src 'none'", policy)
        self.assertIn("connect-src 'none'", policy)
        self.assertIn("script-src 'unsafe-inline'", policy)
        self.assertIn('frame-ancestors ' + self.server.origin, policy)
        self.assertNotIn('allow-same-origin', headers['Content-Security-Policy'])
        self.assertNotIn('Set-Cookie', headers)
        self.assertNotIn(self.server.token.encode(), data)
        main_policy = self.request('/')[1]['Content-Security-Policy']
        self.assertIn("script-src 'self';", main_policy)
        self.assertIn("frame-ancestors 'none'", main_policy)
        self.assertNotIn("script-src 'unsafe-inline'", main_policy)
        self.assertEqual(self.request(path, method='HEAD')[2], b'')
        for change in [dict(ref='INDEX.md'), dict(ref='Works/../INDEX.md'),
                       dict(ref='Works/not-html.md'), dict(ref='https://example.invalid/a.html'),
                       dict(pid='9999'), dict(ref='Works/.hidden.htm')]:
            self.assertEqual(self.request(endpoint + urlencode({**query, **change}))[0], 400)
        self.finish()
        self.start(readonly=True)
        self.assertEqual(self.request(path)[2], html.encode())
        original.write_text(html + '<p>变更</p>', encoding='utf8')
        self.assertEqual(self.request(path)[0], 409)

    def test_setup_three_existing_folders_repeat_add_home_and_preserve_user_notes(self):
        self.project.mkdir()
        originals = {'AGENTS.md': b'personal', 'INDEX.md': b'# first', 'topic.txt': b'memo'}
        for name, content in originals.items():
            (self.project / name).write_bytes(content)
        self.assertFalse(self.api('setup/state')['initialized'])
        projects = [dict(path=str(path), name=path.name) for path in
                    (self.project, self.base / '第二项', self.folder / 'Projects/第三项')]
        result = self.init(projects=projects)
        self.assertEqual(result['projects'], self.init(projects=projects)['projects'])
        self.assertEqual([item['homes'] for item in result['projects']], [['S001'], ['S002'], ['S003']])
        self.assertEqual(len(self.rpc('snapshot')['people']), 3)
        self.assertEqual(len(self.rpc('snapshot', ['S001'])['reads']), 1)
        for name, content in originals.items():
            self.assertEqual((self.project / name).read_bytes(), content)
        member = dict(project_id='1001', staff='S010', role='复核')
        self.api('setup/workstation', member)
        self.api('setup/workstation', member)
        self.assertTrue((self.project / 'Workstations/S010/TODO.md').exists())
        self.assertEqual(len(self.rpc('snapshot')['people']), 4)
        self.api('setup/workstation', dict(member, project_id='1002'), status=400)
        self.assertFalse((self.base / 'isolated/not-selected.json').exists())
        self.assertFalse((self.base / 'isolated/.paos').exists())

    def test_local_command_works_in_chinese_path_without_path_variable(self):
        self.init()
        shell = Path(os.environ['SystemRoot'])/'System32/cmd.exe'
        # The disposable workspace has no binding to the developer's host.
        env = dict(os.environ, PATH='')
        for key in ('CODEX_THREAD_ID', 'OPENCODE_SESSION_ID', 'DSH_SESSION_ID'):
            env.pop(key, None)
        cmd = self.install.parent/'bin/paos.cmd'
        run = subprocess.run([shell, '/d', '/c', 'call', cmd, '--json', 'task', 'new', 'S001',
                              '--title', '第一次任务', '--next', '打开原件'],
                             env=env, capture_output=True, timeout=15)
        self.assertEqual(run.returncode, 0, run.stderr)
        self.assertFalse(run.stderr)
        self.assertTrue(json.loads(run.stdout)['ok'])

    def test_preflight_batch_before_creating_a_workspace(self):
        for bad in [self.project, self.project/'child', self.data, self.ui.parent, SCRIPTS]:
            self.api('setup/init', dict(system_root=str(self.folder),
                     projects=[dict(path=str(self.project)), dict(path=str(bad))]), status=400)
            self.assertFalse(self.folder.exists())
            self.assertFalse(self.project.exists())
            self.assertFalse(self.install.exists())
        self.init(projects=[])
        self.assertEqual(self.api('setup/state')['projects'], [])
        row = self.api('setup/project', dict(path=str(self.project), id='2101', name='初次接入',
                       create_home=dict(staff='S019', role='资料主责')))['project']
        self.assertEqual((row['name'], row['homes']), ('初次接入', ['S019']))
        self.api('setup/init', dict(system_root=str(self.base/'替换')), status=400)

    def test_readonly_no_side_records_or_silent_writes(self):
        self.init()
        self.finish()
        self.start(readonly=True)
        previous = tree(self.base)
        self.assertTrue(self.api('health')['readonly'])
        self.assertTrue(self.api('setup/state')['readonly'])
        self.assertEqual(len(self.rpc('snapshot')['people']), 1)
        self.rpc('layout')
        self.api('memory/search?q=topic')
        self.api('services/cat/status', {})
        for path in ['file/save', 'setup/init', 'setup/project', 'setup/workstation', 'setup/pick',
                     'services/mint/start', 'services/watch/config', 'services/dot/stop',
                     'skins/active', 'mint/arm', 'mint/cancel']:
            self.api(path, {}, status=403)
        for op in ['contact', 'feedback', 'resend', 'remind', 'place', 'measure', 'cat_post']:
            self.api('rpc', dict(op=op, value={}), status=403)
        self.api('highlight', method='DELETE', status=403)
        self.api('shutdown', dict(stop_background=True))
        self.thread.join(3)
        self.assertFalse(self.thread.is_alive())
        self.assertEqual(previous, tree(self.base))

    def test_concurrent_http_save_returns_current_text_and_digest_to_other_editor(self):
        self.init()
        self.file.write_bytes(b'first')
        doc = self.rpc('preview', self.ref)
        self.assertEqual(doc['sha256'], sha256(b'first').hexdigest())
        self.assertEqual(doc['active_collaborators'], [])
        self.assertEqual(doc['mtime_ns'], self.file.stat().st_mtime_ns)
        def save(text):
            request = dict(pid='1001', ref=doc['url']+'#paragraph', base_sha256=doc['sha256'], content=text)
            code, _, result = self.request('/api/file/save', request)
            return code, json.loads(result)
        with ThreadPoolExecutor(4) as pool:
            saved = list(pool.map(save, ['柑橘', '香蕉', '苹果', '草莓']))
        self.assertEqual(sorted(code for code, _ in saved), [200, 409, 409, 409])
        current = self.file.read_bytes()
        for code, row in saved:
            digest = sha256(current).hexdigest()
            if code == 409:
                self.assertEqual(row, dict(ok=False, error='conflict', current_sha256=digest,
                                           current_text=current.decode()))
            else:
                stamp = self.file.stat().st_mtime_ns
                self.assertEqual(row, dict(ok=True, sha256=digest, mtime_ns=stamp,
                                           version=f'{stamp}-{len(current)}'))
        self.assertEqual(list(self.file.parent.iterdir()), [self.file])

    def test_media_range_and_reject_unregistered_files(self):
        self.init()
        file = self.project / 'Works/示例.mp4'
        file.write_bytes(b'0123456789')
        doc = self.rpc('preview', dict(pid='1001', ref=file.as_uri()))
        self.assertEqual(doc['sha256'], sha256(file.read_bytes()).hexdigest())
        self.assertEqual(doc['mtime_ns'], file.stat().st_mtime_ns)
        path = '/api/media?' + urlencode(dict(pid='1001', ref=file.as_uri()))
        status, headers, data = self.request(path, headers={'Range': 'bytes=1-3'})
        self.assertEqual((status, headers['Content-Range'], data), (206, 'bytes 1-3/10', b'123'))
        self.assertEqual(self.request(path, headers={'Range': 'bytes=-3'})[2], b'789')
        self.assertEqual(self.request(path, headers={'Range': 'bytes=9-'})[2], b'9')
        self.assertEqual(self.request(path, headers={'Range': 'bytes=10-'})[0], 416)
        self.assertEqual(self.request(path, method='HEAD')[1]['Content-Type'], 'video/mp4')
        self.assertEqual(self.request(path, auth=False)[0], 401)
        self.file.write_bytes(b'private')
        self.api('media?' + urlencode(self.ref), status=400)
        for ref in ['Works/../AGENTS.md', 'Works/log.md:stream.md', 'Works/.private.md',
                    self.install.as_uri(), 'file://outside/share/a.md', 'file:////remote/file.md']:
            target = dict(pid='1001', ref=ref)
            self.api('file/save', dict(target, content='new', base_sha256='old'), status=400)
            self.api('rpc', dict(op='preview', value=target), status=400)
        with patch('os.startfile') as opened:
            self.api('open', dict(path=str(self.file), url=self.file.as_uri(), whole=True))
            self.api('open', dict(url='https://example.invalid/doc'))
            self.api('open', dict(url='obsidian://open?vault=System'))
            for url in ['http://example.invalid/', 'javascript:alert(1)', 'obsidian://advanced-uri?cmd=any',
                        'obsidian://system-board?vault=System', 'obsidian://paoe-lite?vault=Demo',
                        'file://remote/file.md', 'https://bad:password@example.invalid']:
                self.api('open', dict(url=url, path=str(self.file)), status=400)
            self.assertEqual(opened.call_count, 3)

    def test_live_mint_and_memory_and_method_routes(self):
        self.init()
        at = (datetime.now(timezone.utc) + timedelta(days=1)).isoformat(timespec='seconds')
        arm = dict(home='S001', task='ONBOARD', note='回原稿', at=at)
        point = self.api('mint/arm', arm)['checkpoint_id']
        def first():
            return self.api('mint/reminders?home=S001')['tasks'][0]['checkpoints'][0]
        self.assertEqual(first()['id'], point)
        self.assertEqual(first()['note'], '回原稿')
        self.api('mint/cancel', dict(arm, id=point))
        self.assertEqual(self.api('mint/reminders?home=S001')['tasks'][0]['checkpoints'], [])
        article = self.folder/'EXM/Topics/第一课.md'
        article.write_text('# 原件\n\n桌面协作与重载。', encoding='utf-8')
        match = self.api('memory/search?' + urlencode(dict(q='桌面协作', exact=1)))['results'][0]
        self.assertIn('桌面协作', self.api('memory/read?' + urlencode(dict(file=match['file'])))['text'])
        intake = self.folder/'EXM/Intake/初次深读.md'
        intake.parent.mkdir(exist_ok=True)
        intake.write_text('# 实拍\n\n室内收音复核。',encoding='utf8')
        result = self.api('memory/search?' + urlencode(dict(q='室内收音',exact=1)))['results'][0]
        self.assertEqual(Path(result['file']),intake)
        self.assertEqual(self.api('memory/read?'+urlencode(dict(file=result['file'])))['text'],
                         intake.read_text(encoding='utf8'))
        self.assertIn('室内收音',self.api('memory/read?'+urlencode(dict(file='Intake/初次深读.md')))['text'])
        self.api('memory/read?file=Intake/../Topics/other.md',status=400)
        self.api('memory/read?' + urlencode(dict(file=str(self.project/'INDEX.md'))), status=400)
        self.api('memory/read?file=Topics/../../private.md', status=400)
        for kind in ['skill', 'workflow', 'tool']:
            self.assertEqual(self.api('methods?kind='+kind)['items'], [])
        self.assertEqual(self.api('methods?kind=registered')['body'], '')
        self.api('skins/active', dict(id='swiss-light'))
        self.assertEqual(json.loads((self.data/'runtime/desktop/preferences.json').read_bytes())['active'],
                         'swiss-light')

    def test_desktop_reads_registered_methods_and_rechecks_the_original(self):
        self.init()
        cfg = json.loads(self.install.read_bytes())
        roots = json.loads(Path(cfg['library_roots_config']).read_bytes())
        workflow = Path(roots['workflow_root'])
        skill = Path(roots['skill_root'])
        (workflow / 'Workflows').mkdir(parents=True, exist_ok=True)
        (skill / 'proof').mkdir(parents=True)
        (workflow / 'Workflow流程库.md').write_text(
            '| 任务场景 | 首选入口与关键阶段直达 |\n| **WF-01** | [走查](Workflows/wf-check.md) |', encoding='utf8')
        (skill / 'Skill技能库.md').write_text('## 现行 active Skill\n- [校对](proof/校对.md)', encoding='utf8')
        (skill / 'proof/校对.md').write_text('[打开](SKILL.md)', encoding='utf8')
        for kind, ident, path in [('workflow', 'wf-check', workflow / 'Workflows/wf-check.md'),
                                  ('skill', 'proof', skill / 'proof/SKILL.md')]:
            path.write_text(f'---\nid: {ident}\nstatus: active\n---\n正文', encoding='utf8')
            url = 'methods?kind=' + kind
            self.assertEqual([row['id'] for row in self.api(url)['items']], [ident])
            self.assertEqual(self.api(url + '&id=' + ident)['body'].strip(), '正文')
            path.write_text(f'---\nid: {ident}\nstatus: retired\n---\n旧文', encoding='utf8')
            self.api(url + '&id=' + ident, status=400)

    def test_temporary_workers_optional_dot_and_shutdown(self):
        self.init()
        self.assertFalse(self.api('services/dot/config', {'action': 'profile'})['configured'])
        services = self.server.app.services
        self.addCleanup(services.close, stop_background=True)
        try:
            cat = self.api('services/cat/start', {})
            self.assertTrue(cat['running'])
            self.assertTrue(cat['endpoint'].startswith('http://127.0.0.1:'))
            self.assertEqual(cat['pid'], self.api('services/cat/start', {})['pid'])
            self.assertEqual(self.rpc('cat', dict(url='https://invalid.invalid/'))['rooms'], [])
            # A room without a Human seat must reject this post. Do not auto-join.
            room_server = HTTPConnection('127.0.0.1', urlsplit(cat['endpoint']).port, timeout=5)
            self.addCleanup(room_server.close)
            room_server.request('POST', '/api/rooms', json.dumps(dict(title='空房', created_by='S001')),
                                headers={'Content-Type': 'application/json'})
            room = json.loads(room_server.getresponse().read())['room']['id']
            post = dict(room=room, body='未入座，不发送', id='original-comment', notify=False)
            payload = dict(op='cat_post', value=post)
            denied = self.api('rpc', payload, status=400)
            self.assertEqual(denied['error_code'], 'sender_not_seated')
            self.assertNotIn('error_code', denied['error'])
            self.assertEqual(self.rpc('cat', dict(room=room))['messages'], [])
            uncertain = subprocess.CompletedProcess([], 1, '', '{"ok":false,"error_code":"unreachable"}')
            with patch('reader.subprocess.run', return_value=uncertain):
                self.assertNotIn('error_code', self.api('rpc', payload, status=400))
            self.api('services/watch/config', dict(background=False))
            running = self.api('services/mint/start', {})
            self.assertTrue(running['running'])
            self.assertFalse(running['background'])
            self.assertEqual(self.api('services/watch/status', {})['pid'], running['pid'])
            self.assertFalse(self.api('services/watch/stop', {})['running'])
            self.api('shutdown', dict(stop_background=True))
            self.thread.join(3)
            self.assertFalse(self.thread.is_alive())
            self.assertFalse(services.status('cat')['running'])
        finally:
            services.close(stop_background=True)

    def events(self):
        conn = HTTPConnection('127.0.0.1', self.server.server_port, timeout=6)
        self.addCleanup(conn.close)
        conn.request('GET', '/api/events', headers={'X-PAOE-Token': self.server.token})
        response = conn.getresponse()
        self.addCleanup(response.close)
        self.assertEqual(response.status, 200)
        self.assertEqual(response.headers.get_content_type(), 'text/event-stream')
        def event():
            name = response.fp.readline().decode().strip()
            data = response.fp.readline()
            self.assertTrue(name.startswith('event: '), name)
            self.assertTrue(data.startswith(b'data: '), data)
            self.assertEqual(response.fp.readline(), b'\n')
            return name[7:], json.loads(data[6:])
        self.assertEqual(event(), ('snapshot', {'changed': None}))
        return event

    def test_two_windows_subscribe_before_setup_and_get_windows_directory_changes(self):
        windows = [self.events(), self.events()]
        def both(name, data):
            for receive in windows:
                self.assertEqual(receive(), (name, data))
        self.init()
        both('snapshot', dict(changed=None))
        self.rpc('snapshot')
        self.file.write_bytes(b'hello')
        both('file_changed', self.ref)
        todo = self.project / 'Workstations/S001/TODO.md'
        with todo.open('ab') as stream:
            stream.write(b'\n')
        both('snapshot', dict(changed=['S001']))
        highlight = self.data / 'runtime/system-board/highlight.json'
        body = dict(nodes=['S001'], note='看这里')
        highlight.write_text(json.dumps(body), encoding='utf8')
        both('highlight', body)
        self.assertEqual(self.api('highlight'), body)
        self.api('highlight', method='DELETE')
        both('highlight', dict(nodes=[], note=''))
        self.api('services/cat/config', dict(background=False))
        both('service', dict(items=self.api('services')['items']))
        self.api('setup/wake', dict(home='S001', project_id='1001', action='bind',
                                     driver='codex', session_id='offline-test-session'))
        # Rebinding invalidates both windows' activity and contact snapshots.
        both('snapshot', dict(changed=None))
        first = report(self.data, 'S001', 'offline-test-session', 'offline-test-session', 'active')
        both('presence', {'S001': 'active'})
        report(self.data, 'S001', 'offline-test-session', 'offline-test-session', 'sleeping',
               generation=first['generation'])
        both('presence', {'S001': 'sleeping'})
        self.api('shutdown', {})
        self.thread.join(3)
        self.assertFalse(self.thread.is_alive())

    def wake(self, action, *, project_id='1001', home='S001', status=200, **fields):
        return self.api('setup/wake', dict(action=action, project_id=project_id, home=home, **fields),
                        status=status)

    def test_onboard_copy_and_repair_do_not_claim_another_session_or_clear_stop(self):
        self.init()
        state = self.wake('health')
        self.assertEqual(state['items'][0]['state'], 'unbound')
        before = tree(self.base)
        for driver in ['codex', 'opencode', 'antigravity', 'dsh']:
            text = self.wake('onboard_prompt', driver=driver)['prompt']
            for expected in [str(self.install), 'S001', driver, 'paos_wake_setup.py', 'ENTRY.md',
                             'TODO.md', 'STOP', 'AGENTS.md']:
                self.assertIn(expected, text)
        self.assertEqual(before, tree(self.base))
        self.api('setup/wake', {'action': 'repair'}, status=400)
        self.wake('onboard_prompt', home='S099', driver='codex', status=400)
        original = dict(driver='codex', session_id='local-1')
        self.assertEqual(self.wake('bind', **original)['status'], 'stored')
        store = self.data/'contact/native-targets.json'
        original_bytes = store.read_bytes()
        self.assertEqual(self.wake('bind', **original)['status'], 'unchanged')
        self.wake('bind', driver='codex', session_id='local-2', status=400)
        self.api('setup/workstation', dict(project_id='1001', staff='S010'))
        self.wake('bind', home='S010', status=400, **original)
        self.assertEqual(store.read_bytes(), original_bytes)
        health = self.wake('health')['items'][0]
        self.assertEqual(health['state'], 'needs_repair')
        self.assertFalse(health['auto_repairable'])
        self.assertIs(health['stopped'], False)
        cli = self.install.parent / 'bin/paos.cmd'
        first = cli.read_bytes()
        cli.unlink()
        stop = Path(json.loads(original_bytes)['S001']['stop_file'])
        stop.parent.mkdir(parents=True, exist_ok=True)
        stop.write_bytes(b'')
        paused = self.wake('repair')
        self.assertIs(paused['items'][0]['stopped'], True)
        self.assertIn('STOP', paused['items'][0]['reason'])
        self.assertFalse(paused['repaired'])
        self.assertFalse(cli.exists())
        self.assertTrue(stop.exists())
        stop.unlink()
        self.assertTrue(self.wake('health')['items'][0]['auto_repairable'])
        repaired = self.wake('repair')
        self.assertTrue(repaired['repaired'])
        self.assertEqual(repaired['items'][0]['state'], 'needs_repair')
        self.assertEqual(cli.read_bytes(), first)
        self.assertEqual(self.wake('repair')['repaired'], [])
        cli.write_bytes(b'@echo custom')
        self.init()
        self.assertEqual(self.wake('repair')['repaired'], [])
        self.assertEqual(cli.read_bytes(), b'@echo custom')
        self.assertEqual(store.read_bytes(), original_bytes)

    def test_managed_common_guidance_repair_preserves_local_edits(self):
        self.init()
        self.wake('bind', driver='codex', session_id='fake-owner')
        agents = self.project/'AGENTS.md'
        suffix = '\n# 本地意见\n\n这句末尾保留。'
        template = self.folder / 'System/Project-Template/AGENTS.md'
        content = template.read_text(encoding='utf8')
        last = '<!-- paoe:common:end -->'
        self.assertIn(last, content)
        template.write_text(content.replace(last, '接回原工位。\n' + last), encoding='utf8')
        with agents.open('a', encoding='utf8') as file:
            file.write(suffix)
        self.assertTrue(self.wake('health')['items'][0]['auto_repairable'])
        self.assertTrue(self.wake('repair')['repaired'])
        text = agents.read_text(encoding='utf8')
        self.assertTrue(text.endswith(suffix))
        self.assertIn('接回原工位。', text)
        agents.write_text(text.replace('接回原工位。', '人工作过改动。'), encoding='utf8')
        self.assertFalse(self.wake('repair')['repaired'])
        self.assertIn('人工作过改动。', agents.read_text(encoding='utf8'))

    def test_owner_hook_uses_exact_installation_and_only_restores_its_own_packet(self):
        from paos_codex_enroll import ensure_owner_hook
        self.init()
        self.wake('bind', driver='codex', session_id='test-first')
        hooks = Path(os.environ['CODEX_HOME']) / 'hooks.json'
        self.assertTrue(hooks.is_relative_to(self.base))
        hooks.parent.mkdir()
        with patch.dict(os.environ, CODEX_THREAD_ID='test-first', CODEX_APP_TOOLS_PIPE_PATH='fixture'):
            with self.assertRaises(ValueError):
                ensure_owner_hook(self.install, 'S001', 'unrelated')
            installed = ensure_owner_hook(self.install, 'S001', 'test-first')
            self.assertTrue(installed['trust_review_required'])
            first = hooks.read_bytes()
            self.assertIn('test-first', first.decode())
            self.assertIn('installation.json', first.decode())
            self.assertEqual(ensure_owner_hook(self.install, 'S001', 'test-first')['action'], 'unchanged')
        hooks.unlink()
        self.assertTrue(self.wake('health')['items'][0]['auto_repairable'])
        self.assertTrue(self.wake('repair')['repaired'])
        self.assertEqual(hooks.read_bytes(), first)
        self.api('setup/workstation', dict(project_id='1001', staff='S011'))
        self.wake('bind', home='S011', driver='codex', session_id='test-second')
        with patch.dict(os.environ, CODEX_THREAD_ID='test-second', CODEX_APP_TOOLS_PIPE_PATH='fixture'):
            ensure_owner_hook(self.install, 'S011', 'test-second')
        active = json.loads(hooks.read_bytes())['hooks']
        self.assertEqual(set(active), {'SessionStart', 'UserPromptSubmit'})
        for groups in active.values():
            self.assertEqual(len(groups), 1)
            command = groups[0]['hooks'][0]['command']
            self.assertIn('test-first', command)
            self.assertIn('test-second', command)
        hooks.write_bytes(b'{"hooks":{}}')
        self.assertFalse(self.wake('repair')['repaired'])
        self.assertEqual(hooks.read_bytes(), b'{"hooks":{}}')

    def test_antigravity_get_status_guarded_by_owner_token_without_agentapi(self):
        from wakeup_native.antigravity_sidecar import make_server
        self.init()
        stop = self.base/'STOP'
        sidecar = make_server('conference', stop, ['this-command-must-never-run'], 'test-secret')
        self.addCleanup(sidecar.server_close)
        worker = Thread(target=sidecar.serve_forever, daemon=True)
        worker.start()
        self.addCleanup(sidecar.shutdown)
        path = self.base/'runtime.json'
        record = dict(endpoint=f'http://127.0.0.1:{sidecar.server_port}', targets=['conference'],
                      token='test-secret')
        path.write_text(json.dumps(record), encoding='utf8')
        self.wake('bind', driver='antigravity', session_id='conference',
                  driver_config=dict(runtime_file=str(path)))
        health = self.wake('health')
        self.assertEqual(health['items'][0]['state'], 'ready')
        self.assertNotIn('test-secret', str(health))
        stop.touch()
        self.assertEqual(self.wake('health')['items'][0]['state'], 'needs_repair')
        stop.unlink()
        record['token'] = 'wrong'
        path.write_text(json.dumps(record), encoding='utf8')
        self.assertEqual(self.wake('health')['items'][0]['state'], 'needs_repair')

    def test_transport_status_is_not_a_repair_or_delivery(self):
        from urllib.error import HTTPError, URLError
        from paos_desktop_health import _probe, _retained_router
        from paos_codex_hook_install import selected_groups
        from paos_activity import child_environment
        self.init()
        env = dict(CODEX_THREAD_ID='parent', OPENCODE_SESSION_ID='other', DSH_SESSION_ID='other',
                   CODEX_APP_TOOLS_PIPE_PATH='pipe', PATH='keep')
        self.assertEqual(child_environment(source=env),dict(PATH='keep'))
        self.assertEqual(child_environment('codex',source=env),
                         dict(PATH='keep',CODEX_THREAD_ID='parent',CODEX_APP_TOOLS_PIPE_PATH='pipe'))
        target = dict(runtime='opencode',session_id='ses_123',base_url='http://127.0.0.1:4321')
        for error,status in [(HTTPError('',401,'',{},None),'auth_error'),
                             (HTTPError('',429,'',{},None),'rate_limited'),
                             (URLError(TimeoutError()),'timeout'),(TimeoutError(),'timeout'),
                             (ConnectionRefusedError(),'unknown')]:
            with patch('runtime_transports.base.request',side_effect=error):
                self.assertEqual(_probe(target,self.install)[0],status)
        with patch('paos_desktop_services._run',return_value=dict(staff='S033',subscription=True)) as run:
            self.assertEqual(_probe(dict(runtime='dot',session_id='S033'),self.install),('reachable',''))
            self.assertEqual(run.call_args.args[2],['health'])
            self.assertEqual(_probe(dict(runtime='dot',session_id='S034'),self.install)[0],'unknown')
        home = Path.home()
        install=home/'.paos/installation.json'
        router=home/'System/Core/code/personal-agent-os/scripts/paos_codex_selected_hook.py'
        router.parent.mkdir(parents=True)
        router.write_text('runpy.run_path(str(scripts / Path(__file__).name), run_name="__main__")')
        groups = selected_groups(['test-first','test-second'], install, None, router)
        hooks = {event:[group] for event,group in groups.items()}
        with patch('paos_desktop_health.effective_system_root',return_value=home/'System'), \
                patch('paos_desktop_health._paths',return_value=(None,None)), \
                patch('paos_desktop_health._settings',return_value=hooks):
            self.assertTrue(_retained_router(install,{},'test-second'))
            self.assertFalse(_retained_router(install,{},'not-selected'))
            router.unlink()
            self.assertFalse(_retained_router(install,{},'test-second'))

    def test_health_never_wakes_then_board_notifies_exactly_once_before_claim(self):
        from http.server import BaseHTTPRequestHandler, HTTPServer
        self.init()
        self.api('setup/workstation', dict(project_id='1001', staff='S002'))
        calls, messages = [], []
        class ClientFixture(BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def do_POST(self):
                body = json.loads(self.rfile.read(int(self.headers['Content-Length'])))
                messages.append((self.path, self.headers['Authorization'], body))
                payload = json.dumps(dict(ok=True, accepted=True, sessionId=body['sessionId'],
                                          requestId=body['requestId'], mode=body['mode'])).encode()
                self.send_response(200)
                self.send_header('Content-Length', str(len(payload)))
                self.end_headers()
                self.wfile.write(payload)

            def do_GET(self):
                calls.append(self.path)
                if self.path == '/health':
                    status = dict(ok=self.headers.get('Authorization')=='Bearer '+'isolated-grant'*3,
                                  pid=os.getpid(), service=True)
                elif self.path == '/api/session/active':
                    status = dict(data={'ses_123': dict(type='running')})
                else:
                    status = dict(data=dict(id='ses_123', location=dict(directory='test-folder')))
                body = json.dumps(status).encode()
                self.send_response(200)
                self.send_header('Content-Length', str(len(body)))
                self.end_headers()
                self.wfile.write(body)

        server = HTTPServer(('127.0.0.1', 0), ClientFixture)
        self.addCleanup(server.server_close)
        Thread(target=server.serve_forever, daemon=True).start()
        self.addCleanup(server.shutdown)
        url = f'http://127.0.0.1:{server.server_port}'
        auth = self.base/'auth.json'
        auth.write_text('{"password":"private-value"}')
        self.wake('bind', driver='opencode', session_id='ses_123', status=400,
                  driver_config={'base_url':'https://other.invalid:80'})
        self.wake('bind', driver='opencode', session_id='ses_123',
                  driver_config=dict(base_url=url, auth_file=str(auth), api_version=2))
        secret = self.base/'secret'
        secret.write_text('isolated-grant' * 3)
        receiver = self.base/'receiver.json'
        stamp = datetime.now(timezone.utc).isoformat()
        receiver.write_text(json.dumps(dict(schema='dsh-wake-receiver/v1', url=url, pid=os.getpid(),
                                            secretFile=str(secret), heartbeatAt=stamp)))
        self.wake('bind', home='S002', driver='dsh', session_id='offline-dsh',
                  driver_config=dict(receiver_file=str(receiver)))
        health = self.api('setup/wake', dict(action='health'))
        self.assertEqual([item['state'] for item in health['items']], ['ready','ready'])
        self.assertNotIn('private-value', str(health))
        self.assertCountEqual(calls, ['/api/session/ses_123', '/api/session/active', '/health'])
        self.assertCountEqual([item['status'] for item in health['items']], ['busy','reachable'])
        self.assertFalse(messages)

        # The original incident was one board comment with a registered
        # notification but no native delivery. Exercise the full offline path,
        # not just the badge. Only the remote receiver here is a test double.
        self.file.write_bytes(b'content')
        doc = self.rpc('preview', self.ref)
        note = dict(pid='1001', id='board-'+'3'*32, kind='意见', target=self.ref,
                    work='1001/Works/一份 %23原稿.md', anchor='第一段', text='原信独有内容',
                    tasks=['S002/ONBOARD'], version=doc['version'], to=['S002'], notify=['S002'])
        receipt = self.rpc('feedback', note)['deliveries'][0]
        self.assertEqual((receipt['state'], receipt['wake'], receipt['handoff']),
                         ('delivered', 'submitted', 'awaiting_claim'))
        (path, header, original), = messages
        self.assertEqual((path, header), ('/wake', 'Bearer ' + secret.read_text()))
        self.assertEqual(original['sessionId'], 'offline-dsh')
        self.assertIn(note['id'], original['text'])
        self.assertNotIn(note['text'], original['text'])
        self.api('rpc', dict(op='remind', value=note), status=400)
        def mail(action, *args):
            result = subprocess.run([sys.executable, '-B', '-X', 'utf8', SCRIPTS/'paos.py',
                                     '--installation-file', self.install, '--json', 'mail', action,
                                     '1001', 'S002', note['id'], *args], capture_output=True, check=True)
            return json.loads(result.stdout)
        self.assertIn(note['text'], mail('read')['markdown'])
        self.assertEqual(self.rpc('receipt', note)['deliveries'][0]['handoff'], 'awaiting_claim')
        self.assertTrue(mail('claim', '--task', 'ONBOARD')['ok'])
        self.assertEqual(self.rpc('receipt', note)['deliveries'][0]['handoff'], 'claimed')
        self.assertEqual(len(messages), 1)
        self.assertFalse((self.base/'isolated/.paos').exists())

    def test_directory_junctions_do_not_extend_files_or_exm(self):
        self.init()
        outside = self.base/'其他目录'
        outside.mkdir()
        original = outside/'one.md'
        original.write_text('outside-sentinel', encoding='utf8')
        shell = Path(os.environ['SystemRoot'])/'System32/WindowsPowerShell/v1.0/powershell.exe'
        for parent in (self.project/'Works', self.folder/'EXM/Topics', self.ui/'host'):
            link = parent/'jump'
            parent.mkdir(exist_ok=True)
            self.assertTrue(link.is_relative_to(self.base))
            env = dict(os.environ, TEST_LINK=str(link), TEST_TARGET=str(outside))
            subprocess.run([shell, '-NoProfile', '-NonInteractive', '-Command',
                            "$ErrorActionPreference='Stop';"
                            "New-Item -ItemType Junction -Path $env:TEST_LINK -Target $env:TEST_TARGET | Out-Null"],
                           env=env, check=True, capture_output=True, timeout=12)
            self.assertEqual(link.resolve(), outside)
            self.addCleanup(os.rmdir, link)
        ref = dict(pid='1001', ref='Works/jump/one.md')
        self.api('rpc', dict(op='preview', value=ref), status=400)
        self.api('file/save', dict(ref, content='after', base_sha256=sha256(original.read_bytes()).hexdigest()),
                 status=400)
        self.api('memory/read?file=Topics/jump/one.md', status=400)
        self.assertEqual(self.api('memory/search?q=outside-sentinel&exact=1')['results'], [])
        (outside/'private.js').write_bytes(b'private')
        self.assertEqual(self.request('/host/jump/private.js')[0], 404)
        self.assertEqual(original.read_text(encoding='utf8'), 'outside-sentinel')

    def test_same_board_operations_keep_business_sources_in_the_original_workspace(self):
        self.init()
        self.file.write_text('# 方案', encoding='utf8')
        self.assertEqual(len(self.rpc('snapshot')['people']), 1)
        self.assertEqual(self.rpc('presence'), {})
        self.assertIn('ONBOARD', self.rpc('member', 'S001'))
        shape = dict(id='S001', x=10, y=15, width=100, height=80, label='同事', links=[])
        self.rpc('measure', [shape])
        self.rpc('place', dict(id='S001', x=20, y=25))
        self.assertEqual(self.rpc('layout')['S001']['x'], 20)
        doc = self.rpc('preview', self.ref)
        work = '1001/Works/一份 %23原稿.md'
        contact = dict(pid='1001', id='board-'+'1'*32, kind='留言', text='保留原稿', anchor='',
                       to=['S001'], lead='S001', notify=[])
        sent = self.rpc('contact', contact)
        self.assertEqual(sent['deliveries'][0]['state'], 'delivered')
        self.assertEqual(self.rpc('contact_status', contact)[0]['state'], 'delivered')
        note = dict(pid='1001', id='board-'+'2'*32, kind='意见', target=self.ref, work=work,
                    anchor='第一段', text='回看原稿', tasks=['S001/ONBOARD'],
                    version=doc['version'], to=['S001'], notify=[])
        self.assertEqual(self.rpc('feedback', note)['deliveries'][0]['state'], 'delivered')
        self.assertEqual(self.rpc('history', note)[0]['text'], '回看原稿')
        self.assertEqual(self.rpc('receipt', note)['deliveries'][0]['state'], 'delivered')
        self.assertIn('回看原稿', str(self.rpc('intent', dict(task='S001/ONBOARD'))))
        # Negative operations are sent to the real API: neither missing mail nor
        # a missing reminder exists, so no action is permitted.
        for op, value in [('resend', note), ('remind', note), ('contact_repair', contact),
                          ('contact_remind', contact), ('cat_post', {'room': '', 'body': ''})]:
            error = self.api('rpc', dict(op=op, value=value), status=400)
            self.assertNotIn('未知画板操作', error['error'])
        self.assertEqual(self.file.read_text(encoding='utf8'), '# 方案')

    def test_dot_handoff_uses_request_profile_instead_of_ambient_cli(self):
        from paos_wakeup import bind_wakeup
        with patch.dict(os.environ, PAOS_LIBRARY_ROOTS_CONFIG=str(self.base/'not-the-user.json')):
            self.init()
        bind_wakeup(root=self.project, project_id='1001', agent_id='S001', runtime_id='',
                    native_session_id='S001', driver_name='dot', installation_path=self.install)
        elsewhere = os.environ['PAOS_INSTALLATION_FILE']
        contact = dict(pid='1001', id='board-'+'4'*32, kind='留言', text='临时工位', anchor='',
                       to=['S001'], lead='S001', notify=['S001'])
        # Nothing exits the test folder. This missing adapter represents a fresh
        # installation that does not have a relay, even if a different one does.
        with patch('runtime_transports.dot.adapter_path', return_value=self.base/'absent.py') as locate:
            self.rpc('contact', contact)
        locate.assert_called_once_with(self.install)
        self.assertEqual(os.environ['PAOS_INSTALLATION_FILE'], elsewhere)

    def test_native_gate_respects_prior_inflight_lock_and_creates_no_files(self):
        import msvcrt
        from runtime_transports.base import InjectionError, native_lock
        key = dict(runtime='codex', session_id='isolated-migration')
        previous = self.base/'isolated/.paos/runtime-injection/locks'
        with native_lock(key):
            with self.assertRaises(InjectionError), native_lock(key):
                self.fail('second request entered the same session')
        self.assertFalse(previous.exists())
        previous.mkdir(parents=True)
        name = json.dumps(['codex', '', key['session_id']])
        lock = previous/sha256(name.encode()).hexdigest()
        lock.write_bytes(b'\0')
        stamp = lock.stat().st_mtime_ns
        with lock.open('r+b') as old:
            msvcrt.locking(old.fileno(), msvcrt.LK_NBLCK, 1)
            try:
                with self.assertRaises(InjectionError), native_lock(key):
                    self.fail('old receiver was busy')
            finally:
                msvcrt.locking(old.fileno(), msvcrt.LK_UNLCK, 1)
            with native_lock(key):
                with self.assertRaises(PermissionError):
                    msvcrt.locking(old.fileno(), msvcrt.LK_NBLCK, 1)
        self.assertEqual((lock.stat().st_mtime_ns, lock.read_bytes()), (stamp, b'\0'))

    def test_open_modes_in_normal_and_readonly_never_start_unverified_targets(self):
        self.init()
        doc = self.file.with_suffix('.html')
        doc.write_text('<p>原文</p>', encoding='utf8')
        self.file.write_text('Markdown', encoding='utf8')
        folder = self.file.parent
        exe = folder/'bad.exe'
        exe.touch()
        outside = self.base/'outside.htm'
        outside.touch()
        chrome = self.base/'isolated/Google/Chrome/Application/chrome.exe'
        chrome.parent.mkdir(parents=True)
        chrome.touch()
        explorer = str(Path(os.environ['SystemRoot'])/'explorer.exe')
        request = dict(path=str(doc), url=doc.as_uri())
        for readonly in [False, True]:
            if readonly:
                self.finish()
                self.start(readonly=True)
            with patch('paos_desktop_api.subprocess.Popen') as launch, patch('os.startfile') as shell:
                self.api('open', request)
                shell.assert_called_once_with(str(doc))
                self.api('open', dict(request, mode='folder'))
                launch.assert_called_once_with([explorer, '/select,', str(doc)])
                self.api('open', dict(path=str(folder), mode='folder'))
                launch.assert_called_with([explorer, str(folder)])
                self.api('open', dict(mode='browser', url=doc.as_uri()))
                launch.assert_called_with([str(chrome), doc.as_uri()])
                self.api('open', dict(mode='browser', url='https://example.invalid/doc#section'))
                launch.assert_called_with([str(chrome), 'https://example.invalid/doc#section'])
                with patch('paos_desktop_api.chrome_path', return_value=None):
                    self.api('open', dict(request, mode='browser'))
                    shell.assert_called_with(doc.as_uri())
                for mode in ('folder', 'browser'):
                    for target in [dict(path=str(outside)), dict(path=str(exe)), dict(url='javascript:bad'),
                                   dict(url='obsidian://open?vault=System'), dict(url='file://remote/doc.htm'),
                                   dict(url=doc.as_uri(), path=str(outside))]:
                        self.api('open', dict(target, mode=mode), status=400)
                self.api('open', dict(mode='folder', url='https://example.invalid/'), status=400)
                self.api('open', dict(mode='browser', path=str(self.file)), status=400)
                self.api('open', dict(mode='browser', path=str(folder)), status=400)
                self.assertEqual((launch.call_count, shell.call_count), (4, 2))
