"""Exercise UI + backend packages at the desktop boundary on two temporary projects.

Run after merging, or pass --backend-root to the other checkout. Plugin data
is copied into a temporary directory, where each optional package can be
removed without touching the tested sources or an installed workbench.
"""
import argparse
import json
import os
from pathlib import Path
import shutil
import tempfile
from playwright.sync_api import expect, sync_playwright
from live_desktop import Desktop, ROOT, shot


class App(Desktop):
    def __init__(self,src,folder):
        super().__init__(src/'Core',folder)
        self.plugins=folder/'plugins'
        for manifest in (src/'plugins').glob('*/plugin.json'):
            key=manifest.parent.name
            spec=json.loads(manifest.read_text('utf8'))
            target=shutil.copytree(manifest.parent,self.plugins/key,ignore=shutil.ignore_patterns('__pycache__'))
            assets=Path(os.environ.get('DESKTOP_PLUGINS',ROOT/'plugins'))/key
            for file in [spec['frontend'],*spec['styles']]:
                shutil.copyfile(assets/file,target/file)

    def args(self,entry,*args):
        cmd=super().args(entry,*args)
        if entry=='paos_desktop_server.py':
            cmd+=['--plugins-root',str(self.plugins),'--port','0']
        return cmd


def catalogs(work):
    for kind,rel,title,row in [
        ('workflow','Workflows/wf-field.md','先保留原始录音，再按机位标记声音。',
         '| wf-field | 外景采集 | 影像 | active | 声音, 摄影 | Workflows/wf-field.md |'),
        ('skill','focus/SKILL.md','焦点跟随过桥人物。',
         '| focus | 移动对焦 | active | 5 | 2 | 1 | 4 | 2026-12-24 | focus/SKILL.md |')]:
        base=work/'Libraries'/kind
        file=base/rel
        file.parent.mkdir(parents=True,exist_ok=True)
        file.write_text('## 第一步\n\n'+title,encoding='utf8')
        with (base/'CATALOG.md').open('a',encoding='utf8') as f:
            f.write(row+'\n')
    log=work/'System/FRICTIONS.md'
    log.write_text('# 本周\n\n## 画板上找不到昨日的录音\n\n2026-12-26 已登记，仍需回看。\n',encoding='utf8')


