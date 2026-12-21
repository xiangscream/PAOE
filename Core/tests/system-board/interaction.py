"""Offline interaction check against disposable vaults. No external network or user data."""
from pathlib import Path
from tempfile import TemporaryDirectory
import sys
from playwright.sync_api import sync_playwright,expect

core=Path(__file__).resolve().parents[2]
board=core/'obsidian/system-board'
sys.path.insert(0,str(core/'tests/board'))
from verify import fixture
sys.path.insert(0,str(board))

def run(root,browser):
    from reader import Reader,layout
    from paos_todo import update_task
    reader=Reader(root/'.paos/installation.json')
    layout.FILE=root/'layout.json'
    for i,who in enumerate(['S901','S902','S911']):
        pid='2101' if i<2 else '2102'
        home=dict(home_id=who,home_kind='project_agent',project_id=pid,
                  home_path=str(root/('项目 '+pid)/'Workstations'/who))
        update_task(home,'copy',present='project:2101/Works/topic.md')
        (Path(home['home_path'])/'mailbox').mkdir()
    host=root/'test.html'
    host.write_text('<!doctype html><body style="margin:0"><div id="root" style="height:100vh"></div></body>')
    p=browser.new_page(offline=True,viewport=dict(width=1440,height=900))
    p.set_default_timeout(4000)
    errors=[]
    p.on('pageerror',lambda e:errors.append(str(e)))
    p.goto(host.as_uri())
    lost=[]
    def ask(op,value=None):
        if op=='feedback' and value['text']=='模拟丢回执':
            reader.request(op,value)
            lost.append(value['id'])
            raise OSError('响应中断')
        if op=='measure':return layout.patch(measured=value,path=layout.FILE)
        if op=='place':return layout.patch(move=[value[k] for k in ('id','x','y')],path=layout.FILE)
        return reader.request(op,value)
    p.expose_function('ask',ask)
    files={f.name:f.read_text(encoding='utf8') for f in board.iterdir() if f.suffix in ('.js','.css')}
    snap=reader.snapshot()
    p.evaluate("""({files,snap})=>{
       const load=name=>{const mod={};Function('module',files[name])(mod);return mod.exports}
       const shadow=document.querySelector('#root').attachShadow({mode:'open'})
       const style=document.createElement('style');style.textContent=files['style.css']+files['card.css'];shadow.append(style)
       window.board=load('canvas.js')(shadow,{cat:load('cat.js'),annotate:load('opinion.js'),ask:window.ask,legacy:localStorage})
       board.update(snap)
    }""",dict(files=files,snap=snap))
    card=p.locator('[data-node="work:2101/Works/topic.md"]')
    expect(card).to_have_count(1)
    expect(card).to_contain_text('S901 · S902 · S911')
    card.locator('button').click()
    checks=p.locator('.audience input')
    expect(checks).to_have_count(6)
    expect(p.locator('.audience input:checked')).to_have_count(0)
    box=p.locator('textarea')
    box.fill('保留开头')
    p.get_by_text('仅记录',exact=True).click()
    expect(p.locator('.comment')).to_contain_text('已留注')
    assert not list(root.glob('项目 */Workstations/*/mailbox/*.md'))
    checks.nth(2).check()
    checks.nth(4).check()
    checks.nth(5).check()
    for i in range(2):
        box.fill('改第二页')
        p.locator('.primary').click()
        expect(box).to_have_value('')
        expect(p.locator('.comment')).to_contain_text('S911 · 已入箱 · 提醒已登记')
    assert len(list(root.glob('项目 */Workstations/*/mailbox/*.md')))==4
    assert not list(root.glob('项目 */Workstations/S901/mailbox/*.md'))
    expect(p.locator('.comment details')).to_have_count(3)
    p.get_by_text('全选',exact=True).click()
    expect(p.locator('.audience span label:first-child input:checked')).to_have_count(3)
    p.get_by_text('清空',exact=True).click()
    expect(p.locator('.audience input:checked')).to_have_count(0)
    if len(sys.argv)>1:p.screenshot(path=sys.argv[1])
    p.get_by_text('关闭',exact=True).click()
    card.locator('button').click()
    checks.first.check()
    box.fill('保留一段草稿')
    p.get_by_text('关闭',exact=True).click()
    card.locator('button').click()
    expect(box).to_have_value('保留一段草稿')
    expect(checks.first).to_be_checked()
    box.fill('模拟丢回执')
    p.locator('.primary').click()
    expect(p.locator('.comment')).to_contain_text('原意见已经保存')
    expect(box).to_have_value('')
    expect(p.locator('.comment details')).to_have_count(4)
    assert len(lost)==1 and len(list(root.glob('项目 */Workstations/*/mailbox/*.md')))==5
    assert not errors,errors
    print('PASS shared work, three people, no default, note only, two comments, one reminder target, select and clear all, draft and lost receipt')
    p.close()

if __name__=='__main__':
    with TemporaryDirectory() as tmp,sync_playwright() as pw:
        browser=pw.chromium.launch()
        try:run(fixture(Path(tmp)),browser)
        finally:browser.close()
