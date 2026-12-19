"""Chromium overlay test of the release bundle with real subprocess reads against temporary vaults."""
from verify import HERE, PLUGIN, fixture, member, save, TASK_FIELDS
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import time
from playwright.sync_api import sync_playwright, expect


def run(page,root,out):
    pid='2101'
    vault=root/('项目 '+pid)
    python=[sys.executable,'-B','-X','utf8']
    def once(args):
        script=Path(args[0]).name
        assert script=='read.py' or (script=='review.py' and args[-1]=='get')
        result=subprocess.check_output([*python,PLUGIN/script,*args[1:]])
        doc=json.loads(result)
        if 'root' in doc:
            doc['root']=Path(doc['root']).as_posix()
        return json.dumps(doc)
    proc=subprocess.Popen([*python,PLUGIN/'read.py','--serve',vault,pid],stdin=subprocess.PIPE,stdout=subprocess.PIPE)
    def pipe(line):
        proc.stdin.write(line.encode())
        proc.stdin.flush()
        return proc.stdout.readline().decode()
    page.set_default_timeout(6000)
    errors=[]
    page.on('pageerror',lambda e:(errors.append(str(e)),print(str(e)[:220])))
    page.on('console',lambda m:print(m.text[:240]) if m.type=='error' else None)
    html=root/'preview.html'
    save(html,'<!doctype html><meta charset="utf-8"><style>body{margin:0}main{height:100vh}</style><main></main>')
    page.goto(html.as_uri())
    page.expose_function('pipe',pipe)
    page.expose_function('once',once)
    page.expose_function('readNote',lambda f:(vault/f).read_text('utf8'))
    page.evaluate("""([v,h,i])=>{
        window.base=v;window.fakeHome=h;window.installation=i
        window.process={env:{}}
        window.layoutKey='paoe-board-readonly:2101:layout:v2'
        localStorage.setItem(layoutKey,JSON.stringify({points:{'2101/S901/copy/S901':{x:105,y:93}},fold:{},fixed:{}}))
        localStorage.setItem('paoe-board-readonly:2102:layout:v2','untouched')
    }""",[vault.as_posix(),root.as_posix(),(root/'.paos/installation.json').read_text('utf8')])
    page.add_script_tag(path=str(HERE/'host.js'))
    page.add_script_tag(path=str(PLUGIN/'main.js'))
    L=page.locator
    def event():
        page.evaluate("host.events.get('modify')({path:'Workstations/S901/TODO.md'})")
    def shot(name):
        if out:
            page.screenshot(path=str(out/(name+'.png')))
    try:
        page.evaluate("async()=>{host.plugin=new module.exports();host.plugin.onload();await host.command.callback()}")
        expect(L('.wire-node')).to_have_count(2)
        expect(L('.doc')).to_have_count(2)
        expect(L('.vue-flow__edge-published')).to_have_count(1)
        expect(L('.doc').filter(has_text='未关联')).to_have_count(1)
        expect(L('.doc.pending')).to_have_count(1)
        L('.fit').click()
        page.wait_for_timeout(360)
        assert page.evaluate("JSON.parse(localStorage.getItem(layoutKey)).points['2101/S901/copy/S901'].x===105")
        shot('board')
        L('[data-id=S901] .detail').click()
        if 'present' in TASK_FIELDS:
            expect(L('aside.review')).to_contain_text('检查原稿')
            expect(L('aside.review')).to_contain_text('当前目标')
            L('aside.review').get_by_text('打开成果',exact=False).click()
            page.wait_for_function("host.files.includes('Works/topic.md')")
        else:
            expect(L('aside.review')).to_contain_text('只看本章')
        expect(L('aside.review')).to_contain_text('本次交付')
        times=[]
        for i in range(20):
            title='发布预览 '+str(100+i)
            member(vault,pid,'S901',True,'S902',title)
            start=time.perf_counter()
            event()
            page.wait_for_function("""s=>document.querySelector('main>div').shadowRoot.querySelector('aside.review h3')?.textContent===s""",arg=title)
            page.evaluate('()=>new Promise(r=>requestAnimationFrame(()=>requestAnimationFrame(r)))')
            times.append(round(1000*(time.perf_counter()-start)))
        print('20 update samples ms',times,'P95',sorted(times)[18],flush=True)
        assert sorted(times)[18]<1000
        if 'present' in TASK_FIELDS:
            expect(L('aside.review').get_by_text('打开成果',exact=False)).to_have_attribute('href',(vault/'Works/topic.md').as_uri())
        shot('focus')
        L('aside.review .close').click()
        L('[data-id=S902] .detail').click()
        expect(L('aside.review')).not_to_contain_text('只看本章')
        L('aside.review .close').click()
        L('.doc.pending').dblclick()
        expect(L('#pass')).to_be_visible()
        L('#exit').click()
        L('.doc').filter(has_text='未关联').dblclick()
        expect(L('#pass')).to_have_count(0)
        L('#exit').click()
        L('[data-id=S901] .wire-node, .wire-node[data-id=S901]').first.dispatch_event('contextmenu')
        expect(L('.library-panel header')).to_contain_text('S901')
        L('.library-panel .dismiss').click()
        L('.bar .start').click()
        L('.ops .roster input').first.check()
        L('.ops select').select_option('S901')
        L('.ops textarea').fill('校对第四章')
        L('.ops .prepare').click()
        expect(L('.ops .summary')).to_contain_text('S901')
        L('.ops .close').click()
        L('.bar nav').get_by_text('INDEX').click()
        expect(L('.overview')).to_contain_text('测试课程')
        L('.vp header button').click()
        L('[data-staff=S901]').click()
        expect(L('.profile')).to_contain_text('只看本章')
        shot('member')
        L('.vp header button').click()
        L('.bar nav').get_by_text('画板').click()
        page.evaluate("host.view.contentEl.style.display='none'")
        page.wait_for_function('host.ends===1')
        count=page.evaluate('host.calls.length')
        member(vault,pid,'S901',True,'S902','恢复后')
        event()
        page.wait_for_timeout(750)
        assert page.evaluate('host.calls.length')==count
        page.evaluate("host.view.contentEl.style.display=''")
        expect(L('[data-id=S901] .person')).to_have_text('恢复后')
        assert page.evaluate("localStorage.getItem('paoe-board-readonly:2102:layout:v2')==='untouched'")
        page.evaluate('host.view.onClose()')
        assert page.evaluate('host.starts===host.ends&&host.watchers.length===0')
        assert not errors,errors
        print('PASS explicit review, orphan, old layout, hidden resume, role, close')
    except (AssertionError,RuntimeError,TimeoutError):
        print(page.evaluate("document.querySelector('main>div')?.shadowRoot?.textContent.slice(-380)"))
        raise
    finally:
        shot('last')
        proc.stdin.close()
        proc.wait(timeout=10)


if __name__=='__main__':
    with tempfile.TemporaryDirectory() as tmp, sync_playwright() as pw:
        browser=pw.chromium.launch(executable_path=pw.chromium.executable_path)
        run(browser.new_page(viewport={'width':1280,'height':800}),fixture(Path(tmp)),
            Path(sys.argv[1]) if len(sys.argv)>1 else None)
        browser.close()
