const {Plugin,ItemView}=require('obsidian')
const fs=require('fs'), path=require('path')
const {shell}=require('electron')
const id='system-board'

function readHighlight(file){
  try{
    return JSON.parse(fs.readFileSync(file,'utf8'))
  }catch(e){
    if(e.code==='ENOENT')return {nodes:[],note:''}
    throw e
  }
}

function writeHighlight(file,value){
  const temp=file+'.'+process.pid+'.'+Date.now()+'.tmp'
  try{
    fs.writeFileSync(temp,JSON.stringify(value),'utf8')
    fs.renameSync(temp,file)
  }catch(e){
    try{fs.unlinkSync(temp)}catch(_){}
    throw e
  }
}

// Watch only while visible. A directory notification names the affected home;
// it is not a request to reload every vault.
function watch(snapshot,dir,refresh,issue){
  const watchers=[],queue=new Set()
  let timer,full=false,geometry=false,signal=false
  function invalidate(who){
    if(who===null) full=true
    else if(who==='geometry') geometry=true
    else if(who==='signal') signal=true
    else queue.add(who)
    if(!timer)timer=setTimeout(()=>{
      timer=null
      const changed=full?null:[...queue]
      const viewOnly=!full&&!queue.size
      const onlyLayout=viewOnly&&geometry,onlyHighlight=viewOnly&&signal
      full=false;geometry=false;signal=false;queue.clear()
      refresh(changed,onlyLayout,onlyHighlight)
    },90)
  }
  function on(folder,fn){
    try{
      const w=fs.watch(folder,{persistent:false},(_,name)=>fn(name))
      w.on('error',e=>issue(e.message))
      watchers.push(w)
    }catch(e){issue(e.message)}
  }
  on(dir,n=>{
    if(n==='layout.json')invalidate('geometry')
    else if(n==='highlight.json')invalidate('signal')
  })
  on(snapshot.registration,n=>{if(!n||n.endsWith('.json'))invalidate(null)})
  for(const root of Object.values(snapshot.roots)){
    if(fs.existsSync(root))on(root,n=>{if(!n||n==='TEAM.md'||n==='Workstations')invalidate(null)})
  }
  for(const [home,file] of Object.entries(snapshot.watch)){
    on(path.dirname(file),n=>{if(!n||n==='TODO.md')invalidate(home)})
  }
  return ()=>{clearTimeout(timer);for(const w of watchers)w.close()}
}

// Use the vault root explicitly. A missing note must not create a second memory.
async function openMemory(app){
  const file=app.vault.getAbstractFileByPath('记忆.md')
  if(file?.extension!=='md')throw Error('未找到 System 根目录下的记忆.md')
  const ws=app.workspace
  let leaf=ws.getLeavesOfType('markdown').find(l=>l.getViewState().state?.file===file.path)
  if(!leaf){
    leaf=ws.getLeaf('tab')
    await leaf.openFile(file)
  }
  await ws.revealLeaf(leaf)
  ws.setActiveLeaf(leaf,{focus:true})
}

