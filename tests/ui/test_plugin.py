"""Exercise the shipped plugin entry with a disposable Obsidian API surface."""
import base64
import json
import os
from pathlib import Path
import unittest
from playwright.sync_api import expect, sync_playwright
from fixture import EXAMPLE, BOARD, Demo, serve

HOST = r"""
files => {
  const path={join:(...parts)=>parts.join('/'),resolve:p=>p,extname:p=>p.slice(p.lastIndexOf('.'))}
  const folder='/vault/.obsidian/plugins/system-board/'
  const fs={
    readdirSync(){return ['swiss-light','slate-dark','vfd-console'].map(name=>({name,isDirectory:()=>true}))},
    readFileSync(file,encoding){
      if(file.endsWith('highlight.json')) return '{}'
      const body=files[file.slice(folder.length)]
      if(!body)throw Error('missing asset '+file)
      return encoding ? body : {toString:()=>file.endsWith('.webp')||file.endsWith('.png')?body:btoa(body)}
    },
  }
  class Plugin {
    registerView(name,factory){this.factory=factory}
    registerObsidianProtocolHandler(name,handler){this.jump=handler}
    addCommand(){}
    addRibbonIcon(){}
  }
  class ItemView {
    constructor(leaf){this.app=leaf.app;this.contentEl=leaf.contentEl}
    registerEvent(){}
    addChild(part){window.parts++;return part}
    removeChild(){window.parts--}
  }
  const obsidian={Plugin,ItemView,Component:class{},
    MarkdownRenderer:{render:async(app,text,el)=>window.Paoe.renderMarkdown(text,el)}}
  const recorder=window.Paoe.standalone(window)
  function start(){
    window.starts++
    return {ask:recorder.ask,close:()=>{window.stops++}}
  }
  start.watch=()=>()=>{}
  function load(file){
    if(file==='obsidian')return obsidian
    if(file==='electron')return {shell:{}}
    if(file==='fs')return fs
    if(file==='path')return path
    if(file===folder+'worker.js')return start
    if(!file.startsWith(folder))throw Error(file)
    const source=files[file.slice(folder.length)]
    if(!source)throw Error(file)
    const mod={exports:{}}
    new Function('module','require',source)(mod,load)
    return mod.exports
  }
  window.parts=window.starts=window.stops=0
  const Core={vault:'/vault',plugins:'/vault/.obsidian/plugins',data:'/vault/data',installation:'temporary'}
  const plugin=new (load(folder+'main.js'))()
  const container=document.getElementById('app')
  container.createDiv=()=>container.appendChild(document.createElement('div'))
  const app=plugin.app={vault:{adapter:{getBasePath:()=>'/vault'}},workspace:{
    on(name,cb){window.attach=cb},
    trigger(name,cb){cb({...Core})},
    getLeavesOfType:()=>[{view:window.view}],
    async revealLeaf(){},
    setActiveLeaf(){}
  }}
  plugin.manifest={dir:'.obsidian/plugins/system-board'}
  plugin.onload()
  const view=window.view=plugin.factory({app,contentEl:container})
  window.plugin=plugin
  return view.onOpen()
}
"""


class Plugin(unittest.TestCase):
    def test_hidden_resume_dispose(self):
        demo=Demo()
        demo.people[2]['tasks'][0].update(present='Works/静态稿.htm',work='1101/Works/静态稿.htm')
        demo.html['静态稿.htm']='<section><div><p>第一行</p><p>第二行</p></div></section>'
        for name in ['山谷来信','春季影展']:
            demo.add(dict(name=name,path=(EXAMPLE/name).as_posix()))
        files={p.relative_to(BOARD).as_posix():p.read_text('utf-8')
               for p in BOARD.rglob('*') if p.suffix in {'.js','.css','.svg'} or p.name=='skin.json'}
        files.update({f.relative_to(BOARD).as_posix():base64.b64encode(f.read_bytes()).decode()
                      for folder,pattern in [('portraits','*.webp'),('bongo','*.png')]
                      for f in (BOARD/'host'/folder).rglob(pattern)})
        with serve(demo) as url, sync_playwright() as pw:
            browser=pw.chromium.launch()
            p=browser.new_page(viewport={'width':1440,'height':900})
            try:
                issues=[]
                p.on('pageerror',lambda e:issues.append(str(e)))
                # The test harness supplies DOM, storage and fake IPC. Never
                # launch desktop boot or a real Python worker from this page.
                p.route(url+'/',lambda r:r.fulfill(content_type='text/html',
                    body='<body style="margin:0"><main id="app" hidden style="height:100vh"></main></body>'))
                p.goto(url+'/')
                p.evaluate("()=>{window.Paoe={}}")
                p.add_script_tag(content=files['host/standalone.js'])
                p.add_script_tag(content=files['host/markdown-lite.js'])
                p.context.add_cookies([dict(name='demo',value='on',url=url)])
                p.evaluate(HOST,files)
                p.evaluate("()=>plugin.jump({focus:'S001/T1'})")
                self.assertEqual(p.evaluate('starts'),0)
                p.evaluate("()=>document.querySelector('main').hidden=false")
                expect(p.locator('.linked-task')).to_have_count(1)
                expect(p.locator('.bongo-desk').first).to_be_visible()
                p.locator('.work').filter(has_text='山谷来信').get_by_text('对照').click()
                expect(p.locator('.story')).to_contain_text('挪到清晨')
                expect(p.locator('.md-preview table')).to_have_count(1)
                expect(p.get_by_role('tab',name='快捷编辑')).to_have_count(0)
                self.assertEqual(p.evaluate('parts'),0)
                p.get_by_role('button',name='关闭',exact=True).click()
                p.locator('.work').filter(has_text='静态稿').locator(':scope > button').click()
                frame=p.frame_locator('.panel iframe')
                expect(frame.locator('p')).to_have_text(['第一行','第二行'])
                self.assertIsNotNone(p.locator('.panel iframe').get_attribute('srcdoc'))
                self.assertFalse(any(k=='preview/html' for k,v in demo.log))
                p.get_by_role('button',name='关闭',exact=True).click()
                p.locator('.appearance select').select_option('vfd-console')
                expect(p.locator('[data-skin=vfd-console]')).to_be_visible()
                portrait=p.locator('.node[data-node=S001] svg.portrait')
                expect(portrait).to_have_attribute('viewBox','0 0 40 48')
                p.locator('.node[data-node=S001] .art').hover()
                expect(p.locator('.wires g.hot').first).to_have_css('opacity','1')
                if folder:=os.environ.get('BOARD_SHOTS'):
                    p.screenshot(path=Path(folder)/'vfd-plugin.png')
                p.locator('.appearance select').select_option('slate-dark')
                expect(p.locator('[data-skin=slate-dark]')).to_be_visible()
                if folder:=os.environ.get('BOARD_SHOTS'):
                    p.screenshot(path=Path(folder)/'plugin-host.png')
                p.evaluate("()=>document.querySelector('main').hidden=true")
                p.wait_for_function("stops===1")
                p.evaluate("()=>document.querySelector('main').hidden=false")
                p.wait_for_function("starts===2")
                p.evaluate("()=>view.onClose()")
                self.assertEqual(p.evaluate('stops'),2)
                expect(p.locator('.shell')).to_have_count(0)
                self.assertFalse(issues,issues)
            finally:
                browser.close()

if __name__=='__main__':
    unittest.main(verbosity=2)
