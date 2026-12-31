"""Exercise the actual loopback service with temp files, no real accounts or platforms."""
from concurrent.futures import ThreadPoolExecutor
import base64
from importlib import import_module
from importlib.util import find_spec
import json
import os
from pathlib import Path
import shutil
import sys
from threading import Thread
import unittest
from unittest.mock import patch
from urllib.parse import urlencode

import test_desktop_server as desktop


ROOT = Path(__file__).resolve().parents[1]/'plugins'
INTAKE = 'plugins/paoe-intake/'
CORNER = 'plugins/paoe-guapi-corner/'
RSI = 'plugins/paoe-rsi/'
EXT = 'chrome-extension://' + 'a'*32
TOKEN = 'X-PAOE-Extension-Token'
LINK = 'https://www.youtube.com/watch?v=abcdefghijk'


@unittest.skipUnless(os.name == 'nt', 'Windows desktop events')
class PluginTests(unittest.TestCase):
    """Use the original desktop test's empty workspace, auth and transport helpers."""
    finish = desktop.DesktopTests.finish
    api = desktop.DesktopTests.api
    request = desktop.DesktopTests.request
    rpc = desktop.DesktopTests.rpc
    init = desktop.DesktopTests.init

    def start(self, readonly=False):
        self.server = desktop.create_server(installation_file=self.install, board_root=self.ui,
                                            plugins_root=getattr(self, 'root', ROOT), readonly=readonly, port=0)
        self.thread = Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()

    def setUp(self):
        desktop.DesktopTests.setUp(self)
        self.init()

    def restart(self, readonly=False):
        self.finish()
        self.start(readonly)

    def test_plugin_failure_disable_absence_and_static_policy(self):
        self.root = self.base/'plugins'
        shutil.copytree(ROOT, self.root)
        broken = self.root/'fault'
        broken.mkdir()
        (broken/'plugin.json').write_text(json.dumps(
            dict(id='fault', name='bad', version='1', backend='code.py')))
        (broken/'code.py').write_text("raise RuntimeError('plugin import failed')")
        (self.root/'paoe-intake/panel.js').write_text('export default 1')
        (self.root/'paoe-intake/other.js').write_text('private')
        self.restart()
        result = {p['id']: p for p in self.api('plugins')['plugins']}
        self.assertFalse(result['fault']['enabled'])
        self.assertIn('plugin import failed', result['fault']['error'])
        self.assertTrue(result['paoe-intake']['enabled'])
        self.assertEqual(self.request('/' + INTAKE + 'panel.js')[0], 200)
        for name in ('other.js', 'backend.py', 'plugin.json', '../fault/code.py', '%2e%2e%5csecret.css'):
            self.assertEqual(self.request('/' + INTAKE + name)[0], 404)
        self.api(INTAKE+'toggle', {'enabled': False})
        self.assertEqual(self.request('/' + INTAKE + 'panel.js')[0], 404)
        self.api(INTAKE+'state', status=404)
        self.restart()
        self.api(INTAKE+'state', status=404)
        self.assertTrue(self.api(CORNER+'brief')['ok'])
        self.assertTrue(self.api(INTAKE+'toggle', {'enabled': True})['plugin']['enabled'])
        self.assertTrue(self.api(INTAKE+'state')['ok'])
        for folder in ('paoe-intake', 'paoe-guapi-corner', 'paoe-rsi'):
            with self.subTest(folder=folder):
                original = self.root/folder
                original.rename(self.base/folder)
                self.restart()
                self.assertEqual(len(self.rpc('snapshot')['people']), 1)
                self.assertTrue(self.api('setup/state')['initialized'])
                self.assertNotIn(folder, [row['id'] for row in self.api('plugins')['plugins']])
                for name, route in [(INTAKE, 'state'), (CORNER, 'brief'), (RSI, 'overview')]:
                    if folder not in name:
                        self.assertTrue(self.api(name+route)['ok'])
                (self.base/folder).rename(original)
        self.root = self.base/'no-plugins'
        self.restart()
        self.assertEqual(self.api('plugins')['plugins'], [])
        self.assertEqual(len(self.rpc('snapshot')['people']), 1)

    def test_pair_scopes_and_minimal_project_list(self):
        pair = self.api(INTAKE+'extension-pair', {})
        token = pair['extension_token']
        self.assertEqual(pair['pairing_uri'], f'paoe-clipper://127.0.0.1:{self.server.server_port}/{token}')
        self.restart()
        self.assertEqual(token, self.api(INTAKE+'extension-pair', {})['extension_token'])
        good = {'Origin': EXT, TOKEN: token, 'Sec-Fetch-Site': 'cross-site'}
        # Authentication is decided from headers before the request body.
        # Do not race a second Windows socket write against a completed 401.
        for header in [{'Origin': EXT}, {TOKEN: token}, {**good, TOKEN: 'bad'},
                       {**good, 'Host': 'localhost'}, {**good, 'Origin': 'https://evil.invalid'},
                       {**good, 'Origin': EXT+'/other'}, {**good, 'Origin': 'chrome-extension://id'}]:
            self.api(INTAKE+'state', method='POST', headers=header, auth=False, status=401)
        for route in ('rpc', 'setup/state', 'plugins', CORNER+'brief', INTAKE+'extension-pair',
                      INTAKE+'config', INTAKE+'login', INTAKE+'hydrate', INTAKE+'toggle', INTAKE+'item',
                      INTAKE+'bilibili/qr/start', INTAKE+'bilibili/qr/poll', INTAKE+'refresh-subtitles',
                      INTAKE+'xiaohongshu/confirm'):
            self.api(route, method='POST', headers=good, status=401)
        self.assertTrue(self.api('health', auth=False, headers=good)['ok'])
        for body in [None, {}]:
            data = self.api(INTAKE+'state', body, headers=good, auth=False)
            self.assertEqual(set(data), {'ok', 'projects'})
            self.assertEqual(set(data['projects'][0]), {'id', 'name'})
        preflight = {'Origin': EXT, 'Access-Control-Request-Method': 'POST',
                     'Access-Control-Request-Headers': 'content-type, ' + TOKEN}
        path = '/api/' + INTAKE+'add'
        status, headers, data = self.request(path, method='OPTIONS', auth=False, headers=preflight)
        self.assertEqual((status, data, headers['Access-Control-Allow-Origin']), (204, b'', EXT))
        for extra in [{'Access-Control-Request-Headers': 'X-PAOE-Token'}, {'Origin': 'null'},
                      {'Access-Control-Request-Method': 'PUT'}]:
            self.assertEqual(self.request(path, method='OPTIONS', auth=False, headers={**preflight, **extra})[0], 401)
        self.api(INTAKE+'add', {'input': r'\\server\work\file.mp4'}, headers=good, auth=False, status=400)
        self.api(INTAKE+'add', {'input': LINK, 'note': 'a private prior note'})
        result = self.api(INTAKE+'add', dict(input=LINK, timestamp_sec=72, project_hint='1001',
                          selection_text='chosen', route_to_guapi=True), headers=good, auth=False)
        self.assertTrue(result['routed'])
        self.assertEqual(result['item']['clips'][0]['url'], LINK + '&t=72')
        self.assertNotIn('a private prior note', str(result))
        self.assertNotIn(token, str(self.api(INTAKE+'state')))
        self.api(INTAKE+'toggle', {'enabled': False})
        self.api(INTAKE+'state', {}, auth=False, headers=good, status=401)

    def test_single_asset_keeps_notes_and_references(self):
        msg = dict(input=LINK + '&t=53&utm_source=where', timestamp_sec=53,
                   title='学习 PAOE', note='原话', selection_text='为什么')
        first = self.api(INTAKE+'add', msg)
        self.assertEqual(first['added'], 1)
        self.assertFalse(first['routed'])
        folder = Path(first['asset_dir'])
        day = Path(first['exm_file'])
        self.assertEqual(folder, self.folder/'Assets/intake/youtube/abcdefghijk')
        self.assertEqual(set(p.name for p in folder.iterdir()), {'asset.json', 'note.md', 'derived'})
        self.assertEqual(day.parent, self.folder/'EXM/Intake')
        before = desktop.tree(folder)
        again = self.api(INTAKE+'add', dict(msg, input='https://youtu.be/abcdefghijk?si=one'))
        self.assertEqual((again['added'], again['skipped'], again['excerpt_added']), (0, 1, False))
        self.assertEqual(before, desktop.tree(folder))
        (folder/'derived/test.srt').write_bytes(b'subtitle')
        with (folder/'note.md').open('a', encoding='utf8') as f:
            f.write('\n手改过\n')
        edit = self.api(INTAKE+'add', dict(msg, timestamp_sec=77))
        self.assertTrue(edit['excerpt_added'])
        self.assertEqual(len(edit['item']['clips']), 2)
        result = self.api(INTAKE+'item?' + urlencode({'asset_id': first['item']['asset_id']}))
        self.assertIn('手改过', result['note'])
        self.assertEqual(result['derived'], ['derived/test.srt'])
        for source in (result['note'], day.read_text('utf8')):
            self.assertEqual(source.count('<!-- asset_id='), 1)
            for heading in ('原件身份与覆盖实证', '上下因果链与取舍权衡', '隐形规则与心智模型', '原话实证与 ZRX 收藏动因推测'):
                self.assertIn(heading, source)
        self.assertEqual(self.api(CORNER+'brief')['items'], [])
        self.api(CORNER+'toggle', dict(enabled=False))
        result = self.api(INTAKE+'add', dict(input=LINK, route_to_guapi=True))
        self.assertFalse(result['routed'])
        self.assertEqual(self.api(INTAKE+'state')['items'][0]['asset_id'], first['item']['asset_id'])

    def test_competing_clips_have_one_owner_and_one_day_entry(self):
        def submit(i):
            return self.api(INTAKE+'add', dict(input=LINK, note=str(i % 4)))
        with ThreadPoolExecutor(max_workers=4) as pool:
            actual = list(pool.map(submit, range(12)))
        self.assertEqual(sum(x['added'] for x in actual), 1)
        self.assertEqual(sum(x['excerpt_added'] for x in actual), 4)
        stored = json.loads((Path(actual[0]['asset_dir'])/'asset.json').read_text('utf8'))
        self.assertEqual(len(stored['clips']), 4)
        self.assertEqual(Path(actual[0]['exm_file']).read_text('utf8').count('<!-- asset_id='), 1)

    def test_local_nas_and_url_reject_invalid_sources(self):
        for ref in ['file:///D:/wrong.txt', '../secret.mp4', r'C:\..\secrets.mp4',
                    'https://user:password@example.invalid/a', 'javascript:alert(1)', r'\\.\PhysicalDrive0']:
            self.api(INTAKE+'add', dict(input=ref), status=400)
        for ref in ('local:../outside', 'youtube:../../hello', 'web:C:\\path', 'some:unknown'):
            self.api(INTAKE+'item?' + urlencode({'asset_id': ref}), status=400)
        self.api(INTAKE+'config', dict(assets_root='../'), status=400)
        for ref in [r'D:\尚未挂载\镜头.mp4', r'\\example.invalid\share\cam.mov']:
            result = self.api(INTAKE+'add', dict(input=ref))
            self.assertEqual(result['item']['original_ref'], ref)
            self.assertEqual(self.api(INTAKE+'add', dict(input=ref.upper()))['skipped'], 1)
            timed = self.api(INTAKE+'add', dict(input=ref, timestamp_sec=7, note='原画面'))['item']
            self.assertEqual(timed['original_ref'], ref)
            self.assertEqual(timed['clips'][0]['url'], Path(ref).as_uri() + '#t=7')
            plain = self.api(INTAKE+'add', dict(input=ref, note='整段'))['item']
            self.assertEqual(plain['clips'][1]['url'], ref)
        self.api(INTAKE+'config', dict(assets_root=str(self.base/'Elsewhere')), status=400)
        item = self.api(INTAKE+'add', dict(input='https://example.invalid/article?id=7&token=private'))['item']
        self.assertEqual(item['url'], 'https://example.invalid/article?id=7')

    def test_brief_api_and_external_change_both_reach_same_stream(self):
        brief = CORNER+'brief'
        item = dict(id='choice', level='decision', title='下一步', summary='请核对')
        path = self.data/'runtime/system-board/coordinator-brief.json'
        self.assertFalse(self.api(brief)['enabled_full_power'])
        self.assertFalse(path.exists())
        with self.server.app.events.subscribe() as stream:
            data = self.api(brief, dict(items=[item]))
            self.assertEqual(data['items'][0]['id'], item['id'])
            event = stream.get(timeout=3).decode()
            self.assertIn('event: plugin:paoe-guapi-corner:brief', event)
            self.assertIn('请核对', event)
            data = self.api(brief, dict(enabled_full_power=True))
            self.assertEqual(data['items'][0]['title'], item['title'])
            self.assertIn('"enabled_full_power":true', stream.get(timeout=3).decode())
            path.write_text(json.dumps(dict(items=[], enabled_full_power=False)), encoding='utf8')
            self.assertIn('"enabled_full_power":false', stream.get(timeout=3).decode())
        for args in [dict(items=[item]*6), dict(items=[item, item]),
                     dict(enabled_full_power='yes'), dict(items=[dict(item, level='send')])]:
            self.api(brief, args, status=400)

    def test_readonly_no_changes(self):
        self.restart(readonly=True)
        before = desktop.tree(self.base)
        for path in [INTAKE+'config', INTAKE+'login', INTAKE+'sync', INTAKE+'extension-pair',
                     INTAKE+'add', INTAKE+'hydrate', CORNER+'brief', RSI+'friction', INTAKE+'toggle']:
            self.api(path, {}, status=403)
        self.api(INTAKE+'state')
        self.api(CORNER+'brief')
        self.api(RSI+'overview')
        self.assertEqual(before, desktop.tree(self.base))

    def test_page_and_time_belong_to_clip_not_to_bvid(self):
        link = 'https://www.bilibili.com/video/BV1234567890'
        for part in (1, 2):
            result = self.api(INTAKE+'add', dict(input=f'{link}?p={part}&t=3',
                                                 timestamp_sec=57, selection_text='同一句'))
            self.assertEqual(result['added'], int(part == 1))
            self.assertTrue(result['excerpt_added'])
        self.assertEqual([clip['url'] for clip in result['item']['clips']],
                         [link+'?p=1&t=57', link+'?p=2&t=57'])
        self.assertFalse(self.api(INTAKE+'add', dict(input=link+'?p=2&t=57',
                                                      selection_text='同一句'))['excerpt_added'])
        with patch('os.startfile') as opener:
            self.api(INTAKE+'folder', dict(asset_id='bilibili:BV1234567890'))
            opener.assert_called_once_with(result['asset_dir'])
            self.api(INTAKE+'folder', dict(asset_id='bilibili:BV1234567890', path='C:/'), status=400)
            self.api(INTAKE+'folder', dict(asset_id='bilibili:BV1234567891'), status=404)
            self.api(INTAKE+'folder', dict(asset_id='local:../../other'), status=400)
            self.assertEqual(opener.call_count, 1)

    def test_login_is_separate_visible_and_never_counts_as_read(self):
        backend, ctx = self.server.plugins.loaded['paoe-intake']
        sync = backend.sync
        with patch.object(sync, '_browser', return_value='msedge.exe'), patch.object(sync.login_window,'state',side_effect=['absent','visible']), patch.object(sync.subprocess, 'Popen') as p:
            platform = 'xiaohongshu'
            self.assertTrue(self.api(INTAKE+'login', dict(platform=platform))['launched'])
            expected = self.data/'runtime/intake-browser'/platform
            args = p.call_args[0][0]
            self.assertIn('--user-data-dir=' + str(expected), args)
            self.assertIn('--remote-debugging-port=0', args)
            self.assertNotIn('--headless', args)
            self.assertEqual(args[-1], sync.PAGES[platform])
            self.assertFalse(self.api(INTAKE+'state')['accounts'][platform]['logged_in'])
            self.api(INTAKE+'login',dict(platform='bilibili'),status=400)
            self.api(INTAKE+'login', dict(platform='../elsewhere'), status=400)
            self.assertEqual(p.call_count, 1)
        self.assertTrue(self.api(INTAKE+'bilibili/folders')['needs_login'])
        self.assertTrue(self.api(INTAKE+'sync', dict(platform='bilibili'))['needs_selection'])
        self.assertTrue(self.api(INTAKE+'sync', dict(platform='xiaohongshu'))['needs_login'])
        self.assertFalse((self.folder/'Assets').exists())
        self.assertFalse((self.folder/'EXM/Intake').exists())
        path = self.data/'runtime/intake-browser/xiaohongshu/DevToolsActivePort'
        path.write_text('23456\n/devtools/browser/first\n')
        with patch.object(sync, '_json', return_value=dict(webSocketDebuggerUrl='ws://127.0.0.1:23456/devtools/browser/reused')), \
                patch.object(sync, '_exchange') as exchange:
            self.assertTrue(self.api(INTAKE+'sync', dict(platform='xiaohongshu'))['needs_login'])
            exchange.assert_not_called()

    def test_login_lock_visible_reuse_and_unverified_owner(self):
        backend, ctx = self.server.plugins.loaded['paoe-intake']
        sync = backend.sync
        args = dict(platform='xiaohongshu')
        with patch.object(sync, '_browser', return_value='fixture.exe'), \
                patch.object(sync.login_window, 'state', return_value='visible') as state, \
                patch.object(sync.subprocess, 'Popen') as launch, patch.object(sync, '_exchange') as close:
            with ctx.sync_lock:
                self.api(INTAKE+'login', args, status=400)
            state.assert_not_called()
            self.assertTrue(self.api(INTAKE+'login', args)['launched'])
            state.return_value = 'busy'
            with patch.object(sync, '_browser_endpoint', return_value=(1234, '/devtools/browser/a')):
                self.api(INTAKE+'login', args, status=400)
            close.assert_not_called()
            launch.assert_not_called()

    def test_login_closes_only_owned_headless_then_checks_window(self):
        backend, ctx = self.server.plugins.loaded['paoe-intake']
        sync = backend.sync
        with patch.object(sync, '_browser', return_value='fixture.exe'), \
                patch.object(sync.login_window, 'state', side_effect=['busy','owned','absent','visible','visible']), \
                patch.object(sync, '_browser_endpoint', return_value=(1234, '/devtools/browser/a')), \
                patch.object(sync.subprocess, 'Popen') as launch, patch.object(sync, '_exchange') as close:
            for _ in range(2):
                self.assertTrue(sync.login(ctx, 'xiaohongshu')['launched'])
            launch.assert_called_once()
            close.assert_called_once_with(1234, '/devtools/browser/a', None, timeout=4)
        with patch.object(sync, '_browser', return_value='fixture.exe'), \
                patch.object(sync.login_window, 'state', return_value='absent'), \
                patch.object(sync.subprocess, 'Popen'), patch.object(sync, 'sleep'):
            with self.assertRaisesRegex(ValueError, '未就绪'):
                sync.login(ctx, 'xiaohongshu')

    def test_background_early_failure_still_runs_cleanup(self):
        from contextlib import ExitStack
        backend, ctx = self.server.plugins.loaded['paoe-intake']
        sync = backend.sync
        name = 'xiaohongshu'
        (sync._profile(ctx,name)/'Default').mkdir(parents=True)
        with patch.object(sync, '_target', side_effect=[sync.WindowClosed(),sync.NeedsLogin()]), \
                patch.object(sync, 'login') as start, patch.object(sync, 'sleep'), \
                patch.object(sync, '_close_started') as release:
            with self.assertRaises(sync.NeedsLogin), ExitStack() as stack:
                sync.resume_profile(ctx,name,stack,{})
            release.assert_called_once_with(ctx,name,start.return_value,{})

    def test_cleanup_waits_for_browser_endpoint_even_if_page_failed(self):
        backend, ctx = self.server.plugins.loaded['paoe-intake']
        sync = backend.sync
        receipt = dict(warnings=[])
        profile = sync._profile(ctx,'xiaohongshu')
        profile.mkdir(parents=True)
        file = profile/'DevToolsActivePort'
        file.write_bytes(b'old')
        with patch.object(sync, '_browser', return_value='fixture.exe'), \
                patch.object(sync, 'sleep', side_effect=lambda _: file.write_bytes(b'new')), \
                patch.object(sync, '_browser_endpoint', side_effect=[sync.WindowClosed(),(1234,'nonce')]), \
                patch.object(sync.login_window, 'state', return_value='owned'), \
                patch.object(sync, '_finish_background') as finish:
            sync._close_started(ctx, 'xiaohongshu', 'launcher', receipt)
            finish.assert_called_once_with(ctx, 'xiaohongshu', 'launcher', 1234, 'nonce', receipt)
            self.assertFalse(receipt['warnings'])

    def test_bili_restrictions_are_not_expired_sessions(self):
        backend, ctx = self.server.plugins.loaded['paoe-intake']
        access = backend.bili_access
        path = '/x/v3/fav/resource/list?private=secret'
        for code, reason in [(-101,'未登录'),(-352,'需要验证'),(-412,'访问受限')]:
            client = access.HTTP()
            with patch.object(client, '_get', return_value=(
                    json.dumps(dict(code=code)), {'Content-Type':'application/json'})):
                kind = access.NeedsLogin if code == -101 else access.RequestBlocked
                with self.assertRaisesRegex(kind, reason) as failure:
                    client.json(path)
                self.assertNotIn('secret',str(failure.exception))
        with patch.object(access,'HTTPSConnection') as conn:
            for code, reason in [(403,'访问受限'),(412,'访问受限'),(429,'请求过多')]:
                client = access.HTTP()
                conn.return_value.getresponse.return_value.__enter__.return_value.status = code
                with self.assertRaisesRegex(access.RequestBlocked, reason) as failure:
                    client.json(path)
                self.assertNotIn('secret',str(failure.exception))
            conn.return_value.request.side_effect = TimeoutError()
            with self.assertRaisesRegex(access.RequestBlocked, '网络连接失败'):
                access.HTTP().json(path)
        ctx.accounts['bilibili'] = dict(logged_in=True)
        with patch.object(backend.sync,'folders',side_effect=access.RequestBlocked('网络连接失败')):
            self.api(INTAKE+'bilibili/folders',status=400)
        self.assertTrue(ctx.accounts['bilibili']['logged_in'])

    def test_xhs_confirmation_is_explicit_and_keeps_the_result_on_reopen(self):
        backend, ctx = self.server.plugins.loaded['paoe-intake']
        sync = backend.sync
        path = INTAKE+'xiaohongshu/confirm'
        def state():
            return self.api(INTAKE+'state')['accounts']['xiaohongshu']['logged_in']
        with patch.object(sync, '_read', return_value={'logged_in':True}) as read, \
             patch.object(sync, '_browser', return_value='msedge.exe'), \
             patch.object(sync.login_window, 'state', return_value='visible'), patch.object(sync.subprocess, 'Popen') as launch:
            self.assertFalse(state())
            self.api(path, {'url':'https://invalid.example/'}, status=400)
            with ctx.sync_lock:
                self.api(path, {}, status=400)
            read.assert_not_called()
            result = self.api(path, {})
            self.assertTrue(result['logged_in'])
            self.assertFalse(result['needs_login'])
            self.assertTrue(state())
            launch.assert_not_called()
            self.assertTrue(self.api(INTAKE+'login', dict(platform='xiaohongshu'))['logged_in'])
            self.assertTrue(state())
            read.assert_called_once_with(ctx, 'xiaohongshu', sync._XHS_IDENTITY+'return {logged_in:true};')
            read.return_value = {}
            self.api(path, {}, status=400)
            read.side_effect = sync.PageTimeout()
            self.api(path, {}, status=400)
            self.assertTrue(state())
            read.side_effect = sync.NeedsLogin('需要验证')
            denied = self.api(path, {})
            self.assertFalse(denied['needs_login'])
            self.assertFalse(denied['confirmed'])
            self.assertTrue(state())
        with patch.object(sync,'login') as open_window:
            self.assertFalse(self.api(path, {})['confirmed'])
            open_window.assert_not_called()
        self.assertFalse((self.folder/'Assets').exists())
        self.assertFalse((self.folder/'EXM/Intake').exists())

    def test_platform_selection_duplicate_metadata_and_memory(self):
        backend, _ = self.server.plugins.loaded['paoe-intake']
        seen = []

        def fetch(ctx, platform, script):
            seen.append(script)
            if platform == 'xiaohongshu':
                if 'const key=' in script:
                    return dict(desc='画面 #运镜', tags=['相机'],
                                images=['https://sns.xhscdn.com/post.jpg?signature=hidden'])
                if 'file.readAsDataURL' in script:
                    return dict(data=base64.b64encode(b'\xff\xd8\xff\xe0' + bytes(100)).decode())
                return dict(user='测试', rows=[dict(id='123abcABC012', title='离线手记样本',
                          author='作者', summary='画面 #运镜', tags=['相机'])]*2)
            if 'toview' in script:
                return dict(count=5,rows=[])
            if script.endswith('nav'):
                return dict(mid=123, isLogin=True, uname='本人')
            if 'list-all?' in script:
                return dict(list=[dict(id=8, media_count=2, title='吃的'), dict(id=11, media_count=3, title='无关')])
            if 'media_id=8' in script:
                return dict(medias=[dict(type=2, bvid='BV1234567890', title='离线视频样本', upper=dict(name='UP 主'),
                                        pic='', fav_time=1700000300, duration=240),
                                  dict(type=12, bvid='BV2222222222', title='非视频')], more=False)
            if 'detail?bvid=BV1234567890' in script:
                return dict(Tags=[dict(tag_name='拍摄')], View=dict(bvid='BV1234567890', aid=92, cid=65,
                            pages=[dict(cid=65,page=1,duration=240)], desc='逆光条件下的镜头取舍', tname='相机'))
            if 'player/wbi/v2' in script:
                return dict(bvid='BV1234567890', aid=92, cid=65, subtitle=dict(subtitles=[]))
            raise AssertionError('unexpected platform call')

        config = self.api(INTAKE+'config', dict(bilibili_folders=[8], assets_root=str(self.base/'素材')))
        self.assertEqual(config['config']['bilibili_folders'], ['8'])
        def request(path):
            return fetch(None, 'bilibili', path), None
        with patch.object(backend.bili_access, '_load_session', return_value='offline'), \
                patch.object(backend.bili_access.HTTP, 'json', side_effect=request), \
                patch.object(backend.sync, '_read', side_effect=fetch), patch.object(backend.sync,'pause'):
            folders = self.api(INTAKE+'bilibili/folders')['folders']
            self.assertEqual([f['selected'] for f in folders], [True, False, False])
            first = self.api(INTAKE+'sync', dict(platform='all'))
            self.assertEqual((first['added'], first['skipped']), (2, 0))
            self.assertNotIn('media_id=11', str(seen))
            day = Path(first['exm_file'])
            self.assertEqual(first['candidates'], 1)
            self.assertNotIn('离线手记样本', day.read_text('utf8'))
            self.assertFalse(any('const key=' in script for script in seen))
            selected = self.api(INTAKE+'hydrate', dict(asset_ids=['xiaohongshu:123abcABC012']))
            self.assertEqual(selected['promoted'], 1)
            self.assertFalse(selected['pending_ids'])
            saved = desktop.tree(self.base/'素材')
            before = day.read_bytes()
            second = self.api(INTAKE+'sync', dict(platform='all'))
            self.assertEqual((second['added'], second['skipped']), (0, 2))
            self.assertEqual(sum('detail?bvid' in s for s in seen), 1)
            self.assertEqual(saved, desktop.tree(self.base/'素材'))
            self.assertEqual(before, day.read_bytes())
        data = self.api(INTAKE+'state')
        self.assertTrue(data['accounts']['bilibili']['logged_in'])
        self.assertTrue(data['accounts']['xiaohongshu']['logged_in'])
        self.assertEqual(len(data['items']), 2)
        by_id = {x['platform']: x for x in data['items']}
        bili, red = by_id['bilibili'], by_id['xiaohongshu']
        self.assertEqual((bili['section'], bili['author'], bili['folder_name']), ('相机', 'UP 主', '吃的'))
        self.assertEqual(bili['subtitles'], [])
        self.assertEqual(bili['transcript_status'], 'none')
        self.assertEqual(red['images'], ['https://sns.xhscdn.com/post.jpg'])
        self.assertEqual(red['tags'], ['相机', '运镜'])
        self.assertEqual(before.count(b'<!-- asset_id='), 2)
        results = self.api('memory/search?' + urlencode(dict(q='离线手记样本', exact=1)))['results']
        self.assertEqual(Path(results[0]['file']), day)
        self.assertIn('离线视频样本', self.api('memory/read?' + urlencode(dict(file=bili['exm_ref'])))['text'])
        for arg in [0, '20', 101, -1, True]:
            self.api(INTAKE+'sync', dict(platform='all', limit=arg), status=400)

    def test_second_page_exception_keeps_the_first_twenty_and_selected_folders(self):
        backend, _ = self.server.plugins.loaded['paoe-intake']
        sync = backend.sync
        self.api(INTAKE+'config', dict(bilibili_folders=['29']))
        cards = [dict(id=f'card{n:04}', title=f'收藏 {n}') for n in range(20)]
        first = dict(result=dict(result=dict(value=dict(rows=cards))))
        # Chromium returns an empty JS object AND exceptionDetails. The old
        # reader took {} as a successful page and raised KeyError('rows').
        failure = dict(result=dict(result=dict(value={}), exceptionDetails=dict(
            exception=dict(description='TypeError: root.closest is not a function?private=do-not-log'))))
        with patch.object(sync, '_target', return_value=(1234, '/devtools/page/test')), \
                patch.object(sync, '_exchange', side_effect=[first, failure]) as wire:
            result = self.api(INTAKE+'sync', dict(platform='xiaohongshu'))
        self.assertEqual(wire.call_count, 2)
        self.assertTrue(result['interrupted'])
        self.assertIn('脚本', result['message'])
        self.assertNotIn('do-not-log', str(result))
        self.assertEqual(result['candidates'], 20)
        self.assertIsNone(result['last_sync_at'])
        self.restart()
        state = self.api(INTAKE+'state')
        self.assertEqual(len(state['items']), 20)
        self.assertEqual(state['accounts']['bilibili']['selected_folders'], ['29'])
        self.assertFalse((self.folder/'EXM/Intake').exists())
        self.assertFalse(list((self.folder/'Assets/intake').glob('*/*/note.md')))
        backend, _ = self.server.plugins.loaded['paoe-intake']
        with patch.object(backend.sync, '_read', side_effect=[
                dict(rows=cards), dict(rows=cards+[dict(id='card0020', title='第二页')])]):
            resumed = self.api(INTAKE+'sync', dict(platform='xiaohongshu', limit=21))
        self.assertEqual((resumed['skipped'], resumed['candidates']), (20, 1))

    def test_reopen_only_a_closed_dedicated_profile_once_on_explicit_sync(self):
        backend, ctx = self.server.plugins.loaded['paoe-intake']
        sync = backend.sync
        platform = 'xiaohongshu'
        profile = sync._profile(ctx, platform)
        (profile/'Default').mkdir(parents=True)
        (profile/'DevToolsActivePort').write_text('1234\n/devtools/browser/local\n')
        ready = (1234, '/devtools/page/example')
        with patch.object(sync, 'login') as launch, patch.object(sync, 'sleep'), \
                patch.object(sync, '_target', side_effect=[
                    sync.WindowClosed(), ready, ready, sync.WindowClosed('中途关闭')]), \
                patch.object(sync, '_exchange', return_value=dict(result=dict(result=dict(
                    value=dict(rows=[dict(id='first001', title='首条')]))))):
            self.api(INTAKE+'state')
            launch.assert_not_called()
            result = self.api(INTAKE+'sync', dict(platform=platform))
            launch.assert_called_once_with(ctx, platform, background=True)
            self.assertTrue(result['needs_login'])
            self.assertEqual(result['added'], 1)
        with patch.object(sync, 'login') as launch, \
                patch.object(sync, '_target', side_effect=sync.NeedsLogin('请完成验证')):
            self.assertTrue(self.api(INTAKE+'sync', dict(platform=platform))['needs_login'])
            launch.assert_not_called()

    def test_auth_challenge_aborts_without_partial_writes(self):
        backend, ctx = self.server.plugins.loaded['paoe-intake']
        self.api(INTAKE+'config', dict(bilibili_folders=['1']))
        replies = [dict(mid=12, isLogin=True), dict(list=[dict(id='1', title='吃的', media_count=1)]),
                   dict(medias=[dict(type=2, bvid='BV1234567890', title='原件')])]
        with patch.object(backend.bili_access, '_load_session', return_value='offline'), \
                patch.object(backend.bili_access.HTTP, 'json', side_effect=[
                    *((reply, None) for reply in replies), backend.sync.NeedsLogin('原站验证')]) as wire:
            result = self.api(INTAKE+'sync', dict(platform='all'))
            self.assertEqual(wire.call_count, 4)
            self.assertTrue(result['needs_login'])
            self.assertEqual(result['added'], 0)
            self.assertIsNone(self.api(INTAKE+'state')['last_sync_at'])
            self.assertFalse((self.folder/'Assets').exists())
            self.assertFalse((self.folder/'EXM/Intake').exists())

    def test_catalog_sources_clusters_safe_docs_and_official_cli_write(self):
        workflow = self.folder/'Libraries/workflow'
        skill = self.folder/'Libraries/skill'
        for folder, name, text in [(workflow, 'Workflows/wf-test.md', '工作流说明'), (skill, 'focus/SKILL.md', '技能说明')]:
            file = folder/name
            file.parent.mkdir(parents=True, exist_ok=True)
            file.write_text(text, encoding='utf8')
        with (workflow/'CATALOG.md').open('a', encoding='utf8') as f:
            f.write('| wf-test | 拍摄\\|用光 | Workflows | active | 光线, camera | Workflows\\wf-test.md |\n')
        with (skill/'CATALOG.md').open('a', encoding='utf8') as f:
            f.write('| focus | 对焦 | active | 17 | 3 | 2 | 4.5 | 2026-12-18 | focus\\SKILL.md |\n')
            f.write('| old | 旧技能 | retired | 1 | 0 | 1 |  |  | old\\SKILL.md |\n')
        tools = self.folder/'System/TOOL-CATALOG.md'
        tools.write_text('---\nschema: paos-tool-catalog/v1\n---\n\n'
                         '| tool_id | 用途 | 安装位置（真实路径） | 调用入口 | 关键 IO | 依赖环境 | 维护者 | 可用状态 |\n'
                         '| --- | --- | --- | --- | --- | --- | --- | --- |\n'
                         '| camera | 读照片 | C:/ | 程序 | 图片 | Windows | S010 | 已验证 |\n', encoding='utf8')
        registry = self.data/'library-roots.json'
        registry.write_text(json.dumps(dict(json.loads(registry.read_text('utf8')), tool_catalog=str(tools))), encoding='utf8')
        log = self.folder/'System/FRICTIONS.md'
        log.write_text('# 本周\n\n## 提醒未收到\n\n2026-12-18 现场。\n状态：已解决\n\n'
                       '## 12 月 19 日 · 画板提醒没响\n\n已入箱，还没确认。\n', encoding='utf8')
        res = self.api(RSI+'overview')
        self.assertEqual(res['workflows'][0]['title'], '拍摄|用光')
        self.assertEqual(res['skills'][0]['uses_30d'], 3)
        self.assertEqual(res['tools'][0]['maintainer'], 'S010')
        self.assertEqual(res['rsi_summary']['retired_methods'], 1)
        self.assertEqual(res['frictions']['clusters'][0]['count'], 2)
        self.assertEqual(res['frictions']['resolved_count'], 1)
        self.assertEqual(res['frictions']['unknown_count'], 1)
        for kind, key, expected in [('skill', 'focus', '技能说明'), ('workflow', 'wf-test', '工作流说明'),
                                    ('tool', 'camera', '读照片'), ('friction', res['frictions']['items'][0]['id'], '已入箱')]:
            self.assertIn(expected, self.api(RSI+'doc?' + urlencode(dict(kind=kind, id=key)))['text'])
            self.api(RSI+'doc?' + urlencode(dict(kind=kind, id='../../private')), status=404)
        unknown = self.api(RSI+'friction', dict(home='S010', title='未登记员工', detail='不应写入'))
        self.assertFalse(unknown['ok'])
        self.assertNotIn('未登记员工', log.read_text('utf8'))
        added = self.api(RSI+'friction', dict(home='S001', title='唤醒定位', detail='第一次未读\n第二次已读',
                                              source_ref='Works/证据.md'))['entry']
        self.assertEqual(added['source'], 'S001')
        self.assertEqual(added['status'], 'open')
        self.assertEqual(log.read_text('utf8').count('唤醒定位'), 1)
        self.assertIn('> 第一次未读', log.read_text('utf8'))
        self.assertEqual(self.api(RSI+'overview')['frictions']['total'], 3)
        with (skill/'CATALOG.md').open('a', encoding='utf8') as f:
            f.write('| evil | 越界 | active | 0 | 0 | 0 |  |  | ../../System/FRICTIONS.md |\n')
        self.api(RSI+'doc?kind=skill&id=evil', status=400)

    def test_disabled_and_broken_manifests_do_not_own_the_board(self):
        self.root = self.base/'test-plugins'
        shutil.copytree(ROOT, self.root)
        bad = self.root/'bad'
        bad.mkdir()
        (bad/'plugin.json').write_text('{broken')
        skipped = self.root/'disabled'
        skipped.mkdir()
        (skipped/'plugin.json').write_text(json.dumps(dict(id='disabled', version='1', name='off',
                                                            backend='backend.py')))
        (skipped/'backend.py').write_text("raise AssertionError('disabled code was executed')")
        settings = self.data/'runtime/desktop/plugins.json'
        settings.parent.mkdir(parents=True, exist_ok=True)
        settings.write_text('{"disabled":false}')
        self.restart()
        rows = {r['id']:r for r in self.api('plugins')['plugins']}
        self.assertNotIn('error', rows['disabled'])
        self.assertIn('JSONDecodeError', rows['bad']['error'])
        self.assertTrue(self.api(RSI+'overview')['ok'])
        self.assertTrue(self.api(CORNER+'brief')['ok'])
        self.assertTrue(self.rpc('snapshot')['people'])
        (self.root/'paoe-intake').rename(self.base/'removed')
        self.api(INTAKE+'state', status=404)
        self.assertNotIn('paoe-intake', [row['id'] for row in self.api('plugins')['plugins']])
        self.assertEqual(len(self.rpc('snapshot')['people']), 1)
        self.api(CORNER+'toggle', dict(enabled=False))
        self.assertFalse(self.server.app.events.watches)
        self.api(CORNER+'toggle', dict(enabled=True))
        self.assertIn('plugin:paoe-guapi-corner:brief', self.server.app.events.watches)

    def test_default_port_collision_and_explicit_zero(self):
        # No port on any existing workstation is contacted or released here.
        import paos_desktop_server as server
        import errno
        maker = server.create_server
        with patch.object(server, 'DesktopServer', side_effect=[
                OSError(errno.EADDRINUSE, 'in use'), 'auto', 'readonly', 'chosen']) as constructor:
            self.assertEqual(maker(installation_file=self.install), 'auto')
            self.assertEqual(maker(installation_file=self.install, readonly=True), 'readonly')
            self.assertEqual(maker(installation_file=self.install, port=0), 'chosen')
            self.assertEqual([call.args[4] for call in constructor.call_args_list], [18421, 0, 0, 0])
        with patch.object(server, 'DesktopServer', side_effect=PermissionError('not allowed')) as constructor:
            with self.assertRaises(PermissionError):
                maker(installation_file=self.install)
            self.assertEqual(constructor.call_count, 1)

    def test_suggested_uses_are_real_candidates_and_route_is_a_plugin_reference(self):
        (self.project/'INDEX.md').write_text('# Orbit · 相机项目\n', encoding='utf8')
        index = self.folder/'Libraries/skill/.paos/catalog.json'
        catalog = json.loads(index.read_text('utf8'))
        catalog['items'] = [dict(id='camera', title='拍摄方法', status='active', tags=['光线']),
                            dict(id='old', title='旧稿', status='retired', tags=['光线'])]
        index.write_text(json.dumps(catalog), encoding='utf8')
        before = desktop.tree(self.project)
        args = dict(input=LINK, title='Orbit 的光线', route_to_guapi=True)
        item = self.api(INTAKE+'add', args)['item']
        self.assertEqual([x['label'] for x in item['suggested_uses']], ['Orbit · 相机项目', '拍摄方法'])
        docs = self.api(CORNER+'brief')['items']
        self.assertEqual(docs[0]['doc_ref'], 'plugin:paoe-intake/'+item['asset_id'])
        self.assertEqual(before, desktop.tree(self.project))
        choices = [dict(id=str(i), title='重要决定', level='decision') for i in range(5)]
        self.api(CORNER+'brief', dict(items=choices))
        result = self.api(INTAKE+'add', dict(args, input='https://example.invalid/another'))
        self.assertEqual(result['added'], 1)
        self.assertFalse(result['routed'])
        self.assertEqual([row['id'] for row in self.api(CORNER+'brief')['items']], [str(i) for i in range(5)])

    def test_escaped_clipping_and_preserved_manual_bytes_across_days(self):
        backend, _ = self.server.plugins.loaded['paoe-intake']
        args = dict(input=LINK, title='标题 ![[干扰]]', selection_text='## 意外标题\n![](https://example.invalid/x)')
        with patch.object(backend, '_now', return_value='2026-01-01T23:59:59+08:00'):
            result = self.api(INTAKE+'add', args)
        note = Path(result['asset_dir'])/'note.md'
        self.assertNotIn('![[', note.read_text('utf8'))
        self.assertNotIn('![](', note.read_text('utf8'))
        manual = b'\xef\xbb\xbf' + note.read_bytes().replace(b'\n', b'\r\n') + '手工分析   '.encode()
        note.write_bytes(manual)
        day = Path(result['exm_file'])
        original = day.read_bytes()
        self.restart()
        next_day = self.api(INTAKE+'add', dict(input=LINK, note='新发现'))
        self.assertEqual(next_day['exm_file'], result['exm_file'])
        self.assertTrue(note.read_bytes().startswith(manual))
        self.assertEqual(list(day.parent.iterdir()), [day])
        self.assertEqual(day.read_bytes(), original)

    def test_reject_redirected_assets_and_reserved_roots(self):
        import subprocess
        for location in (self.project/'Works', self.data, self.folder/'EXM', self.folder/'System',
                         self.folder/'Libraries/skill'):
            self.api(INTAKE+'config', dict(assets_root=str(location)), status=400)
        outside = self.base/'outside'
        outside.mkdir()
        link = self.folder/'Assets/intake/youtube'
        link.parent.mkdir(parents=True)
        shell = Path(os.environ['SystemRoot'])/'System32/WindowsPowerShell/v1.0/powershell.exe'
        subprocess.run([shell, '-NoProfile', '-NonInteractive', '-Command',
                        "$ErrorActionPreference='Stop';"
                        "New-Item -ItemType Junction -Path $env:TEST_LINK -Target $env:TEST_TARGET | Out-Null"],
                       env=dict(os.environ, TEST_LINK=str(link), TEST_TARGET=str(outside)),
                       check=True, capture_output=True, timeout=12)
        self.addCleanup(os.rmdir, link)
        self.assertEqual(link.resolve(), outside)
        self.api(INTAKE+'add', dict(input=LINK), status=403)
        self.api(INTAKE+'item?asset_id=youtube:abcdefghijk', status=403)
        with patch('os.startfile') as opener:
            self.api(INTAKE+'folder', dict(asset_id='youtube:abcdefghijk'), status=403)
            opener.assert_not_called()
        self.assertFalse(list(outside.iterdir()))

    def test_two_servers_share_first_pair_and_collection(self):
        other = self.__class__()
        other.server = desktop.create_server(installation_file=self.install, port=0)
        other.thread = Thread(target=other.server.serve_forever, daemon=True)
        other.thread.start()
        self.addCleanup(other.finish)
        clients = [self, other]
        with ThreadPoolExecutor(max_workers=6) as pool:
            keys = list(pool.map(lambda c: c.api(INTAKE+'extension-pair', {})['extension_token'], clients))
            self.assertEqual(keys[0], keys[1])

            def send(i):
                if i % 5 == 0:
                    clients[i%2].api(INTAKE+'state')
                    return {}
                return clients[i%2].api(INTAKE+'add', dict(input=LINK, note=str(i%7)))

            results = list(pool.map(send, range(35)))
        self.assertEqual(sum(r.get('added', 0) for r in results), 1)
        self.assertEqual(sum(r.get('excerpt_added', 0) for r in results), 7)
        item = self.api(INTAKE+'state')['items'][0]
        self.assertEqual(item['clip_count'], 7)
        self.assertNotIn('clips', item)
        self.assertNotIn('derived_count', item)
        path = Path(results[1]['asset_dir'])/'asset.json'
        record = json.loads(path.read_text('utf8'))
        record['derived'].append(dict(kind='keyframe', path='derived/key.jpg'))
        path.write_text(json.dumps(record))
        self.assertEqual(other.api(INTAKE+'state')['items'][0]['derived_count'], 1)
        self.assertEqual(other.api(INTAKE+'item?asset_id=youtube:abcdefghijk')['derived'], [])

    def test_open_reader_cannot_block_replacement_mid_save(self):
        from threading import Event
        import paos_plugin_host as host
        from paos_local_writer import BusyWriter, edit_file
        path = Path(self.api(INTAKE+'add', dict(input=LINK))['asset_dir'])/'asset.json'
        opened, release = Event(), Event()

        def read_now(file):
            with file.open(encoding='utf8') as stream:
                opened.set()
                self.assertTrue(release.wait(6))
                return json.load(stream)

        with patch.object(host, 'preferences', side_effect=read_now), ThreadPoolExecutor(max_workers=1) as pool:
            reading = pool.submit(host.read_json, path)
            self.assertTrue(opened.wait(6))
            try:
                with self.assertRaises(BusyWriter), edit_file(path, timeout=0):
                    self.fail('A writer must wait until the Windows file handle closes')
            finally:
                release.set()
            self.assertEqual(reading.result()['item_id'], 'abcdefghijk')
        self.assertTrue(self.api(INTAKE+'add', dict(input=LINK, note='接续'))['excerpt_added'])

    def test_clips_do_not_displace_prior_suggestions_or_predict_a_decision(self):
        first = dict(input=LINK, title='视频', note='第一段', route_to_guapi=True)
        second = dict(input='https://example.invalid/next', title='文章', route_to_guapi=True)
        for args in (first, second, first, dict(first, note='第二段')):
            self.assertTrue(self.api(INTAKE+'add', args)['routed'])
        items = self.api(CORNER+'brief')['items']
        self.assertEqual([item['title'] for item in items], ['视频', '文章'])
        self.assertEqual(items[0]['summary'], '第二段')
        self.assertEqual(items[0]['suggested_reply'], '')
        path = self.data/'runtime/system-board/coordinator-brief.json'
        path.write_text('not valid json')
        saved = self.api(INTAKE+'add', dict(second, input='https://example.invalid/third'))
        self.assertTrue(saved['added'])
        self.assertFalse(saved['routed'])
        self.assertTrue(saved['route_error'])
        self.assertTrue(Path(saved['exm_file']).is_file())
        self.assertEqual(path.read_text(), 'not valid json')

    def test_clipper_enriches_a_note_without_leaking_the_access_link(self):
        link = 'https://www.xiaohongshu.com/explore/123456ABCD'
        token = 'sample-for-offline-unit-test'
        signed = link + '?xsec_token=' + token + '&xsec_source=pc_user&utm_source=elsewhere'
        project = self.api(INTAKE+'extension-pair', {})
        headers = {'Origin': EXT, TOKEN: project['extension_token']}
        msg = dict(input=signed, title='离线笔记', author='原作者', tags=['#观察', '观察', '摄影'],
                   images=['https://sns-webpic-qc.xhscdn.com/sample.png?token=discard'],
                   excerpt='原文'*2000, note='原链 ' + signed, route_to_guapi=True)
        reply = self.api(INTAKE+'add', msg, headers=headers, auth=False)
        item = self.api(INTAKE+'item?asset_id=xiaohongshu:123456ABCD')
        fields = item['item']
        self.assertEqual(fields['author'], '原作者')
        self.assertEqual(fields['tags'], ['观察', '摄影'])
        self.assertEqual(fields['body_status'], 'excerpt')
        self.assertEqual(fields['transcript_status'], 'none')
        self.assertEqual(fields['distill_status'], 'pending')
        self.assertEqual(fields['xsec_url'], link+'?xsec_token='+token+'&xsec_source=pc_user')
        self.assertEqual(fields['images'], ['https://sns-webpic-qc.xhscdn.com/sample.png'])
        self.assertIn('原作者', item['note'])
        self.assertIn('图 1', item['note'])
        self.assertIn('摄影', item['note'])
        for value in (reply, self.api(CORNER+'brief'), self.api(INTAKE+'state'), item['note'],
                      Path(reply['exm_file']).read_text('utf8')):
            self.assertNotIn(token, str(value))
        self.assertNotIn('images', reply['item'])
        again = self.api(INTAKE+'add', dict(input=link, author='短', excerpt='摘要'))['item']
        self.assertEqual(again['author'], fields['author'])
        self.assertEqual(again['summary'], fields['summary'])
        for delta in (dict(images=['https://xhscdn.com.example.invalid/p.jpg']),
                      dict(images=['http://sns.xhscdn.com/p.jpg']), dict(images=['https://a@xhscdn.com/p']),
                      dict(images=['https://sns.xhscdn.com/img']*65), dict(tags='not an array'),
                      dict(part=3), dict(excerpt='文'*4001)):
            self.api(INTAKE+'add', {**msg, **delta}, status=400)
        data = self.api(INTAKE+'add', dict(input='BV1234567890', part=3, timestamp_sec=21))
        self.assertTrue(data['item']['clips'][0]['url'].endswith('?p=3&t=21'))

    def test_media_only_serves_local_regular_verified_images(self):
        data = self.api(INTAKE+'add', dict(input=LINK))
        folder = Path(data['asset_dir'])
        asset = data['item']['asset_id']
        prefix = '/api/'+INTAKE+'media?'
        def get(name, **options):
            return self.request(prefix+urlencode(dict(asset_id=asset, file=name)), **options)
        jpeg = b'\xff\xd8\xff\xe0' + bytes(100)
        path = folder/'derived/cover.jpg'
        path.write_bytes(jpeg)
        self.assertEqual(get('derived/cover.jpg', auth=False)[0], 401)
        pair = self.api(INTAKE+'extension-pair', {})
        self.assertEqual(get('derived/cover.jpg', headers={'Origin': EXT, TOKEN:pair['extension_token']})[0], 401)
        status, headers, raw = get('derived/cover.jpg')
        self.assertEqual((status, headers['Content-Type'], raw), (200, 'image/jpeg', jpeg))
        self.assertEqual(headers['X-Content-Type-Options'], 'nosniff')
        self.assertEqual(get('derived/cover.jpg', method='HEAD')[2], b'')
        for name in ('../cover.jpg', 'derived/../cover.jpg', 'derived/.private.jpg',
                     'derived/.hidden/f.jpg', 'derived/cover.jpg:s', 'derived/p.svg', 'asset.json',
                     'derived\\cover.jpg', 'derived/%2e%2e/image.png', str(path)):
            self.assertEqual(get(name)[0], 400, name)
        for content in [b'<html>not an image', b'\x89PNG\r\n\x1a\n'+bytes(128), jpeg+bytes(5*1024*1024)]:
            path.write_bytes(content)
            self.assertEqual(get('derived/cover.jpg')[0], 400)
        path.write_bytes(jpeg)
        self.restart(readonly=True)
        self.assertEqual(get('derived/cover.jpg')[2], jpeg)
        with patch.object(self.server.plugins, 'request', return_value=('text/html', b'<script>')):
            self.assertEqual(get('derived/cover.jpg')[0], 400)

    def test_image_protection_is_visible_without_reading_or_changing_previews(self):
        data=self.api(INTAKE+'add',dict(input=LINK))
        folder=Path(data['asset_dir'])
        asset=data['item']['asset_id']
        manifest=folder/'asset.json'
        cover='derived/cover.jpg'
        photo='derived/images/001.jpg'
        (folder/photo).parent.mkdir()
        jpeg=b'\xff\xd8\xff\xe0'+bytes(100)
        for name in (cover,photo):
            (folder/name).write_bytes(jpeg)
        entry=json.loads(manifest.read_text('utf-8-sig'))
        entry['cover_file']=cover
        manifest.write_text(json.dumps(entry),encoding='utf8')
        before=manifest.read_bytes()
        self.restart(readonly=True)
        def summary():
            return self.api(INTAKE+'state')['items'][0]
        def detail():
            return self.api(INTAKE+'item?'+urlencode(dict(asset_id=asset)))['item']
        def fetch(name):
            return self.request('/api/'+INTAKE+'media?'+urlencode(dict(asset_id=asset,file=name)))
        self.assertFalse(summary().get('image_issues'))
        for name in (cover,photo):
            (folder/(Path(name).stem+'.link')).hardlink_to(folder/name)
        self.assertEqual(summary()['image_issues'],{cover:'protected'})
        self.assertEqual(detail()['image_issues'],{cover:'protected',photo:'protected'})
        for name in (cover,photo):
            self.assertEqual(fetch(name)[0],403)
            (folder/(Path(name).stem+'.link')).unlink()
            self.assertEqual(fetch(name)[2],jpeg)
        self.assertFalse(detail().get('image_issues'))
        (folder/cover).unlink()
        self.assertEqual(summary()['image_issues'],{cover:'missing'})
        self.assertEqual(fetch(cover)[0],404)
        self.assertEqual(manifest.read_bytes(),before)

    def test_preview_repairs_only_requested_cards_and_survives_restart(self):
        backend, _ = self.server.plugins.loaded['paoe-intake']
        sync = backend.sync
        card = dict(id='card1234', images=['https://sns.xhscdn.com/old.jpg'])
        original = b'\xff\xd8\xfforiginal'
        with patch.object(sync, '_collection', return_value=dict(rows=[card])), \
                patch.object(sync, 'pause'), patch.object(backend.media, 'fetch', return_value=original):
            item = self.api(INTAKE+'sync', dict(platform='xiaohongshu', limit=1))['items'][0]
        asset = item['asset_id']
        folder = self.folder/'Assets/intake/xiaohongshu'/card['id']
        (self.base/'sync-link').hardlink_to(folder/item['cover_file'])
        before = desktop.tree(folder)
        url = 'https://sns.xhscdn.com/card.webp?ticket=private'
        preview = b'RIFF1234WEBPsample'
        calls = []
        def read(ctx, platform, script):
            calls.append(script)
            if 'await fetch' in script:
                return dict(data=base64.b64encode(preview).decode())
            return dict(rows=[dict(id='other123', cover='https://sns.xhscdn.com/other'),
                              dict(id=card['id'], cover=url)])
        route = INTAKE+'xiaohongshu/covers'
        request = dict(asset_ids=[asset])
        endpoint = '/api/'+INTAKE+'cover-preview?'+urlencode(dict(asset_id=asset))
        media = '/api/'+INTAKE+'media?'+urlencode(dict(asset_id=asset, file=item['cover_file']))
        with patch.dict(os.environ, LOCALAPPDATA=str(self.base/'local')):
            with patch.object(sync, '_read', side_effect=read), patch.object(sync, 'pause'):
                self.api(route, dict(request, url=url), status=400)
                self.assertFalse(calls)
                result = self.api(route, request)
                self.assertEqual((result['requested'], result['restored']), (1, 1))
                self.assertNotIn('private', str(result))
                self.assertEqual(self.api(route, request)['requested'], 0)
                self.assertEqual(len(calls), 2)
                self.assertIn(url, calls[1])
            self.restart(readonly=True)
            self.api(route, request, status=403)
            self.assertEqual(self.request(endpoint, auth=False)[0], 401)
            self.assertEqual(self.request(endpoint)[2], preview)
            self.assertEqual(self.request(media)[0], 403)
            current = self.api(INTAKE+'state')['items'][0]
            self.assertTrue(current['cover_preview'])
            self.assertEqual(current['intake_stage'], 'candidate')
            self.assertFalse((self.folder/'EXM/Intake').exists())
            self.assertEqual(before, desktop.tree(folder))
            cached = next((self.base/'local').rglob('*.img'))
            (self.base/'second-link').hardlink_to(cached)
            self.assertEqual(self.request(endpoint)[0], 403)
            self.assertEqual(self.api(INTAKE+'state')['items'][0]['image_issues'],
                             {item['cover_file']: 'protected'})
            (self.base/'sync-link').unlink()
            self.assertFalse(self.api(INTAKE+'state')['items'][0].get('cover_preview'))
            self.assertEqual(self.request(media)[2], original)

    def test_cover_repair_stops_on_login_and_skips_saved_cards_on_resume(self):
        backend, _ = self.server.plugins.loaded['paoe-intake']
        sync = backend.sync
        rows = [dict(id=f'note00{n}', cover=f'https://sns.xhscdn.com/{n}.jpg') for n in range(3)]
        ids = ['xiaohongshu:'+row['id'] for row in rows]
        route = INTAKE+'xiaohongshu/covers'
        jpeg = b'\xff\xd8\xffpicture'
        with patch.dict(os.environ, LOCALAPPDATA=str(self.base/'local')), \
                patch.object(sync, '_collection', return_value=dict(rows=rows)), \
                patch.object(sync, 'pause'), patch.object(backend.media, 'fetch', return_value=jpeg) as fetch:
            self.api(INTAKE+'sync', dict(platform='xiaohongshu', limit=3))
            for row in rows:
                (self.folder/'Assets/intake/xiaohongshu'/row['id']/'derived/cover.jpg').unlink()
            fetch.reset_mock()
            fetch.side_effect = [jpeg, sync.NeedsLogin('expired')]
            partial = self.api(route, dict(asset_ids=ids))
            self.assertTrue(partial['needs_login'])
            self.assertEqual((partial['requested'], partial['restored'], fetch.call_count), (3, 1, 2))
            fetch.side_effect = [b'not an image', jpeg]
            resumed = self.api(route, dict(asset_ids=ids))
            self.assertEqual((resumed['requested'], resumed['restored']), (2, 1))
            self.assertEqual(len(resumed['warnings']), 1)
            items = self.api(INTAKE+'state')['items']
            self.assertEqual({i['asset_id'] for i in items if i.get('cover_preview')}, {ids[0], ids[2]})
            self.assertTrue(all(i['intake_stage']=='candidate' for i in items))

    def test_watch_later_and_near_matching_names_require_approval(self):
        backend, _ = self.server.plugins.loaded['paoe-intake']
        sync = backend.sync
        self.api(INTAKE+'config', dict(bilibili_folders=['toview', '8']))
        seen = []

        def fetch(ctx, path, projection):
            seen.append(path)
            if path.endswith('nav'):
                return dict(mid=1)
            if 'list-all' in path:
                return dict(folders=[dict(id=8, title='吃的备选', media_count=1)])
            if 'toview' in path:
                return dict(count=1, rows=[dict(type=2, bvid='BV0000000001', title='稍后')])
            if 'media_id=8' in path:
                return dict(rows=[dict(type=2, bvid='BV0000000002', title='普通')])
            if 'detail?' in path:
                return dict(bvid='BV0000000001', aid=1, cid=12, title='选中的视频', pages=[dict(page=1, cid=12, part='第一章', duration=20)],
                            stat=dict(view=20), pubdate=1234567)
            if '/x/player/wbi/v2' in path:
                return dict(bvid='BV0000000001', aid=1, cid=12, subtitles=[])
            raise AssertionError('unexpected request')

        with patch.object(sync, '_bili', side_effect=fetch), patch.object(backend.bili_access, '_load_session', return_value='offline'):
            later = self.api(INTAKE+'bilibili/folders')['folders'][-1]
            self.assertEqual(later, dict(id='toview', title='稍后再看', selected=True, media_count=1))
            found = self.api(INTAKE+'sync', dict(platform='bilibili', force=True))
            self.assertEqual(found['candidates'], 2)
            self.assertFalse((self.folder/'EXM/Intake').exists())
            self.assertFalse(any('detail?' in url for url in seen))
            for item in found['items']:
                self.assertEqual(item['intake_stage'], 'candidate')
                self.assertFalse(item['exm_ref'])
            self.api(INTAKE+'hydrate', dict(asset_ids=[]), status=400)
            self.api(INTAKE+'hydrate', dict(asset_ids=['bilibili:BV0000000001', '../other']), status=400)
            self.assertFalse(any('detail?' in url for url in seen))
            ids = ['bilibili:BV0000000001']*2
            # The title remains public. Expiration between reading the list
            # and submitting checked IDs must stop before a detail or EXM write.
            with patch.object(sync, 'bili_account', side_effect=sync.NeedsLogin('请重新登录')):
                expired = self.api(INTAKE+'hydrate', dict(asset_ids=ids))
            self.assertTrue(expired['needs_login'])
            self.assertEqual(expired['pending_ids'], ids[:1])
            self.assertEqual(expired['promoted'], 0)
            self.assertFalse((self.folder/'EXM/Intake').exists())
            self.assertFalse(any('detail?' in url for url in seen))
            approved = self.api(INTAKE+'hydrate', dict(asset_ids=ids))
            self.assertEqual(approved['promoted_ids'], ids[:1])
            self.assertEqual(approved['items'][0]['transcript_status'], 'none')
            self.assertEqual(approved['items'][0]['pages'][0]['part'], '第一章')
            self.assertEqual(approved['items'][0]['stat']['view'], 20)
            again = self.api(INTAKE+'hydrate', dict(asset_ids=ids))
            self.assertEqual(again['already_archived_ids'], ids[:1])
            self.assertEqual(sum('detail?' in url for url in seen), 1)
            self.assertNotIn('普通', Path(approved['exm_file']).read_text('utf8'))
            direct = self.api(INTAKE+'add', dict(input='BV0000000002', note='手动确认'))
            self.assertTrue(direct['promoted'])
            self.assertEqual(direct['item']['intake_stage'], 'archived')
            self.assertEqual(Path(direct['exm_file']).read_text('utf8').count('<!-- asset_id='), 2)

    def test_exact_food_folder_preferred_track_and_unavailable_video(self):
        backend, _ = self.server.plugins.loaded['paoe-intake']
        sync = backend.sync
        self.api(INTAKE+'config', dict(bilibili_folders=['1', '2']))
        raw = json.dumps(dict(body=[{'from':7.7,'to':8,'content':'原话'}, {'from':3660.3,'to':3661,'content':'一小时以后'}])).encode()
        resources = []

        def public(url, kind):
            resources.append(kind)
            if kind=='subtitle':
                self.assertIn('zh-CN', url)
                return raw
            return b'\x89PNG\r\n\x1a\n'+bytes(40)

        def read(ctx, path, code):
            if path.endswith('nav'):
                return dict(mid=1)
            if 'list-all?' in path:
                return dict(folders=[dict(id=1,title='其他',media_count=1),dict(id=2,title='吃的',media_count=2)])
            if 'media_id=1' in path:
                return dict(rows=[dict(bvid='BV0000000002',type=2)])
            if 'media_id=2' in path:
                return dict(rows=[dict(type=2,bvid='BV0000000001',time=60),dict(type=2,bvid='BV0000000002')])
            if 'detail?bvid=BV0000000001' in path:
                raise ValueError('视频下架')
            if 'detail?bvid=BV0000000002' in path:
                return dict(bvid='BV0000000002', aid=77, cid=3, title='新视频',
                            pages=[dict(page=1, cid=3, duration=3700)], subtitles=[dict(lan='zh-CN', id='33')],
                            cover='https://i0.hdslb.com/sample.png')
            if 'player/wbi/v2' in path:
                return dict(bvid='BV0000000002', aid=77, cid=3, subtitles=[dict(lan=lang, id='33', lan_doc=lang, subtitle_url='https://aisubtitle.hdslb.com/'+lang+'?token=private')
                                       for lang in ('en','ai-zh','zh-CN')])
            raise AssertionError('unexpected request')

        with patch.object(sync, '_bili', side_effect=read), patch.object(backend.bili_access, '_load_session', return_value='offline'), \
                patch.object(backend.bili_access.HTTP, 'resource', side_effect=public):
            result = self.api(INTAKE+'sync', dict(platform='bilibili'))
        self.assertEqual((result['added'],result['skipped'],result['candidates']), (1,1,0))
        self.assertEqual(result['warnings'][0]['item_id'], 'BV0000000001')
        self.assertEqual(resources, ['subtitle','bilibili'])
        item = result['items'][0]
        folder = self.folder/'Assets/intake/bilibili/BV0000000002'
        self.assertEqual(item['intake_stage'], 'archived')
        self.assertEqual(item['transcript_status'], 'ready')
        self.assertNotIn('private', str(item))
        self.assertEqual((folder/'derived/subtitles.zh-CN.json').read_bytes(),raw)
        self.assertEqual((folder/item['transcript_file']).read_text('utf8'),'[00:07] 原话\n[61:00] 一小时以后\n')
        self.assertEqual(item['cover_file'],'derived/cover.png')
        self.assertEqual(self.request('/api/'+INTAKE+'media?'+urlencode(dict(asset_id=item['asset_id'],
                         file=item['cover_file'])))[1]['Content-Type'], 'image/png')
        self.assertIn('实际侧落脚点', (folder/'note.md').read_text('utf8'))

    def test_fourteen_saved_then_challenge_then_resume_without_early_stop(self):
        backend, _ = self.server.plugins.loaded['paoe-intake']
        sync = backend.sync
        self.api(INTAKE+'config', dict(bilibili_folders=['9']))
        calls = []
        challenged = True
        def read(ctx, path, code):
            if path.endswith('nav'):
                return dict(mid=1)
            if 'list-all?' in path:
                return dict(folders=[dict(id=9,title='吃的',media_count=16)])
            if 'media_id=9' in path:
                return dict(rows=[dict(type=2,bvid='BV'+str(i).zfill(10)) for i in range(1,17)])
            if 'detail?' in path:
                n=int(path[-10:])
                calls.append(n)
                if n==15 and challenged:
                    raise sync.NeedsLogin('原站验证')
                return dict(bvid=path[-12:], aid=10+n, cid=n, pages=[dict(page=1,cid=n,duration=95)], title=f'测试{n}')
            if 'player/wbi/v2' in path:
                n=int(path.rsplit('=',1)[1])
                return dict(bvid='BV'+str(n).zfill(10), aid=10+n, cid=n, subtitles=[])
            raise AssertionError('unexpected request')
        with patch.object(sync, '_bili', side_effect=read), patch.object(backend.bili_access, '_load_session', return_value='offline'):
            first = self.api(INTAKE+'sync',dict(platform='bilibili'))
            self.assertCountEqual(calls,range(1,16))
            self.assertTrue(first['needs_login'])
            self.assertEqual(first['added'],14)
            self.assertEqual(Path(first['exm_file']).read_text('utf8').count('<!-- asset_id='),14)
            self.assertEqual(len(self.api(INTAKE+'state')['items']),14)
            challenged = False
            second = self.api(INTAKE+'sync',dict(platform='bilibili'))
            self.assertEqual((second['added'],second['skipped']),(2,14))
            self.assertCountEqual(calls,list(range(1,16))+[15,16])
            third = self.api(INTAKE+'sync',dict(platform='bilibili'))
            self.assertEqual((third['added'],third['skipped']),(0,2))
            self.assertEqual(Path(first['exm_file']).read_text('utf8').count('<!-- asset_id='),16)

    def test_xhs_scroll_then_only_selected_details_and_resumable_interruption(self):
        backend, _ = self.server.plugins.loaded['paoe-intake']
        sync = backend.sync
        calls = []
        rows = [dict(id=f'id0000{n}',url=f'https://www.xiaohongshu.com/explore/id0000{n}?xsec_token=private{n}',
                     title=f'卡片{n}',author='作者',images=[]) for n in range(4)]
        def read(ctx, platform, code):
            if 'const key=' in code:
                key=code.split('const key="')[1].split('"')[0]
                calls.append(key)
                if key=='id00002':
                    raise sync.NeedsLogin('请完成验证')
                return dict(desc='完整正文 ![[不应嵌入]] #镜头', pubdate='2026-12-27',
                            images=['https://sns.xhscdn.com/one.png', 'https://sns.xhscdn.com/two.png'])
            return dict(rows=rows if 'if (true)' in code else rows[:2])
        with patch.object(sync, '_read', side_effect=read),patch.object(sync, 'pause'), \
                patch.object(backend.media,'fetch',return_value=b'\x89PNG\r\n\x1a\n'+bytes(30)):
            found = self.api(INTAKE+'sync',dict(platform='xiaohongshu'))
            self.assertEqual(found['candidates'],4)
            self.assertNotIn('private',str(found))
            self.assertFalse(calls)
            self.assertFalse((self.folder/'EXM/Intake').exists())
            ids = [f'xiaohongshu:id0000{n}' for n in (1,2,3)]
            result = self.api(INTAKE+'hydrate',dict(asset_ids=ids))
            self.assertTrue(result['needs_login'])
            self.assertEqual(result['promoted_ids'],ids[:1])
            self.assertEqual(result['pending_ids'],ids[1:])
            self.assertEqual(calls,['id00001','id00002'])
        detail=self.api(INTAKE+'item?asset_id='+ids[0])
        self.assertIn('完整正文', detail['note'])
        self.assertNotIn('![[', detail['note'])
        self.assertIn('derived/images/002.png',detail['derived'])
        self.assertEqual(detail['item']['transcript_status'],'text_ready')
        self.assertNotIn('private',Path(result['exm_file']).read_text('utf8'))
        self.assertNotIn('private',str(self.api(INTAKE+'state')))
        self.assertIn('xsec_token=private1',detail['item']['xsec_url'])
        self.assertEqual(len([x for x in self.api(INTAKE+'state')['items'] if x['intake_stage']=='archived']),1)

    def test_official_qr_can_link_to_the_phone_account_site(self):
        _, ctx = self.server.plugins.loaded['paoe-intake']
        for site, valid in [('https://account.bilibili.com', True),
                            ('http://account.bilibili.com', False),
                            ('https://account.bilibili.com.example.org', False)]:
            response = dict(url=site+'/scan?mock=offline', qrcode_key='opaque')
            with self.subTest(site=site), patch.object(ctx.qr, '_request', return_value=(response, None)):
                if valid:
                    self.assertEqual(ctx.qr.start()['url'], response['url'])
                else:
                    with self.assertRaises(ValueError):
                        ctx.qr.start()

    def test_after_click_only_the_original_tab_can_supply_the_profile(self):
        backend, ctx = self.server.plugins.loaded['paoe-intake']
        sync = backend.sync
        base = self.data/'runtime/intake-browser/xiaohongshu'
        base.mkdir(parents=True)
        (base/'DevToolsActivePort').write_text('23456\n/devtools/browser/one\n')
        version = dict(webSocketDebuggerUrl='ws://127.0.0.1:23456/devtools/browser/one')
        url = 'https://www.xiaohongshu.com/user/profile/me'
        other = dict(id='other',type='page',url=url)
        original = dict(id='first',type='page',url='')
        previous = (23456, '/devtools/page/first')
        with patch.object(sync,'_json',side_effect=[version,[other,original],version,[other,dict(original,url=url)]]), \
                patch.object(sync,'sleep') as wait, patch.object(sync,'_exchange',return_value={
                    'result':{'result':{'value':{'entered':True}}}}) as exchange:
            self.assertTrue(sync._read(ctx,'xiaohongshu','return {entered:true};',previous=previous)['entered'])
            wait.assert_called_once()
            self.assertEqual(exchange.call_args.args[:2],previous)
        with patch.object(sync,'_json',side_effect=lambda port,p: version if p=='/json/version' else [
                other,dict(original,url='https://www.xiaohongshu.com/404')]), \
                patch.object(sync,'sleep'),patch.object(sync,'_exchange') as exchange:
            with self.assertRaisesRegex(ValueError,'未进入本人主页'):
                sync._read(ctx,'xiaohongshu','',previous=previous)
            exchange.assert_not_called()

    def test_image_without_detail_text_does_not_promote_the_card_summary(self):
        backend, _ = self.server.plugins.loaded['paoe-intake']
        sync = backend.sync
        row = dict(id='still001',url='https://www.xiaohongshu.com/explore/still001',
                   title='标题',summary='只有摘要',author='作者',images=[])
        with patch.object(sync,'_read',return_value=dict(rows=[row])),patch.object(sync,'pause'):
            self.assertEqual(self.api(INTAKE+'sync',dict(platform='xiaohongshu'))['candidates'],1)
        ids = ['xiaohongshu:still001']
        with patch.object(sync,'_read',return_value=dict(desc='',images=['https://example.invalid/photo'])), \
                patch.object(sync,'pause'),patch.object(backend.media,'fetch') as fetch:
            result = self.api(INTAKE+'hydrate',dict(asset_ids=ids))
        self.assertEqual(result['promoted_ids'],[])
        self.assertEqual(result['pending_ids'],ids)
        self.assertIn('有图片',result['warnings'][0]['message'])
        self.assertEqual(self.api(INTAKE+'state')['items'][0]['intake_stage'],'candidate')
        fetch.assert_not_called()

    def test_lost_collection_stops_the_batch_but_one_absent_card_does_not(self):
        backend, _ = self.server.plugins.loaded['paoe-intake']
        sync = backend.sync
        rows = [dict(id=f'note000{n}',url=f'https://www.xiaohongshu.com/explore/note000{n}',
                     title='收藏',author='作者',images=[]) for n in range(10)]
        ids = ['xiaohongshu:'+row['id'] for row in rows]
        with patch.object(sync, '_read', return_value=dict(rows=rows)), patch.object(sync, 'pause'):
            self.assertEqual(self.api(INTAKE+'sync',dict(platform='xiaohongshu'))['candidates'],10)
        with patch.object(sync, 'pause'), patch.object(sync,'_read',side_effect=[
                dict(unavailable='已移出收藏'), ValueError('未能打开本人的收藏标签')]) as read:
            report = self.api(INTAKE+'hydrate',dict(asset_ids=ids))
        self.assertEqual(read.call_count,2)
        self.assertEqual(report['pending_ids'],ids)
        self.assertTrue(report['interrupted'])
        self.assertFalse(report['needs_login'])
        self.assertIn('收藏标签',report['message'])
        self.assertEqual(len(report['warnings']),1)

    def test_official_qr_uses_one_private_session_and_never_opens_edge(self):
        from email.message import Message
        backend, ctx = self.server.plugins.loaded['paoe-intake']
        access = backend.bili_access
        fresh = dict(url='https://passport.bilibili.com/scan?mock=offline', qrcode_key='opaque')
        headers = Message()
        headers.add_header('Set-Cookie', 'SESSDATA=example-only; Secure; HttpOnly')
        headers.add_header('Set-Cookie', 'extra=not-needed; Secure')
        qr = INTAKE+'bilibili/qr/'
        with patch.object(ctx.qr, '_request', side_effect=[
                (fresh, None), (fresh, None), (dict(code=86101), None),
                (dict(code=86090), None), (dict(code=0), headers)]) as request:
            first = self.api(qr+'start', {})
            self.assertNotIn('opaque', str(first))
            new = self.api(qr+'start', {})
            self.assertEqual(self.api(qr+'poll', dict(login_id=first['login_id']))['status'], 'expired')
            for status in ('waiting', 'scanned', 'confirmed', 'expired'):
                reply = self.api(qr+'poll', dict(login_id=new['login_id']))
                self.assertEqual(reply['status'], status)
                self.assertNotIn('example-only', str(reply))
            self.assertEqual(request.call_count, 5)
        encrypted = access._session_file(ctx).read_bytes()
        self.assertNotIn(b'example-only', encrypted)
        self.assertEqual(access._load_session(ctx), 'example-only')
        self.restart()
        backend, ctx = self.server.plugins.loaded['paoe-intake']
        access = backend.bili_access
        with patch.object(access, '_load_session', side_effect=AssertionError('state unlocked credentials')):
            account = self.api(INTAKE+'state')['accounts']['bilibili']
            self.assertTrue(account['has_saved_login'])
            self.assertFalse(account['logged_in'])
        with patch.object(access.HTTP, 'json', side_effect=access.NeedsLogin('已失效')):
            self.assertTrue(self.api(INTAKE+'bilibili/folders')['needs_login'])
            account = self.api(INTAKE+'state')['accounts']['bilibili']
            self.assertTrue(account['has_saved_login'])
            self.assertTrue(account['needs_login'])
        with patch.object(backend.sync, '_read', side_effect=AssertionError('unexpected debugger')), \
                patch.object(backend.sync, 'login', side_effect=AssertionError('unexpected window')), \
                patch.object(access.HTTP, 'json', side_effect=[
                    (dict(isLogin=True, mid=1, uname='本人'), None),
                    (dict(list=[dict(id=92,title='吃的')]), None), (dict(list=[]), None)]):
            self.assertEqual(self.api(INTAKE+'bilibili/folders')['folders'][0]['id'], '92')
            self.assertFalse(self.api(INTAKE+'state')['accounts']['bilibili'].get('needs_login'))
        with patch.object(ctx.qr, '_request', return_value=(fresh, None)):
            new = self.api(qr+'start', {})
        with patch.object(access, 'monotonic', return_value=float('inf')):
            self.assertEqual(self.api(qr+'poll',dict(login_id=new['login_id']))['status'], 'expired')
        self.assertEqual(access._session_file(ctx).read_bytes(), encrypted)

    def test_bili_cookie_stays_on_api_host_and_no_redirect_or_challenge_retry(self):
        from unittest.mock import MagicMock
        backend, _ = self.server.plugins.loaded['paoe-intake']
        access = backend.bili_access
        connection = MagicMock()
        response = connection.getresponse.return_value.__enter__.return_value
        response.status, response.read.return_value = 200, b'data'
        with patch.object(access, 'HTTPSConnection', return_value=connection):
            client = access.HTTP('example-only')
            self.addCleanup(client.close)
            client._get(access.API, '/x/web-interface/nav')
            self.assertIn('Cookie', connection.request.call_args.kwargs['headers'])
            client.resource('https://i0.hdslb.com/p.png', 'bilibili')
            self.assertNotIn('Cookie', connection.request.call_args.kwargs['headers'])
            response.status = 302
            with self.assertRaises(ValueError):
                client._get(access.API, '/x/web-interface/nav')
            response.status = 412
            with self.assertRaisesRegex(access.RequestBlocked, "HTTP 412"):
                client._get(access.API, '/x/web-interface/nav')
            with self.assertRaisesRegex(access.RequestBlocked, "HTTP 412"):
                client._get(access.API, '/x/web-interface/nav')
            self.assertEqual(connection.request.call_count, 4)

    def test_subtitle_identity_requires_part_track_and_duration_independently(self):
        backend, _ = self.server.plugins.loaded['paoe-intake']
        video = backend.sync.bili_video
        bv, aid, cid = 'BV0000000008', 109870445555555, 44599870851
        first = dict(page=1, cid=cid, duration=38)
        detail = dict(bvid=bv, aid=aid, cid=cid, duration=2200, pages=[first, dict(page=2,cid=cid+1)])
        part = video.identity(bv, detail)
        url = f'https://aisubtitle.hdslb.com/bfs/ai_subtitle/prod/{aid}{cid}' + 'a'*32
        original = dict(id=1601358140857896960, id_str='1601358140857896901',
                        lan='ai-zh', subtitle_url=url, lan_doc='中文')
        response = video.player(dict(bvid=bv, aid=aid, cid=cid, subtitle=dict(subtitles=[original])))
        listed = response['subtitles']
        track = video.select_track(part, listed, response)
        self.assertEqual(track['id'], original['id_str'])
        for delta in [dict(bvid='BV0000000009'),dict(aid=aid+1),dict(cid=cid+1),dict(cid=None),
                      dict(subtitles=[dict(track,id='1601358140857896902')]),
                      dict(subtitles=[dict(track,subtitle_url=url.replace(str(cid),str(cid+1)))])]:
            with self.subTest(delta=list(delta)), self.assertRaises(ValueError):
                video.select_track(part, listed, dict(response, **delta))
        bad = json.dumps(dict(body=[dict(content='超出首段', **{'from':35,'to':49})])).encode()
        with self.assertRaises(ValueError):
            video.write_track(self.base, part, track, bad)
        self.assertFalse((self.base/'derived').exists())
        hidden = dict(id='1',lan='zh-CN',lan_doc='中文',subtitle_url='https://i0.hdslb.com/bfs/subtitle/abc')
        with self.assertRaises(ValueError):
            video.select_track(part, [], dict(response,subtitles=[hidden]))
        self.assertEqual(video.select_track(part,[hidden],dict(response,subtitles=[hidden])),hidden)

    def test_refresh_same_language_rejects_mixed_player_preserves_notes_clips_and_learning(self):
        backend, ctx = self.server.plugins.loaded['paoe-intake']
        bv = 'BV0000000008'
        key = 'bilibili:'+bv
        created = self.api(INTAKE+'add', dict(input=bv, title='首 P', note='现场手记'))
        folder = Path(created['asset_dir'])
        meta, note, day = folder/'asset.json', folder/'note.md', Path(created['exm_file'])
        handwritten = '\r\n手写段落  \r\n'.encode()
        for path in (note, day):
            path.write_bytes(path.read_bytes()+handwritten)
        before = note.read_bytes(),day.read_bytes()
        text = folder/'derived/subtitles.zh.txt'
        raw = text.with_suffix('.json')
        text.write_bytes(b'old')
        raw.write_bytes(b'{}')
        item = json.loads(meta.read_bytes())
        item.update(transcript_status='ready',transcript_file='derived/'+text.name,transcript_cid=4,
                    pages=[dict(page=1,cid=4,duration=8)],derived=[
                        dict(kind='transcript',path='derived/'+text.name),dict(kind='subtitle_json',path='derived/'+raw.name)])
        meta.write_text(json.dumps(item),encoding='utf-8')
        self.assertEqual(self.api(INTAKE+'state')['items'][0]['transcript_status'],'unverified')
        self.assertFalse(self.api(INTAKE+'item?asset_id='+key)['derived'])
        self.assertEqual(text.read_bytes(), b'old')
        client = backend.bili_access.HTTP
        backend.bili_access._save_session(ctx, 'example-only')
        track = dict(id_str='789',lan='zh',lan_doc='中文',subtitle_url='https://i0.hdslb.com/bfs/subtitle/offline')
        view = dict(aid=2,bvid=bv,cid=4,pages=item['pages'],subtitle=dict(list=[track]))
        player = dict(aid=2,bvid=bv,cid=4,subtitle=dict(subtitles=[dict(track, id_str='999')]))
        def get(path):
            if path.endswith('/nav'):
                return dict(isLogin=True,mid=1),None
            if 'detail?' in path:
                return dict(View=view), None
            self.assertEqual(path,f'/x/player/wbi/v2?aid=2&bvid={bv}&cid=4')
            return player,None
        valid = json.dumps(dict(body=[{'from':1,'to':3,'content':'原轨样本'}])).encode()
        with patch.object(client, 'json', side_effect=get), patch.object(client, 'resource', return_value=valid) as fetch:
            bad = self.api(INTAKE+'refresh-subtitles', dict(asset_ids=[key]))
            self.assertEqual(bad['unverified_ids'],[key])
            self.assertEqual(bad['pending_ids'],[key])
            fetch.assert_not_called()
            self.assertFalse(text.exists())
            self.assertFalse(raw.exists())
            self.assertEqual(next(folder.glob('derived/.previous-*/subtitles.zh.txt')).read_bytes(), b'old')
            player['subtitle']['subtitles'] = [track]
            good = self.api(INTAKE+'refresh-subtitles', dict(asset_ids=[key,key]))
            self.assertEqual(good['refreshed_ids'],[key])
            self.assertFalse(good['pending_ids'])
            fetch.assert_called_once()
        verified = json.loads(meta.read_bytes())
        self.assertEqual(verified['transcript_source']['track_id'],'789')
        self.assertEqual(verified['clips'],item['clips'])
        self.assertEqual((note.read_bytes(),day.read_bytes()), before)
        self.assertEqual(raw.read_bytes(),valid)
        self.assertIn('[00:01] 原轨样本',text.read_text('utf8'))
        self.assertEqual(len(verified['derived']),2)
        self.api(INTAKE+'refresh-subtitles', dict(asset_ids=[key,'xiaohongshu:sample00']),status=400)

    def test_list_only_exact_folder_stops_before_known_id_without_storage(self):
        backend, ctx = self.server.plugins.loaded['paoe-intake']
        access = backend.bili_access
        before = desktop.tree(self.folder)
        def request(path):
            if path == '/x/web-interface/nav':
                return dict(mid=9,isLogin=True), None
            if path.endswith('list-all?up_mid=9'):
                return dict(list=[dict(id=45,title='人吃的'),dict(id=46,title='吃的')]), None
            self.assertEqual(path, '/x/v3/fav/resource/list?media_id=46&pn=1&ps=20&order=mtime')
            return dict(medias=[dict(type=2,bvid='BV1234567890',title='新收藏',fav_time=1700000100,
                                     cover='private-cover',intro='private-intro'),
                                dict(type=2,bvid='BV1234567891',title='旧收藏',fav_time=1700000000)]), None
        with patch.object(access, '_load_session', return_value='fixture'), \
                patch.object(access.HTTP, 'json', side_effect=request), \
                patch.object(backend.sync, '_candidate', side_effect=AssertionError), \
                patch.object(backend, '_save', side_effect=AssertionError):
            result = backend.list_cards(ctx, 'bilibili','46',30,'BV1234567891')
            self.assertTrue(result['boundary_found'])
            self.assertEqual([row['title'] for row in result['items']], ['新收藏'])
            self.assertEqual(result['items'][0]['folder'], '吃的')
            self.assertNotIn('private-',str(result))
            for wrong in [None,'吃的','47']:
                with self.assertRaises(ValueError):
                    backend.list_cards(ctx,'bilibili',wrong,30,None)
        self.assertEqual(before,desktop.tree(self.folder))

    def test_list_only_xhs_projects_public_fields_with_no_detail_or_media(self):
        backend, ctx = self.server.plugins.loaded['paoe-intake']
        before = desktop.tree(self.folder)
        first = dict(id='card0001',title='甲',url='https://www.xiaohongshu.com/explore/card0001?secret=abc',
                     images=['secret'],summary='secret',author='secret')
        with patch.object(backend.sync,'_collection', side_effect=[
                dict(rows=[first]), dict(rows=[first,dict(id='card0002',title='乙')])]) as scan, \
                patch.object(backend.sync,'_candidate', side_effect=AssertionError), \
                patch.object(backend.sync,'_staging', side_effect=AssertionError):
            result = backend.list_cards(ctx,'xiaohongshu',None,2,'card0003')
        self.assertTrue(result['limit_reached'])
        self.assertFalse(result['boundary_found'])
        self.assertEqual([row['id'] for row in result['items']],['card0001','card0002'])
        self.assertNotIn('secret',str(result))
        self.assertIsNone(result['items'][0]['time'])
        self.assertNotIn('images:images',scan.call_args.args[1])
        self.assertEqual(before,desktop.tree(self.folder))

    def test_list_command_is_json_and_does_not_create_a_library(self):
        import subprocess
        cmd = [sys.executable,'-B','-X','utf8',str(ROOT/'paoe-intake/cli.py'),
               '--installation-file',str(self.install),'list','--platform','bilibili',
               '--folder-id','123','--limit','1','--json']
        before = desktop.tree(self.folder)
        result = subprocess.run(cmd, capture_output=True, encoding='utf8',timeout=20)
        self.assertEqual(result.returncode,1,result.stderr)
        self.assertIn('扫码',json.loads(result.stdout)['message'])
        self.assertEqual(before,desktop.tree(self.folder))

    def test_command_uses_the_selected_workspace_and_never_expands_approval(self):
        import subprocess
        target = self.api(INTAKE+'add', dict(input='BV1234567890', note='私有手写笔记'))
        cmd = [sys.executable, '-B', '-X', 'utf8', str(ROOT/'paoe-intake/cli.py'),
               '--installation-file',str(self.install),'hydrate']
        ids = self.base/'中文 确认清单.json'
        ids.write_text(json.dumps([target['item']['asset_id']]*2), encoding='utf-8-sig')
        def call(*args):
            proc = subprocess.run(cmd + list(args), cwd=self.base, capture_output=True,
                                  timeout=18, encoding='utf-8')
            self.assertNotIn('私有手写笔记', proc.stdout)
            self.assertEqual(proc.stderr, '')
            return proc.returncode, json.loads(proc.stdout)
        code, result = call('--ids-file',ids.name)
        self.assertEqual(code,0,result)
        self.assertEqual(result['already_archived_ids'], ['bilibili:BV1234567890'])
        ids.write_text('[]', encoding='utf8')
        self.assertEqual(call('--ids-file', ids.name)[0],1)
        self.assertEqual(call('--asset-id', '../sibling')[0],1)
        self.api(INTAKE+'toggle',dict(enabled=False))
        self.assertEqual(call('--asset-id', target['item']['asset_id'])[0],1)

    def test_page_deadline_keeps_the_pending_ids_and_does_not_retry(self):
        import subprocess
        backend, _ = self.server.plugins.loaded['paoe-intake']
        sync = backend.sync
        with patch.object(sync, '_read', return_value=dict(rows=[dict(id='xxxx0001', title='选中项')])):
            self.api(INTAKE+'sync',dict(platform='xiaohongshu',limit=1))
        ids = ['xiaohongshu:xxxx0001']
        with patch.object(sync,'_target',return_value=(1234,'/devtools/page/local')), \
                patch.object(sync.subprocess, 'run', side_effect=subprocess.TimeoutExpired('child',30)) as run:
            result = self.api(INTAKE+'hydrate', dict(asset_ids=ids))
            self.assertEqual(run.call_count,1)
            self.assertEqual(run.call_args.kwargs['timeout'],30)
        self.assertTrue(result['interrupted'])
        self.assertFalse(result['needs_login'])
        self.assertEqual(result['pending_ids'],ids)
        self.assertIn('笔记详情',result['message'])
        self.assertFalse((self.folder/'EXM/Intake').exists())

    def test_image_timeout_preserves_finished_items_and_never_exposes_the_url(self):
        backend, _ = self.server.plugins.loaded['paoe-intake']
        sync = backend.sync
        rows = [dict(id='approved'+str(n), title='已勾选') for n in range(3)]
        ids = ['xiaohongshu:'+row['id'] for row in rows]
        with patch.object(sync,'_read',return_value=dict(rows=rows)):
            self.api(INTAKE+'sync',dict(platform='xiaohongshu'))
        url = 'https://sns.xhscdn.com/private.jpg'
        with patch.object(sync,'pause'), patch.object(sync,'_read',side_effect=[
                dict(desc='已归档'),dict(desc='待完成',images=[url])]) as page, \
                patch.object(backend.media,'fetch',side_effect=sync.PageTimeout('读取超时')) as read:
            result = self.api(INTAKE+'hydrate',dict(asset_ids=ids))
        self.assertEqual(result['promoted_ids'],ids[:1])
        self.assertEqual(result['pending_ids'],ids[1:])
        self.assertTrue(result['interrupted'])
        self.assertFalse(result['needs_login'])
        self.assertIn('第 1 张图片',result['message'])
        self.assertNotIn('private',str(result))
        self.assertEqual(page.call_count,2)
        self.assertEqual(read.call_count,1)

    def test_background_closes_only_the_instance_we_started_and_shows_a_login_gate_once(self):
        from unittest.mock import Mock
        backend, ctx = self.server.plugins.loaded['paoe-intake']
        sync = backend.sync
        proc = Mock()
        proc.poll.return_value = None
        platform = 'xiaohongshu'
        nonce = '/devtools/browser/fixture'
        ref = 'ws://127.0.0.1:2121'+nonce
        receipt = dict(warnings=[], needs_login=True, platform=platform)
        with patch.object(sync,'_json',side_effect=[dict(webSocketDebuggerUrl=ref+'2'),
                                                  dict(webSocketDebuggerUrl=ref)]), \
                patch.object(sync,'_exchange') as wire, patch.object(sync,'login') as show:
            sync._finish_background(ctx, platform, proc, 2121, nonce, receipt)
            wire.assert_not_called()
            show.assert_not_called()
            sync._finish_background(ctx, platform, proc, 2121, nonce, receipt)
            wire.assert_called_once_with(2121,nonce,None,timeout=4)
            proc.wait.assert_called_once()
            show.assert_called_once_with(ctx,platform)
        with patch.object(sync,'_browser',return_value='fixture.exe'),patch.object(sync.subprocess,'Popen') as start:
            sync.login(ctx,platform,background=True)
            args=start.call_args.args[0]
            self.assertIn('--headless=new',args)
            self.assertNotIn('--new-window',args)
            self.assertIn('--user-data-dir='+str(sync._profile(ctx,platform)),args)

    def test_bili_without_qr_does_not_attach_to_an_old_window_even_for_refresh(self):
        backend, _ = self.server.plugins.loaded['paoe-intake']
        key = 'bilibili:BV0000000002'
        saved = self.api(INTAKE+'add', dict(input=key.split(':')[1], note='手写'))
        self.api(INTAKE+'config',dict(bilibili_folders=['8']))
        folder = Path(saved['asset_dir'])
        before = desktop.tree(folder)
        with patch.object(backend.sync, '_target') as browser, patch.object(backend.bili_access.HTTP, 'json') as request:
            for op, args in [('bilibili/folders',None),('sync',dict(platform='bilibili')),
                             ('refresh-subtitles',dict(asset_ids=[key]))]:
                result = self.api(INTAKE+op,args)
                self.assertTrue(result['needs_login'],op)
                self.assertIn('扫码',result['message'])
            self.assertEqual(result['pending_ids'],[key])
            browser.assert_not_called()
            request.assert_not_called()
        self.assertEqual(desktop.tree(folder),before)
        self.assertEqual(self.api(INTAKE+'state')['accounts']['bilibili']['selected_folders'],['8'])


