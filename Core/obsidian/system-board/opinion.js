(function(){
// One plain note per work: write the words, pick recipients, send or record only.
function opinion({view,d,source,scope,people,api,el,button,error,showDelivery,onRecorded}){
 const authors=people.flatMap(p=>p.tasks.filter(t=>t.work===scope.work).map(t=>({
   member:p.id,staff:p.staff,task:p.id+'/'+t.id,title:t.title,pid:p.pid
 })))
 if(!authors.length)return
 const relatedTasks=[...new Set(authors.map(a=>a.task))]
 const container=el('section','comment')
 const audience=el('div','audience'),text=el('textarea'),status=el('div','line')
 const checks=[]
 for(const a of authors){
   if(checks.some(c=>c.id===a.member))continue
   const check=el('input');check.type='checkbox'
   check.checked=authors.some(x=>x.member===a.member&&x.task===scope.task)
   const label=el('label');label.append(check,a.staff)
   label.style.fontSize='inherit';label.style.color='inherit'
   const pair=el('span');pair.append(label);audience.append(pair)
   checks.push({id:a.member,check})
 }
 const draftKey='paoe.system.draft.'+JSON.stringify([scope.work,d.url,scope.task])
 let saved=null
 try{saved=JSON.parse(api.drafts.getItem(draftKey)||'null')}catch(e){error(e)}
 const pid=saved?.pid||scope.pid||d.pid
 const media=view.body.querySelector('video,audio')
 const here=()=>({at:media?media.currentTime.toFixed(2)+' s':(d.anchor||''),version:d.version||d.url})
 text.placeholder='写下意见或决定…'
 text.setAttribute('aria-label','作品批注')
 let pinned=null,busy=false,pending='',loadNumber=0
 if(saved&&typeof saved==='object'){
   text.value=typeof saved.text==='string'?saved.text:''
   if(saved.pinned&&typeof saved.pinned==='object')pinned=saved.pinned
   if(Array.isArray(saved.to))for(const c of checks)c.check.checked=saved.to.includes(c.id)
   if(typeof saved.pending==='string')pending=saved.pending
   status.textContent='已恢复草稿，请重新核对收件人'
 }
 const all=button('全选',()=>{
   const on=checks.some(c=>!c.check.checked)
   for(const c of checks)c.check.checked=on
   persist()
 })
 const keep=button('仅记录',()=>submit(false))
 const send=button('发送',()=>submit(true),'primary')
 function reference(){return {pid,work:scope.work}}
 function persist(){
   if(text.value){
     if(!pinned)pinned=here()
     api.drafts.setItem(draftKey,JSON.stringify({text:text.value,pinned,pid,pending,to:checks.filter(c=>c.check.checked).map(c=>c.id)}))
   }else{
     pinned=null
     api.drafts.removeItem(draftKey)
   }
   update()
 }
 function update(){
   const count=checks.filter(c=>c.check.checked).length
   send.textContent=count?'发给 '+count+' 人':'发送'
   for(const c of checks)c.check.disabled=busy
   text.disabled=busy;all.disabled=busy
   send.disabled=busy||!count||!text.value.trim()
   keep.disabled=busy||!text.value.trim()
   all.textContent=count===checks.length?'清空':'全选'
 }
 function recorded(){onRecorded?.()}
 function receipt(r,prefix=''){
   if(!r.deliveries.length){
     status.textContent=(prefix?prefix+'\n':'')+'已留注，无人收到通知'
     return
   }
   const req={...reference(),id:r.id}
   showDelivery(status,r.deliveries,async remind=>{
     receipt(await api.ask(remind?'remind':'resend',req),prefix)
   })
   if(prefix)status.prepend(prefix+'\n')
 }
 async function showReceipt(id,prefix=''){
   try{receipt(await api.ask('receipt',{...reference(),id}),prefix)}
   catch(e){
     status.textContent=(prefix?prefix+' ':'')+'查原号失败：'+e.message
     status.append(button('查原号',()=>showReceipt(id,prefix)))
   }
 }
 async function settle(){
   const seq=++loadNumber
   let items
   try{items=await api.ask('history',reference())}
   catch(e){
     if(seq!==loadNumber)return
     status.textContent='未能读取记录，草稿可继续编辑。'+(pending?'请先核对原号 '+pending+'。':'')+e.message
     return
   }
   if(seq!==loadNumber||!pending)return
   const pendingId=pending,committed=items.find(entry=>entry.id===pendingId)
   pending=''
   if(committed){
     if(text.value===committed.text)text.value=''
     persist();recorded()
     if(committed.to.length)await showReceipt(committed.id,'原意见已经保存。')
     else status.textContent='原意见已经保存。未发信。'
   }else{
     if(saved?.pending===pendingId)status.textContent='原批注未写入，草稿已恢复，可修改后发送。'
     persist()
   }
 }
 async function submit(withRecipients){
   if(busy||!text.value.trim())return
   if(pending){await settle();return}
   const recipients=withRecipients?checks.filter(c=>c.check.checked):[]
   const at=pinned||here()
   const request={...reference(),id:'board-'+crypto.randomUUID().replaceAll('-',''),
     tasks:relatedTasks,kind:'意见',target:source,version:at.version,text:text.value,anchor:at.at,
     to:recipients.map(c=>c.id),notify:recipients.map(c=>c.id)}
   busy=true;pending=request.id;persist()
   try{
     const result=await api.ask('feedback',request)
     pending='';text.value='';persist();recorded();receipt(result)
   }catch(e){
     status.textContent=request.id+' · '+e.message
   }finally{
     busy=false;update()
     await settle()
   }
 }
 text.oninput=()=>{media?.pause();persist()}
 audience.onchange=persist
 const controls=el('div','row')
 if(checks.length>1)controls.append(all)
 controls.append(keep,send)
 container.append(el('h3','','作品批注'),audience,text,controls,status)
 view.body.after(container)
 persist();settle().catch(error)
}
if(typeof module==='object')module.exports=opinion
else window.Paoe.opinion=opinion
})()