def exercise(browser,app):
    work=app.folder/'独立桌面'
    errors=[]
    page=browser.new_page(viewport=dict(width=1440,height=900),locale='zh-CN')
    page.set_default_timeout(7500)
    page.on('pageerror',lambda e:errors.append(str(e)))
    page.on('response',lambda r:errors.append((r.status,r.url.partition('?')[0])) if r.status>=400 else None)
    page.on('console',lambda m:errors.append(m.text) if m.type=='error' else None)
    page.route('**/*',lambda r:r.continue_() if r.request.url.startswith('http://127.0.0.1:') else r.abort())
    find=page.locator
    def click(title):
        page.get_by_role('button',name=title,exact=True).click()
    def launch(url):
        page.goto(url)
        expect(find('.node').first).to_be_visible()
    def send(part):
        click('＋ 手动投递')
        page.get_by_label('链接或本地视频路径').fill('https://www.bilibili.com/video/BV1234567890?p='+str(part)+'&t=57')
        page.get_by_label('标题（选填）').fill('石桥的水声怎样接到下一幕')
        page.get_by_label('想法或摘录（选填）').fill('让水声先于镜头切换。')
        page.get_by_label('同时放进瓜皮的建议列表').check()
        click('保存到收藏')
        expect(find('dialog.intake-form')).to_have_count(0)
        expect(find('.intake-feedback')).to_contain_text('已列为建议')
        expect(find('.asset-main')).to_have_count(1)
    try:
        with app.serving() as url:
            page.goto(url)
            find('.folder-control input').fill(str(work))
            click('下一步')
            find('.project-input input').first.fill(str(app.folder/'山谷来信'))
            click('＋ 添加另一个文件夹')
            find('.project-input input').nth(1).fill(str(app.folder/'春季影展'))
            click('接入项目')
            click('进入工作区')
            expect(find('.node:not(.work)')).to_have_count(2)
            expect(find('.brief-handle')).to_be_visible()
            print('Ready: two new projects and the plugin rail after first setup')
            catalogs(work)
            click('方法与演进')
            expect(find('.method-row').first).to_contain_text('外景采集')
            find('.method-row').first.click()
            expect(find('.md-preview')).to_contain_text('保留原始录音')
            click('关闭')
            click('技能')
            expect(find('.method-row').first).to_contain_text('移动对焦')
            click('摩擦与改进')
            expect(find('.status-totals')).to_contain_text('未标状态 1')
            click('＋ 记一条摩擦')
            page.get_by_label('标题',exact=True).fill('画板标题难以辨认')
            page.get_by_label('经过',exact=True).fill('手动调整字号后可以辨认。')
            click('记入摩擦表')
            expect(find('.method-row').first).to_contain_text('画板标题难以辨认')
            assert (work/'System/FRICTIONS.md').read_text('utf8').count('画板标题难以辨认')==1
            shot(page,'live-friction')
            print('Read original workflow and skill, retained unknown, exactly one CLI friction')
            click('收藏与路由')
            send(1)
            send(2)
            folder=work/'Assets/intake/bilibili/BV1234567890'
            saved=json.loads((folder/'asset.json').read_text('utf8'))
            assert len(saved['clips'])==2 and [c['part'] for c in saved['clips']]==[1,2]
            (folder/'derived'/'现场声音.txt').write_text('开头',encoding='utf8')
            print('Single local master, two part-specific clips; no remote requests')
            click('协作画板')
            expect(find('.brief-handle')).to_contain_text('1 条建议')
            find('.brief-handle').click()
            click('火力全开')
            expect(find('.mode')).to_have_attribute('aria-pressed','true')
            # A captured link alone does not speak for the user. Only the
            # named suggestion on this disposable brief may fill the editor.
            editor=page.get_by_label('下一句话草稿')
            editor.press('Tab')
            expect(editor).to_have_value('')
            suggestion='我想把过桥这一段放在开头，先听两种衔接。'
            await_brief=page.evaluate("""async text=>{
              const path='/api/plugins/paoe-guapi-corner/brief'
              const {items}=await (await fetch(path)).json()
              items[0].suggested_reply=text
              const r=await fetch(path,{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({items})})
              return r.ok
            }""",suggestion)
            assert await_brief
            expect(editor).to_have_attribute('placeholder',suggestion)
            editor.press('Tab')
            expect(editor).to_have_value(suggestion)
            shot(page,'live-brief')
            click('查看原稿 ↗')
            expect(find('.panel')).to_contain_text('P2 · 0:57')
            expect(find('.panel')).to_contain_text('P1 · 0:57')
            expect(find('.panel')).to_contain_text('衍生文件 · 1')
            shot(page,'live-original')
            click('学习轨迹 ↗')
            expect(find('.md-preview')).to_contain_text('石桥的水声')
            expect(find('.md-preview')).not_to_contain_text('<!-- asset_id=')
            shot(page,'live-memory')
            click('关闭')
            print('Brief event, explicit Tab, original and EXM entry reached')
            click('工作区设置')
            page.get_by_role('switch',name='关闭收藏与路由').click()
            expect(page.get_by_role('switch',name='启用收藏与路由')).to_be_visible()
            expect(page.get_by_role('button',name='收藏与路由')).to_have_count(0)
            page.reload()
            click('工作区设置')
            page.get_by_role('switch',name='启用收藏与路由').click()
            click('收藏与路由')
            expect(find('.asset-row')).to_have_count(1)
            print('Hot toggle, persisted reload, one retrievable master')
            # An external collector can supply a timestamp. A local video stays
            # a reference: this test never opens a player or the clipboard.
            source=app.folder/'桥下第七秒.mp4'
            saved=page.evaluate("""async input=>{
              const result=await fetch('/api/plugins/paoe-intake/add',{
                method:'POST',headers:{'Content-Type':'application/json'},
                body:JSON.stringify({input,title:'清晨桥下',timestamp_sec:7,note:'看桥边的雾'})
              })
              return result.json()
            }""",str(source))
            assert saved['ok'] and saved['item']['original_ref']==str(source)
            page.goto('about:blank')
        with app.serving(readonly=True) as url:
            launch(url)
            click('收藏与路由')
            expect(find('.asset-main')).to_have_count(2)
            expect(find('.channels button')).to_have_count(0)
            page.evaluate("navigator.clipboard.writeText=async text=>{window.copied=text}")
            find('.asset-main').filter(has_text='清晨桥下').click()
            click('复制视频位置')
            assert page.evaluate('window.copied')==str(source)
            click('复制 0:07 定位链接')
            assert page.evaluate('window.copied')==source.as_uri()+'#t=7'
            shot(page,'live-local')
            day=work/'EXM'/saved['item']['exm_ref']
            original=day.read_bytes()
            assert ('<!-- asset_id='+saved['item']['asset_id']+' -->').encode() in original
            click('学习轨迹 ↗')
            expect(find('.md-preview')).to_contain_text('清晨桥下')
            expect(find('.md-preview')).not_to_contain_text('<!-- asset_id=')
            assert day.read_bytes()==original
            find('.md-preview > :last-child').scroll_into_view_if_needed()
            shot(page,'live-local-memory')
            click('关闭')
            print('Local path and file URI with #t=7 copied to stub, no launch')
            click('方法与演进')
            click('摩擦与改进')
            expect(find('.method-row')).to_have_count(2)
            expect(page.get_by_text('＋ 记一条摩擦')).to_have_count(0)
            page.goto('about:blank')
            print('Read-only restart retains records and hides mutations')
        for pkg in list(app.plugins.iterdir()):
            if not (pkg/'plugin.json').is_file():continue
            outside=app.folder/pkg.name
            pkg.rename(outside)
            try:
                with app.serving(readonly=True) as url:
                    launch(url)
                    click('工作区设置')
                    expect(find('.settings-section').filter(has_text='插件管理').locator('.settings-row')).to_have_count(2)
                    click('任务清单')
                    expect(find('.task-row').first).to_be_visible()
                    click('协作画板')
                    expect(find('.node:not(.work)')).to_have_count(2)
                    page.goto('about:blank')
                    print('Removed '+pkg.name+': remaining packages and board usable')
            finally:
                outside.rename(pkg)
        assert not errors,errors
        print('PASS: standalone host, package toggles, local writes, event, restart and removal')
    finally:
        if errors:print(errors)
        if page.url.startswith('http:'):shot(page,'diagnostic')
        page.close()


if __name__=='__main__':
    parser=argparse.ArgumentParser()
    parser.add_argument('--backend-root',type=Path,default=ROOT)
    args=parser.parse_args()
    with tempfile.TemporaryDirectory(prefix='pa-051-') as folder,sync_playwright() as pw:
        browser=pw.chromium.launch()
        try:exercise(browser,App(args.backend_root.resolve(),Path(folder)))
        finally:browser.close()