@unittest.skipUnless(os.name == 'nt' and find_spec('playwright'), 'Requires the desktop UI test browser')
class CollectionPageTests(unittest.TestCase):
    """Run the shipped scripts on an actual document. No account or network."""

    def test_wait_for_main_body_not_empty_shell_comment_or_delayed_return_route(self):
        from playwright.sync_api import sync_playwright
        with patch.object(sys, 'path', [str(ROOT), *sys.path]):
            sync = import_module('paoe-intake.sync')
        html = """<!doctype html><meta charset="utf-8"><button>编辑资料</button>
        <button role="tab" aria-selected="true">收藏</button>
        <section class="note-item"><a class="cover" href="/user/profile/me/choice01">摘要</a></section>
        <script>
        document.querySelector('a').onclick=e=>{
          e.preventDefault();
          history.pushState({},'',e.target.href);
          const panel=document.createElement('div');
          panel.id='noteContainer';
          panel.innerHTML='<div class="note-content"><div id="detail-desc" style="min-height:20px"></div></div>'+
              '<div class="comments-container"><span class="note-text">这只是评论</span></div>'+
              '<div class="swiper-wrapper"></div><button aria-label="关闭">关</button>';
          panel.querySelector('button').onclick=()=>{
            panel.remove();
            setTimeout(()=>history.replaceState({},'','/user/profile/me'),90);
          };
          document.body.appendChild(panel);
          setTimeout(()=>{
            panel.querySelector('#detail-desc').textContent='真';
          },150);
          setTimeout(()=>{
            panel.querySelector('.swiper-wrapper').innerHTML='<img src="https://fixture.invalid/image.jpg">';
          },300);
        }
        </script>"""
        with sync_playwright() as pw:
            browser = pw.chromium.launch()
            try:
                page = browser.new_page(offline=True,service_workers='block')
                url = 'https://fixture.invalid/user/profile/me'
                page.route('**/*',lambda r:r.abort())
                page.route(url,lambda r:r.fulfill(content_type='text/html; charset=utf-8',body=html))
                page.goto(url)
                code = sync._XHS_NOTE % '"choice01"'
                result = page.evaluate('async () => {'+sync._GUARD+"const step='start';"+code+'}')
                self.assertEqual(result['desc'],'真')
                self.assertEqual(result['images'],['https://fixture.invalid/image.jpg'])
                self.assertNotIn('stop',result)
                self.assertEqual(page.url,url)
            finally:
                browser.close()

    def test_visible_cover_wins_over_first_hidden_same_id_link(self):
        from playwright.sync_api import sync_playwright
        with patch.object(sys, 'path', [str(ROOT), *sys.path]):
            sync = import_module('paoe-intake.sync')
        # Both links point to the requested ID. Only the visible cover opens
        # the in-page reader. The first anchor navigates away to a dead URL.
        html = """<!doctype html><meta charset="utf-8"><button>编辑资料</button>
        <button role="tab" aria-selected="true">收藏</button>
        <section class="note-item">
          <a hidden href="/explore/demo001">hidden</a>
          <a class="cover" href="/user/profile/me/demo001">封面<img data-src="https://sns.xhscdn.com/1.jpg"></a>
        </section>
        <section class="note-item"><a hidden href="/explore/demo002">无可见入口</a></section>
        <script>
        window.opened=[];
        document.addEventListener('click',event=>{
          const a=event.target.closest('a');
          if (!a) return;
          window.opened.push(a.pathname);
          if (!a.classList.contains('cover')) return;
          event.preventDefault();
          const panel = document.createElement('div'); panel.id='noteContainer';
          panel.innerHTML='<div id="detail-desc">目标正文</div><button aria-label="关闭">关闭</button>';
          panel.querySelector('button').onclick=()=>panel.remove();
          document.body.appendChild(panel);
        });
        </script>"""
        with sync_playwright() as pw:
            browser = pw.chromium.launch()
            try:
                page = browser.new_page(offline=True, service_workers='block')
                url = 'https://fixture.invalid/user/profile/me'
                page.route('**/*',lambda r:r.fulfill(status=404,body='404'))
                page.route(url,lambda r:r.fulfill(content_type='text/html; charset=utf-8',body=html))
                page.goto(url)
                def evaluate(code):
                    return page.evaluate('async () => {'+sync._GUARD+"const step='start';"+code+'}')
                listing = evaluate(sync._XHS_CARDS % 'false')
                self.assertEqual([r['url'] for r in listing['rows']],[url+'/demo001'])
                self.assertEqual(evaluate(sync._XHS_COVERS % 'false')['rows'],
                                 [dict(id='demo001', cover='https://sns.xhscdn.com/1.jpg')])
                self.assertEqual(page.evaluate('window.opened'),[])
                self.assertEqual(evaluate(sync._XHS_NOTE % '"demo001"')['desc'],'目标正文')
                self.assertEqual(page.evaluate('window.opened'),['/user/profile/me/demo001'])
                self.assertEqual(page.url,url)
            finally:
                browser.close()

    def test_follow_native_me_link_and_wait_for_own_collection(self):
        from playwright.sync_api import sync_playwright
        with patch.object(sys, 'path', [str(ROOT), *sys.path]):
            sync = import_module('paoe-intake.sync')
        # A hard navigation to the href lands on 404. Only the site's router
        # activates this profile. URL, tab and feed appear at different times.
        html = """<!doctype html><meta charset="utf-8">
          <nav><a href="/user/profile/me">我</a></nav>
          <div id="userPostedFeeds"><section class="note-item">
            <a class="cover" href="/explore/notmine1">旧页面</a></section></div>
          <script>
          window.visits=0;
          document.querySelector('nav a').onclick=(e)=>{
            e.preventDefault();window.visits++;
            history.pushState({},'','/user/profile/me');
            setTimeout(()=>{
              const tab=document.createElement('button');
              tab.textContent='收藏';tab.className='reds-tab-item';
              tab.onclick=()=>{
                tab.classList.add('active');
                setTimeout(()=>document.body.insertAdjacentHTML('beforeend',
                  '<section class="note-item"><a class="cover" href="/explore/choice01">本人收藏</a></section>'),60);
              };
              document.body.appendChild(tab);
            },90);
          };
          </script>"""
        with sync_playwright() as pw:
            browser = pw.chromium.launch()
            try:
                page = browser.new_page(offline=True, service_workers='block')
                page.route('**/*',lambda r:r.fulfill(status=404,body='404'))
                page.route('https://fixture.invalid/404', lambda r:r.fulfill(
                    content_type='text/html; charset=utf-8',body=html))
                page.goto('https://fixture.invalid/404')
                def read(ctx, platform, code, **kwargs):
                    result = page.evaluate('async () => {'+sync._GUARD+code+'}')
                    if result.get('entering'):
                        result['tab'] = 'same'
                    return result
                with patch.object(sync,'_read',side_effect=read):
                    for _ in range(2):
                        result = sync._collection(None,sync._XHS_CARDS % 'false')
                        self.assertEqual([r['id'] for r in result['rows']],['choice01'])
                self.assertEqual(page.evaluate('window.visits'),1)
                self.assertEqual(page.url,'https://fixture.invalid/user/profile/me')
            finally:
                browser.close()

    def test_check_does_not_open_profile_or_collect_and_ignores_other_authors(self):
        from playwright.sync_api import sync_playwright
        with patch.object(sys, 'path', [str(ROOT), *sys.path]):
            sync = import_module('paoe-intake.sync')
        with sync_playwright() as pw:
            browser = pw.chromium.launch()
            try:
                page = browser.new_page(offline=True, service_workers='block')
                url = 'https://fixture.invalid/explore'
                html = """<li class="user side-bar-component">
                    <a class="link-wrapper" href="/user/profile/me"><span class="channel">我</span></a></li>
                    <button role="tab" onclick="window.clicked=true">收藏</button>"""
                page.route(url, lambda r: r.fulfill(content_type='text/html; charset=utf-8',body=html))
                page.goto(url)
                def check():
                    return page.evaluate('async () => {'+sync._GUARD+sync._XHS_IDENTITY+'return {logged_in:true};}')
                self.assertEqual(check(), {'logged_in':True})
                self.assertEqual(page.url, url)
                self.assertFalse(page.evaluate('!!window.clicked'))
                page.set_viewport_size(dict(width=787,height=700))
                page.set_content('<div class="bottom-menu-component"><a class="bottom-channel" href="/user/profile/me">我</a></div>')
                self.assertEqual(check(), {'logged_in':True})
                page.evaluate("document.body.insertAdjacentHTML('afterbegin','<div class=login-modal>登录</div>')")
                self.assertTrue(check()['needs_login'])
                page.set_content('<section class="note-item"><nav>'+html+'</nav></section>')
                self.assertTrue(check()['needs_login'])
            finally:
                browser.close()

    def test_unnamed_feed_paginates_and_reopens_only_the_selected_note(self):
        from playwright.sync_api import sync_playwright
        with patch.object(sys, 'path', [str(ROOT), *sys.path]):
            sync = import_module('paoe-intake.sync')

        # The first real failure was after 20 cards. There was an active
        # tab but no #userCollectFeeds. A mock returning rows skipped this.
        html = """<!doctype html><meta charset="utf-8"><button>编辑资料</button>
        <div role="tab" aria-selected="true">收藏</div><div class="feeds-container"></div>
        <script>
        const feed = document.querySelector('.feeds-container');
        const append = n => feed.insertAdjacentHTML('beforeend',
            '<section class="note-item" style="height:90px"><a class="cover" href="/explore/card' +
            n + '"><span class="title">收藏 ' + n + '</span></a></section>');
        for (let i=10; i<30; i++) append(i);
        window.addEventListener('scroll', () => append(30), {once:true});
        window.opened = [];
        feed.onclick = event => {
            event.preventDefault();
            window.opened.push(event.target.closest('a').pathname);
            const panel = document.createElement('div');
            panel.id = 'noteContainer';
            panel.innerHTML = '<div id="detail-desc">第二页正文</div><button aria-label="关闭">关</button>';
            panel.querySelector('button').onclick = () => panel.remove();
            document.body.appendChild(panel);
        };
        </script>"""
        with sync_playwright() as pw:
            browser = pw.chromium.launch()
            try:
                page = browser.new_page(offline=True, service_workers='block')
                url = 'https://fixture.invalid/user/profile/me'
                page.route(url, lambda route: route.fulfill(content_type='text/html; charset=utf-8', body=html))
                page.goto(url)

                def evaluate(script):
                    return page.evaluate('async () => {' + sync._GUARD + "const step='start';" + script + '}')

                self.assertEqual(len(evaluate(sync._XHS_CARDS % 'false')['rows']), 20)
                self.assertEqual(evaluate(sync._XHS_CARDS % 'true')['rows'][-1]['id'], 'card30')
                self.assertEqual(page.evaluate('window.opened'), [])
                page.goto(url)
                self.assertEqual(page.locator('section.note-item').count(), 20)
                result = evaluate(sync._XHS_NOTE % json.dumps('card30'))
                self.assertNotIn('error', result)
                self.assertEqual(result.get('desc'), '第二页正文')
                self.assertEqual(page.evaluate('window.opened'), ['/explore/card30'])
            finally:
                browser.close()


