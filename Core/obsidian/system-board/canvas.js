// System keeps only view state. No reading action changes Current or sends a message.
module.exports=function mount(root,api){
 const doc=root.ownerDocument,win=doc.defaultView
 function el(tag,cls='',text=''){
   const e=doc.createElement(tag);e.className=cls;e.textContent=text;return e
 }
 function error(e){alert.textContent=e.message||String(e)}
 function button(text,fn,cls=''){
   const e=el('button',cls,text)
   e.onclick=async ev=>{ev.stopPropagation();alert.textContent='';try{await fn(ev)}catch(err){error(err)}}
   return e
 }
 const shell=el('div','shell'),top=el('header'),nav=el('nav'),stage=el('div','stage'),scene=el('div','scene')
 const foot=el('footer'),panel=el('aside','panel'),alert=el('div','alert'),count=el('span')
 const wire=doc.createElementNS('http://www.w3.org/2000/svg','svg')
 wire.classList.add('wires');scene.append(wire);stage.append(scene)
 const brand=el('div','row');brand.append(el('b','','PAOE'),el('span','','／'),el('strong','','System 画板'))
 brand.title='收起侧栏，返回画板'
 brand.style.cursor='pointer'
 brand.onclick=()=>{if(!panel.hidden)close()}
 top.append(brand,nav);panel.hidden=true;alert.onclick=()=>alert.textContent=''
 shell.append(top,stage,foot,panel,alert);root.append(shell)
 const cards=new Map(),open=new Set(),selected=new Set(),pinned=new Set()
 let data,graph=[],people=[],scale=1,x=34,y=56,first=true,drag,epoch=0,history=[],dead=false
 const zoom=button('100%',()=>magnify(1))
 nav.append(button('成员',team),button('协作',()=>contact([...selected])),button('CAT',rooms),button('旧版记录',legacy),button('刷新',async()=>api.refresh()),
   button('−',()=>magnify(scale/1.16)),zoom,button('＋',()=>magnify(scale*1.16)),button('全览',fit))
 foot.append(count,el('span','hint','拖动留白平移　·　Ctrl 多选　·　F 全览'))
 function transform(){
   scene.style.transform='translate('+x+'px,'+y+'px) scale('+scale+')'
   stage.style.backgroundPosition=x+'px '+y+'px'
   zoom.textContent=Math.round(scale*100)+'%'
 }
 function magnify(next,cx=stage.clientWidth/2,cy=stage.clientHeight/2){
   next=Math.max(.08,Math.min(2,next))
   x=cx-(cx-x)*next/scale;y=cy-(cy-y)*next/scale;scale=next;transform()
 }
 function fit(){
   if(!cards.size)return
   const rows=[...cards.values()]
   const left=Math.min(...rows.map(c=>c.x)),upper=Math.min(...rows.map(c=>c.y))
   const w=Math.max(...rows.map(c=>c.x+c.node.offsetWidth))-left+60
   const h=Math.max(...rows.map(c=>c.y+c.node.offsetHeight))-upper+60
   scale=Math.min(1,stage.clientWidth/w,stage.clientHeight/h)
   x=(stage.clientWidth-w*scale)/2+(30-left)*scale
   y=(stage.clientHeight-h*scale)/2+(30-upper)*scale
   transform()
 }
 function locate(key){
   const c=cards.get(key)
   if(!c)throw Error('节点暂不可读')
   scale=Math.min(1,(stage.clientWidth-30)/400)
   x=(stage.clientWidth-400*scale)/2-c.x*scale
   y=Math.max(14,(stage.clientHeight-c.node.offsetHeight*scale)/2)-c.y*scale
   transform();select(key,false)
 }
 function select(key,add){
   const remove=selected.has(key)
   if(!add)selected.clear()
   if(add&&remove)selected.delete(key);else selected.add(key)
   for(const [id,c] of cards)c.node.classList.toggle('selected',selected.has(id))
 }
 const mediaUrls=new Set()
 function releaseMedia(){
   for(const url of mediaUrls)win.URL.revokeObjectURL(url)
   mediaUrls.clear()
 }
 function overlay(title,wide=false,remember=true){
   const token=++epoch
   if(remember&&!panel.hidden)history.push({nodes:[...panel.childNodes],wide:panel.classList.contains('wide')})
   panel.hidden=false;panel.classList.toggle('wide',wide)
   const bar=el('div'),body=el('article')
   if(history.length)bar.append(button('←',()=>{
     ++epoch
     releaseMedia();const last=history.pop();panel.replaceChildren(...last.nodes);panel.classList.toggle('wide',last.wide)
   }))
   const label=el('strong','clip',title);label.title=title
   bar.append(label,button('关闭',close))
   panel.replaceChildren(bar,body)
   return {bar,body,valid:()=>token===epoch}
 }
 function close(){releaseMedia();++epoch;panel.hidden=true;panel.replaceChildren();history=[]}
 function showDelivery(status,rows,repair){
   const words={delivered:'已入箱',deleted:'已清理',archived:'已归档',missing:'缺件',unknown:'投递待核，不能补发'}
   const alerts={registered:'提醒已登记',missing:'提醒未登记',unknown:'提醒待核',closed:'无需再提醒'}
   const wakes={submitted:'原生已受理',deferred:'等待休眠',not_submitted:'提醒未提交',uncertain:'提醒结果待核',
     missing:'提醒已登记，尚未提交',binding_lost:'会话绑定失效',cancelled:'提醒已取消'}
   status.textContent=rows.map(r=>[r.home,words[r.state]||r.state,r.wake?(wakes[r.wake]||'提醒待核'):alerts[r.alert],
     ['claimed','resolved','transferred'].includes(r.handoff)?'已接手':''].filter(Boolean).join(' · ')).join('\n')
   if(rows.some(r=>r.state==='missing')&&rows.every(r=>['delivered','missing','deleted','archived'].includes(r.state)))
     status.append(button('原号补缺',()=>repair(false)))
   const missing=rows.filter(r=>r.alert==='missing'||r.wake==='missing').map(r=>r.home)
   if(missing.length)status.append(button('只补提醒 '+missing.join('、'),()=>repair(true)))
 }
 function references(body,ref){
   const box=el('details'),tabs=el('div','row'),items=el('div','list'),read=el('section')
   box.append(el('summary','','选择参考'),tabs,items,read)
   let key=0
   for(const [kind,title] of [['workflow','工作流'],['skill','技能'],['tool','工具'],['local','本机登记']]){
     tabs.append(button(title,async()=>{
       const seq=++key,lib=api.methods()
       items.replaceChildren();read.replaceChildren()
       if(kind==='local'){
         const book=await lib.registeredTools()
         if(seq===key)read.append(el('pre','',book.body))
         return
       }
       const list=await lib.methods(kind)
       if(seq!==key)return
       for(const entry of list)items.append(button(entry.title,async()=>{
         const content=await entry.original()
         if(seq!==key)return
         read.replaceChildren(button('附到原话',()=>{
           if(ref.readOnly)throw Error('本次已经提交')
           ref.value=[ref.value,entry.title+' · '+entry.path].filter(Boolean).join(' / ')
           ref.oninput();box.open=false
         }),el('pre','',content))
         read.scrollIntoView({block:'nearest'})
       }))
     }))
   }
   body.append(box)
 }
 function contact(ids,task='',invite=false){
   const members=people.filter(p=>ids.includes(p.id))
   if(!members.length||members.length!==ids.length)throw Error('请只选中成员，按 Ctrl 可以多选')
   const kind=invite?'加入协作':members.length>1?'邀请协作':'留言'
   const {body}=overlay(kind)
   const lead=el('select'),pid=el('select'),input=el('textarea'),ref=el('input'),status=el('div','line')
   function option(select,value,title){
     const o=el('option','',title);o.value=value;select.append(o)
   }
   for(const id of new Set([...members.map(p=>p.pid).filter(Boolean),...Object.keys(data.roots)]))option(pid,id,'项目 '+id)
   const targets=[]
   for(const p of members){
     option(lead,p.id,'负责人 '+p.staff)
     const check=el('input'),label=el('label')
     check.type='checkbox'
     label.append(check,'提醒 '+p.staff)
     targets.push([p.id,check,label])
   }
   lead.value=ids[0]
   const picks=el('div','audience')
   for(const [, ,label] of targets)picks.append(label)
   const draftKey='paoe.system.contact.'+JSON.stringify([ids,task])
   const draft=JSON.parse(api.legacy.getItem(draftKey)||'{}')
   input.placeholder=invite?'补充分工与加入原因':'给选中成员写下原话'
   input.value=draft.text||'';ref.value=draft.ref||''
   ref.placeholder='附参考 · 工作流、技能或原件链接（选填）'
   const send=button('发送'+kind,async()=>{
     if(!input.value.trim())throw Error('请填写原话')
     const request={pid:pid.value,id:'board-'+crypto.randomUUID().replaceAll('-',''),kind,
       to:ids,lead:lead.value,notify:targets.filter(v=>v[1].checked).map(v=>v[0]),
       text:input.value,anchor:[task,ref.value].filter(Boolean).join(' · ')}
     freeze(request)
     try{
       report(request,(await api.ask('contact',request)).deliveries)
     }catch(e){lookup(request,e.message)}
   })
   function freeze(request){
     for(const control of [send,pid,lead,...targets.map(t=>t[1])])control.disabled=true
     input.readOnly=ref.readOnly=true
     api.legacy.setItem(draftKey,JSON.stringify({...request,ref:ref.value}))
   }
   function lookup(request,message){
     status.textContent=message+' · '+request.id
     status.append(button('查原号',async()=>report(request,await api.ask('contact_status',request))))
   }
   function report(request,rows){
     showDelivery(status,rows,async remind=>{
       try{
         const result=await api.ask(remind?'contact_remind':'contact_repair',request)
         report(request,result.deliveries)
       }catch(e){lookup(request,e.message)}
     })
     status.append('\n'+request.id)
     if(rows.length&&rows.every(r=>['delivered','archived','deleted'].includes(r.state)&&!['unknown','missing'].includes(r.alert)&&r.wake!=='missing'))
       api.legacy.removeItem(draftKey)
   }
   input.oninput=ref.oninput=()=>api.legacy.setItem(draftKey,JSON.stringify({text:input.value,ref:ref.value}))
   if(draft.id){
     if(draft.lead)lead.value=draft.lead
     pid.value=draft.pid
     for(const [id,c] of targets)c.checked=draft.notify?.includes(id)||false
     freeze(draft)
     if(draft.kind)lookup(draft,'已有待核提交')
     else status.textContent='旧版缺少完整名单，请按原号人工核对 '+draft.id
   }
   body.append(el('p','',members.map(m=>m.staff).join(' · ')),el('p','',task),pid)
   if(members.length>1)body.append(lead)
   body.append(input,ref)
   if(!draft.id)references(body,ref)
   body.append(picks,send,status)
 }

 function team(){
   const {body}=overlay('团队 · '+people.length+' 人')
   const q=el('input'),list=el('div','list')
   q.placeholder='查工号、项目、职责或任务'
   const draw=()=>{
     list.replaceChildren()
     for(const p of people){
       const caption=[p.staff,p.pid||'System',p.role].join(' · ')
       if(![caption,...p.tasks.map(t=>t.title)].join(' ').toLowerCase().includes(q.value.trim().toLowerCase()))continue
       list.append(button(caption+'　'+p.tasks.length+' 项',()=>{
         close();pinned.add(p.id);open.add(p.id);render();locate(p.id)
       }))
     }
     if(!list.children.length)list.textContent='未找到成员'
   }
   q.oninput=draw;body.append(q,list);draw();q.focus()
 }
 async function rooms(){
   const view=overlay('CAT · 讨论房')
   view.body.textContent='读取中…'
   const list=await api.ask('cat','')
   if(!view.valid())return
   view.body.textContent=list.rooms.length?'':'暂无讨论'
   for(const room of list.rooms)view.body.append(button(room.title+' · '+room.message_count,async()=>{
     const thread=overlay(room.title)
     const key='paoe.system.cat.'+room.id
     const draft=JSON.parse(api.legacy.getItem(key)||'{}')
     const body=el('textarea'),log=el('div'),status=el('div','line'),quote=el('div','row')
     body.value=draft.body||'';body.placeholder='在当前房间继续讨论…'
     let pending=draft.id||'',reply=draft.reply||''
     function save(){
       if(body.value||pending||reply)api.legacy.setItem(key,JSON.stringify({body:body.value,id:pending,reply}))
       else api.legacy.removeItem(key)
       body.readOnly=!!pending;send.disabled=!!pending||!body.value.trim()
       quote.replaceChildren()
       if(reply){
         quote.append('回复 '+reply)
         if(!pending)quote.append(button('取消回复',()=>{reply='';save()}))
       }
     }
     async function read(){
       const result=await api.ask('cat',room.id)
       if(!thread.valid())return
       log.replaceChildren()
       for(const m of result.messages){
         const block=el('section','entry')
         block.append(el('b','',m.sender_id+' · '+m.seq),button('回复',()=>{
           if(!pending){reply=m.id;save();body.focus()}
         }),el('div','line',m.body))
         log.append(block)
       }
       if(!result.messages.length)log.textContent='暂无消息'
       if(pending){
         const found=result.messages.find(m=>m.id===pending&&m.sender_id==='human')
         status.textContent=found?'已在原房间读到第 '+found.seq+' 条':'请核对原号，未确认送达 · '+pending
         if(found)pending=reply=body.value=''
       }
       save()
     }
     const send=button('发送到原房间 · 不提醒',async()=>{
       if(pending||!body.value.trim())return
       pending='board-'+win.crypto.randomUUID().replaceAll('-','')
       save()
       status.textContent='核对原号 '+pending
       await api.ask('cat_post',{id:pending,room:room.id,body:body.value,reply})
       await read()
     })
     body.oninput=save
     thread.body.append(button('刷新原房',read),log,quote,body,send,status)
     save();await read()
   }))
 }
 async function legacy(){
   const {body}=overlay('旧版记录 · 只读')
   for(const window of await api.ask('windows')){
     const section=el('details')
     section.append(el('summary','','旧窗口 · '+window.root+' · '+window.name))
     for(const [key,value] of Object.entries(window.items)){
       const entry=el('details')
       const label=key.startsWith('poe.cat.draft.')?'CAT 草稿':key.startsWith('poe.collab.')?'协作草稿':
         key.includes(':layout')?'布局':key.includes(':receipts:')?'回执':'展示'
       entry.append(el('summary','',label+' · '+key),el('pre','',value))
       section.append(entry)
     }
     body.append(section)
   }
   for(const key of Object.keys(api.legacy).filter(k=>k.startsWith('poe.cat.draft.'))){
     const entry=el('details')
     entry.append(el('summary','','CAT 草稿 · '+key.slice(14)),el('pre','',api.legacy.getItem(key)))
     body.append(entry)
   }
   for(const pid of Object.keys(data.roots)){
     const group=el('details');group.append(el('summary','',pid))
     for(const key of Object.keys(api.legacy)){
       if(!key.startsWith('paoe-board:'+pid+':')&&!key.startsWith('paoe-board-readonly:'+pid+':')&&key!=='poe.collab.'+pid)continue
       const record=el('details')
       const value=api.legacy.getItem(key)
       record.append(el('summary','',key),el('pre','',value))
       if(key.endsWith(':layout:v2')){
         const old=JSON.parse(value)
         for(const [staff,refs] of Object.entries(old.members||{})){
           const p=people.find(a=>a.staff===staff&&a.pid===pid)
           if(!p||!cards.has(p.id)||refs.length!==1||!old.points[refs[0]])continue
           const point=old.points[refs[0]]
           record.append(button('采用 '+staff+' 的旧坐标 ('+Math.round(point.x)+', '+Math.round(point.y)+')',async()=>{
             position(await api.ask('place',{id:p.id,x:point.x,y:point.y}));close();locate(p.id)
           }))
         }
       }
       group.append(record)
     }
     group.append(button('查看历史展示',async()=>{
       const view=overlay(pid+' · 旧版展示')
       const items=await api.ask('legacy',pid)
       if(!items.length)view.body.textContent='未配置或无旧展示'
       for(const item of items){
         view.body.append(el('h3','',item.label||item.home+' · '+item.task))
         view.body.append(el('p','',[item.home,item.task,item.version,item.review?'原件有审阅请求':'展示'].filter(Boolean).join(' · ')))
         for(const block of item.blocks)view.body.append(block.ref?button(block.text,()=>preview(pid,block.ref)):el('p','',block.text))
       }
     }))
     body.append(group)
   }
 }
 function markdown(body,d,scope){
   const nodes=[]
   for(const line of d.text.split(/\r?\n/)){
     const row=el(/^#/.test(line)?'h3':'div','line')
     let end=0
     for(const m of line.matchAll(/\[([^\]]+)\]\((<[^>]+>|[^)]+)\)/g)){
       row.append(line.slice(end,m.index),button(m[1],()=>preview(d.pid,m[2].replace(/^<|>$/g,''),d.name,scope)))
       end=m.index+m[0].length
     }
     row.append(line.slice(end));body.append(row);nodes.push(row)
   }
   if(d.anchor){
     const target=nodes.find(n=>n.textContent.replace(/^#+\s*/,'')===d.anchor)
     if(target)target.scrollIntoView({block:'nearest'})
     else body.prepend(el('p','','未找到原章节 · '+d.anchor))
   }
 }
 // The side panel reads the authors' own sources only when opened.
 function fold(parent,label,load){
   const box=el('details'),content=el('div')
   box.append(el('summary','',label),content);parent.append(box)
   box.ontoggle=async()=>{
     if(!box.open)return
     const part=el('div','', '正在读取…')
     content.replaceChildren(part)
     try{await load(part)}catch(e){part.textContent=e.message||String(e)}
   }
   return box
 }
 // Display the author's own headings and quotes. No inferred decisions or required template.
 function story(host,d){
   if(d.kind!=='md'){host.append(el('div','line',d.text));return}
   let block=host
   for(const line of d.text.split(/\r?\n/)){
     if(!line.trim())continue
     const heading=line.match(/^(#{1,6})\s+(.+)/)
     if(heading){
       if(heading[1]==='##'){
         block=el('section','turn')
         host.append(block)
       }
       block.append(el(heading[1]==='#'?'h2':'h3','',heading[2]))
       continue
     }
     const row=el(line.startsWith('>')?'blockquote':'p','line')
     const text=line.replace(/^> ?/,'')
     let end=0
     for(const m of text.matchAll(/\*\*(.+?)\*\*|\[([^\]]+)\]\((<[^>]+>|[^)]+)\)/g)){
       row.append(text.slice(end,m.index))
       if(m[1])row.append(el('b','',m[1]))
       else row.append(button(m[2],()=>preview(d.pid,m[3].replace(/^<|>$/g,''),d.name)))
       end=m.index+m[0].length
     }
     row.append(text.slice(end));block.append(row)
   }
 }
 async function readDraft(host,doc){
   const draft=await api.ask('preview',{pid:doc.pid,ref:doc.url})
   host.replaceChildren()
   if(draft.text==null){host.textContent='原稿已迁移，可在下方查交付时的原文。';return}
   story(host,draft)
 }
 async function intent(body,source,pid){
   const authors=await api.ask('intent',source)
   body.replaceChildren()
   if(!authors.length)body.append(el('p','',source.task?'这项任务已退出当前待办。':'当前没有任务关联这件作品。'))
   for(const a of authors){
     const group=el('section','intent')
     body.append(group)
     group.append(el('div','byline',a.staff+'　/　'+a.title))
     const current=a.drafts.at(-1)
     if(current){
       const main=el('div','story','正在读取原稿…')
       group.append(main)
       readDraft(main,current).catch(e=>{main.textContent=e.message})
     }else{
       if(a.body)group.append(el('div','line',a.body))
       if(a.plan)group.append(el('div','quiet','当前打算'),el('div','line',a.plan))
       group.append(el('p','quiet','作者尚未关联独立稿。'))
     }
     for(const doc of a.drafts){
       if(doc!==current)fold(group,doc.name.split('/').pop(),part=>readDraft(part,doc))
     }
     if(a.stages.length)fold(group,'交付时的原文',part=>{
       part.replaceChildren()
       for(const {snapshot,result,file} of a.stages){
         fold(part,result,async text=>{
           const saved=await api.ask('intent',{...source,snapshot})
           text.replaceChildren(el('small','',file),el('div','line',saved.text))
         })
       }
     })
   }
   if(pid)fold(body,'你的批注与决定',async part=>{
     const rows=await api.ask('history',{pid,work:source.work})
     part.textContent=rows.length?'':'这件作品还没有批注。'
     for(const r of rows)part.append(el('small','',r.at.slice(0,19).replace('T',' ')+' · '+r.kind),el('div','line',r.text))
   })
 }
 function showIntent(source,name,pid){
   const view=overlay('意图稿 · '+name,true)
   view.body.textContent='正在读取…'
   return intent(view.body,source,pid)
 }
 async function preview(pid,ref,base='',scope=null,compare=false){
   const d=await api.ask('preview',{pid,ref,base})
   const view=overlay((d.pid||'外部')+' · '+(d.name||ref),true)
   if(scope){
     // Keep the original preview and comment form mounted while comparing.
     const reading=el('div','reading')
     const source=scope.task?{task:scope.task}:{work:scope.work}
     const draft=fold(reading,'意图稿',part=>intent(part,source))
     view.body.replaceWith(reading)
     reading.append(view.body)
     draft.open=compare
   }
   const address=new URL(d.url)
   const positioned=address.protocol==='file:'&&(address.search||address.hash)
   const launch=()=>api.open(d,!!positioned)
   if(positioned){
     const line=el('div','line','此链接带有参数或章节。复制到浏览器可保留定位。仅打开文件会从文件默认位置开始。 ')
     line.append(button('复制完整链接',async e=>{
       const btn=e.currentTarget
       await win.navigator.clipboard.writeText(d.url)
       btn.textContent='已复制'
     }))
     view.body.append(line)
   }
   view.bar.insertBefore(button(positioned?'仅打开文件 ↗':'外开 ↗',launch),view.bar.lastChild)
   if(d.kind==='relocated'){
     view.body.append(el('p','','原入口已迁移。请外开原版，保留配套文件的相对位置。'),el('p','line',decodeURI(d.url)))
     return
   }
   if(d.kind==='md')markdown(view.body,d,scope)
   else if(d.kind==='txt')view.body.append(el('pre','',d.text))
   else if(d.kind==='url')view.body.append(button('在浏览器打开 '+d.url,launch))
   else if(d.kind==='pdf')view.body.append(el('p','line','请从上方打开 PDF'))
   else if(['html','htm'].includes(d.kind)){
     // Obsidian cannot frame file: URLs. Keep the page opaque, including its scripts.
     const frame=el('iframe')
     frame.title=d.name;frame.setAttribute('sandbox','allow-scripts')
     const policy='<meta http-equiv="Content-Security-Policy" content="default-src \'none\'; script-src \'unsafe-inline\'; style-src \'unsafe-inline\'; img-src data: blob:; media-src data: blob:; font-src data:; base-uri \'none\'; form-action \'none\'">'
     const loc=JSON.stringify(d.anchor).replaceAll('<','\\u003c')
     const scroll=d.anchor?'<script>addEventListener("load",()=>document.getElementById('+loc+')?.scrollIntoView())</script>':''
     frame.srcdoc='<!doctype html>'+policy+d.text.replace(/^\s*<!doctype[^>]*>/i,'')+scroll
     view.body.append(el('small','','单页预览 · 如需配套文件、网址参数或完整演示，请点外开'),frame)
   }else{
     const tag=['mp4','webm'].includes(d.kind)?'video':['mp3','wav'].includes(d.kind)?'audio':'img'
     const types={jpg:'image/jpeg',mp3:'audio/mpeg'}
     const type=types[d.kind]||(tag==='img'?'image':tag)+'/'+d.kind
     const media=el(tag);media.controls=true;media.title=d.name
     const hint=el('p','line','正在读取媒体，亦可直接外开')
     view.body.append(hint)
     let bytes
     try{bytes=await api.mediaBytes(d.path)}
     catch(e){hint.textContent='无法读取媒体，请核对原件或点外开';throw e}
     if(!view.valid())return
     const url=win.URL.createObjectURL(new win.Blob([bytes],{type}))
     d.fingerprint=async()=>Array.from(new Uint8Array(await win.crypto.subtle.digest('SHA-256',bytes)),v=>v.toString(16).padStart(2,'0')).join('')
     mediaUrls.add(url)
     media.onerror=()=>{hint.textContent='此媒体无法预览，请点外开';media.remove()}
     media.onload=media.onloadeddata=()=>hint.remove()
     media.src=url;view.body.append(media)
   }
   if(scope&&api.annotate)api.annotate({view,d,source:{pid,ref,base},scope,people,projects:Object.keys(data.roots),api,el,button,error,showDelivery})
 }
 function taskIntent(p,t){
   return button('意图稿',()=>showIntent({task:p.id+'/'+t.id},t.title))
 }
 function detail(c,p){
   const box=el('div','detail')
   for(const task of p.tasks){
     const section=el('section','entry')
     section.append(el('div','meta',task.id+' · '+(task.state==='waiting'?'等待':'未完')),el('h3','',task.title))
     for(const value of [task.plan,task.waiting,task.result])if(value)section.append(el('p','',value))
     for(const link of task.links){
       const target=people.find(a=>a.id===link.home)
       section.append(button((link.kind==='wait'?'等待 ':'分工 ')+(target?.staff||link.home)+' ↗',()=>{
         if(!target?.tasks.some(t=>t.id===link.task))throw Error('原关联未读到 · '+link.task)
         open.add(target.id);render();locate(target.id)
       }))
     }
     section.append(button('留言',()=>contact([p.id],p.id+'/'+task.id)))
     section.append(button('邀请加入',()=>{
       const ids=[...new Set([p.id,...selected])]
       if(ids.length<2)throw Error('请按 Ctrl 选中要加入的成员')
       contact(ids,p.id+'/'+task.id,true)
     }))
     section.append(taskIntent(p,task))
     if(task.present)section.append(button('看成果 ↗',()=>preview(p.pid,task.present,'',{pid:p.pid,work:task.work,task:p.id+'/'+task.id})))
     if(task.artifact_ref)section.append(button('本次交付 ↗',()=>preview(p.pid,task.artifact_ref)))
     box.append(section)
   }
   const raw=el('details');raw.append(el('summary','','完整 TODO 原文'))
   raw.ontoggle=async()=>{if(raw.open&&raw.children.length===1){
     try{raw.append(el('pre','',await api.ask('member',p.id)))}catch(e){error(e)}
   }}
   box.append(raw);c.append(box)
 }
 function person(p){
   const node=el('section','node'),main=el('div','main'),art=el('div','art'),content=el('div')
   art.innerHTML=api.cat(p.staff)
   const identity=el('div','identity'),label=el('span')
   label.append(el('b','',p.staff),el('i','role',p.role||p.pid));label.title=p.role
   const state=p.error?'不可读':p.presence==='active'?'活跃':p.presence==='sleeping'?(p.tasks.some(t=>t.waiting)?'休眠 · 等待':'休眠'):'未自报'
   identity.append(label,el('small','',state))
   const focus=p.tasks.find(t=>t.id===p.focus)
   const title=el('h2','',focus?.title.replace(/^claim: /,'')||(p.tasks.length===1?p.tasks[0].title.replace(/^claim: /,''):p.tasks.length?p.tasks.length+' 项未完 · 未指定焦点':'暂无未完事项'))
   title.title=title.textContent
   const plan=el('p','summary',p.error||focus?.plan||focus?.waiting||(p.tasks.length===1?'未指定焦点 · '+(p.tasks[0].waiting||p.tasks[0].plan):p.tasks.map(t=>t.title).join(' · '))||p.role)
   plan.title=plan.textContent
   const ops=el('div','ops')
   const expand=button((open.has(p.id)?'收起':'展开')+' TODO ('+p.tasks.length+')',()=>{
     if(open.has(p.id))open.delete(p.id);else open.add(p.id)
     render()
   })
   expand.setAttribute('aria-expanded',open.has(p.id));expand.append(el('i','chev'));ops.append(expand)
   const current=focus||(p.tasks.length===1?p.tasks[0]:null)
   if(current)ops.append(taskIntent(p,current))
   if(current?.present)ops.append(button('成果 ↗',()=>preview(p.pid,current.present,'',
     {pid:p.pid,work:current.work,task:p.id+'/'+current.id})))
   else if(p.tasks.some(t=>t.waiting))ops.append(el('span','total','有等待'))
   content.append(identity,title,plan,ops)
   main.oncontextmenu=ev=>{ev.preventDefault();contact([p.id])}
   main.append(art,content,el('i','pin west'),el('i','pin east'));node.append(main)
   if(open.has(p.id))detail(node,p)
   return node
 }
 function paths(){
   wire.replaceChildren()
   const W=400,collab=[],works=[],used=[]
   const trim=pts=>pts.filter((p,i)=>!i||Math.abs(p[0]-pts[i-1][0])>.001||Math.abs(p[1]-pts[i-1][1])>.001)
   const segments=pts=>{
     pts=trim(pts);const out=[]
     for(let i=1;i<pts.length;i++)out.push([pts[i-1][0],pts[i-1][1],pts[i][0],pts[i][1]])
     return out
   }
   // Two orthogonal segments share an edge only when collinear with positive overlap;
   // a crossing point does not count.
   const share=(a,b)=>{
     const ah=Math.abs(a[1]-a[3])<.01,bh=Math.abs(b[1]-b[3])<.01
     if(ah!==bh)return false
     if(ah)return Math.abs(a[1]-b[1])<.5&&
       Math.min(Math.max(a[0],a[2]),Math.max(b[0],b[2]))-Math.max(Math.min(a[0],a[2]),Math.min(b[0],b[2]))>.5
     return Math.abs(a[0]-b[0])<.5&&
       Math.min(Math.max(a[1],a[3]),Math.max(b[1],b[3]))-Math.max(Math.min(a[1],a[3]),Math.min(b[1],b[3]))>.5
   }
   const clear=pts=>{
     const own=segments(pts)
     return !own.some(s=>used.some(u=>share(s,u)))
   }
   const number=n=>Math.round(n*100)/100
   const draw=(pts,width,dashed)=>{
     const p=trim(pts)
     let d='M'+number(p[0][0])+' '+number(p[0][1])
     for(let i=1;i<p.length;i++){
       const [x,y]=p[i],[px,py]=p[i-1]
       d+=Math.abs(y-py)<.01?'H'+number(x):'V'+number(y)
     }
     const path=doc.createElementNS(wire.namespaceURI,'path')
     path.setAttribute('d',d);path.setAttribute('stroke-width',width)
     if(dashed)path.setAttribute('stroke-dasharray','5 4')
     wire.append(path);used.push(...segments(p))
   }
   for(const [a,b,dashed] of graph){
     const l=cards.get(a),r=cards.get(b)
     if(!l||!r||a===b)continue
     const wa=String(a).startsWith('work:'),wb=String(b).startsWith('work:')
     if(wa||wb){
       const ownerKey=wa?b:a,key=wa?a:b
       works.push({ownerKey,owner:cards.get(ownerKey),work:cards.get(key),dashed})
     }else collab.push([l,r,dashed])
   }
   // Collaboration lines stay thick and keep their midpoint routes, including wait dashes.
   for(const [l,r,dashed] of collab){
     const from=l.x<r.x?l:r,to=l.x<r.x?r:l
     const x1=from.x+W,x2=to.x,y1=from.y+from.anchor,y2=to.y+to.anchor
     const mid=(x1+x2)/2,outer=Math.max(x1,x2+W)+16
     draw(x2>x1?[[x1,y1],[mid,y1],[mid,y2],[x2,y2]]:[[x1,y1],[outer,y1],[outer,y2],[x2+W,y2]],'2.4',dashed)
   }
   const groups=new Map()
   for(const e of works){
     const {owner,work}=e
     const gapRight=work.x-(owner.x+W),gapLeft=owner.x-(work.x+W)
     if(gapRight>=16){e.side='east';e.across=true;e.tx=work.x}
     else if(gapLeft>=16){e.side='west';e.across=true;e.tx=work.x+W}
     else if(work.x+W/2>=owner.x+W/2){e.side='east';e.across=false;e.tx=work.x+W}
     else{e.side='west';e.across=false;e.tx=work.x}
     const key=e.ownerKey+'|'+e.side
     if(!groups.has(key))groups.set(key,[])
     groups.get(key).push(e)
   }
   const portOffsets=n=>{
     const step=Math.min(14,84/Math.max(1,Math.ceil(n/2))),vals=[]
     for(let i=1;i<=Math.ceil(n/2);i++)vals.push(i*step,-i*step)
     return vals.slice(0,n).sort((a,b)=>a-b)
   }
   const firstRoute=(e,sx,sy,ty)=>{
     if(e.across){const mid=(sx+e.tx)/2;return [[sx,sy],[mid,sy],[mid,ty],[e.tx,ty]]}
     const dir=e.side==='east'?1:-1
     const base=e.side==='east'?Math.max(sx,e.tx):Math.min(sx,e.tx)
     return [[sx,sy],[base+dir*16,sy],[base+dir*16,ty],[e.tx,ty]]
   }
   const cleanRoute=(e,sx,sy,ty)=>{
     if(e.across){
       const lo=Math.min(sx,e.tx),hi=Math.max(sx,e.tx),mid=(sx+e.tx)/2
       for(let d=0;d<(hi-lo)/2;d+=4){
         for(const lane of d?[mid+d,mid-d]:[mid]){
           if(lane<=lo+3||lane>=hi-3)continue
           const pts=[[sx,sy],[lane,sy],[lane,ty],[e.tx,ty]]
           if(clear(pts))return pts
         }
       }
       return null
     }
     const dir=e.side==='east'?1:-1
     const base=e.side==='east'?Math.max(sx,e.tx):Math.min(sx,e.tx)
     for(let k=0;k<64;k++){
       const lane=base+dir*(16+k*8),pts=[[sx,sy],[lane,sy],[lane,ty],[e.tx,ty]]
       if(clear(pts))return pts
     }
     return null
   }
   // A work line leaves its owning agent edge at its own port, never at the
   // collaboration pin, and takes a lane clear of every collaboration segment.
   for(const list of groups.values()){
     list.sort((a,b)=>(a.work.y+a.work.anchor)-(b.work.y+b.work.anchor)||a.work.x-b.work.x)
     const pref=portOffsets(list.length),portYs=[],pool=[]
     for(let i=1;i<=8;i++)for(const sign of [1,-1])pool.push(sign*i*12)
     for(let idx=0;idx<list.length;idx++){
       const e=list[idx],owner=e.owner,sx=e.side==='east'?owner.x+W:owner.x,ty=e.work.y+e.work.anchor
       let route=null,sy=0
       for(const off of [pref[idx],...pool]){
         sy=owner.y+owner.anchor+off
         if(portYs.some(y=>Math.abs(y-sy)<.5)||sy<owner.y+4||sy>owner.y+owner.anchor*2-4)continue
         route=cleanRoute(e,sx,sy,ty)
         if(route)break
       }
       if(!route){sy=owner.y+owner.anchor+pref[idx];route=firstRoute(e,sx,sy,ty)}
       portYs.push(sy);draw(route,'1.1',e.dashed)
     }
   }
 }
 function position(rows){
   data.layout=rows
   const placed=[]
   for(const [key,c] of [...cards].sort((a,b)=>a[1].baseY-b[1].baseY)){
     const pos=rows[key]
     if(pos){c.x=pos.x;c.baseY=pos.y}
     c.y=c.baseY
     for(const other of placed){
       if((other.y!==other.baseY||other.node.querySelector('.detail'))&&Math.abs(c.x-other.x)<400&&c.y<other.y+other.node.offsetHeight+32)
         c.y=other.y+other.node.offsetHeight+32
     }
     c.node.style.left=c.x+'px';c.node.style.top=c.y+'px'
     placed.push(c)
   }
   paths()
 }
 function render(){
   const docs=new Map(),active=people.filter(p=>p.tasks.length||p.presence==='active'||p.error||pinned.has(p.id))
   const cols=Math.min(3,Math.max(1,Math.floor(stage.clientWidth/440)))
   const measure=[]
   graph=[]
   for(const p of active){
     for(const t of p.tasks){
       for(const edge of t.links)if(active.some(a=>a.id===edge.home&&a.tasks.some(q=>q.id===edge.task)))
         graph.push([p.id,edge.home,edge.kind==='wait'])
       if(!t.present)continue
       const key='work:'+t.work
       if(!docs.has(key))docs.set(key,{pid:p.pid,ref:t.present,people:new Set()})
       docs.get(key).people.add(p.staff)
       graph.push([p.id,key,false])
     }
   }
   graph=[...new Map(graph.map(e=>[JSON.stringify(e),e])).values()]
   const old=cards.size?new Map(cards):null
   cards.clear()
   const proposed=new Map(),byStaff=new Map(active.map(p=>[p.staff,p.id]))
   let line=0
   const group=(key,col,offset)=>{
     if(proposed.has(key))return
     const left=col*475
     let y=line+offset
     proposed.set(key,{left,y})
     y+=255
     for(const [k,d] of docs){
       if(proposed.has(k)||byStaff.get([...d.people][0])!==key)continue
       proposed.set(k,{left,y});y+=122
     }
     return y
   }
   // Place connected people before unrelated roster entries. Every new work
   // starts under an actual contributor. Saved geometry always wins.
   for(const p of active){
     if(proposed.has(p.id))continue
     const peers=active.filter(a=>a.id!==p.id&&!proposed.has(a.id)&&graph.some(e=>e[0]===p.id&&e[1]===a.id))
     if(!peers.length)continue
     const center=cols===3?1:0
     const ys=[group(p.id,center,0)]
     let sides=[...Array(cols).keys()].filter(k=>k!==center)
     for(const col of sides)if(peers.length)ys.push(group(peers.shift().id,col,cols===3?202:0))
     line=Math.max(...ys)+42
   }
   let ends=[]
   for(const p of active)if(!proposed.has(p.id)){
     ends.push(group(p.id,ends.length,0))
     if(ends.length===cols){line=Math.max(...ends)+42;ends=[]}
   }
   function put(id,node,label,index){
     const pos=data.layout[id]||old?.get(id)
     let left=pos?.x,upper=pos?.baseY??pos?.y
     if(left==null){
       const nodeHeight=node.classList.contains('work')?84:214
       const initial=proposed.get(id)
       left=initial.left;upper=initial.y
       while([...Object.values(data.layout),...cards.values()].some(o=>
          Math.abs(o.x-left)<430&&upper<(o.baseY??o.y)+(o.height||o.node?.offsetHeight||214)+22&&
          upper+nodeHeight+22>(o.baseY??o.y)))upper+=122
     }
     node.dataset.node=id;node.classList.toggle('selected',selected.has(id))
     const prior=old?.get(id)
     if(prior&&prior.label===label&&prior.signature===index)node=prior.node
     else if(prior)prior.node.replaceWith(node)
     else scene.append(node)
     cards.set(id,{node,x:left,y:upper,baseY:upper,label,signature:index,anchor:node.classList.contains('work')?node.offsetHeight/2:107})
   }
   for(const p of active)put(p.id,person(p),p.staff,JSON.stringify([p,open.has(p.id)]))
   for(const [id,d] of docs){
     const node=el('section','node work')
     const label=[...d.people].join(' · ')
     const work=id.slice(5),name=d.ref.split('/').pop(),pid=d.pid||work.match(/^([0-9]+)\//)?.[1]||''
     const head=el('div','work-head')
     head.append(el('small','clip',pid?label+'　／　'+pid:label),
       button('意图稿',()=>showIntent({work},name,pid)),
       button('对照',()=>preview(d.pid,d.ref,'',{pid,work},true)))
     node.append(head,button(name+' ↗',()=>preview(d.pid,d.ref,'',{pid,work})),el('i','pin west'),el('i','pin east'))
     put(id,node,label,d.ref)
   }
   if(old)for(const [id,c] of old)if(!cards.has(id))c.node.remove()
   position(data.layout)
   for(const [id,c] of cards){
     const row={id,x:c.x,y:c.baseY,width:c.node.offsetWidth,height:c.node.offsetHeight,label:c.label,
       links:[...new Set(graph.filter(e=>e[0]===id||e[1]===id).map(e=>e[0]===id?e[1]:e[0]))]}
     const prev=data.layout[id]
     if(!prev||['label','height','width','links'].some(k=>JSON.stringify(prev[k])!==JSON.stringify(row[k])))measure.push(row)
   }
   if(measure.length)api.ask('measure',measure).then(rows=>{if(!dead)position(rows)}).catch(error)
   count.textContent=active.length+' 位成员　／　'+docs.size+' 件成果'
   if(first&&cards.size){first=false;scale=Math.min(1,(stage.clientWidth-30)/400);x=(stage.clientWidth-((cols-1)*475+400)*scale)/2;transform()}
 }
 function update(snapshot){
   data=snapshot;people=data.people
   alert.textContent=Object.entries(data.errors).map(([id,v])=>id+' · '+v).join('　')
   render()
 }
 stage.onpointerdown=e=>{
   if(e.button!==0||e.target.closest('button,details,.detail'))return
   const n=e.target.closest('[data-node]'),key=n?.dataset.node,c=cards.get(key)
   if(c)select(key,e.ctrlKey||e.metaKey)
   drag={key,c,ox:e.clientX,oy:e.clientY,x:c?c.x:x,y:c?c.y:y,multi:e.ctrlKey||e.metaKey}
   stage.setPointerCapture(e.pointerId)
 }
 stage.onpointermove=e=>{
   if(!drag)return
   const {c,ox,oy}=drag
   const dx=e.clientX-ox,dy=e.clientY-oy
   if(!drag.moved&&Math.hypot(dx,dy)<4)return
   drag.moved=true
   if(c){
     c.x=drag.x+dx/scale;c.y=drag.y+dy/scale
     c.node.style.left=c.x+'px';c.node.style.top=c.y+'px';paths()
   }else{x=drag.x+dx;y=drag.y+dy;transform()}
 }
 stage.onpointerup=async()=>{
   const move=drag;drag=null
   if(!move)return
   // Pointer capture also sends node drags here. Only a plain tap on free space dismisses the panel.
   if(!move.c){
     if(!move.moved&&!move.multi&&!panel.hidden)close()
     return
   }
   if(!move.moved)return
   try{position(await api.ask('place',{id:move.key,x:move.c.x,y:move.c.y}))}
   catch(e){position(data.layout);error(e)}
 }
 stage.onpointercancel=()=>{drag=null;position(data.layout)}
 stage.onwheel=e=>{
   if(e.target.closest('.detail')&&!e.ctrlKey)return
   e.preventDefault()
   const rect=stage.getBoundingClientRect()
   if(e.ctrlKey||e.metaKey)magnify(scale*Math.exp(-e.deltaY*.004),e.clientX-rect.left,e.clientY-rect.top)
   else{x-=e.deltaX;y-=e.deltaY;transform()}
 }
 stage.tabIndex=0;shell.onkeydown=e=>{
   if(e.key==='Escape')close()
   if(e.key.toLowerCase()==='f'&&!e.target.closest('input,textarea')&&!e.ctrlKey&&!e.metaKey)fit()
 }
 return {update,error,position,dispose(){dead=true;close();shell.remove()}}
}
