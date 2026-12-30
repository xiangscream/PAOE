// Both shells use the existing CAT read/send calls. Drafts are local to one
// room. Opening, quoting, searching and refreshing never post or notify.
(function(){
 'use strict'

 const pageSize=50
 const sender=m=>m.sender_id==='human'?'你':m.sender_id
 const excerpt=m=>sender(m)+' · 第 '+m.seq+' 条　'+m.body.replace(/\s+/g,' ').slice(0,90)
 const info=(room,count)=>{
   const state={closed:'已结束',pending_close:'待确认'}[room.status]
   return [state,room.task_context?.project_id,room.member_count!=null?room.member_count+' 位参与者':'',
     count+' 条消息'].filter(Boolean).join(' · ')
 }

 async function rooms(ctx,page){
   const {el,icon,button,api,overlay,loading,openServices}=ctx
   const inline=page?.nodeType===1
   const columns=el('div','cat-columns'),listPane=el('section','room-list'),threadPane=el('section','thread')
   const view=inline?{body:listPane,valid:()=>page.contains(columns)}:overlay('CAT · 讨论房')
   if(inline){
     columns.append(listPane,threadPane);page.replaceChildren(columns)
     const empty=el('div','empty-room muted','选择房间，继续讨论')
     empty.prepend(icon('cat'))
     threadPane.append(empty)
     if(!api.desktop.services.some(s=>s.key==='cat'&&s.running)){
       columns.replaceChildren(el('div','empty-room muted','CAT 尚未启动。'))
       if(!api.readonly)columns.firstChild.append(button('查看本地服务',openServices))
       return
     }
   }
   const list=await loading(view.body,api.ask('cat',''))
   if(!view.valid())return
   const roomList=el('div','room-choices')
   view.body.replaceChildren()
   if(!list.rooms.length){
     view.body.append(el('p','muted','暂无讨论。'))
     if(inline)threadPane.textContent='从项目发起讨论后，就可以在这里接着聊。'
     return
   }
   if(inline){
     const field=el('label','room-filter'),filter=el('input')
     filter.type='search'
     filter.placeholder='查找房间'
     filter.setAttribute('aria-label','查找房间')
     field.append(icon('search'),filter)
     const noResults=el('p','muted','没有匹配的房间。')
     noResults.hidden=true
     filter.oninput=()=>{
       const query=filter.value.trim().toLowerCase()
       for(const row of roomList.children)row.hidden=!row.textContent.toLowerCase().includes(query)
       noResults.hidden=!!roomList.querySelector('button:not([hidden])')
     }
     view.body.append(field,noResults)
   }
   view.body.append(roomList)
   for(const room of list.rooms){
     const item=button('',async()=>{
       if(!inline)return openRoom(ctx,room,item,overlay(room.title))
       if(item.getAttribute('aria-pressed')==='true'){
         columns.classList.add('in-room')
         return
       }
       for(const row of roomList.children)row.setAttribute('aria-pressed',String(row===item))
       const section=el('div','room-body')
       threadPane.replaceChildren(section)
       columns.classList.add('in-room')
       await openRoom(ctx,room,item,{
         body:section,valid:()=>page.contains(section),
         back(){columns.classList.remove('in-room');item.focus()},
       })
     },'room-choice')
     item.title=room.title
     item.append(el('strong','',room.title),el('small','muted',info(room,room.message_count)))
     roomList.append(item)
   }
 }

 function tool(ctx,label,glyph,act,kind=''){
   const control=ctx.button('',act,'icon-button '+kind)
   control.setAttribute('aria-label',label)
   control.title=label
   control.append(ctx.icon(glyph))
   return control
 }

 // Message identity comes from CAT. Keep a real row in view when loading
 // older messages or refreshing while the reader has scrolled away.
 function conversation(ctx,thread,reply){
   const {el,button,icon,win,portrait}=ctx
   const clock=new Intl.DateTimeFormat('zh-CN',{hour:'2-digit',minute:'2-digit'})
   const date=new Intl.DateTimeFormat('zh-CN',{month:'long',day:'numeric',weekday:'short'})
   const inline=!!thread.back, log=el('div',inline?'thread-log':'room-log')
   const tools=el('div','log-tools'),older=button('',()=>prepend(first-pageSize),'older')
   const findBar=el('div','message-search'),query=el('input'),hits=el('small','muted')
   const search=tool(ctx,'查找消息','search',()=>searching(findBar.hidden))
   const latest=tool(ctx,'最新','down',end,'latest')
   const back=button('',()=>{const id=origin;clearOrigin();jump(id)},'return-message')
   let origin='',selected='',matches=[],cursor=-1
   let messages=[],first=0
   const byId=new Map()
   const lookup=id=>byId.get(id)?.message
   tools.append(back,latest)
   log.tabIndex=0
   log.setAttribute('aria-label','讨论消息')
   let following=true
   function track(){following=atEnd();latest.hidden=following}
   log.onscroll=track
   if(inline){
     // Follow a resize only for someone reading the latest message.
     // The hidden room behind a narrow room list has no viewport.
     const resize=new win.ResizeObserver(()=>{
       if(!log.isConnected){resize.disconnect();return}
       if(!log.clientHeight)return
       if(following)log.scrollTop=log.scrollHeight
       track()
     })
     resize.observe(log)
   }
   latest.hidden=back.hidden=findBar.hidden=true
   query.type='search'
   query.placeholder='查消息、发言人或 #序号'
   query.setAttribute('aria-label','查消息、发言人或 #序号')
   hits.setAttribute('aria-live','polite')
   const prev=tool(ctx,'上一处','up',()=>move(-1)),next=tool(ctx,'下一处','down',()=>move(1))
   findBar.append(query,hits,prev,next,tool(ctx,'关闭查找','close',()=>searching(false)))
   search.setAttribute('aria-expanded','false')
   function searching(open){
     findBar.hidden=!open
     search.setAttribute('aria-expanded',String(open))
     if(open){query.focus();query.select()}
     else {query.value='';find();search.focus()}
   }
   query.oninput=()=>find()
   query.onkeydown=e=>{
     if(e.isComposing)return
     if(e.key==='Enter'){e.preventDefault();move(e.shiftKey?-1:1)}
     if(e.key==='Escape'){e.preventDefault();e.stopPropagation();searching(false)}
   }
   function find(keep=''){
     const value=query.value.trim().toLowerCase()
     const byNumber=/^#\d+$/.test(value)
     matches=value?messages.filter(m=>byNumber?String(m.seq)===value.slice(1):
       (sender(m)+' '+m.body).toLowerCase().includes(value)):[]
     prev.disabled=next.disabled=matches.length<2
     hits.textContent=value?'0 / 0':''
     cursor=matches.findIndex(m=>m.id===keep)
     if(matches.length)move(cursor<0?1:0)
     else if(!origin)mark('')
   }
   function move(step){
     if(!matches.length)return
     cursor=(cursor+step+matches.length)%matches.length
     hits.textContent=(cursor+1)+' / '+matches.length
     jump(matches[cursor].id,null,query.value.trim())
   }
   function mark(id){
     const previous=byId.get(selected)
     if(previous?.entry){
       previous.entry.classList.remove('target-message')
       const hit=previous.entry.querySelector('.line mark')
       if(hit)hit.parentNode.textContent=previous.message.body
     }
     selected=id
     byId.get(id)?.entry?.classList.add('target-message')
   }
   function clearOrigin(){origin='';back.hidden=true}
   function atEnd(){return log.scrollHeight-log.clientHeight-log.scrollTop<=1}
   function end(){
     log.scrollTop=log.scrollHeight
     track()
     clearOrigin()
     mark('')
   }
   function jump(id,from,term){
     const row=byId.get(id)
     if(!row)return
     if(!row.entry)prepend(row.index)
     if(from){
       origin=from.id
       back.title='回到第 '+from.seq+' 条'
       back.setAttribute('aria-label',back.title)
       back.textContent='回 #'+from.seq
       back.hidden=false
     }
     if(row.expand?.getAttribute('aria-expanded')==='false')row.expand.click()
     mark(id)
     let target=row.entry
     if(term&&!/^#\d+$/.test(term)){
       const text=row.message.body
       const start=text.toLowerCase().indexOf(term.toLowerCase())
       if(start>=0){
         target=el('mark','',text.slice(start,start+term.length))
         row.entry.querySelector('.line').replaceChildren(text.slice(0,start),target,text.slice(start+term.length))
       }
     }
     const r=target.getBoundingClientRect()
     if(inline){
       log.scrollTop+=r.top-log.getBoundingClientRect().top-Math.max(0,(log.clientHeight-r.height)/2)
       track()
     }else target.scrollIntoView({block:'center'})
   }

   function render(m){
     const row=byId.get(m.id)
     const entry=el('section','entry'),content=el('div','message-text'),meta=el('div','message-meta')
     row.entry=entry
     entry.dataset.seq=m.seq
     entry.dataset.side=m.sender_id==='human'?'self':'peer'
     if(inline){
       const face=el('span','message-face')
       if(m.sender_id==='human')face.append(icon('person'))
       else if(!portrait(face,m.sender_id))face.textContent=m.sender_id.slice(0,2)
       face.setAttribute('aria-hidden','true')
       entry.append(face)
     }
     const name=el('strong','clip',sender(m))
     name.title=sender(m)
     meta.append(name,el('small','muted code','#'+m.seq))
     if(m.created_at){
       const stamp=new Date(m.created_at)
       const time=el('time','muted code',clock.format(stamp))
       time.dateTime=m.created_at
       time.title=stamp.toLocaleString('zh-CN')
       meta.append(time)
       name.title=sender(m)+' · '+time.title
       if(inline)entry.dataset.day=date.format(stamp)
     }
     const actions=el('div','message-actions')
     if(inline){
       const copy=tool(ctx,'复制原文','copy',async()=>{
         await win.navigator.clipboard.writeText(m.body)
         copy.replaceChildren(icon('ok'))
         win.setTimeout(()=>copy.replaceChildren(icon('copy')),1300)
       })
       actions.append(copy)
     }
     if(reply)actions.append(button('回复',()=>reply(m),'reply'))
     meta.append(actions)
     content.append(meta)
     if(m.reply_to){
       const source=lookup(m.reply_to)
       if(source){
         const link=button(excerpt(source),()=>jump(source.id,m),'quoted-message')
         link.title=source.body.slice(0,240)
         content.append(link)
       }else content.append(el('small','muted','原消息暂不可见'))
     }
     const text=el('div','line',m.body)
     content.append(text)
     // Use the conversation client's long-message policy. Copy, search
     // and replies always see the original text, including its line breaks.
     if(m.body.length>600||m.body.split('\n').length>12){
       text.classList.add('folded')
       row.expand=button('展开全文',()=>{
         const folded=text.classList.toggle('folded')
         row.expand.textContent=folded?'展开全文':'收起'
         row.expand.setAttribute('aria-expanded',String(!folded))
         if(folded)entry.scrollIntoView({block:'nearest'})
       },'expand-message')
       row.expand.setAttribute('aria-expanded','false')
       content.append(row.expand)
     }
     entry.append(content)
     return entry
   }

   function dayBoundary(entry){
     if(!entry?.dataset.day)return
     const sameDay=entry.previousElementSibling?.dataset.day===entry.dataset.day
     entry.classList.toggle('day-start',!sameDay)
   }
   function pageLabel(){
     older.hidden=!first
     older.textContent='查看之前的 '+Math.min(pageSize,first)+' 条'
   }
   // Page locally over the messages already returned by the CAT reader.
   // Loading earlier rows never issues another request or changes read state.
   function prepend(index){
     const anchor=older.nextElementSibling
     const top=anchor.getBoundingClientRect().top
     const start=Math.max(0,index)
     const fragment=log.ownerDocument.createDocumentFragment()
     for(let i=start;i<first;i++)fragment.append(render(messages[i]))
     older.after(fragment)
     for(let i=start;i<=first;i++)dayBoundary(byId.get(messages[i].id).entry)
     first=start
     pageLabel()
     log.scrollTop+=anchor.getBoundingClientRect().top-top
   }
   function show(batch){
     const follow=atEnd()
     const size=messages.length
     // Appending instead of rebuilding keeps selection, open text and the
     // original quote targets. A removal or edit needs a new index.
     const same=batch.length>=size&&messages.every((m,i)=>{
       const n=batch[i]
       return m.id===n.id&&m.seq===n.seq&&m.body===n.body&&m.sender_id===n.sender_id&&
         m.created_at===n.created_at&&m.reply_to===n.reply_to
     })
     const append=size&&same
     const anchor=!append&&size&&!follow?Array.from(log.children).find(e=>
       e.dataset.seq&&e.getBoundingClientRect().bottom>log.getBoundingClientRect().top):null
     const y=anchor?.getBoundingClientRect().top
     messages=batch
     if(!append){
       byId.clear()
       first=inline?Math.max(0,batch.length-pageSize):0
       if(anchor){
         const i=batch.findIndex(m=>m.seq>=Number(anchor.dataset.seq))
         if(i>=0)first=Math.min(first,i)
       }
       log.replaceChildren(older)
       pageLabel()
       if(!batch.length)log.append(el('div','empty-room muted','暂无消息'))
     }
     for(let i=append?size:0;i<batch.length;i++){
       const message=batch[i]
       byId.set(message.id,{message,index:i})
     }
     const fragment=log.ownerDocument.createDocumentFragment()
     for(let i=append?size:first;i<batch.length;i++)fragment.append(render(batch[i]))
     log.append(fragment)
     for(let i=append?size:first;i<batch.length;i++)dayBoundary(byId.get(batch[i].id).entry)
     if(!byId.has(origin))clearOrigin()
     if(!append&&selected)mark(selected)
     if(query.value.trim())find(selected)
     else if(inline&&follow)end()
     else if(anchor){
       const target=batch.find(m=>m.seq>=Number(anchor.dataset.seq))
       if(target)log.scrollTop+=byId.get(target.id).entry.getBoundingClientRect().top-y
     }
     track()
   }
   return {log,tools,search,findBar,lookup,show,jump}
 }
 async function openRoom(ctx,room,item,thread){
   const {el,button,win,api}=ctx
   const inline=!!thread.back
   const key='paoe.system.cat.'+room.id
   const draft=JSON.parse(api.drafts.getItem(key)||'{}')
   const body=el('textarea'),status=el('div','line'),quote=el('div','row reply-line')
   const notice=el('label','row cat-notice'),notify=el('input')
   const roomMeta=el('small','muted clip')
   let canWrite=!api.readonly&&room.status!=='closed',seatChanged=false
   let pending=draft.id||'',reply=draft.reply||'',stamp=0
   const chat=conversation(ctx,thread,canWrite?m=>respond(m.id):null)
   notify.type='checkbox'
   notice.append(notify,'同时提醒房内参与者')
   body.value=draft.body||''
   body.placeholder='在当前房间继续讨论…'
   body.setAttribute('aria-label','发到 '+room.title)
   status.setAttribute('role','status')
   function respond(id){
     if(!canWrite||pending)return
     reply=id
     save()
     body.focus()
   }
   function save(){
     if(!canWrite)return
     if(body.value||pending||reply)api.drafts.setItem(key,JSON.stringify({body:body.value,id:pending,reply}))
     else api.drafts.removeItem(key)
     body.readOnly=!!pending
     send.disabled=!!pending||!body.value.trim()||!!(reply&&!chat.lookup(reply))
     notify.disabled=!!pending
     const label=notify.checked?'发送并提醒房内参与者':'发送到原房间 · 不提醒'
     send.setAttribute('aria-label',label)
     send.textContent=inline?(notify.checked?'发送并提醒':'发送'):label
     quote.replaceChildren()
     if(reply){
       const target=chat.lookup(reply)
       quote.append(target?button('回复 '+excerpt(target),()=>chat.jump(reply),'clip quote-jump'):
         el('span','clip muted','原消息暂不可见'))
       if(!pending)quote.append(button('取消回复',()=>respond('')))
     }
   }
   function showInfo(count){
     const text=info(room,count)
     roomMeta.textContent=text
     item.querySelector('small').textContent=text
   }
   async function read(refreshInfo=false){
     const seq=++stamp
     const result=await api.ask('cat',room.id)
     if(!thread.valid()||seq!==stamp)return
     if(pending&&canWrite){
       const found=result.messages.find(m=>m.id===pending&&m.sender_id==='human')
       status.textContent=found?'已在原房间读到第 '+found.seq+' 条':'未确认送达，请核对原号 · '+pending
       if(found)pending=reply=body.value=''
     }
     showInfo(result.messages.length)
     chat.show(result.messages)
     save()
     // Only the directory owns seat counts. A sender is not proof of membership.
     if(!refreshInfo&&!seatChanged)return
     const directory=await api.ask('cat','')
     if(!thread.valid()||seq!==stamp)return
     const updated=directory.rooms.find(r=>r.id===room.id)
     if(!updated)return
     seatChanged=false
     Object.assign(room,updated)
     showInfo(room.message_count)
     if(room.status==='closed'&&canWrite){
       canWrite=false
       notify.disabled=send.disabled=body.readOnly=true
       thread.body.classList.add('closed-room')
       status.textContent='讨论已结束，未发出的草稿仍留在本机。'
     }
   }
   const send=button('',async()=>{
     if(!canWrite||pending||!body.value.trim())return
     api.requireCat()
     const remind=notify.checked
     notify.checked=false
     pending='board-'+win.crypto.randomUUID().replaceAll('-','')
     save()
     status.textContent='正在核对发送结果…'
     try{
       await api.ask('cat_post',{id:pending,room:room.id,body:body.value,reply,notify:remind})
     }catch(e){
       if(!thread.valid())return
       // Only a structured refusal can unlock an uncommitted draft.
       const reason={sender_not_seated:'请先加入该房间。',seat_not_participating:'当前席位已暂停或离开。',
         room_closed:'该讨论已经结束。',reply_target_missing:'回复的消息不存在，请取消回复。'}[e.detail?.error_code]
       if(reason){
         seatChanged=true
         pending=''
         save()
         status.textContent='未发送，草稿已保留。'+reason
       }else status.textContent='发送结果待核，请刷新原房确认。原号 '+pending
       return
     }
     if(thread.valid())await read()
   })
   body.oninput=save
   notify.onchange=save
   body.onkeydown=e=>{
     if(e.isComposing)return
     if(e.key==='Escape'&&reply){e.stopPropagation();e.preventDefault();respond('')}
     if(e.key==='Enter'&&(e.ctrlKey||e.metaKey)){
       e.preventDefault()
       if(!e.repeat)send.click()
     }
   }
   const refresh=()=>read(true)
   if(inline){
     const heading=el('div','thread-heading'),composer=el('div','composer')
     const title=el('strong','clip',room.title)
     title.title=room.title
     const back=tool(ctx,'返回房间列表','back',thread.back,'room-back')
     const transcript=el('div','transcript')
     transcript.append(chat.log)
     heading.append(back,title,roomMeta,chat.tools,chat.search,tool(ctx,'刷新原房','refresh',refresh))
     send.className='primary'
     send.title='Ctrl / ⌘ + Enter'
     send.setAttribute('aria-keyshortcuts','Control+Enter Meta+Enter')
     composer.append(quote,body,notice,el('kbd','send-hint','Ctrl ↵'),send,status)
     thread.body.append(heading,chat.findBar,transcript)
     if(canWrite)thread.body.append(composer)
     else if(room.status==='closed')thread.body.append(el('p','muted room-end','讨论已结束，仅供回看。'))
   }else{
     thread.body.append(button('刷新原房',refresh),chat.search,chat.findBar,chat.log,chat.tools)
     if(canWrite)thread.body.append(quote,body,notice,send,status)
   }
   save()
   await read()
 }
 if(typeof module==='object')module.exports=rooms
 else window.Paoe.rooms=rooms
})()
