const fs=require('fs'), path=require('path')
const {spawn}=require('child_process')

// One pipe per visible view. IDs let panel, graph and presence reads overlap.
// Only explicit submissions invoke mail or feedback. Never replay a failed request.
module.exports=function openReader(script,core){
 // Only the child gets this installation. Other vault windows share the host.
 const child=spawn(core.python,['-B','-X','utf8',script,'--serve'],{
   windowsHide:true,env:{...process.env,PAOS_INSTALLATION_FILE:core.installation}
 })
 const pending=new Map()
 let seq=0,buffer='',diagnostic='',ended
 function close(reason=Error('画板读取已停止')){
  if(ended)return
  ended=reason
  child.stdin.end()
  for(const job of pending.values())job.reject(reason)
  pending.clear()
 }
 child.on('error',close)
 child.stdin.on('error',close)
 child.stderr.on('data',s=>{diagnostic+=s})
 child.on('close',()=>close(Error(diagnostic.trim().split('\n').at(-1)||'读取程序已退出')))
 child.stdout.setEncoding('utf8')
 child.stdout.on('data',chunk=>{
  buffer+=chunk
  const messages=buffer.split('\n')
  buffer=messages.pop()
  for(const line of messages){
   let reply
   try{reply=JSON.parse(line)}catch(e){close(e);return}
   const job=pending.get(reply.id)
   if(!job)continue
   pending.delete(reply.id)
   if(reply.error!==undefined)job.reject(Error(reply.error))
   else job.resolve(reply.value)
  }
 })
 function ask(op,who){
  if(ended)return Promise.reject(ended)
  return new Promise((resolve,reject)=>{
   const id=++seq
   pending.set(id,{resolve,reject})
   child.stdin.write(JSON.stringify({id,op,who})+'\n')
  })
 }
 return {ask,close}
}

// Watch only while visible. A directory notification names the affected home;
// it is not a request to reload every vault.
module.exports.watch=function watch(snapshot,dir,refresh,updatePresence,issue){
  const watchers=[],queue=new Set()
  let timer,full=false,geometry=false,signal=false,presence=false,contacts=false
  function invalidate(who){
    if(who===null) full=true
    else if(who==='geometry') geometry=true
    else if(who==='signal') signal=true
    else if(who==='presence') presence=true
    else if(who==='contacts') contacts=true
    else queue.add(who)
    if(!timer)timer=setTimeout(()=>{
      timer=null
      const viewOnly=!full&&!queue.size
      if(!viewOnly||geometry||signal)refresh(full?null:[...queue],viewOnly&&geometry,viewOnly&&signal)
      if(!full&&(contacts||presence))updatePresence(contacts)
      full=geometry=signal=presence=contacts=false
      queue.clear()
    },90)
  }
  function on(folder,fn){
    try{
      const w=fs.watch(folder,{persistent:false},(_,name)=>fn(name))
      w.on('error',e=>issue(e.message))
      watchers.push(w)
      return w
    }catch(e){issue(e.message)}
  }
  on(dir,n=>{
    if(n==='layout.json')invalidate('geometry')
    else if(n==='highlight.json')invalidate('signal')
  })
  // The host can start or finish a turn without touching a note. A fresh vault
  // may not have a contact or event directory yet. Watch its parent until then.
  const stores=new Map()
  function observeStore(file,changed){
    const folder=path.dirname(file)
    if(!stores.has(folder))stores.set(folder,new Map())
    stores.get(folder).set(path.basename(file),changed)
  }
  observeStore(snapshot.journal,'presence')
  observeStore(snapshot.journal+'-wal','presence')
  observeStore(snapshot.contacts,snapshot.activityFiles?null:'contacts')
  for(const [home,files] of Object.entries(snapshot.activityFiles||{})){
    for(const file of files)observeStore(file,home)
  }
  // First input may create runtime, the adapter directory and a Home at once.
  // Walk down from the nearest existing parent. Never poll a missing file.
  function follow(folder,files){
    let ready=folder
    while(!fs.existsSync(ready)){
      const parent=path.dirname(ready)
      if(parent===ready){issue('无法订阅目录 '+folder);return}
      ready=parent
    }
    if(ready===folder){
      on(folder,n=>{
        if(!n)files.forEach(invalidate)
        else if(files.has(n))invalidate(files.get(n))
      })
      return
    }
    const child=path.relative(ready,folder).split(path.sep)[0]
    const attach=name=>{
      if(!parent||(name&&name!==child)||!fs.existsSync(path.join(ready,child)))return
      parent.close()
      parent=null
      follow(folder,files)
      files.forEach(invalidate)
    }
    let parent=on(ready,attach)
    attach() // Creation between existsSync and watch must not lose the first input.
  }
  for(const [folder,files] of stores)follow(folder,files)
  on(snapshot.registration,n=>{if(!n||n.endsWith('.json'))invalidate(null)})
  for(const root of Object.values(snapshot.roots)){
    if(fs.existsSync(root))on(root,n=>{if(!n||n==='TEAM.md'||n==='Workstations')invalidate(null)})
  }
  for(const [home,file] of Object.entries(snapshot.watch)){
    on(path.dirname(file),n=>{if(!n||n==='TODO.md')invalidate(home)})
  }
  return ()=>{clearTimeout(timer);for(const w of watchers)w.close()}
}
