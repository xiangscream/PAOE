"""Independent checks for the System board highlight CLI, local file read and canvas signal."""
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from playwright.sync_api import sync_playwright
from vault_fixture import board_assets, canvas_host

CORE = Path(__file__).resolve().parents[2]
BOARD = Path(os.environ.get('BOARD_PLUGIN',CORE / 'obsidian/system-board'))
sys.path.insert(0, str(BOARD))
import layout

SNAP = {
    'people': [
        {'pid': '2101', 'id': 'S901', 'staff': 'S901', 'role': '主笔', 'error': '', 'focus': 'copy', 'presence': 'active',
         'tasks': [
             {'id': 'copy', 'title': '第四章作品标题', 'state': 'doing', 'waiting': '', 'plan': '检查原稿', 'result': '',
              'present': 'Works/topic.md', 'artifact_ref': '', 'work': '2101/Works/topic.md',
              'links': [{'home': 'S902', 'task': 'copy', 'kind': 'assign'}]},
         ]},
        {'pid': '2101', 'id': 'S902', 'staff': 'S992', 'role': '校对', 'error': '', 'focus': 'copy', 'presence': 'active',
         'tasks': [{'id': 'copy', 'title': '校对目录', 'state': 'doing', 'waiting': '', 'plan': '检查标点', 'result': '',
                    'present': '', 'artifact_ref': '', 'work': '', 'links': []}]},
    ],
    'errors': {},
    'roots': {'2101': str(Path('.'))},
    'layout': {
        'S901': {'x': 100, 'y': 60},
        'S902': {'x': 600, 'y': 60},
        'work:2101/Works/topic.md': {'x': 100, 'y': 390},
    },
    'highlight': {'nodes': ['S901', 'work:2101/Works/topic.md'], 'note': '先看作品，再核对成员。'},
}


