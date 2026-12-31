"""Exercise the desktop HTTP service in an empty temporary profile.

Pass --core to test a separately delivered Core directory. The board assets
come from BOARD_ROOT when set, or the current checkout. No installed profile
or existing project is used. Never contact a real client from this exercise.
"""
import argparse
from contextlib import contextmanager
import json
import os
import shutil
from pathlib import Path
import subprocess
import sys
import tempfile
import time
from urllib.request import Request, urlopen

from playwright.sync_api import Error as BrowserError, expect, sync_playwright

ROOT = Path(__file__).resolve().parents[2]
UI = Path(os.environ.get('BOARD_ROOT', ROOT/'Core/runtime/system-board'))
SHOTS = os.environ.get('BOARD_SHOTS')


def shot(page, name):
    if SHOTS:
        page.screenshot(path=Path(SHOTS)/(name+'.png'), animations='disabled')


class Desktop:
    def __init__(self, core, folder):
        self.scripts = core/'code/paoe/scripts'
        # A third skin is installed into a disposable copy of the delivered
        # application. There is no manifest edit or JS build in this test.
        self.ui = shutil.copytree(UI,folder/'test-ui')
        self.skin = self.ui/'skins/ink-paper'
        shutil.copytree(self.ui/'skins/swiss-light',self.skin)
        manifest=self.skin/'skin.json'
        skin=json.loads(manifest.read_text('utf8'))
        skin.update(id='ink-paper',name='水墨纸纹')
        skin['avatars']['variants']=['assets/portrait.png']
        skin['wires']['agentWidth']=3
        manifest.write_text(json.dumps(skin,ensure_ascii=False),encoding='utf8')
        self.folder = folder
        self.profile = folder/'profile'
        self.profile.mkdir()
        self.install = self.profile/'installation.json'
        self.env = dict(os.environ, PATH='', PAOS_INSTALLATION_FILE=str(self.install),
                        HOME=str(self.profile), USERPROFILE=str(self.profile),
                        APPDATA=str(self.profile/'roaming'), LOCALAPPDATA=str(self.profile/'local'))

    def args(self, entry, *args):
        return [sys.executable, '-B', '-X', 'utf8', str(self.scripts/entry),
                '--installation-file', str(self.install), *args]

    def cli(self, *args):
        proc = subprocess.run(self.args('paos.py', '--json', *args), env=self.env, cwd=self.folder,
                              capture_output=True, text=True, encoding='utf8', timeout=25)
        if proc.returncode:
            raise RuntimeError(proc.stderr or proc.stdout)
        return json.loads(proc.stdout)

    @contextmanager
    def serving(self, readonly=False):
        cmd = self.args('paos_desktop_server.py', '--ui-dir', str(self.ui))
        if readonly:
            cmd.append('--readonly')
        with subprocess.Popen(cmd, env=self.env, cwd=self.folder, stdin=subprocess.DEVNULL,
                              stdout=subprocess.PIPE, text=True, encoding='utf8',
                              creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0)) as proc:
            info = None
            try:
                info = json.loads(proc.stdout.readline())
                yield info['url']+'/#token='+info['token']
            finally:
                if proc.poll() is None and info:
                    request = Request(info['url']+'/api/shutdown', data=b'{"stop_background":true}',
                                      headers={'Content-Type':'application/json',
                                               'X-PAOE-Token':info['header_token'], 'Origin':info['url']})
                    try:
                        with urlopen(request, timeout=5) as response:
                            assert response.status == 200
                        proc.wait(timeout=6)
                    finally:
                        if proc.poll() is None:
                            proc.terminate()