@unittest.skipUnless(os.name == 'nt' and find_spec('websockets') and find_spec('websockets.sync'),
                     'Requires a native Windows browser test host')
class BackgroundCollectionTests(unittest.TestCase):
    """A focus-emulated page cannot reproduce a suspended browser tab."""

    def test_frozen_page_completes_async_read_and_stays_hidden(self):
        from subprocess import CREATE_NO_WINDOW, DEVNULL, Popen
        from tempfile import TemporaryDirectory
        from time import sleep
        from websockets.sync.client import connect

        with patch.object(sys, 'path', [str(ROOT), *sys.path]):
            sync = import_module('paoe-intake.sync')
        # Edge can release the temporary profile after its parent exits.
        # Wait for held files or late profile writes, never retry the test.
        def release_profile(profile):
            from time import monotonic
            deadline = monotonic() + 6
            while True:
                try:
                    profile.cleanup()
                    return
                except OSError as exc:
                    if exc.winerror not in (32, 145) or monotonic() >= deadline:
                        raise
                    sleep(0.05)

        profile = TemporaryDirectory()
        self.addCleanup(release_profile, profile)
        folder = profile.name
        # Only a disposable browser and blank pages. All external names
        # are deliberately unresolvable, no user's login is involved.
        proc = Popen([sync._browser(), '--headless=new', '--user-data-dir='+folder,
                      '--remote-debugging-port=0', '--no-first-run', '--no-default-browser-check',
                      '--disable-background-networking', '--no-proxy-server',
                      '--host-resolver-rules=MAP * ~NOTFOUND, EXCLUDE localhost', 'about:blank'],
                     creationflags=CREATE_NO_WINDOW, stdout=DEVNULL, stderr=DEVNULL)
        try:
            entry = Path(folder)/'DevToolsActivePort'
            for _ in range(100):
                if entry.exists() and len(entry.read_text().splitlines()) == 2:
                    break
                sleep(0.1)
            port, nonce = entry.read_text().splitlines()
            host = 'ws://127.0.0.1:'+port
            sequence = 0

            def command(channel, method, **params):
                nonlocal sequence
                sequence += 1
                channel.send(json.dumps(dict(id=sequence, method=method, params=params)))
                while True:
                    reply = json.loads(channel.recv(timeout=5))
                    if reply.get('id') == sequence:
                        self.assertNotIn('error', reply)
                        return reply['result']

            with connect(host+nonce, open_timeout=3, close_timeout=1) as browser:
                page_id = command(browser, 'Target.createTarget', url='about:blank', background=True)['targetId']
                target = '/devtools/page/'+page_id
                with connect(host+target, open_timeout=3, close_timeout=1) as control:
                    def check(expression):
                        result = command(control, 'Runtime.evaluate', expression=expression)
                        return result['result'].get('value')

                    self.assertEqual(check('document.visibilityState'), 'hidden')
                    check("document.addEventListener('freeze',()=>window.wasFrozen=true)")
                    command(control, 'Page.setWebLifecycleState', state='frozen')
                    self.assertIs(check('window.wasFrozen'), True)
                    self.assertEqual(check('1+1'), 2)
                    # Only the shipped child is allowed to resume this tab.
                    # Timers and FileReader both hung here in the first build.
                    script = """new Promise(resolve => setTimeout(()=>{
                        const f=new FileReader();
                        f.onload=()=>resolve(f.result);
                        f.readAsText(new Blob(['sample']));
                    }, 150))"""
                    reply = sync._exchange(int(port), target, script, timeout=8)
                    self.assertEqual(reply['result']['result']['value'], 'sample')
                    self.assertEqual(check('document.visibilityState'), 'hidden')
                command(browser, 'Browser.close')
            proc.wait(timeout=6)
        finally:
            if proc.poll() is None:
                proc.terminate()
                proc.wait(timeout=6)