class SystemView extends ItemView{
  getViewType(){return id}
  getDisplayText(){return 'System 画板'}
  async onOpen(){
    const vault=this.app.vault.adapter.getBasePath()
    const ws=this.app.workspace
    const message=this.contentEl.createDiv()
    message.textContent='请启用 PAOE 主体并接入当前库。'
    let session,closed=false
    this.focusTarget=target=>{
      if(session)session.focus(target)
      else this.pendingTarget=target
    }
    // Subscribe first. A previously loaded core answers the request synchronously.
    // A CAT change only replaces the endpoint, not an open draft or a reader.
    const connect=api=>{
      if(closed)return
      if(api&&path.resolve(api.vault)!==path.resolve(vault))return
      if(api&&session&&['installation','python','source','data','plugins'].every(k=>session.core[k]===api[k])){
        session.core.catUrl=api.catUrl
        return
      }
      session?.dispose()
      session=null
      message.hidden=!!api
      if(!api)return
      session=this.mountBoard({...api})
      if(this.pendingTarget){
        session.focus(this.pendingTarget)
        this.pendingTarget=null
      }
    }
    this.registerEvent(ws.on('paoe:core',connect))
    this.disposeBoard=()=>{closed=true;session?.dispose();message.remove()}
    ws.trigger('paoe:request',connect)
  }
  mountBoard(core){
    const dir=path.join(core.plugins,id)
    const load=name=>require(path.join(dir,name))
    const start=load('worker.js'),mount=load('canvas.js')
    const container=this.contentEl
    container.style.padding='0'
    const host=container.createDiv()
    host.style.height='100%'
    const root=host.attachShadow({mode:'open'})
    const doc=host.ownerDocument,win=doc.defaultView
    const stateDir=path.join(core.data,'runtime','system-board')
    const highlightFile=path.join(stateDir,'highlight.json')
    const styles=doc.createElement('style')
    styles.textContent=['style.css','card.css'].map(name=>fs.readFileSync(path.join(dir,name),'utf8')).join('\n')
    root.append(styles)
    let current,unwatch,query,epoch=0,ready=false,pendingFocus
    function stop(){
      epoch++
      ready=false
      unwatch?.();unwatch=null
      current?.close();current=null
    }
    function requireCat(){
      if(!core.catUrl)throw Error('当前库的 CAT 未启用，请启用后再试。')
      return core.catUrl
    }
    function ask(op,value){
      if(!current)throw Error('画板已暂停，请返回画板再试。')
      if(op==='cat')value={room:value,url:requireCat()}
      if(op==='cat_post')value={...value,url:requireCat()}
      return current.ask(op,value)
    }
    const board=mount(root,{cat:load('cat.js'),annotate:load('opinion.js'),ask,requireCat,
      // Only the reader returns a checked local file, never take a path from an HTML frame.
      mediaBytes:file=>fs.promises.readFile(file),
      methods:()=>{
        const lib=load('methods.mjs')
        return {methods:kind=>lib.methods(kind,core.installation),
          registeredTools:()=>lib.registeredTools(core.installation)}
      },
      open:load('open.js')(shell),legacy:win.localStorage,memory:()=>openMemory(this.app),
      highlightClear:()=>writeHighlight(highlightFile,{nodes:[],note:''}),
      refresh:()=>refresh(null)})
    function report(e){board.error(e.message||String(e))}
    // A link may reveal a hidden tab before its first snapshot or resize.
    // Consume the latest request once, so future file events never move the user.
    const focus=target=>{pendingFocus=target;flushFocus()}
    function flushFocus(){
      if(!pendingFocus||!ready||doc.hidden||!host.clientWidth||!host.clientHeight)return
      const target=pendingFocus
      pendingFocus=null
      try{board.focusTarget(target)}catch(e){report(e)}
    }
    async function refresh(changed,onlyLayout=false,onlyHighlight=false){
      const session=epoch
      if(!current)return
      try{
        if(onlyLayout){
          const rows=await current.ask('layout')
          if(session!==epoch)return
          board.position(rows)
          if(onlyHighlight)board.highlight(readHighlight(highlightFile))
          return
        }
        if(onlyHighlight){
          board.highlight(readHighlight(highlightFile))
          return
        }
        const snap=await current.ask('snapshot',changed)
        if(session!==epoch)return
        snap.highlight=readHighlight(highlightFile)
        board.update(snap)
        ready=true
        flushFocus()
        if(changed===null){
          unwatch?.()
          unwatch=watch(snap,stateDir,refresh,report)
          // Reconcile files touched while attaching the initial watchers.
          board.highlight(readHighlight(highlightFile))
          const recent=Object.entries(snap.watch).filter(([,file])=>{
            try{return fs.statSync(file).mtimeMs>=query}catch(e){return e.code==='ENOENT'}
          }).map(([who])=>who)
          if(recent.length)refresh(recent)
        }
      }catch(e){if(session===epoch)report(e)}
    }
    function visible(){
      const show=!doc.hidden&&host.clientWidth>0&&host.clientHeight>0
      if(show===Boolean(current)){
        if(show)flushFocus()
        return
      }
      if(!show){stop();return}
      current=start(path.join(dir,'reader.py'),core)
      query=Date.now()
      refresh(null)
    }
    const resize=new win.ResizeObserver(visible)
    resize.observe(host)
    doc.addEventListener('visibilitychange',visible)
    visible()
    return {core,focus,dispose(){
      resize.disconnect()
      doc.removeEventListener('visibilitychange',visible)
      stop();board.dispose();host.remove()
    }}
  }
  async onClose(){this.disposeBoard?.()}
}
module.exports=class SystemBoard extends Plugin{
  onload(){
    this.registerView(id,leaf=>new SystemView(leaf))
    const show=async target=>{
      const ws=this.app.workspace
      let leaf=ws.getLeavesOfType(id)[0]
      if(!leaf){
        leaf=ws.getLeaf('tab')
        await leaf.setViewState({type:id,active:true})
      }
      await ws.revealLeaf(leaf)
      ws.setActiveLeaf(leaf,{focus:true})
      if(target)leaf.view.focusTarget(target)
    }
    this.registerObsidianProtocolHandler(id,params=>show(params.focus))
    this.addCommand({id:'open-system-board',name:'打开 System 画板',callback:()=>show()})
    this.addRibbonIcon('workflow','System 画板',()=>show())
  }
}
