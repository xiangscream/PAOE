'use strict'
const fs=require('fs'), path=require('path')
const id='system-board'
module.exports = function obsidianHost({ItemView, Component, MarkdownRenderer}, shell) {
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
    // The board keeps static text and its own link handlers. Do not keep
    // the renderer or its event subscriptions alive when the user moves on.
    const renderMarkdown=async(markdown,target)=>{
      const part=this.addChild(new Component())
      try{await MarkdownRenderer.render(this.app,markdown,target,'',part)}
      finally{this.removeChild(part)}
    }
    const setting='paoe.skin.'+core.installation
    const asset=file=>fs.readFileSync(path.join(dir,file),'utf8')
    const skins=()=>{
      const names=fs.readdirSync(path.join(dir,'skins'),{withFileTypes:true})
        .filter(f=>f.isDirectory()&&/^[a-z0-9][a-z0-9-]*$/.test(f.name))
        .map(f=>f.name)
      const catalog=names.map(name=>{
        const skin=JSON.parse(asset('skins/'+name+'/skin.json'))
        if(skin.id!==name)throw Error('皮肤标识与目录不符 · '+name)
        return skin
      })
      return {active:win.localStorage.getItem(setting)||'swiss-light',skins:catalog}
    }
    const texture=file=>{
      const type={svg:'svg+xml',jpg:'jpeg'}[path.extname(file).slice(1)]||path.extname(file).slice(1)
      return 'data:image/'+type+';base64,'+fs.readFileSync(path.join(dir,file)).toString('base64')
    }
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
    const app=load('host/adapter.js')(root,{
      asset,skins,texture,rememberSkin:id=>win.localStorage.setItem(setting,id),
      ask,requireCat,renderMarkdown,
      // Only the reader returns a checked local file, never take a path from an HTML frame.
      mediaBytes:file=>fs.promises.readFile(file),
      methods:()=>{
        const lib=load('methods.mjs')
        return {methods:kind=>lib.methods(kind,core.installation),
          registeredTools:()=>lib.registeredTools(core.installation)}
      },
      open:load('open.js')(shell),drafts:win.localStorage,memory:()=>openMemory(this.app),
      highlightClear:()=>writeHighlight(highlightFile,{nodes:[],note:''}),
      refresh:()=>refresh(null)
    },{
      mount,paths:load('host/paths.js'),dock:load('host/dock.js'),pixelCat:load('host/pixels.js'),keyboard:load('host/bongo.js'),cat:load('cat.js'),opinion:load('opinion.js'),read:load('reading.js'),
      workspace:load('desktop/workspace.js'),list:load('desktop/list-view.js'),rooms:load('desktop/rooms.js'),
      review:load('desktop/review.js'),icons:load('desktop/icons.js')
    })
    const {board}=app
    let styled=false,disposed=false
    app.ready.then(()=>{styled=true;if(!disposed)visible()}).catch(report)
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
    async function updatePresence(rebind){
      const session=epoch
      if(!current)return
      try{
        // The same reader serializes note and host events. A disposed view
        // cannot apply its last result to the next one.
        const changes=await current.ask('presence',rebind)
        if(session===epoch&&Object.keys(changes).length)board.presence(changes)
      }catch(e){if(session===epoch)report(e)}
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
        board.update(snap,changed)
        ready=true
        flushFocus()
        if(changed===null){
          unwatch?.()
          unwatch=start.watch(snap,stateDir,refresh,updatePresence,report)
          updatePresence(true)
          // Reconcile files touched while attaching the initial watchers.
          board.highlight(readHighlight(highlightFile))
          function touched(file,missing){
            try{return fs.statSync(file).mtimeMs>=query}
            catch(e){if(e.code==='ENOENT')return missing;throw e}
          }
          const recent=Object.entries(snap.watch).filter(([who,file])=>
            touched(file,true)||(snap.activityFiles?.[who]||[]).some(f=>touched(f,false))
          ).map(([who])=>who)
          if(recent.length)refresh(recent)
        }
      }catch(e){if(session===epoch)report(e)}
    }
    function visible(){
      const show=styled&&!doc.hidden&&host.clientWidth>0&&host.clientHeight>0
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
      disposed=true;stop();app.dispose();host.remove()
    }}
  }
  async onClose(){this.disposeBoard?.()}
}
return SystemView
}