class HighlightTests(unittest.TestCase):
    def test_layout_cli_and_independent_file(self):
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            script = folder / 'layout.py'
            shutil.copy2(BOARD / 'layout.py', script)
            install = folder/'installation.json'
            install.write_text(json.dumps({'data_root':str(folder/'data')}),encoding='utf8')
            state = folder/'data/runtime/system-board'
            env = {**os.environ, 'PYTHONIOENCODING': 'utf-8','PAOS_INSTALLATION_FILE':str(install)}
            run = lambda *args: subprocess.run(
                [sys.executable, '-B', str(script), *args],
                capture_output=True, text=True, encoding='utf8', env=env)

            result = run('highlight', 'S901', 'work:2101/Works/topic.md', 'S901', '--note', '先看这页\n再核对')
            self.assertEqual(result.returncode, 0, result.stderr)
            expected = {'nodes': ['S901', 'work:2101/Works/topic.md'], 'note': '先看这页\n再核对'}
            self.assertEqual(json.loads((state / 'highlight.json').read_text('utf8')), expected)
            self.assertEqual(json.loads(result.stdout), expected)
            self.assertFalse((state / 'layout.json').exists())
            self.assertFalse((folder / 'highlight.json').exists())

            result = run('highlight', '--clear')
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(json.loads((state / 'highlight.json').read_text('utf8')), {'nodes': [], 'note': ''})
            old='{"S901":{"x":17,"y":42}}'
            (folder/'layout.json').write_text(old,encoding='utf8')
            (folder/'highlight.json').write_text('{"nodes":["S901"]}',encoding='utf8')
            self.assertEqual(json.loads(run('layout').stdout)['S901']['x'],17)
            self.assertEqual(run('place','S901','--x','81','--y','91').returncode,0)
            self.assertEqual(json.loads(run('layout').stdout)['S901']['x'],81)
            self.assertEqual((folder/'layout.json').read_text('utf8'),old)
            self.assertEqual(json.loads((state/'highlight.json').read_text('utf8'))['nodes'],[])
            self.assertFalse((folder/'layout.lock').exists())

            for args in [['highlight'], ['highlight', '--clear', 'S901'], ['highlight', '--clear', '--note', 'x']]:
                bad = run(*args)
                self.assertNotEqual(bad.returncode, 0, args)

            custom = folder / 'other' / 'highlight.json'
            custom.parent.mkdir()
            self.assertEqual(layout.highlight(['S902'], '单看', path=custom),
                             {'nodes': ['S902'], 'note': '单看'})
            self.assertEqual(layout.highlight(clear=True, path=custom), {'nodes': [], 'note': ''})
            with self.assertRaises(ValueError):
                layout.highlight([], path=custom, clear=True, note='x')

    def test_canvas_highlight_and_dismissal(self):
        with tempfile.TemporaryDirectory() as tmp:
            host = Path(tmp) / 'highlight.html'
            host.write_text('<!doctype html><body style="margin:0"><div id="root" style="height:100vh"></div></body>', encoding='utf8')
            files = board_assets(BOARD)
            # Parse the host-side watcher/reader source even though Obsidian supplies its runtime.
            main_script = files['main.js']
            layout_state = {k: dict(v) for k, v in SNAP['layout'].items()}
            ops = []

            def ask(op, value=None):
                ops.append(op)
                if op == 'measure':
                    for item in value:
                        row = layout_state.setdefault(item['id'], {})
                        row.update(item)
                    return layout_state
                if op == 'place':
                    row = layout_state.setdefault(value['id'], {})
                    row.update(x=value['x'], y=value['y'])
                    return layout_state
                if op == 'preview':
                    return {'pid': value['pid'], 'name': value['ref'].split('/').pop(),
                            'url': 'https://example.test/' + value['ref'], 'kind': 'txt',
                            'text': '作品正文', 'anchor': ''}
                return {}

            with sync_playwright() as pw:
                browser = pw.chromium.launch()
                try:
                    context = browser.new_context(offline=True, viewport={'width': 1440, 'height': 900})
                    context.grant_permissions(['clipboard-read', 'clipboard-write'])
                    page = context.new_page()
                    errors = []
                    page.on('pageerror', lambda e: errors.append(str(e)))
                    page.goto(host.as_uri())
                    parsed = page.evaluate("src=>{try{new Function('require','module','exports',src);return true}catch(e){return e.message}}", main_script)
                    self.assertIs(parsed, True, parsed)
                    page.expose_function('ask', ask)
                    canvas_host(page,files)
                    page.evaluate("""async snap=>{
                       const shadow=document.querySelector('#root').attachShadow({mode:'open'})
                       window.shadow=shadow;window.cleared=0
                       const cat=()=>'<svg viewBox="0 0 48 48" aria-hidden="true"><rect width="48" height="48" fill="#ddd"/></svg>'
                       window.board=await mountForTest(shadow,{ask:window.ask,drafts:localStorage,
                         methods:()=>({methods:async()=>[]}),refresh:()=>{},
                         highlightClear:()=>{window.cleared++}},{cat})
                       board.update(snap)
                    }""", SNAP)
                    page.wait_for_timeout(350)

                    def signal_state():
                        return page.evaluate("""()=>{
                          const n=shadow.querySelector('.highlight-note')
                          return {
                            nodes:[...shadow.querySelectorAll('.node.highlighted')].map(e=>e.dataset.node).sort(),
                            note:n.textContent, hidden:n.hidden, display:getComputedStyle(n).display,
                            pointer:n?getComputedStyle(n).pointerEvents:null,
                            outline:getComputedStyle(shadow.querySelector('[data-node="S901"]')).outlineStyle,
                            plain:getComputedStyle(shadow.querySelector('[data-node="S902"]')).outlineStyle,
                            cleared:window.cleared, selected:[...shadow.querySelectorAll('.node.selected')].map(e=>e.dataset.node).sort()
                          }
                        }""")

                    # First open uses highlight included in the snapshot, before any directory event.
                    s = signal_state()
                    self.assertEqual(s['nodes'], ['S901', 'work:2101/Works/topic.md'])
                    self.assertEqual(s['note'], SNAP['highlight']['note'])
                    self.assertFalse(s['hidden'])
                    self.assertEqual(s['pointer'], 'none')
                    self.assertNotEqual(s['outline'], 'none')
                    self.assertEqual(s['plain'], 'none')

                    # Directory-style live update reaches only the canvas highlight state.
                    page.evaluate("board.highlight({nodes:['S992'],note:'只看这一步'})")
                    s = signal_state()
                    self.assertEqual(s['nodes'], ['S902'])
                    self.assertEqual(s['note'], '只看这一步')
                    page.evaluate("board.highlight({nodes:[],note:''})")
                    s = signal_state()
                    self.assertEqual(s['nodes'], [])
                    self.assertTrue(s['hidden'])
                    self.assertEqual(s['cleared'], 0)

                    def restore():
                        page.evaluate("board.highlight({nodes:['S901','S902'],note:'按建议顺序阅读'})")
                        page.wait_for_timeout(20)

                    # Ctrl multi-select still works; a plain tap on the card exits the highlight.
                    restore()
                    page.locator('[data-node="S901"] .art').click()
                    page.wait_for_timeout(40)
                    s = signal_state()
                    self.assertEqual(s['nodes'], [])
                    self.assertTrue(s['hidden'])
                    self.assertEqual(s['cleared'], 1)
                    page.keyboard.down('Control')
                    page.locator('[data-node="S902"] .art').click()
                    page.keyboard.up('Control')
                    page.wait_for_timeout(40)
                    self.assertEqual(signal_state()['selected'], ['S901', 'S902'])
                    self.assertEqual(signal_state()['cleared'], 1)

                    # Dragging a card or panning free space preserves the highlight.
                    restore()
                    before = page.evaluate("()=>[shadow.querySelector('[data-node=\"S901\"]').style.left,shadow.querySelector('[data-node=\"S901\"]').style.top]")
                    box = page.locator('[data-node="S901"] .art').bounding_box()
                    page.mouse.move(box['x'] + box['width'] / 2, box['y'] + box['height'] / 2)
                    page.mouse.down()
                    page.mouse.move(box['x'] + box['width'] / 2 + 24, box['y'] + box['height'] / 2 + 14, steps=5)
                    page.mouse.up()
                    page.wait_for_timeout(150)
                    after = page.evaluate("()=>[shadow.querySelector('[data-node=\"S901\"]').style.left,shadow.querySelector('[data-node=\"S901\"]').style.top]")
                    self.assertNotEqual(after, before)
                    self.assertEqual(signal_state()['nodes'], ['S901', 'S902'])
                    restore()
                    transform = page.locator('.scene').evaluate('e=>e.style.transform')
                    blank = page.evaluate("""()=>{
                      const stage=shadow.querySelector('.stage'),r=stage.getBoundingClientRect()
                      for(let y=r.top+20;y<r.bottom-20;y+=20)for(let x=r.left+20;x<r.right-20;x+=20){
                        const e=shadow.elementFromPoint(x,y)
                        if(e&&!e.closest('[data-node]')&&!e.closest('.panel')&&!e.closest('header')&&!e.closest('footer'))return {x,y}
                      }
                    }""")
                    page.mouse.move(blank['x'], blank['y'])
                    page.mouse.down()
                    page.mouse.move(blank['x'] + 22, blank['y'] + 12, steps=5)
                    page.mouse.up()
                    page.wait_for_timeout(80)
                    self.assertNotEqual(page.locator('.scene').evaluate('e=>e.style.transform'), transform)
                    self.assertEqual(signal_state()['nodes'], ['S901', 'S902'])

                    # Selecting/copying text still works and does not dismiss on the selection drag.
                    restore()
                    page.evaluate('getSelection().removeAllRanges()')
                    rect = page.locator('[data-node="S901"] h2').evaluate("""e=>{
                      const r=document.createRange();r.selectNodeContents(e);return [...r.getClientRects()].map(x=>({x:x.x,y:x.y,w:x.width,h:x.height})).filter(x=>x.w>12)[0]
                    }""")
                    x1, y = rect['x'] + 2, rect['y'] + rect['h'] / 2
                    page.mouse.move(x1, y)
                    page.mouse.down()
                    page.mouse.move(rect['x'] + rect['w'] - 2, y, steps=6)
                    page.mouse.up()
                    page.keyboard.press('Control+C')
                    page.wait_for_timeout(60)
                    self.assertIn('第四章作品标题', page.evaluate('getSelection().toString()'))
                    self.assertEqual(signal_state()['nodes'], ['S901', 'S902'])

                    # A work preview still opens by clicking the file name, and its click dismisses.
                    restore()
                    page.locator('[data-node="work:2101/Works/topic.md"] > button').click()
                    page.locator('.panel').wait_for(state='visible')
                    self.assertIn('作品正文', page.locator('.panel').inner_text())
                    s = signal_state()
                    self.assertEqual(s['nodes'], [])
                    self.assertTrue(s['hidden'])
                    self.assertGreaterEqual(s['cleared'], 2)
                    page.get_by_text('关闭', exact=True).click()

                    # A plain click on free canvas dismisses too; it still closes an open panel.
                    restore()
                    page.mouse.click(blank['x'], blank['y'])
                    page.wait_for_timeout(50)
                    s = signal_state()
                    self.assertEqual(s['nodes'], [])
                    self.assertTrue(s['hidden'])
                    self.assertGreaterEqual(s['cleared'], 3)
                    self.assertEqual([op for op in ops if op not in ('measure', 'place', 'preview')], [])
                    self.assertFalse(errors, errors)
                    context.close()
                finally:
                    browser.close()

    def test_main_reads_highlight_from_directory_events(self):
        assets = board_assets(BOARD)
        with tempfile.TemporaryDirectory() as tmp, sync_playwright() as pw:
            host = Path(tmp) / 'main.html'
            host.write_text('<!doctype html><body></body>', encoding='utf8')
            browser = pw.chromium.launch()
            try:
                page = browser.new_page()
                page.goto(host.as_uri())
                result = page.evaluate("""async assets=>{
                  const packageRoot='/vault/.obsidian/plugins/system-board/'
                  const mainScript=assets['main.js'], workerScript=assets['worker.js']
                  const files={},pending={}
                  const highlightFile='/B/data/runtime/system-board/highlight.json'
                  let highlight=JSON.stringify({nodes:['S901'],note:'初次打开'})
                  const watchers=[]
                  const sleep=ms=>new Promise(r=>setTimeout(r,ms))
                  let hasContactDir=false
                  function emit(name,dir=highlightDir()){
                    for(const w of watchers)if(w.folder===dir&&!w.closed)w.cb('rename',name)
                  }
                  function highlightDir(){return '/B/data/runtime/system-board'}
                  const fs={
                    watch(folder,opts,cb){
                      const w={folder,cb,closed:false}
                      watchers.push(w)
                      return {on(){},close(){w.closed=true}}
                    },
                    existsSync(dir){return dir!=='/B/data/contact'||hasContactDir},
                    readdirSync(dir){
                      if(dir!==packageRoot+'skins')throw Error(dir)
                      return [{name:'swiss-light',isDirectory:()=>true}]
                    },
                    readFileSync(file){
                      if(file.startsWith(packageRoot)){
                        const key=file.slice(packageRoot.length)
                        if(!(key in assets))throw Error('missing asset '+key)
                        return assets[key]
                      }
                      if(file===highlightFile){
                        if(highlight===null)throw Object.assign(Error('ENOENT'),{code:'ENOENT'})
                        return highlight
                      }
                      return files[file]||''
                    },
                    writeFileSync(file,data){pending[file]=data},
                    renameSync(from,to){
                      files[to]=pending[from];delete pending[from]
                      if(to===highlightFile){highlight=files[to];setTimeout(()=>emit('highlight.json'),0)}
                    },
                    unlinkSync(file){delete pending[file]},
                    statSync(){return {mtimeMs:Date.now()-1000}},
                    promises:{readFile:async()=>Buffer.from('')}
                  }
                  const path={
                    resolve:value=>value,
                    join:(...parts)=>parts.join('/').replace(/\\/+/g,'/'),
                    extname:file=>file.slice(file.lastIndexOf('.')),
                    basename:file=>file.split('/').pop(),
                    dirname:file=>file.slice(0,file.lastIndexOf('/'))||'.'
                  }
                  const state={updates:[],highlights:[],positions:[],errors:[],asks:[]}
                  let apiRef,connect,starts=0,stops=0
                  const core={vault:'/vault',plugins:'/vault/.obsidian/plugins',installation:'/B/install.json',python:'/B/python',data:'/B/data',catUrl:null}
                  const worker={
                    async ask(op,who){
                      state.asks.push(op)
                      if(op==='cat'||op==='cat_post')return who.url
                      if(op==='snapshot')return {people:[],errors:{},roots:{},registration:'/registry',watch:{},layout:{},
                        journal:'/B/data/content/events.sqlite3',contacts:'/B/data/contact/native-targets.json'}
                      if(op==='layout')return {S901:{x:1,y:2}}
                      if(op==='presence')return {S901:who?'active':'ended_error'}
                      return {}
                    },
                    close(){stops++}
                  }
                  function makeBoard(root,api){
                    apiRef=api
                    return {
                      update(snap){state.updates.push(JSON.parse(JSON.stringify(snap)))},
                      presence(changes){state.presence=changes.S901},
                      focusTarget(target){state.target=target},
                      highlight(value){state.highlights.push(JSON.parse(JSON.stringify(value)))},
                      position(rows){state.positions.push(rows)},
                      error(e){state.errors.push(String(e))},
                      dispose(){state.disposed=true}
                    }
                  }
                  class Plugin{
                    registerView(id,factory){this.factory=factory}
                    registerObsidianProtocolHandler(id,handler){this.protocol=handler}
                    addCommand(){}
                    addRibbonIcon(){}
                  }
                  class Component{
                    addChild(child){return child}
                    removeChild(){}
                  }
                  class ItemView{
                    constructor(leaf){this.app=leaf.app;this.contentEl=leaf.contentEl}
                    registerEvent(){}
                    addChild(child){return child}
                    removeChild(){}
                  }
                  function fakeRequire(name){
                    if(name==='obsidian')return {Plugin,ItemView,Component,MarkdownRenderer:{render:async()=>{}}}
                    if(name==='electron')return {shell:{}}
                    if(name==='fs')return fs
                    if(name==='path')return path
                    const base=name.split('/').pop()
                    if(name==='child_process')return {}
                    if(base==='worker.js'){
                      // Test the real directory subscriptions. Only the Python
                      // process is replaced by the controlled reader above.
                      const module={exports:{}}
                      new Function('require','module','exports',workerScript)(fakeRequire,module,module.exports)
                      function start(script,api){starts++;state.install=api.installation;return worker}
                      start.watch=module.exports.watch
                      return start
                    }
                    if(base==='reading.js')return ()=>{}
                    if(base==='canvas.js')return makeBoard
                    if(base==='cat.js')return ()=>''
                    if(base==='opinion.js')return ()=>{}
                    if(base==='open.js')return ()=>({})
                    if(name==='/vault/.obsidian/plugins/system-board/methods.mjs')return {registeredTools:install=>install}
                    if(name.startsWith(packageRoot)){
                      const key=name.slice(packageRoot.length)
                      if(!(key in assets))throw Error('missing module '+key)
                      const module={exports:{}}
                      new Function('require','module','exports',assets[key])(fakeRequire,module,module.exports)
                      return module.exports
                    }
                    throw Error('unexpected require '+name)
                  }
                  window.process={pid:4242}
                  window.ResizeObserver=class{
                    constructor(cb){this.cb=cb}
                    observe(){window.resizeBoard=this.cb;this.cb()}
                    disconnect(){}
                  }
                  const mod={exports:{}}
                  new Function('require','module','exports',mainScript)(fakeRequire,mod,mod.exports)
                  const PluginClass=mod.exports
                  const plugin=new PluginClass()
                  const app={vault:{adapter:{getBasePath:()=>'/vault'},configDir:'.obsidian'}}
                  plugin.app=app
                  plugin.manifest={dir:'.obsidian/plugins/system-board'}
                  plugin.onload()
                  const contentEl=document.createElement('div')
                  contentEl.style.width='800px';contentEl.style.height='600px'
                  contentEl.createDiv=()=>{const d=document.createElement('div');contentEl.append(d);return d}
                  document.body.append(contentEl)
                  const view=plugin.factory({app,contentEl})
                  const boardLeaf={view},notes=[],active=[]
                  app.workspace={
                    on(name,fn){if(name==='paoe:core')connect=fn},
                    trigger(name,fn){if(name==='paoe:request'&&connect)fn({...core,vault:'/other'})},
                    getLeavesOfType:t=>t==='system-board'?[boardLeaf]:notes,
                    getLeaf:()=>({async openFile(file){this.file=file;notes.push(this)},getViewState(){return {state:{file:this.file.path}}}}),
                    async revealLeaf(){},setActiveLeaf:leaf=>active.push(leaf)
                  }
                  contentEl.hidden=true
                  await view.onOpen()
                  await plugin.protocol({focus:'S901/copy'})
                  const beforeReveal=state.asks.length
                  if(starts!==0)throw Error('wrong vault connected')
                  connect(core)
                  if(starts!==0)throw Error('hidden board started a process')
                  contentEl.hidden=false
                  window.resizeBoard()
                  await sleep(100)
                  const report={}
                  report.localMethods=[apiRef.methods().registeredTools(),state.install]
                  report.focus=[beforeReveal,state.target,active[0]===boardLeaf]
                  app.vault.getAbstractFileByPath=name=>null
                  try{await apiRef.memory()}catch(e){report.missing=e.message}
                  app.vault.getAbstractFileByPath=name=>({path:name,extension:'md'})
                  await apiRef.memory()
                  await apiRef.memory()
                  report.memory=[notes.length,notes[0].file.path,active.at(-1)===notes[0]]
                  report.initialUpdates=state.updates.length
                  report.initialHighlight=state.updates[0]?.highlight
                  report.initialHighlights=state.highlights.length

                  // A directory highlight event reads the file directly, without reloading tasks.
                  highlight=JSON.stringify({nodes:['S902'],note:'目录更新'})
                  emit('highlight.json')
                  await sleep(160)
                  report.asksAfterSignal=[...state.asks]
                  report.signal=state.highlights.at(-1)
                  report.updatesAfterSignal=state.updates.length

                  // Clearing from the canvas callback writes the independent empty file and settles in place.
                  await apiRef.highlightClear()
                  await sleep(180)
                  report.clearedFile=JSON.parse(highlight)
                  report.clearedSignal=state.highlights.at(-1)

                  // A layout directory event still uses the worker and positions the board.
                  emit('layout.json')
                  await sleep(160)
                  report.asksAfterLayout=[...state.asks]
                  report.positions=state.positions.length
                  emit('events.sqlite3-wal','/B/data/content')
                  await sleep(160)
                  report.hostEnd=state.presence
                  hasContactDir=true
                  emit('contact','/B/data')
                  await sleep(160)
                  emit('native-targets.json','/B/data/contact')
                  await sleep(160)
                  report.hostChange=[state.presence,state.updates.length,state.asks.slice(-3)]
                  report.errors=state.errors
                  try{await apiRef.ask('cat','')}catch(e){report.offline=e.message}
                  connect({...core,catUrl:'http://127.0.0.1:19701'})
                  report.endpoint=await apiRef.ask('cat','')
                  connect({...core,catUrl:'http://127.0.0.1:19702'})
                  report.updated=await apiRef.ask('cat_post',{body:'test'})
                  connect(null)
                  report.unloaded=[starts,stops,watchers.every(w=>w.closed)]
                  connect(core)
                  await sleep(30)
                  view.onClose()
                  connect(core)
                  report.closed=[starts,stops]
                  report.closedWatchers=watchers.every(w=>w.closed)
                  contentEl.remove()
                  return report
                }""", assets)
                self.assertEqual(result['initialUpdates'], 1, result)
                self.assertEqual(result['localMethods'], ['/B/install.json']*2)
                self.assertIn('未启用',result['offline'])
                self.assertEqual(result['endpoint'],'http://127.0.0.1:19701')
                self.assertEqual(result['updated'],'http://127.0.0.1:19702')
                self.assertEqual(result['unloaded'],[1,1,True])
                self.assertEqual(result['closed'],[2,2])
                self.assertEqual(result['focus'], [0,'S901/copy',True])
                self.assertEqual(result['memory'], [1,'记忆.md',True])
                self.assertIn('未找到',result['missing'])
                self.assertEqual(result['initialHighlight'], {'nodes': ['S901'], 'note': '初次打开'})
                self.assertEqual(result['initialHighlights'], 1)
                self.assertEqual(result['asksAfterSignal'], ['snapshot', 'presence'])
                self.assertEqual(result['signal'], {'nodes': ['S902'], 'note': '目录更新'})
                self.assertEqual(result['updatesAfterSignal'], 1)
                self.assertEqual(result['clearedFile'], {'nodes': [], 'note': ''})
                self.assertEqual(result['clearedSignal'], {'nodes': [], 'note': ''})
                self.assertEqual(result['asksAfterLayout'], ['snapshot', 'presence', 'layout'])
                self.assertEqual(result['hostEnd'], 'ended_error')
                self.assertEqual(result['hostChange'], ['active', 1, ['presence']*3])
                self.assertEqual(result['positions'], 1)
                self.assertEqual(result['errors'], [])
                self.assertTrue(result['closedWatchers'])
            finally:
                browser.close()


if __name__ == '__main__':
    unittest.main(verbosity=2)
