import {Plugin,ItemView,Notice,Component,MarkdownRenderer} from 'obsidian'
import {execFile} from 'child_process'
import path from 'path'
import fs from 'fs'
import {fileURLToPath} from 'url'
import {shell} from 'electron'
import {createShadowHost} from 'workspace-host'
import {listen} from './live'
import {source} from './display-source'
import {mount,css} from './board'
import {openReader} from './worker'
import {project} from './project'
const id='paoe-board-readonly'
const title='项目画板'
function invoke(args,request){
 return new Promise((resolve,reject)=>{
  const proc=execFile('python',['-B','-X','utf8',...args],{windowsHide:true,encoding:'utf8',maxBuffer:4*1024*1024},(err,out,stderr)=>{
   if(err&&!out.trim())return reject(Error(stderr.trim().split('\n').at(-1)||err.message))
   try{
    const reply=JSON.parse(out)
    if(reply.id&&reply.id!==request.id)throw Error('返回的操作号与请求不符')
    if(err&&reply.ok)throw err
    resolve(reply)
   }catch(e){reject(e)}
  })
  proc.stdin.on('error',reject)
  proc.stdin.end(JSON.stringify(request),'utf8')
 })
}
// Resolve the actual registration before constructing any per-project UI or state.
function identify(folder,vault){
 return new Promise((resolve,reject)=>{
  execFile('python',['-B','-X','utf8',path.join(folder,'read.py'),vault],
   {windowsHide:true,encoding:'utf8'},(err,stdout,stderr)=>{
    if(err)return reject(Error(stderr.trim().split('\n').at(-1)||err.message))
    try{resolve(JSON.parse(stdout))}catch(e){reject(e)}
   })
 })
}
class ReadView extends ItemView{
 constructor(leaf,plugin){super(leaf);this.plugin=plugin}
 getViewType(){return id}
 getDisplayText(){return title}
 getIcon(){return 'workflow'}
 async onOpen(){
  const projectDir=this.app.vault.adapter.getBasePath()
  const folder=path.join(projectDir,this.plugin.manifest.dir)
  const reader=path.join(folder,'read.py')
  let scope,settings
  try{
   scope=await identify(folder,projectDir)
   settings=await this.plugin.loadData()||{}
   if(fs.realpathSync(projectDir)!==scope.root)throw Error('登记路径不匹配')
  }catch(e){this.contentEl.textContent='无法打开项目画板 · '+e.message;return}
  if(this.closed)return
  const action=[path.join(folder,'action.py'),scope.root,scope.project]
  function verified(uri){
   if(!uri)return ''
   const url=new URL(uri)
   if(url.protocol==='https:'&&!url.username&&!url.password)return uri
   const file=fileURLToPath(url)
   const rel=path.relative(path.join(scope.root,'Works'),file)
   if(rel.startsWith('..')||path.isAbsolute(rel)||fs.realpathSync(file)!==file||
      !/\.(md|html?|png|jpe?g|webp|pdf|txt)$/i.test(file))throw Error('原件超出当前项目范围')
   return uri
  }
  this.host=createShadowHost(this.contentEl,css)
  const root=this.host.root
  const problem=message=>new Notice(message,6500)
  let worker
  function start(){worker=openReader(reader,scope)}
  function stop(){worker?.close();worker=null}
  const documentHost={
   problem,project:scope.project,root:scope.root,
   displays:source(scope,folder,settings.publications||'',dir=>worker.ask('offers',dir),uri=>openDocument(verified(uri))),
   member:who=>worker.ask('member',who),
   async text(file){
    const target=app.vault.getFileByPath(file)
    if(!target)throw Error('本库未找到 '+file)
    return app.vault.read(target)
   },
   render(element,body,file){
    const owner=new Component()
    owner.load()
    MarkdownRenderer.render(app,body,element,file,owner).catch(e=>{element.textContent=e.message})
    return ()=>owner.unload()
   },
   async open(file,line,anchor){
    const target=app.vault.getFileByPath(file)
    if(!target)throw Error('本库未找到 '+file)
    if(anchor)return app.workspace.openLinkText(file+'#'+anchor,'', 'tab')
    const leaf=app.workspace.getLeaf('tab')
    await leaf.openFile(target,line?{state:{mode:'source'},eState:{line:line-1}}:undefined)
    await app.workspace.revealLeaf(leaf)
   }
  }
  const app=this.app
  const receipts=new Set()
  const call=async request=>{
   const reply=await invoke(action,request)
   receipts.clear()
   for(const d of reply.deliveries){
    if(d.artifact)receipts.add(verified(d.artifact))
   }
   return reply
  }
  let approvedLinks=new Set()
  const read=async()=>{
   const input=await worker.ask('board')
   const allowed=new Set()
   const view=project(input,uri=>{
    const u=verified(uri)
    if(u)allowed.add(u)
    return u
   },scope.project)
   return {...view,presence:input.presence,approve:()=>{approvedLinks=allowed}}
  }
  async function openDocument(uri){
   const url=new URL(uri)
   if(url.protocol==='https:')return shell.openExternal(uri)
   const file=fileURLToPath(url)
   const relative=path.relative(scope.root,file).replace(/\\/g,'/')
   if(/\.md$/i.test(file))return documentHost.open(relative,null,decodeURIComponent(url.hash.slice(1)))
   if(/\.html?$/i.test(file)&&url.hash)return shell.openExternal(uri)
   const problem=await shell.openPath(file)
   if(problem)throw Error(problem)
  }
  const open=async e=>{
   const a=e.target.closest('a')
   if(!a||a.closest('.pages,.turn-body'))return
   e.preventDefault()
   try{
    const uri=a.getAttribute('href')
    if(!approvedLinks.has(uri)&&!receipts.has(uri))throw Error('原件不在当前读取范围')
    await openDocument(verified(uri))
   }catch(err){new Notice('打开失败 · '+err.message)}
  }
  root.addEventListener('click',open)
  const subscribe=notify=>{
   const detach=listen({app,root,start,stop,project:projectDir,
    intent:scope.rooter,displays:documentHost.displays,notify,problem})
   return ()=>{
    detach()
    root.removeEventListener('click',open)
   }
  }
  this.stop=mount(root,read,open,call,subscribe,documentHost)
 }
 async onClose(){this.closed=true;this.stop?.();this.host?.dispose()}
}
export default class ProjectBoard extends Plugin{
 onload(){
  this.registerView(id,leaf=>new ReadView(leaf,this))
  const show=async()=>{
   const ws=this.app.workspace
   let leaf=ws.getLeavesOfType(id)[0]
   if(!leaf){
    leaf=ws.getLeaf('tab')
    await leaf.setViewState({type:id,active:true})
   }
   await ws.revealLeaf(leaf)
  }
  this.addCommand({id:'open-project-board',name:'打开项目画板',callback:show})
  this.addRibbonIcon('workflow',title,show)
 }
}