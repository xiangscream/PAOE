import fs from 'fs'
import {spawn} from 'child_process'
import path from 'path'
import {pathToFileURL} from 'url'
import {execFile} from 'child_process'
const types={png:'png',jpg:'jpeg',jpeg:'jpeg',webp:'webp'}
export function source(scope,folder,directory,readOffers,openDocument){
 const root=scope.root
 if(directory&&(!/^Works\//.test(directory)||directory.split('/').some(part=>!part||part.startsWith('.')||/[\\:]/.test(part))
    ||fs.realpathSync(path.join(root,directory))!==path.join(root,directory)))throw Error('展示目录不属于当前库')
 const reader=[path.join(folder,'review.py'),root,scope.project,directory]
 let assets=new Map()
 function relevant(p){
  const home=/^Workstations\/([^/]+)\/TODO\.md$/.exec(p)
  if(home)return !!directory
  return assets.has(p)||(['published','pieces'].some(folder=>p?.startsWith(directory+'/'+folder+'/'))&&p.endsWith('.json'))
 }
 function locate(ref){
  const [file,anchor,...extra]=ref.split('#')
  if(extra.length||!file.startsWith('Works/')||/[\\:?]/.test(file)||file.split('/').some(s=>!s||s==='..'||s==='.')||
    (anchor&&/[\r\n]/.test(anchor)))throw Error('请使用本库作品的相对路径')
  const target=path.join(root,file)
  if(fs.realpathSync(target)!==target)throw Error('请使用原件的实际路径')
  const url=pathToFileURL(target)
  if(anchor)url.hash=anchor
  return {file,target,anchor,href:url.href}
 }
 function items(doc){
  if(doc.project!==scope.project||!Array.isArray(doc.items))throw Error('展示来源不属于本项目')
  const next=new Map()
  function block(b){
   if(!b.ref)return {text:b.text,kind:b.kind}
   const result={kind:b.kind,text:b.text,ref:b.ref}
   if(b.issue){next.set(b.ref.split('#')[0],{});return {...result,issue:b.issue}}
   if(b.folder)return {...result,folder:b.folder}
   try{
    const {target,file,href}=locate(b.ref)
    const stat=fs.statSync(target)
    const stamp=stat.mtimeMs+'/'+stat.size
    const record={stamp}
    next.set(file,record)
    result.stamp=stamp
    const ext=file.split('.').at(-1).toLowerCase()
    if(Object.hasOwn(types,ext)){
     record.preview??='data:image/'+types[ext]+';base64,'+fs.readFileSync(target,'base64')
     result.preview=record.preview
    }
    if(/\.html?$/i.test(file)){
     result.href=href
    }else if(!/\.(md|txt)$/i.test(file)){
     result.path=target
    }
   }catch(e){result.issue=e.message}
   return result
  }
  const list=doc.items.map(item=>{
   const key=[item.home,item.task,item.piece].filter(Boolean).join('/')
   const blocks=item.blocks.map(block)
   const revision=JSON.stringify([item.reviewId,item.review===true,item.title,item.label,item.version,item.space,blocks.map(({kind,text,ref,folder,issue,stamp})=>[kind,text,ref,folder,issue,stamp])])
   return {...item,key,blocks,revision}
  })
  assets=next
  return list
 }
 async function read(){
  if(!directory)return ()=>[]
  const doc=await readOffers(directory)
  return ()=>items(doc)
 }
 function open(block){
  if(block.folder){
   const dir=block.folder
   if(fs.realpathSync(dir)!==dir||!fs.statSync(dir).isDirectory())throw Error('交付目录已变更')
   // /n asks Windows for a visible new Explorer window, even if this exact
   // folder is already behind the board. Never pass a shell command or a file.
   return new Promise((resolve,reject)=>{
    const explorer=path.join(process.env.SystemRoot,'explorer.exe')
    const proc=spawn(explorer,['/n,',dir],{stdio:'ignore',windowsHide:false})
    proc.once('error',reject)
    proc.once('spawn',()=>resolve())
   })
  }
  return openDocument(locate(block.ref).href)
 }
 function review(request){
  return new Promise((resolve,reject)=>{
   const proc=execFile('python',['-B','-X','utf8',...reader],{windowsHide:true,encoding:'utf8',timeout:180000},(err,out,stderr)=>{
    if(err)return reject(Error(stderr.trim()||err.message))
    try{resolve(JSON.parse(out))}catch(e){reject(e)}
   })
   proc.stdin.on('error',reject)
   proc.stdin.end(JSON.stringify(request),'utf8')
  })
 }
 return {read,open,review,relevant,directory}
}