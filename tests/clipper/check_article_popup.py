"""Offline article capture and real MV3 popup → worker → live-mode ZIP.

The extension requests activeTab only after an explicit gesture. In a headless
test opening its popup programmatically does not grant access to other sites.
Run the same extractor on local fixture DOMs and supply its result at that one
boundary. No extra host permissions, real platform requests or account keys.
"""
import argparse
import json
from pathlib import Path
import sys
import tempfile
import zipfile
from playwright.sync_api import expect, sync_playwright

from test_articles import BILI, VIDEO, XHS, NOTE, EXTENSION, read_fixture

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from test_desktop_bundle import running, request

INTAKE = '/api/plugins/paoe-intake/'


def exercise(browser, extension, port, cookie, project_id, shots):
    pair = request(port, INTAKE+'extension-pair', cookie, {})['pairing_uri']
    source = extension / 'content/extract.js'
    assert source.read_bytes() == (EXTENSION / 'content/extract.js').read_bytes()
    with tempfile.TemporaryDirectory(prefix='PAOE MV3 ') as profile:
        ctx = browser.launch_persistent_context(profile, channel='chromium', headless=True, args=[
            '--load-extension=' + str(extension), '--disable-extensions-except=' + str(extension),
            '--disable-background-networking','--host-resolver-rules=MAP * ~NOTFOUND,EXCLUDE 127.0.0.1'])
        try:
            ctx.set_default_timeout(6000)
            worker = next(iter(ctx.service_workers), None) or ctx.wait_for_event('serviceworker')
            popup_url = worker.evaluate('()=>chrome.runtime.getURL(chrome.runtime.getManifest().action.default_popup)')
            for index, (url, html, name) in enumerate([(XHS, NOTE, '笔记'), (BILI, VIDEO, '视频')]):
                clip = read_fixture(ctx.pages[0], url, html)
                popup = ctx.new_page()
                popup.add_init_script("""(() => {
                  const capture = """ + json.dumps(clip,ensure_ascii=False) + """
                  const send = chrome.runtime.sendMessage.bind(chrome.runtime)
                  chrome.runtime.sendMessage = msg =>
                    msg.action === 'capture' ? Promise.resolve({value:capture}) : send(msg)
                })()""")
                popup.goto(popup_url)
                if index == 0:
                    popup.get_by_label('桌面配对串').fill(pair)
                    popup.get_by_role('button',name='连接',exact=True).click()
                expect(popup.locator('#send')).to_be_enabled()
                expect(popup.locator('#workspace')).to_have_text('声音地图')
                assert 'xsec_token' not in popup.locator('body').inner_html()
                expect(popup.locator('#byline')).to_contain_text(clip['author'])
                if index == 0:
                    expect(popup.locator('#byline')).to_contain_text('2 张图')
                    popup.get_by_label('一句话备注').fill('这段转场可以用在声音地图的开头吗？')
                else:
                    expect(popup.locator('#byline')).to_contain_text('第 2 集')
                    expect(popup.locator('#time')).to_have_text('0:57')
                    popup.get_by_role('checkbox',name='交给瓜皮').uncheck()
                    popup.get_by_label('直接关联项目').select_option(project_id)
                    expect(popup.locator('#send')).to_have_text('归档并关联项目')
                if shots:
                    shots.mkdir(parents=True, exist_ok=True)
                    popup.locator('body').screenshot(path=shots/(name+'.png'))
                popup.locator('#send').click()
                expect(popup.locator('#receipt')).to_be_visible()
                state = request(port, INTAKE+'state', cookie)
                assert len(state['items']) == index+1
                assert 'fixture-only' not in json.dumps(state)
                platform = 'bilibili' if index else 'xiaohongshu'
                item, = [row for row in state['items'] if row['platform'] == platform]
                folder = Path(state['assets_root']) / 'intake' / platform / item['item_id']
                assert folder.is_relative_to(extension.parent)
                record = json.loads((folder/'asset.json').read_bytes())
                assert record['author'] == clip['author'] and record['tags'] == clip['tags']
                assert record['title'] == clip['title']
                assert record['clips'][0]['excerpt'] == clip['excerpt']
                note = (folder/'note.md').read_text('utf8')
                assert 'fixture-only' not in note and 'xsec_token' not in note
                if index:
                    assert record['project_hint'] == project_id
                    assert record['clips'][0]['part'] == 2 and record['clips'][0]['timestamp_sec'] == 57
                else:
                    assert len(record['images']) == 2 and record['xsec_url'] == XHS
                last = worker.evaluate("async()=>JSON.stringify((await chrome.storage.local.get('last')).last)")
                assert 'fixture-only' not in last and 'xsec_token' not in last
                popup.close()
            day, = Path(state['exm_intake_dir']).glob('*.md')
            note = day.read_text('utf8')
            assert note.count('<!-- asset_id=') == 2 and 'fixture-only' not in note
            brief, = request(port, '/api/plugins/paoe-guapi-corner/brief', cookie)['items']
            assert '转场' in brief['title']
            print('Two offline articles → packaged MV3 popup → live-mode desktop in test profile. '
                  'Two originals, two EXM entries, 1 coordinator note + 1 project, no private link in receipts.')
        finally:
            ctx.close()


def run(args):
    with tempfile.TemporaryDirectory(prefix='PAOE 收藏 ') as tmp:
        root = Path(tmp).resolve()
        folder = root / 'PAOE-Desktop'
        for path in [args.desktop, args.extension]:
            with zipfile.ZipFile(path) as archive:
                archive.extractall(root)
        project = root / '声音地图'
        project.mkdir()
        with running(folder) as (port, cookie):
            state = request(port, '/api/setup/init', cookie, {
                'system_root': str(root/'工作区'),
                'projects': [{'name': project.name, 'path': str(project)}],
            })['state']
        machine = root/'.paos/installation.json'
        machine.parent.mkdir(exist_ok=True)
        # Only the simulated Windows account has an installation. An unintended
        # return to ordinary mode would fail to see the project and the pairing.
        (folder/'Data/installation.json').rename(machine)
        saved = machine.read_bytes()
        with running(folder, live=True) as (port, cookie), sync_playwright() as pw:
            exercise(pw.chromium, root / 'PAOE-Clipper-Extension', port, cookie, state['projects'][0]['id'], args.screens)
        assert machine.read_bytes() == saved and not (folder/'Data/installation.json').exists()


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('desktop', type=Path)
    parser.add_argument('extension', type=Path)
    parser.add_argument('--screens', type=Path)
    run(parser.parse_args())
