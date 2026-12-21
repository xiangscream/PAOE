// This form has no default broadcast. A draft pins the target visible on first input.
module.exports=function opinion({view,d,source,scope,people,projects,api,el,button,error}){
 const authors=people.flatMap(p=>p.tasks.filter(t=>t.work===scope.work).map(t=>({
   member:p.id,staff:p.staff,task:p.id+'/'+t.id,title:t.title,pid:p.pid
 })))
 if(!authors.length)return
 const container=el('section','comment')
 const note=el('input'),pin=el('input'),text=el('textarea'),log=el('div'),status=el('div','line')
 const kind=el('select'),line=el('select'),tasks=el('select')
 const audience=el('div','audience'),toolbar=el('div','row')
 function option(select,value,title=value){
   const op=el('option','',title);op.value=value;select.append(op)
 }
 for(const label of ['意见','请修改','通过此版','撤回意见'])option(kind,label)
 for(const pid of new Set([scope.pid,...authors.map(a=>a.pid),...projects].filter(Boolean)))option(line,pid,pid+' · 意图稿')
 option(tasks,'','作品 · 全部关联任务')
 for(const a of authors)option(tasks,a.task,a.staff+' · '+a.title)
 tasks.value=scope.task||''
 const checks=[]
 for(const a of authors){
   if(checks.some(x=>x.id===a.member))continue
   const check=el('input'),wake=el('input')
   check.type=wake.type='checkbox'
   check.checked=a.task===scope.task
   wake.disabled=!check.checked
   const label=el('label'),remind=el('label')
   label.append(check,a.staff);remind.append(wake,'提醒')
   const pair=el('span')
   pair.append(label,remind);audience.append(pair)
   checks.push({id:a.member,check,wake})
 }
 const destKey='paoe.system.notebook.'+scope.work
 const dest=JSON.parse(api.legacy.getItem(destKey)||'null')
 if(dest)line.value=dest.pid
 note.value=dest?.note||'Works/作品意图.md';note.setAttribute('aria-label','批注写入位置')
 const draftKey='paoe.system.draft.'+JSON.stringify([scope.work,d.url,scope.task])
 const saved=JSON.parse(api.legacy.getItem(draftKey)||'null')
 text.placeholder='写下意见或决定…'
 pin.placeholder='章节、页码、选文或通过范围'
 let pinned=null,busy=false,previous='',pending='',loadNumber=0
 if(saved){
   text.value=saved.text;pin.value=saved.pin;pinned=saved.pinned
   note.value=saved.note;line.value=saved.pid;kind.value=saved.kind
   if(saved.tasks)tasks.value=saved.tasks
   if(saved.to)for(const c of checks){
     c.check.checked=saved.to.includes(c.id);c.wake.checked=saved.notify.includes(c.id)
   }
   previous=saved.previous||'';pending=saved.pending||''
   status.textContent='已恢复草稿，请重新核对对象与收件人'
 }
 const target=el('div','line')
 const media=view.body.querySelector('video,audio')
 function here(){
   return {at:media?media.currentTime.toFixed(2)+' s':(d.anchor||''),version:d.version||d.url}
 }
 function persist(){
   if(text.value){
     if(!pinned)pinned=here()
     api.legacy.setItem(draftKey,JSON.stringify({text:text.value,pin:pin.value,pinned,note:note.value,pid:line.value,kind:kind.value,
       previous,pending,tasks:tasks.value,to:checks.filter(c=>c.check.checked).map(c=>c.id),
       notify:checks.filter(c=>c.check.checked&&c.wake.checked).map(c=>c.id)}))
   }else{
     pinned=null;api.legacy.removeItem(draftKey)
   }
   target.textContent=[pinned?'所见版本 '+pinned.version+' '+pinned.at+(pinned.version!==here().version?' · 旧稿，需重新核对':''):'',previous?'关联原意见 '+previous:'',pending?'正核对原号 '+pending:''].filter(Boolean).join(' · ')
   update()
 }
 const all=button('全选',()=>{
   const on=checks.some(c=>!c.check.checked)
   for(const c of checks)c.check.checked=on
   persist()
 })
 const keep=button('仅记录',()=>submit(false))
 const send=button('发送',()=>submit(true),'primary')
 function update(){
   const count=checks.filter(c=>c.check.checked).length
   for(const {wake,check} of checks){wake.disabled=!check.checked;if(!check.checked)wake.checked=false}
   send.textContent=kind.value+' · 发给 '+count+' 人'
   for(const field of [line,note,pin,kind,tasks,text,all,...checks.map(c=>c.check)])field.disabled=busy||!!pending
   for(const c of checks)c.wake.disabled=busy||!!pending||!c.check.checked
   send.disabled=busy||!!pending||!count||!text.value.trim()
   keep.disabled=busy||!!pending||!text.value.trim()||kind.value==='通过此版'
   all.textContent=count===checks.length?'清空':'全选'
 }
 function receipt(r){
   const alerts=(r.alerts||[]).filter(a=>a.state==='activation_requested').map(a=>a.agent_id)
   const words={delivered:'已入箱',deleted:'已清理',archived:'已归档',missing:'缺件',unknown:'待核'}
   status.textContent=r.deliveries.length?r.deliveries.map(a=>a.home+' · '+(words[a.state]||a.state)+
     (alerts.includes(a.home)?' · 提醒已登记':'')+(['claimed','resolved','transferred'].includes(a.handoff)?' · 已接手':'')).join('\n'):'已留注，无人收到通知'
   if(r.deliveries.some(a=>a.state==='missing')){
     status.append(button('原号补缺',async()=>receipt(await api.ask('resend',{...reference(),id:r.id}))))
   }
 }
 function reference(){return {pid:line.value,work:scope.work,note:note.value}}
 async function history(){
   const seq=++loadNumber
   const items=await api.ask('history',reference())
   if(seq!==loadNumber)return
   if(pending){
     const committed=items.find(entry=>entry.id===pending)
     pending=''
     if(committed){
       status.textContent='原意见已经保存。'+(committed.to.length?'点查原号核实投递。':'未发信。')
       text.value=pin.value=previous=''
     }
     persist()
   }
   log.replaceChildren()
   for(const entry of items.reverse()){
     if(tasks.value&&!entry.tasks.includes(tasks.value))continue
     const row=el('details')
     row.append(el('summary','',entry.kind+' · '+entry.anchor+' '+entry.at.slice(0,19).replace('T',' ')+'　'+entry.text.split('\n')[0].slice(0,34)),
       el('p','line',entry.text),el('small','','关联 '+entry.tasks.join(' / ')+' · 收件 '+(entry.to.join('、')||'无')+' · '+entry.id))
     row.append(el('p','line',(entry.version===here().version&&entry.target.ref===source.ref?'所见版本':'其他版本或位置')+' · '+entry.version+' · '+entry.target.ref+(entry.previous?' · 原意见 '+entry.previous:'')))
     if(entry.kind!=='撤回意见')row.append(button('撤回这条意见',()=>{
       if(busy||pending||text.value)throw Error('请先处理当前草稿')
       previous=entry.id;kind.value='撤回意见'
       for(const c of checks)c.check.checked=c.wake.checked=false
       text.focus();persist()
     }))
     if(entry.to.length)row.append(button('查原号',async()=>receipt(await api.ask('receipt',{...reference(),id:entry.id}))))
     log.append(row)
   }
 }
 async function submit(notify){
   if(busy||!text.value.trim())return
   const recipients=notify?checks.filter(c=>c.check.checked):[]
   const request={...reference(),id:'board-'+crypto.randomUUID().replaceAll('-',''),
     tasks:tasks.value?[tasks.value]:authors.map(a=>a.task),
     kind:kind.value,target:source,version:pinned.version,previous,
     text:text.value,anchor:[pinned.at,pin.value].filter(Boolean).join(' · '),
     to:recipients.map(c=>c.id),notify:recipients.filter(c=>c.wake.checked).map(c=>c.id)}
   if(tasks.selectedIndex<0||!request.tasks.every(Boolean))throw Error('请重新选择关联任务')
   if(request.kind==='通过此版'&&(!tasks.value||!pin.value.trim()))throw Error('请选择发起任务，写明通过范围')
   if(request.kind==='通过此版'&&(pinned.version!==d.version||(!d.seen&&!d.fingerprint)))throw Error('请重新打开可核对的版本')
   busy=true;pending=request.id;persist()
   try{
     if(request.kind==='通过此版')request.seen=d.seen||await d.fingerprint()
     const result=await api.ask('feedback',request)
     pending=previous=text.value=pin.value=''
     kind.value='意见'
     api.legacy.setItem(destKey,JSON.stringify({pid:request.pid,note:request.note}))
     persist();receipt(result)
   }catch(e){
     status.textContent=request.id+' · '+e.message
   }finally{
     busy=false;update()
     await history()
   }
 }
 line.setAttribute('aria-label','写入和发信的业务项目')
 tasks.setAttribute('aria-label','这条意见关联的任务')
 kind.setAttribute('aria-label','意见类型')
 toolbar.append(line,kind,tasks)
 const controls=el('div','row')
 controls.append(all,keep,send)
 container.append(el('h3','','作品批注'),toolbar,note,audience,pin,text,target,controls,status,log)
 if(media)controls.prepend(button('定位当前帧',()=>{media.pause();pinned=here();persist()}))
 text.oninput=()=>{media?.pause();persist()}
 pin.oninput=kind.onchange=persist
 tasks.onchange=note.onchange=line.onchange=()=>{persist();history().catch(error)}
 audience.onchange=persist
 view.body.append(container)
 persist();history().catch(error)
}
