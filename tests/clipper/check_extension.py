"""Run the packaged Chromium popup against a fresh Windows desktop.

Usage: python tests/clipper/check_extension.py Desktop.zip Clipper.zip [--screens DIR]
Uses Playwright's full Chromium in a temporary profile. No user browser,
internet, platform login, or installed PAOE workspace is involved.
"""
from __future__ import annotations

import argparse
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
from pathlib import Path
import sys
import tempfile
from threading import Thread
import zipfile

from playwright.sync_api import expect, sync_playwright

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from test_desktop_bundle import running, request


BOOK = '/api/plugins/paoe-intake/'
BRIEF = '/api/plugins/paoe-guapi-corner/brief'
QUOTE = '听到卷帘门拉开的声音，再切到第一辆公交车进站。'
TITLE = '清晨五点，沿街听一遍'


class Article(BaseHTTPRequestHandler):
    def do_GET(self):
        self.send_response(200)
        self.send_header('Content-Type', 'text/html; charset=utf-8')
        self.end_headers()
        self.wfile.write(f'<title>{TITLE}</title><p>{QUOTE}</p>'.encode())

    def log_message(self, *args):
        pass


@contextmanager
def client(engine, root: Path, url: str):
    """Load only the shipped extension in this disposable browser."""
    ext = root / 'PAOE-Clipper-Extension'
    context = engine.launch_persistent_context(
        root / 'profile', channel='chromium', headless=True,
        args=['--disable-extensions-except=' + str(ext), '--load-extension=' + str(ext),
              '--disable-background-networking', '--host-resolver-rules=MAP * ~NOTFOUND,EXCLUDE 127.0.0.1'])
    try:
        context.set_default_timeout(7000)
        worker = next(iter(context.service_workers), None) or context.wait_for_event('serviceworker')
        page = context.pages[0]
        page.goto(url)
        page.evaluate("() => getSelection().selectAllChildren(document.querySelector('p'))")
        yield worker, page
    finally:
        context.close()


def editor(worker, page):
    # The headless Playwright tab list excludes the toolbar bubble. Open exactly
    # its declared HTML in a background tab so tabs.query still reads the article.
    page.bring_to_front()
    with page.context.expect_page() as opened:
        worker.evaluate("""async () => chrome.tabs.create({
          url:chrome.runtime.getURL(chrome.runtime.getManifest().action.default_popup),active:false
        })""")
    popup = opened.value
    expect(popup.get_by_role('heading', name=TITLE)).to_be_visible()
    expect(popup.get_by_text(QUOTE, exact=True)).to_be_visible()
    return popup


def evidence(popup, screens: Path | None, name: str):
    if screens:
        screens.mkdir(parents=True, exist_ok=True)
        popup.locator('body').screenshot(path=screens / (name + '.png'))


def submit(popup, label: str):
    popup.locator('#send').click()
    expect(popup.get_by_role('heading', name=label, exact=True)).to_be_visible()


