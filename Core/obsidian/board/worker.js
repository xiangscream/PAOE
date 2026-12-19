import {spawn} from 'child_process'

// One pipe per visible view. IDs let panel, graph and presence reads overlap.
// Neither the document nor any mutation is sent to the worker.
export function openReader(script,scope){
 const child=spawn('python',['-B','-X','utf8',script,'--serve',scope.root,scope.project],{windowsHide:true})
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