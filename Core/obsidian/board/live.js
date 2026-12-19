// A visible split keeps updating even when another leaf has keyboard focus.
import fs from 'fs'
import path from 'path'

// Keep independent invalidations. A TODO burst cannot delay a changed publication.
export function listen({app,root,project,start,stop,intent,displays,notify,problem}){
 const doc=root.ownerDocument,win=doc.defaultView,off=[],timers=new Map()
 let shown=false
 function change(kind){
  if(!shown)return
  notify.invalidate(kind)
  if(timers.has(kind))return
  timers.set(kind,win.setTimeout(()=>{
   timers.delete(kind)
   if(shown)notify(kind)
  },65))
 }
 // The first load and every resume share this single transition. A mounted
 // background leaf can have a client rect even when one dimension is zero.
 function visible(){
  const next=!doc.hidden&&root.clientWidth>0&&root.clientHeight>0
  if(next===shown)return
  shown=next
  if(!shown){
   notify.pause()
   stop()
   timers.forEach(id=>win.clearTimeout(id));timers.clear()
   return
  }
  start()
  notify()
  notify.document()
 }
 function fileChanged(file){
  if(!file||!shown)return
  notify.document(file)
  if(file==='INDEX.md'||file==='TEAM.md'||/^Workstations\/[^/]+\/TODO\.md$/.test(file))change('team')
  if(displays.relevant(file))change('offers')
 }
 for(const name of ['modify','create','delete','rename']){
  const ref=app.vault.on(name,(file,old)=>{fileChanged(file.path);fileChanged(old)})
  off.push(()=>app.vault.offref(ref))
 }
 // Obsidian does not index all JSON writes or external TODOs.
 function watch(dir,accept){
  const fail=()=>problem('无法监听 '+path.basename(dir)+'，请手动刷新')
  try{
   const watcher=fs.watch(dir,{persistent:false},(_,name)=>accept(name))
   watcher.on('error',fail)
   off.push(()=>watcher.close())
  }catch(e){fail()}
 }
 if(intent&&fs.existsSync(intent))watch(intent,name=>{
  if(!name||name==='TODO.md'){change('team');change('offers')}
 })
 if(displays.directory)for(const folder of ['pieces','published']){
  if(!fs.existsSync(path.join(project,displays.directory,folder)))continue
  watch(path.join(project,displays.directory,folder),name=>{
   if(!name||name.endsWith('.json'))change('offers')
  })
 }
 const observer=new win.ResizeObserver(()=>visible())
 observer.observe(root)
 const ref=app.workspace.on('active-leaf-change',visible)
 doc.addEventListener('visibilitychange',visible)
 visible()
 return ()=>{
  shown=false
  stop()
  timers.forEach(id=>win.clearTimeout(id))
  doc.removeEventListener('visibilitychange',visible)
  observer.disconnect()
  app.workspace.offref(ref)
  off.forEach(fn=>fn())
 }
}