def run(root: Path, article: str, engine, screens: Path | None):
    folder = root / 'PAOE-Desktop'
    project = root / '声音地图'
    project.mkdir()
    with running(folder) as (port, cookie):
        request(port, '/api/setup/init', cookie, {
            'system_root': str(root / '工作区'),
            'projects': [{'name': project.name, 'path': str(project)}],
        })
        pair = request(port, BOOK + 'extension-pair', cookie, {})['pairing_uri']
        pid = request(port, '/api/setup/state', cookie)['projects'][0]['id']
        with client(engine, root, article) as (worker, page):
            popup = editor(worker, page)
            popup.get_by_label('桌面配对串').fill(pair)
            popup.get_by_role('button', name='连接', exact=True).click()
            expect(popup.get_by_role('button', name='保存并交给瓜皮')).to_be_enabled()
            popup.get_by_label('一句话备注').fill('先留作片头参考。')
            popup.get_by_role('checkbox', name='交给瓜皮').uncheck()
            evidence(popup, screens, '仅归档')
            submit(popup, '已归档')
            popup.close()
            assert not request(port, BRIEF, cookie)['items']
            state = request(port, BOOK + 'state', cookie)
            item, = state['items']
            parent = Path(state['assets_root']) / 'intake' / item['platform'] / item['item_id']
            assert parent.is_relative_to(root) and Path(state['exm_intake_dir']).is_relative_to(root)
            assert QUOTE in (parent / 'note.md').read_text('utf8')
            popup = editor(worker, page)
            popup.get_by_role('checkbox', name='交给瓜皮').uncheck()
            popup.get_by_label('直接关联项目').select_option(pid)
            popup.get_by_label('一句话备注').fill('对照上一段进站声。')
            submit(popup, '已补充摘录')
            popup.close()
            record = json.loads((parent / 'asset.json').read_bytes())
            assert any(p['project_id'] == pid for p in record['suggested_uses'])
            assert not request(port, BRIEF, cookie)['items']
            # Leave the note editor open and withdraw the collector on the
            # desktop. A rejected request must preserve both note and pairing.
            popup = editor(worker, page)
            expect(popup.get_by_role('button', name='保存并交给瓜皮')).to_be_enabled()
            popup.get_by_label('一句话备注').fill('尚未发出')
            request(port, BOOK + 'toggle', cookie, {'enabled': False})
            popup.get_by_role('button', name='保存并交给瓜皮').click()
            expect(popup.get_by_role('alert')).to_contain_text('启用')
            expect(popup.get_by_label('一句话备注')).to_have_value('尚未发出')
            expect(popup.get_by_role('button', name='保存并交给瓜皮')).to_be_enabled()
            request(port, BOOK + 'toggle', cookie, {'enabled': True})
            assert len(json.loads((parent / 'asset.json').read_bytes())['clips']) == 2
            popup.close()

    # Stop both sides and open the same profiles without entering the pairing
    # string again. The initial port must be available for this test.
    with running(folder) as (port2, cookie):
        assert port == port2, 'Busy primary port. Retest restart when the ordinary desktop is closed.'
        with client(engine, root, article) as (worker, page):
            popup = editor(worker, page)
            expect(popup.get_by_role('button', name='保存并交给瓜皮')).to_be_enabled()
            page.context.set_default_timeout(9000)
            popup.emulate_media(color_scheme='dark')
            popup.get_by_label('一句话备注').fill('切回声音地图时，提醒我听第一段。')
            evidence(popup, screens, '投递预览')
            submit(popup, '已补充摘录 · 已加入瓜皮线索')
            evidence(popup, screens, '投递回执')
            popup.get_by_text('查看素材和 EXM 的完整位置', exact=True).click()
            expect(popup.locator('#where')).to_contain_text(str(parent))
            expect(popup.locator('#where')).to_contain_text('收藏与学习轨迹.md')
            popup.close()
            pulse, = request(port, BRIEF, cookie)['items']
            assert pulse['level'] == 'pulse' and '第一段' in pulse['summary']
            assert pulse['doc_ref'] == 'plugin:paoe-intake/' + item['asset_id']
            assert len(request(port, BOOK + 'state', cookie)['items']) == 1
            assert len(json.loads((parent / 'asset.json').read_bytes())['clips']) == 3
            daily, = Path(state['exm_intake_dir']).glob('*.md')
            assert daily.read_text('utf8').count('<!-- asset_id=') == 1
            request(port, '/api/plugins/paoe-guapi-corner/toggle', cookie, {'enabled': False})
            popup = editor(worker, page)
            popup.get_by_label('一句话备注').fill('切回声音地图时，提醒我听第一段。')
            submit(popup, '已在收藏中 · 未加入瓜皮线索')
            assert len(json.loads((parent / 'asset.json').read_bytes())['clips']) == 3
            popup.close()
            request(port, '/api/plugins/paoe-guapi-corner/toggle', cookie, {'enabled': True})
            assert request(port, BRIEF, cookie)['items'] == [pulse]
            assert 'POPUP' in worker.evaluate("""async () => {
              await chrome.action.openPopup()
              return (await chrome.runtime.getContexts({})).map(c => c.contextType)
            }""")
            print('Toolbar opened. Actual shortcut:', worker.evaluate(
                "()=>chrome.commands.getAll().then(xs=>xs.find(x=>x.name==='send-to-guapi').shortcut)"))
            print('Paired across restarts. Archive, project, coordinator: 3 notes, 1 item, 1 EXM entry, 1 pulse.')


if __name__ == '__main__':
    args = argparse.ArgumentParser(description=__doc__)
    args.add_argument('desktop', type=Path)
    args.add_argument('clipper', type=Path)
    args.add_argument('--screens', type=Path)
    options = args.parse_args()
    with tempfile.TemporaryDirectory(prefix='PAOE Clipper ') as tmp, sync_playwright() as browser:
        base = Path(tmp).resolve()
        for archive in [options.desktop, options.clipper]:
            with zipfile.ZipFile(archive) as z:
                z.extractall(base)
        with ThreadingHTTPServer(('127.0.0.1', 0), Article) as server:
            Thread(target=server.serve_forever, daemon=True).start()
            try:
                run(base, f'http://127.0.0.1:{server.server_port}/morning', browser.chromium, options.screens)
            finally:
                server.shutdown()
