// Verify the same files the launcher packages. No npm install is required.
const test = require('node:test')
const assert = require('node:assert/strict')
const fs = require('node:fs')
const path = require('node:path')
const root=path.resolve(__dirname,'../../Core/obsidian/system-board')
const board=process.env.BOARD_PLUGIN||root
const read=file=>fs.readFileSync(path.join(board,file),'utf8')
const runtime=fs.readFileSync(path.join(root,'runtime.txt'),'utf8').trim().split(/\r?\n/)
const styles=['styles/layout.css','styles/components.css']
const ids=fs.readdirSync(path.join(board,'skins'),{withFileTypes:true}).filter(d=>d.isDirectory()).map(d=>d.name)
test('plugin opens only supported targets through the requested shell action',async()=>{
  const calls=[]
  const open=require(path.join(board,'open.js'))({
    showItemInFolder:p=>calls.push(p),openExternal:url=>calls.push(url)
  })
  const doc={path:'/draft.HTM',url:'file:///draft.HTM#top'}
  await open(doc,{mode:'folder'})
  await open(doc,{mode:'browser'})
  await open({url:'https://example.org/'},{mode:'browser'})
  await assert.rejects(open({path:'/a.md',url:'file:///a.md'},{mode:'browser'}))
  await assert.rejects(open({url:'https://example.org/'},{mode:'folder'}))
  assert.deepEqual(calls,[doc.path,doc.url,'https://example.org/'])
})
test('both shells ship from one manifest',()=>{
  assert.equal(runtime.length,new Set(runtime).size)
  for(const file of runtime) assert.ok(fs.statSync(path.join(board,file)).size,file)
  assert.ok(!runtime.includes('card.css')&&!runtime.includes('style.css'))
  for(const [,file] of read('desktop/index.html').matchAll(/(?:src|href)="\/([^"]+)"/g)) assert.ok(runtime.includes(file),file)
  for(const [,file] of read('host/obsidian.js').matchAll(/load\('([^']+)'\)/g)) assert.ok(runtime.includes(file),file)
  for(const file of runtime.filter(s=>s.endsWith('.js'))) new Function(read(file))
})
test('geometry and semantic components contain no paint constants',()=>{
  for(const file of styles) {
    const css=read(file)
    assert.doesNotMatch(css,/#(?:[\da-f]{3,8})\b|\b(?:rgba?|hsla?|oklch|color)\(|\b(?:black|white(?!-space)|red|green|blue|gray|grey)\b/i)
    for (const [,name] of css.matchAll(/var\((--[\w-]+)/g)) assert.match(name,/^--(?:paoe-|rail-size$|review-size$)/)
  }
  assert.doesNotMatch(read(styles[0]),/background|font-family|box-shadow|border-radius|text-shadow/i)
  for(const file of runtime.filter(n=>n.endsWith('.js') && !n.startsWith('host/'))) {
    for(const id of ids) assert.ok(!read(file).includes(id),'skin-specific branch in '+file)
  }
})
test('all 100 staff portraits are distinct, local, and in the bundle',()=>{
  const pictures=runtime.filter(n=>n.startsWith('host/portraits/'))
  assert.equal(pictures.length,100)
  const buffers=Array.from({length:100},(_,i)=>{
    const name='host/portraits/CAT-'+String(i+1).padStart(3,'0')+'.webp'
    assert.ok(pictures.includes(name))
    const bytes=fs.readFileSync(path.join(board,name))
    assert.equal(bytes.toString('ascii',8,12),'WEBP')
    return bytes
  })
  assert.equal(new Set(buffers.map(b=>b.toString('base64'))).size,100)
  assert.ok(buffers.reduce((total,b)=>total+b.length,0)<=1500000)
})
test('stacked works share a spine and only the chosen branch is incident',()=>{
  const paths=require(path.join(board,'host/paths.js'))
  const box=(id,top)=>({id,top,bottom:top+80,left:0,right:400,pin:top+40})
  const items=[box('S001',0),box('work:A',120),box('work:B',240),box('work:C',360)]
  const lines=paths(items,items.slice(1).map(w=>['S001',w.id,false]))
  assert.equal(lines.filter(l=>l.start).length,1)
  assert.equal(lines.filter(l=>l.end).length,3)
  const mid=lines.filter(l=>l.targets.includes('work:B'))
  assert.equal(mid.length,3)
  assert.deepEqual(mid.filter(l=>l.end).map(l=>l.points.at(-1)),[[0,280]])
  assert.ok(!mid.flatMap(l=>l.points).some(([x,y])=>y>280))
})
test('two authors sharing a column have separate spines even if works are slightly off centre',()=>{
  const paths=require(path.join(board,'host/paths.js'))
  const box=(id,left,top)=>({id,left,right:left+400,top,bottom:top+100,pin:top+50})
  const items=[box('A',0,0),box('B',0,170),box('work:1',6,313),box('work:2',-13,454)]
  const links=['A','B'].flatMap(a=>['work:1','work:2'].map(w=>[a,w]))
  const lines=paths(items,links)
  const rails=lines.filter(l=>l.start).map(l=>l.points.at(-1)[0])
  assert.equal(rails.length,2)
  assert.ok(Math.min(...rails)<-13&&Math.max(...rails)>406)
  for(const id of ['work:1','work:2']){
    const ends=lines.filter(l=>l.end&&l.targets.includes(id)).map(l=>l.points.at(-1)[0])
    assert.equal(new Set(ends).size,2)
  }
})
test('parallel member tracks turn outside blocked cards, independent of distance',()=>{
  const paths=require(path.join(board,'host/paths.js'))
  const box=(id,left,top)=>({id,left,right:left+400,top,bottom:top+214,pin:top+107})
  const boxes=[box('A',0,0),box('B',475,0),box('C',950,0),box('D',1425,0),box('E',100000,0)]
  const before=JSON.stringify(boxes)
  const lines=paths(boxes,[['A','C'],['A','D',true],['A','E'],['A','A'],['A','missing']])
  assert.equal(lines.length,3)
  assert.equal(JSON.stringify(boxes),before)
  assert.equal(lines.filter(l=>l.dashed).length,1)
  const tracks=new Set()
  for(const {points,d} of lines){
    assert.ok(d.includes(' Q'))
    for(let i=1;i<points.length;i++){
      const [x,y]=points[i-1],[u,v]=points[i]
      assert.ok(x===u||y===v)
      if(x<475&&u>875){
        assert.ok(y<0||y>214)
        tracks.add(y)
      }
    }
  }
  assert.equal(tracks.size,3)
})
test('eight complete skins with actual texture files',()=>{
  for(const id of ['swiss-light','film-negative','vfd-console','slate-dark','warm-paper','pixel-studio','glass-aurora','terminal-amber'])assert.ok(ids.includes(id),id)
  const dynamic=['canvas-image','card-image','panel-image','node-border-image','status-image',
    'lit','phase','face-0','face-1','face-2','agent-width','work-width']
  for(const id of ids){
    const dir='skins/'+id+'/'
    const data=JSON.parse(read(dir+'skin.json'))
    assert.equal(data.schema,'paoe-skin/v1')
    assert.equal(data.id,id)
    const tokens=read(dir+data.tokens)
    assert.match(tokens,/^:host\s*\{/)
    assert.doesNotMatch(tokens,/@import|url\(/)
    const declared=new Set([...tokens.matchAll(/--paoe-([\w-]+)\s*:/g)].map(m=>m[1]).concat(dynamic))
    const allRules=styles.map(read).join('\n')
    const rules=data.card==='instrument'?allRules:allRules.replace(/:host\(\[data-card=instrument\]\)[^{}]+\{[^{}]*\}/g,'')
    for (const [,name] of (rules+tokens).matchAll(/var\(--paoe-([\w-]+)/g)) {
      assert.ok(declared.has(name),name)
    }
    assert.ok(data.wires.agentWidth>data.wires.workWidth)
    assert.equal(data.avatars.strategy,'staff-catalog')
    assert.deepEqual(data.avatars.variants,[])
    const samples=data.avatars.samples||[]
    if(data.card==='instrument'){
      assert.equal(data.order,3)
      for(let i=1;i<=100;i++)assert.ok(declared.has('emitter-'+i))
    }else assert.equal(new Set(samples).size,3)
    for(const file of [...samples,...Object.values(data.surfaces)].filter(Boolean)){
      assert.ok(runtime.includes(dir+file),file)
      assert.doesNotMatch(read(dir+file),/<script|(?:href|onload)=/i)
    }
  }
})
test('new views are optional and use only the selected skin palette',()=>{
  const shell=runtime.filter(name=>name.endsWith('.js')).map(read).join('\n')
  assert.doesNotMatch(shell,/paoe-(?:intake|rsi|guapi-corner)|瓜皮|小红书|收藏与路由|方法与演进/)
  const addons=process.env.DESKTOP_PLUGINS||path.resolve(__dirname,'../../plugins')
  for(const [name,entry] of [['paoe-intake','panel'],['paoe-rsi','panel'],['paoe-guapi-corner','widget']]){
    const sheet=fs.readFileSync(path.join(addons,name,entry+'.css'),'utf8')
    assert.doesNotMatch(sheet,/#(?:[\da-f]{3,8})\b|\b(?:rgba?|hsla?|oklch|color)\(/i)
    for(const [,token] of sheet.matchAll(/var\((--[\w-]+)/g))assert.match(token,/^--paoe-/)
  }
})
test('desktop scripts have no Node, remote import, or code evaluation dependency',()=>{
  for(const [,name] of read('desktop/index.html').matchAll(/<script defer src="\/([^"]+)"/g)) {
    const source=read(name)
    // Only a local, server-declared frontend module can be imported.
    const body=name==='desktop/plugin-host.js'?source.replace("import('/plugins/'+id+'/'+frontend)",''):source
    assert.doesNotMatch(body,/\brequire\(|\beval\(|new Function\b|import\s*\(/)
  }
  assert.doesNotMatch(read('host/markdown-lite.js'),/\.innerHTML\s*=|insertAdjacentHTML|\.src\s*=/)
})

test('each numbered seat has a distinct pixel cat at every native size',()=>{
  const draw=require(path.join(board,'host/pixels.js'))
  for(const [detail,size] of [['card','40 48'],['head','24 24'],['tiny','16 16']]){
    const seen=new Set()
    for(let i=1;i<=999;i++){
      const svg=draw(i,detail)
      assert.ok(svg.includes('viewBox="0 0 '+size+'"'))
      assert.equal(svg.includes('bongo-desk'),detail==='card')
      seen.add(svg)
    }
    assert.equal(seen.size,999,detail)
  }
})
