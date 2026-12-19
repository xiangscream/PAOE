// Minimal local desktop harness. No Obsidian files, real messaging or editing.
window.module={exports:{}}
const host=window.host={events:new Map(),calls:[],errors:[],watchers:[],files:[],base:window.base}
function events(){return {on(k,fn){host.events.set(k,fn);return k},offref(k){host.events.delete(k)}}}
const vault={adapter:{getBasePath(){return host.base}},...events()}
const workspace={...events(),getLeavesOfType(){return host.view?[host.leaf]:[]},getLeaf(kind){
 if(kind!=='tab')throw Error('would reuse current document')
 return host.leaf={async openFile(f){host.files.push(f)},async setViewState({type}){workspace.activeLeaf=host.leaf;host.view=host.factory(host.leaf);await host.view.onOpen()}}
},revealLeaf(){}}
vault.getFileByPath=f=>f; vault.read=f=>window.readNote(f); const app={vault,workspace};host.workspace=workspace
const obsidian={
 Component:class{load(){} unload(){}},
 MarkdownRenderer:{async render(app,body,element,path){element.textContent=body; element.style.whiteSpace='pre-wrap'}},
 Plugin:class{
  app=app; manifest={dir:'.obsidian/plugins/paoe-board-readonly'};async loadData(){return {publications:'Works/show'}}
  registerView(k,make){host.factory=make}
  addCommand(c){host.command=c}
  addRibbonIcon(){}
 },
 ItemView:class{app=app;constructor(leaf){this.leaf=leaf;this.contentEl=document.querySelector('main')}},
 Modal:class{constructor(){this.titleEl=document.createElement('h2');this.contentEl=document.createElement('div')}
  open(){this.onOpen();host.files.push(this.titleEl.textContent)}},
 Notice:class{constructor(s){host.errors.push(s)}}
}
const modules={
 obsidian,os:{homedir:()=> window.fakeHome},http:{request(){return {on(){},end(){},destroy(){}}}},https:{},
 fs:{readdirSync:()=>[],realpathSync:s=>s,statSync:()=>({mtimeMs:window.reviewTime}),existsSync(){return true},readFileSync(file){return file.endsWith('installation.json')?window.installation:'Read '+file},watch(_,opts,fn){host.watchers.push(fn);return{on(){},close(){host.watchers.splice(host.watchers.indexOf(fn),1)}}}},
 electron:{shell:{async openExternal(url){host.files.push(url)},async openPath(f){host.files.push(f);return ''}}},
 path:{resolve:s=>s,dirname:s=>s.slice(0,s.lastIndexOf('/')),basename:s=>s.split('/').pop(),join:(...s)=>s.join('/'),
 relative:(base,s)=>s.startsWith(base+'/')?s.slice(base.length+1):'../'+s,isAbsolute:s=>s.includes(':/')},
 url:{pathToFileURL(s){return new URL('file:///'+s)},fileURLToPath(s){return decodeURIComponent(new URL(s).pathname.slice(1))}},
 child_process:{
  execFile(_,args,options,done){
   if(args.at(-1)==='get'||args[3].endsWith('read.py')){
    window.once(args.slice(3)).then(s=>done(null,s,''),e=>done(e,'',e.message))
    return {kill(){}}
   }
   throw Error('Unexpected write')
  },
  spawn(_,args){
   if(!args.includes('--serve'))throw Error('Unexpected process')
   let data
   const noop={on(){}}
   host.starts=(host.starts||0)+1
   return {on(){},stderr:noop,stdout:{setEncoding(){},on(k,f){data=f}},
    stdin:{on(){},end(){host.ends=(host.ends||0)+1},write(line){
     host.calls.push(JSON.parse(line).op)
     window.pipe(line).then(data)
    }}}
  }
 }
}
window.require=k=>{if(!modules[k])throw Error('Unexpected module '+k);return modules[k]}