def exercise(browser, backend, wake):
    page = browser.new_page(viewport={'width':1440, 'height':900}, locale='zh-CN')
    page.set_default_timeout(6500)
    page.on('pageerror', lambda e: print('PAGE ERROR', e))
    page.on('response', lambda r: print('HTTP',r.status,r.url.split('/api/')[-1].split('?')[0])
            if r.status>=400 else None)
    page.on('console', lambda m: print(m.text) if m.type=='error' else None)
    find = page.locator
    def click(name):
        page.get_by_role('button', name=name, exact=True).click()
    def tool(name):
        find('.review-tools').get_by_role('button', name=name, exact=True).click()

    work = backend.folder/'我的工作区'
    a, b = backend.folder/'山谷来信', backend.folder/'春季影展'
    a.mkdir()
    (a/'保留原件.txt').write_text('现场材料', encoding='utf8')
    with backend.serving() as url:
        try:
            start = time.perf_counter()
            page.goto(url)
            expect(find('dialog.onboarding')).to_be_visible()
            assert page.url == url.split('#')[0]
            print('Cold wizard ms', round((time.perf_counter()-start)*1000))
            find('.folder-control input').fill(str(work))
            click('下一步')
            find('.project-input input').fill(str(a))
            click('＋ 添加另一个文件夹')
            find('.project-input input').nth(1).fill(str(b))
            click('接入项目')
            expect(find('.clients')).to_be_visible()
            assert (a/'保留原件.txt').read_text(encoding='utf8')=='现场材料'
            if wake:
                page.context.grant_permissions(['clipboard-read','clipboard-write'])
                for label in ['Codex','Antigravity','OpenCode','DS-H']:
                    click(label)
                    click('复制初始化指令')
                    expect(find('.wake-result')).to_contain_text('已复制')
                    prompt = page.evaluate('navigator.clipboard.readText()')
                    assert 'S001' in prompt and 'ENTRY.md' in prompt and 'TODO.md' in prompt
                click('验证连通')
                expect(find('.wake-health')).to_contain_text('尚未绑定')
                shot(page, 'live-wake')
            click('进入工作区')
            expect(find('dialog.onboarding')).to_have_count(0)
            expect(find('.node:not(.work)')).to_have_count(2)
            assert all(t.exists() for t in (a/'Workstations/S001/TODO.md',b/'Workstations/S002/TODO.md'))
            print('Two-project UI init ms', round((time.perf_counter()-start)*1000))
            expect(find('.node').get_by_text('查看接入',exact=True)).to_have_count(2)
            first=find('.node[data-node=S001]').bounding_box()
            second=find('.node[data-node=S002]').bounding_box()
            assert first['y']==second['y'] and first['x']!=second['x']
            shot(page,'live-first-open')
            if wake:
                find('.node[data-node=S002]').get_by_text('查看接入',exact=True).click()
                expect(find('.wake-form select')).to_have_value('S002')
                expect(find('.wake-health')).to_contain_text('尚未绑定')
                click('关闭')
            file = a/'Works/石桥与河谷.md'
            original = '# 石桥与河谷\n\n清晨五点半，桥下录音。\n'
            file.write_bytes(original.encode('utf8'))
            start = time.perf_counter()
            backend.cli('task','new','S001','--title','录制日出前的环境声','--next','核对集合时间',
                        '--quote','先在桥下收音，再上山。','--present','Works/'+file.name)
            expect(find('.work')).to_be_visible()
            print('CLI new through visible ms', round((time.perf_counter()-start)*1000))
            backend.cli('task','new','S002','--title','整理春季影展展签','--next','核对创作者姓名')
            expect(find('.node:not(.work)')).to_have_count(2)
            click('全览 (F)')
            first=find('.node[data-node=S001]').bounding_box()
            work_card=find('.work').bounding_box()
            assert first['x']==work_card['x'] and first['y']<work_card['y']<first['y']+300
            shot(page,'live-board')
            # A local raster portrait, taken straight from the rendered fixture.
            find('.art').first.screenshot(path=backend.skin/'assets/portrait.png',animations='disabled')
            find('.work').get_by_text('对照',exact=True).click()
            expect(find('.md-preview')).to_contain_text('清晨五点半')
            tool('批注')
            comment = find('.comment textarea')
            comment.fill('请保留环境声的原始素材。')
            position=find('.scene').get_attribute('style')
            find('.appearance select').select_option('ink-paper')
            expect(find('#app')).to_have_attribute('data-skin','ink-paper')
            expect(comment).to_have_value('请保留环境声的原始素材。')
            assert find('.scene').get_attribute('style')==position
            assert find('.art svg').count()==0
            assert find('.art').first.evaluate("""async e=>{
                const url=getComputedStyle(e).backgroundImage.slice(5,-2)
                const image=new Image()
                image.src=url
                await image.decode()
                return image.naturalWidth>0 && url.endsWith('/assets/portrait.png')
            }""")
            find('.appearance select').select_option('swiss-light')
            expect(find('#app')).to_have_attribute('data-skin','swiss-light')
            expect(find('.art .bongo-desk').first).to_be_attached()
            tool('编辑')
            editor = page.get_by_label('编辑原稿')
            draft = original.replace('桥下','桥下和码头')
            editor.fill(draft)
            latest = original.replace('五点半','六点半')
            file.write_bytes(latest.encode('utf8'))
            expect(find('.warning')).to_be_visible()
            click('保存原稿')
            expect(find('.edit-disk pre')).to_contain_text('六点半')
            expect(editor).to_have_value(draft)
            assert file.read_bytes()==latest.encode('utf8')
            shot(page,'live-conflict')
            click('已核对，保留左侧修改')
            merged = draft.replace('五点半','六点半')
            editor.fill(merged)
            click('保存原稿')
            expect(find('.edit-actions .muted')).to_have_text('已保存')
            assert file.read_text(encoding='utf8')==merged
            tool('对照')
            expect(comment).to_have_value('请保留环境声的原始素材。')
            expect(find('.intent')).to_contain_text('先在桥下收音')
            expect(find('.intent')).not_to_contain_text('尚未关联独立稿')
            shot(page,'live-compare')
            click('关闭')
            find('.appearance select').select_option('slate-dark')
            expect(find('#app')).to_have_attribute('data-skin','slate-dark')
            click('任务清单')
            expect(find('.task-row').filter(has_text='录制日出前的环境声')).to_have_count(1)
            expect(find('.task-row').filter(has_text='整理春季影展展签')).to_have_count(1)
            shot(page,'live-list')
            click('Mint 提醒')
            expect(find('.reminders')).to_contain_text('暂无预约')
            find('input[type=datetime-local]').fill('2099-03-30T08:30')
            page.get_by_placeholder('到时检查什么？').fill('核对临时项目录音')
            click('预约回看')
            expect(find('.reminders')).to_contain_text('核对临时项目录音')
            expect(find('.reminders')).to_contain_text('08:30')
            shot(page,'live-mint')
            click('取消预约')
            expect(find('.reminders')).to_contain_text('暂无预约')
            topic = work/'EXM/Topics/石桥.md'
            topic.write_text('# 北坡\n\n石桥下录音。\n',encoding='utf8')
            click('记忆检索')
            page.get_by_label('检索记忆').fill('石桥下录音')
            click('搜索')
            find('.search-hit').first.click()
            expect(find('.panel article')).to_contain_text('石桥下录音')
            shot(page,'live-memory')
            click('关闭')
            cat = work/'Data/runtime/plugins'
            cat.mkdir(parents=True,exist_ok=True)
            (cat/'preferences.json').write_text('{"cat":{"port":0,"background":false}}',encoding='utf8')
            click('本地服务')
            service=find('.service-row').filter(has_text='CAT')
            service.get_by_role('button',name='启动').click()
            expect(service).to_contain_text('运行中',timeout=12000)
            shot(page,'live-services')
            url = json.loads((cat/'cat.json').read_text('utf8'))['endpoint']
            assert url.startswith('http://127.0.0.1:') and not url.endswith(':8870')
            room=backend.cli('cat','--url',url,'create','--title','桥下录音安排','--from','human')['room']['id']
            click('CAT 圆桌')
            find('.room-list button').filter(has_text='桥下录音').click()
            expect(find('.thread')).to_contain_text('暂无消息')
            text='临时房间的第一条消息。'
            draft=find('.thread textarea')
            draft.fill(text)
            click('发送到原房间 · 不提醒')
            expect(find('.composer')).to_contain_text('请先加入',timeout=10000)
            expect(draft).to_be_editable()
            expect(draft).to_have_value(text)
            assert not backend.cli('cat','--url',url,'read',room,'--after','0')['messages']
            shot(page,'live-cat-unseated')
            backend.cli('cat','--url',url,'join',room,'--home','human')
            click('发送到原房间 · 不提醒')
            expect(find('.thread')).to_contain_text('已在原房间读到',timeout=10000)
            expect(find('.thread-log')).to_contain_text('临时房间的第一条消息。')
            expect(find('.room-choice')).to_contain_text('1 位参与者')
            expect(find('.room-choice')).to_contain_text('1 条消息')
            click('回复')
            find('.thread textarea').fill('确认桥下收音地点。')
            click('发送到原房间 · 不提醒')
            expect(find('.thread-log .entry')).to_have_count(2,timeout=10000)
            expect(find('.thread-log')).to_contain_text('确认桥下收音地点。')
            with page.expect_response(lambda r:r.url.endswith('/api/rpc') and r.request.post_data_json.get('op')=='cat'):
                click('刷新原房')
            expect(find('.thread-log .entry')).to_have_count(2)
            messages=backend.cli('cat','--url',url,'read',room,'--after','0')['messages']
            assert len(messages)==2 and messages[1]['reply_to']==messages[0]['id']
            assert all(not m.get('recipients') for m in messages)
            expect(find('.room-choice')).to_contain_text('2 条消息')
            shot(page,'live-cat')
            click('本地服务')
            service.get_by_role('button',name='停止').click()
            expect(service).to_contain_text('未启动',timeout=12000)
            page.close()
        except (AssertionError, RuntimeError, BrowserError) as error:
            shot(page,'live-error')
            print(str(error)[:360], page.locator('.alert').inner_text()[:400] if find('.alert').count() else '')
            raise
        finally:
            if not page.is_closed():
                page.close()
    with backend.serving(readonly=True) as url:
        page = browser.new_page(viewport={'width':1440,'height':900})
        page.goto(url)
        expect(page.locator('.readonly')).to_be_visible()
        expect(page.locator('#app')).to_have_attribute('data-skin','slate-dark')
        page.locator('.work').get_by_text('对照',exact=True).click()
        expect(page.locator('.md-preview')).to_contain_text('桥下和码头')
        expect(page.locator('.comment')).to_have_count(0)
        expect(page.locator('.review-tools').get_by_role('button',name='编辑')).to_have_count(0)
        shot(page,'live-readonly')
        page.close()
    print('OK: two projects, CLI, added bitmap skin, edit conflict and preservation, Mint, memory, CAT refusal and two silent messages, read-only restart')


def main():
    args = argparse.ArgumentParser(description=__doc__)
    args.add_argument('--core',type=Path,default=ROOT/'Core')
    args.add_argument('--wake',action='store_true',help='Also exercise the four client instructions without binding or sending')
    options = args.parse_args()
    with tempfile.TemporaryDirectory(prefix='PAOE UI ') as folder, sync_playwright() as pw:
        browser = pw.chromium.launch()
        try:
            exercise(browser, Desktop(options.core.resolve(),Path(folder)),options.wake)
        finally:
            browser.close()


if __name__=='__main__':
    main()
