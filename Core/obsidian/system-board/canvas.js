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
 const highlightNote=el('div','highlight-note');highlightNote.hidden=true;highlightNote.setAttribute('role','status');stage.append(highlightNote)
 const brand=el('div','row');brand.append(el('b','','PAOE'),el('span','','／'),el('strong','','System 画板'))
 brand.title='收起侧栏，返回画板'
 brand.style.cursor='pointer'
 brand.onclick=()=>{if(!panel.hidden)close()}
 top.append(brand,nav);panel.hidden=true;alert.onclick=()=>alert.textContent=''
 shell.append(top,stage,foot,panel,alert);root.append(shell)
 const cards=new Map(),open=new Set(),selected=new Set(),pinned=new Set()
 let data,graph=[],people=[],scale=1,x=34,y=56,first=true,drag,tap,epoch=0,history=[],dead=false
 let signal={nodes:[],set:new Set(),note:''}
 let linked=null
 const zoom=button('100%',()=>magnify(1))
 nav.append(button('成员',team),button('协作',()=>contact([...selected])),button('CAT',rooms),button('记忆',()=>api.memory()),button('旧版记录',legacy),button('刷新',async()=>api.refresh()),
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
   stage.scrollTo(0,0)
   const rows=[...cards.values()]
   const left=Math.min(...rows.map(c=>c.x)),upper=Math.min(...rows.map(c=>c.y))
   const w=Math.max(...rows.map(c=>c.x+c.node.offsetWidth))-left+60
   const h=Math.max(...rows.map(c=>c.y+c.node.offsetHeight))-upper+60
   scale=Math.min(1,stage.clientWidth/w,stage.clientHeight/h)
   x=(stage.clientWidth-w*scale)/2+(30-left)*scale
   y=(stage.clientHeight-h*scale)/2+(30-upper)*scale
   transform()
 }
 function locate(key,choose=true){
   const c=cards.get(key)
   if(!c)throw Error('节点暂不可读')
   // Tab navigation can scroll the clipping viewport as well as the scene.
   stage.scrollTo(0,0)
   scale=Math.min(1,(stage.clientWidth-30)/400)
   x=(stage.clientWidth-400*scale)/2-c.x*scale
   y=Math.max(14,(stage.clientHeight-c.node.offsetHeight*scale)/2)-c.y*scale
   transform()
   if(choose)select(key,false)
 }
 // A shared link navigates only. Recipients, Current and saved CLI highlights
 // belong to their original actions and must survive a jump.
 function focusTarget(target){
   const [who,task,...extra]=target.split('/')
   const matches=people.filter(p=>p.id===who||p.staff===who)
   if(!who||matches.length!==1||matches[0].error)throw Error('无法定位成员 · '+who)
   const p=matches[0]
   if(extra.length||task!==undefined&&!p.tasks.some(t=>t.id===task))throw Error('未找到在办任务 · '+target)
   if(!panel.hidden)close()
   linked={id:p.id,task}
   if(task)open.add(p.id)
   if(!cards.has(p.id))pinned.add(p.id)
   render()
   locate(p.id,false)
   if(!task)return
   const row=cards.get(p.id).node.querySelector('.linked-task')
   const detail=row.parentElement
   detail.scrollTop=row.offsetTop-detail.offsetTop
   // A short pane may show only the member header. Bring the task title up.
   const top=row.getBoundingClientRect().top-stage.getBoundingClientRect().top
   if(top>stage.clientHeight/2){y+=stage.clientHeight/3-top;transform()}
 }
 function select(key,add){
   const remove=selected.has(key)
   if(!add)selected.clear()
   if(add&&remove)selected.delete(key);else selected.add(key)
   for(const [id,c] of cards)c.node.classList.toggle('selected',selected.has(id))
 }
 function applyHighlight(){
   for(const [id,c] of cards){
     c.node.classList.toggle('highlighted',id===linked?.id||signal.set.has(id)||(!id.startsWith('work:')&&signal.set.has(c.label)))
     for(const row of c.node.querySelectorAll('.entry'))row.classList.toggle('linked-task',id===linked?.id&&row.dataset.task===linked.task)
   }
   highlightNote.textContent=signal.note
   highlightNote.hidden=!signal.note.trim()
 }
 function showHighlight(value){
   const raw=value&&typeof value==='object'?value:{}
   const nodes=[...new Set(Array.isArray(raw.nodes)?raw.nodes.filter(n=>typeof n==='string'&&n):[])]
   const note=typeof raw.note==='string'?raw.note:''
   signal={nodes,set:new Set(nodes),note}
   applyHighlight()
 }
 function clearHighlight(){
   if(linked){linked=null;applyHighlight();return}
   if(!signal.nodes.length&&!signal.note.trim())return
   showHighlight({nodes:[],note:''})
   if(api.highlightClear)Promise.resolve().then(()=>api.highlightClear()).catch(error)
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
         if(seq===key)read.append(el('pre','',book?.body||'本机还没有登记工具。'))
         return
       }
       const list=await lib.methods(kind)
       if(seq!==key)return
       if(!list.length)items.textContent=kind==='tool'?'还没有登记工具。':
        '还没有可选的'+title+'。添加后执行 paos library catalog '+kind+' --root "'+title+'库路径" 更新目录。'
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
       const row=button(caption+'　'+p.tasks.length+' 项',()=>{
         close();pinned.add(p.id);open.add(p.id);render();locate(p.id)
       })
       const state=el('span','',' · '+status(p))
       state.dataset.personState=p.id
       row.append(state)
       list.append(row)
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
     const notice=el('label','row cat-notice'),notify=el('input')
     notify.type='checkbox'
     notice.append(notify,'同时提醒房内参与者')
     body.value=draft.body||'';body.placeholder='在当前房间继续讨论…'
     let pending=draft.id||'',reply=draft.reply||''
     function save(){
       if(body.value||pending||reply)api.legacy.setItem(key,JSON.stringify({body:body.value,id:pending,reply}))
       else api.legacy.removeItem(key)
       body.readOnly=!!pending;send.disabled=!!pending||!body.value.trim()
       notify.disabled=!!pending
       send.textContent=notify.checked?'发送并提醒房内参与者':'发送到原房间 · 不提醒'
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
     const send=button('',async()=>{
       if(pending||!body.value.trim())return
       // An offline draft has never been submitted. Do not freeze it as pending.
       api.requireCat()
       // Reminder consent applies to one send only, never to a restored draft.
       const remind=notify.checked
       notify.checked=false
       pending='board-'+win.crypto.randomUUID().replaceAll('-','')
       save()
       status.textContent='核对原号 '+pending
       await api.ask('cat_post',{id:pending,room:room.id,body:body.value,reply,notify:remind})
       await read()
     })
     body.oninput=save
     notify.onchange=save
     thread.body.append(button('刷新原房',read),log,quote,body,notice,send,status)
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
 // Standalone Obsidian block IDs are interpreted only in Markdown prose. A
 // fenced example, an inline caret or quoted text stays part of the author's words.
 // Markdown is rendered by Obsidian's MarkdownRenderer through api.renderMarkdown
 // when running inside Obsidian. The fallback below keeps the offline interaction
 // check self-contained. Both paths then share link, block-anchor and DOM cleanup
 // so notes never execute scripts, load remote resources or bypass preview/open.
 const MARKDOWN_LINK_PREFIX='https://paoe.invalid/__paoe_link/'
 function markdownPlaceholder(index){return MARKDOWN_LINK_PREFIX+index}
 function markdownLabelEnd(text,open){
   let depth=0,i=open+1
   while(i<text.length){
     const char=text[i]
     if(char==='\\'&&i+1<text.length){i+=2;continue}
     if(char==='`'){
       const run=text.slice(i).match(/^`+/)[0]
       const end=text.indexOf(run,i+run.length)
       if(end!==-1){i=end+run.length;continue}
     }
     if(char==='[')depth++
     else if(char===']'){
       if(depth===0)return i
       depth--
     }
     i++
   }
   return -1
 }
 function escapeMarkdownLabel(label){
   let out='',i=0
   while(i<label.length){
     const char=label[i]
     if(char==='\\'&&i+1<label.length){out+=label.slice(i,i+2);i+=2;continue}
     if(char==='`'){
       const run=label.slice(i).match(/^`+/)[0]
       const end=label.indexOf(run,i+run.length)
       if(end!==-1){out+=label.slice(i,end+run.length);i=end+run.length;continue}
     }
     if(char==='!'&&label[i+1]==='['){out+='[';i+=2;continue}
     if(char==='<'){out+='&lt;';i++;continue}
     out+=char;i++
   }
   return out
 }
 function markdownWikiLink(line,start){
   if(line[start]!=='['||line[start+1]!=='[')return null
   const close=line.indexOf(']]',start+2)
   if(close===-1)return null
   const inside=line.slice(start+2,close)
   if(!inside.trim())return null
   const pipe=inside.indexOf('|')
   const target=(pipe===-1?inside:inside.slice(0,pipe)).trim()
   const label=(pipe===-1?target:inside.slice(pipe+1)).trim()||target
   return {target,label,end:close+2}
 }
 function markdownLinkAt(line,start){
   let image=false
   if(line[start]==='!'&&line[start+1]==='[')image=true
   else if(line[start]!=='[')return null
   const labelStart=start+(image?2:1)
   if(line[labelStart]==='[')return null
   let j=labelStart,depth=0
   while(j<line.length){
     const char=line[j]
     if(char==='\\'){j+=2;continue}
     if(char==='`'){
       const run=line.slice(j).match(/^`+/)[0]
       const end=line.indexOf(run,j+run.length)
       if(end!==-1){j=end+run.length;continue}
     }
     if(char==='[')depth++
     else if(char===']'){
       if(depth===0)break
       depth--
     }
     j++
   }
   if(j>=line.length||line[j]!==']'||line[j+1]!=='(')return null
   const label=line.slice(labelStart,j)
   let k=j+2
   while(k<line.length&&/\s/.test(line[k]))k++
   let url=''
   if(line[k]==='<'){
     const end=line.indexOf('>',k+1)
     if(end===-1)return null
     url=line.slice(k+1,end);k=end+1
   }else{
     const begin=k;let paren=0
     while(k<line.length){
       const char=line[k]
       if(char==='\\'&&k+1<line.length){k+=2;continue}
       if(char==='('){paren++;k++;continue}
       if(char===')'){
         if(paren===0)break
         paren--;k++;continue
       }
       if(/\s/.test(char)&&paren===0)break
       k++
     }
     url=line.slice(begin,k)
   }
   while(k<line.length&&/\s/.test(line[k]))k++
   if(k<line.length&&(line[k]==='"'||line[k]==="'"||line[k]==='(')){
     const close=line[k]==='('?')':line[k]
     const end=line.indexOf(close,k+1)
     if(end!==-1)k=end+1
   }
   while(k<line.length&&/\s/.test(line[k]))k++
   if(line[k]!==')')return null
   return {image,label,url,end:k+1}
 }
 function markdownLine(raw,links){
   let out='',i=0
   while(i<raw.length){
     const char=raw[i]
     if(char==='\\'&&i+1<raw.length){out+=raw.slice(i,i+2);i+=2;continue}
     if(char==='`'){
       const run=raw.slice(i).match(/^`+/)[0]
       const end=raw.indexOf(run,i+run.length)
       if(end!==-1){out+=raw.slice(i,end+run.length);i=end+run.length;continue}
     }
     if(char==='!'&&raw[i+1]==='['&&raw[i+2]==='['){
       const wiki=markdownWikiLink(raw,i+1)
       if(wiki){
         const index=links.push({target:wiki.target,image:true})-1
         out+='['+escapeMarkdownLabel(wiki.label)+']('+markdownPlaceholder(index)+')'
         i=wiki.end;continue
       }
     }
     if(char==='['&&raw[i+1]==='['){
       const wiki=markdownWikiLink(raw,i)
       if(wiki){
         const index=links.push({target:wiki.target,image:false})-1
         out+='['+escapeMarkdownLabel(wiki.label)+']('+markdownPlaceholder(index)+')'
         i=wiki.end;continue
       }
     }
     if(char==='['||(char==='!'&&raw[i+1]==='[')){
       const link=markdownLinkAt(raw,i)
       if(link){
         const index=links.push({target:link.url,image:link.image})-1
         const label=escapeMarkdownLabel(link.label)||(link.image?'图片':'')
         out+='['+label+']('+markdownPlaceholder(index)+')'
         i=link.end;continue
       }
       if(char==='!'){
         // An unmatched image marker must never become an auto-loaded image.
         out+='[';i+=2;continue
       }
     }
     if(char==='<'){
       const auto=raw.slice(i).match(/^<((?:https?:\/\/|mailto:)[^\s<>]+)>/i)
       if(auto){
         const index=links.push({target:auto[1],image:false})-1
         out+='['+escapeMarkdownLabel(auto[1])+']('+markdownPlaceholder(index)+')'
         i+=auto[0].length;continue
       }
       out+='&lt;';i++;continue
     }
     out+=char;i++
   }
   return out
 }
 function prepareMarkdown(source,anchors='none'){
   const links=[],anchorList=[],lines=[]
   let fence=''
   for(const raw of String(source??'').replace(/\r\n?/g,'\n').split('\n')){
     const marker=raw.match(/^ {0,3}(`{3,}|~{3,})(.*)$/)
     if(fence||marker){
       if(!fence)fence=marker[1]
       else if(marker&&marker[1].startsWith(fence)&&!marker[2].trim())fence=''
       lines.push(raw);continue
     }
     const anchor=raw.match(/^ {0,3}(\^[a-zA-Z0-9-]+)[ \t]*$/)
     if(anchor){
       if(anchors==='markers'){
         const token='PAOEBLOCKANCHOR'+anchorList.length+'END'
         anchorList.push({id:anchor[1],token})
         lines.push(token)
       }else lines.push('')
       continue
     }
     lines.push(markdownLine(raw,links))
   }
   return {text:lines.join('\n'),links,anchors:anchorList}
 }
 function decodeMarkdownText(text){
   return text.replace(/&lt;/g,'<').replace(/&gt;/g,'>').replace(/&quot;/g,'"')
     .replace(/&#39;/g,"'").replace(/&amp;/g,'&')
 }
 function fallbackInline(host,text){
   let buffer='',i=0
   const flush=()=>{if(buffer){host.append(decodeMarkdownText(buffer));buffer=''}}
   while(i<text.length){
     const char=text[i]
     if(char==='\\'&&i+1<text.length){buffer+=text[i+1];i+=2;continue}
     if(char==='`'){
       const run=text.slice(i).match(/^`+/)[0]
       const end=text.indexOf(run,i+run.length)
       if(end!==-1){flush();const code=el('code');code.textContent=text.slice(i+run.length,end);host.append(code);i=end+run.length;continue}
     }
     if(text.startsWith('**',i)||text.startsWith('__',i)){
       const mark=text.slice(i,i+2),end=text.indexOf(mark,i+2)
       if(end>i+2){flush();const strong=el('strong');fallbackInline(strong,text.slice(i+2,end));host.append(strong);i=end+2;continue}
     }
     if(text.startsWith('~~',i)){
       const end=text.indexOf('~~',i+2)
       if(end>i+2){flush();const strike=el('del');fallbackInline(strike,text.slice(i+2,end));host.append(strike);i=end+2;continue}
     }
     if((char==='*'||char==='_')&&text[i+1]!==char){
       const end=text.indexOf(char,i+1)
       if(end>i+1){flush();const em=el('em');fallbackInline(em,text.slice(i+1,end));host.append(em);i=end+1;continue}
     }
     if(char==='['){
       const end=markdownLabelEnd(text,i)
       if(end!==-1&&text[end+1]==='('){
         const close=text.indexOf(')',end+2)
         if(close!==-1){
           const dest=text.slice(end+2,close)
           if(dest.startsWith(MARKDOWN_LINK_PREFIX)){
             flush();const anchor=el('a');anchor.setAttribute('href',dest);fallbackInline(anchor,text.slice(i+1,end));host.append(anchor);i=close+1;continue
           }
         }
       }
     }
     buffer+=char;i++
   }
   flush()
 }
 function fallbackMarkdown(text,target){
   const lines=text.split('\n')
   const tableRule=/^\s*\|?\s*:?-{3,}:?\s*(?:\|\s*:?-{3,}:?\s*)+\|?\s*$/
   function splitRow(line){
     const cells=[];let cell='',inCode=false
     for(let j=0;j<line.length;j++){
       const char=line[j]
       if(char==='\\'&&j+1<line.length){cell+=line.slice(j,j+2);j++;continue}
       if(char==='`'){inCode=!inCode;cell+=char;continue}
       if(char==='|'&&!inCode){cells.push(cell);cell='';continue}
       cell+=char
     }
     cells.push(cell)
     if(line.trim().startsWith('|'))cells.shift()
     if(line.trim().endsWith('|'))cells.pop()
     return cells.map(cell=>cell.trim())
   }
   function alignments(line){
     return splitRow(line).map(cell=>{
       const match=cell.match(/^(:?)-{3,}(:?)$/)
       return match?.[1]&&match?.[2]?'center':match?.[2]?'right':match?.[1]?'left':''
     })
   }
   function isBlockStart(index){
     const line=lines[index]
     if(!line.trim())return true
     if(/^ {0,3}(#{1,6})[ \t]+/.test(line))return true
     if(/^ {0,3}(`{3,}|~{3,})/.test(line))return true
     if(/^ {0,3}([-*_])(?:[ \t]*\1){2,}[ \t]*$/.test(line))return true
     if(/^ {0,3}>/.test(line))return true
     if(/^ {0,3}(?:[-+*]|\d+[.)])[ \t]+/.test(line))return true
     if(line.includes('|')&&index+1<lines.length&&tableRule.test(lines[index+1]))return true
     return false
   }
   let i=0
   while(i<lines.length){
     const line=lines[i]
     if(!line.trim()){i++;continue}
     const fence=line.match(/^ {0,3}(`{3,}|~{3,})(.*)$/)
     if(fence){
       const marker=fence[1],codeLines=[];i++
       while(i<lines.length){
         const close=lines[i].match(/^ {0,3}(`{3,}|~{3,})[ \t]*$/)
         if(close&&close[1][0]===marker[0]&&close[1].length>=marker.length){i++;break}
         codeLines.push(lines[i]);i++
       }
       const pre=el('pre'),code=el('code');code.textContent=codeLines.join('\n');pre.append(code);target.append(pre);continue
     }
     const heading=line.match(/^ {0,3}(#{1,6})[ \t]+(.*)$/)
     if(heading){
       const title=heading[2].replace(/[ \t]+#+[ \t]*$/,'')
       const h=el('h'+heading[1].length);fallbackInline(h,title);target.append(h);i++;continue
     }
     if(/^ {0,3}([-*_])(?:[ \t]*\1){2,}[ \t]*$/.test(line)){target.append(el('hr'));i++;continue}
     if(line.includes('|')&&i+1<lines.length&&tableRule.test(lines[i+1])){
       const header=splitRow(line),align=alignments(lines[i+1]);i+=2
       const table=el('table'),head=el('thead'),headRow=el('tr')
       header.forEach((cell,index)=>{const th=el('th');if(align[index])th.setAttribute('align',align[index]);fallbackInline(th,cell);headRow.append(th)})
       head.append(headRow);table.append(head)
       const body=el('tbody')
       while(i<lines.length&&lines[i].trim()&&lines[i].includes('|')){
         const row=splitRow(lines[i]);i++;const tr=el('tr')
         for(let col=0;col<Math.max(header.length,row.length);col++){
           const td=el('td');if(align[col])td.setAttribute('align',align[col]);fallbackInline(td,row[col]||'');tr.append(td)
         }
         body.append(tr)
       }
       table.append(body);target.append(table);continue
     }
     if(/^ {0,3}>/.test(line)){
       const quote=el('blockquote'),part=el('p'),content=[]
       while(i<lines.length&&/^ {0,3}>/.test(lines[i])){
         content.push(lines[i].replace(/^ {0,3}> ?/,''));i++
       }
       content.forEach((segment,index)=>{if(index)part.append(el('br'));fallbackInline(part,segment)})
       quote.append(part);target.append(quote);continue
     }
     const listItem=line.match(/^ {0,3}([-+*]|\d+[.)])[ \t]+(.*)$/)
     if(listItem){
       const ordered=/\d/.test(listItem[1]),list=el(ordered?'ol':'ul')
       while(i<lines.length){
         const item=lines[i].match(/^ {0,3}([-+*]|\d+[.)])[ \t]+(.*)$/)
         if(!item)break
         const li=el('li');fallbackInline(li,item[2]);list.append(li);i++
       }
       target.append(list);continue
     }
     const paragraph=[]
     while(i<lines.length&&lines[i].trim()&&!isBlockStart(i)){paragraph.push(lines[i]);i++}
     if(!paragraph.length){paragraph.push(lines[i]);i++}
     const row=el('p')
     paragraph.forEach((segment,index)=>{if(index)row.append(el('br'));fallbackInline(row,segment)})
     target.append(row)
   }
 }
 function convertMarkdownLinks(holder,links,d,scope){
   for(const anchor of [...holder.querySelectorAll('a')]){
     if(anchor.classList.contains('tag')){
       const span=el('span','tag')
       while(anchor.firstChild)span.append(anchor.firstChild)
       anchor.replaceWith(span);continue
     }
     let target=''
     for(const value of [anchor.getAttribute('href')||'',anchor.getAttribute('data-href')||'']){
       const match=value.match(/__paoe_link\/(\d+)(?:$|[?#])/)
       if(match&&links[Number(match[1])]){target=links[Number(match[1])].target;break}
     }
     if(!target)target=anchor.getAttribute('data-href')||anchor.getAttribute('href')||''
     target=String(target).trim()
     if(!d||!d.pid||!target||/^(?:javascript|data|vbscript):/i.test(target.replace(/\s+/g,''))){
       const span=el('span','md-link-plain')
       while(anchor.firstChild)span.append(anchor.firstChild)
       anchor.replaceWith(span);continue
     }
     const link=el('button','md-link')
     link.type='button';link.title=target
     while(anchor.firstChild)link.append(anchor.firstChild)
     link.onclick=async event=>{
       event.stopPropagation();alert.textContent=''
       try{await preview(d.pid,target,d.name,scope)}catch(error){alert.textContent=error.message||String(error)}
     }
     anchor.replaceWith(link)
   }
 }
 function sanitizeMarkdownDom(holder){
   const blocked=new Set(['script','style','link','meta','base','iframe','frame','frameset','object','embed','applet','form','textarea','select','option','img','picture','video','audio','source','track','canvas','svg','template','noscript'])
   for(const node of [...holder.querySelectorAll('*')]){
     if(!holder.contains(node))continue
     const tag=node.tagName.toLowerCase()
     if(blocked.has(tag)){node.remove();continue}
     if(tag==='input'){
       const mark=el('span','md-task',node.hasAttribute('checked')?'☑':'☐')
       node.replaceWith(mark);continue
     }
     for(const name of node.getAttributeNames()){
       const lower=name.toLowerCase()
       if(lower.startsWith('on')||['style','src','srcset','poster','background','action','formaction','xlink:href','srcdoc','href','data-href'].includes(lower)
         ||!['class','colspan','rowspan','align','start','title','type'].includes(lower))node.removeAttribute(name)
     }
   }
 }
 function renameMarkdownTag(node,tag){
   const next=doc.createElement(tag)
   for(const attribute of node.attributes)next.setAttribute(attribute.name,attribute.value)
   while(node.firstChild)next.append(node.firstChild)
   node.replaceWith(next)
   return next
 }
 function normalizePreviewHeadings(holder){
   for(const heading of [...holder.querySelectorAll('h1,h2,h3,h4,h5,h6')]){
     if(heading.tagName!=='H3')renameMarkdownTag(heading,'h3')
   }
 }
 function resolvePreviewAnchors(holder,anchors){
   const targets=new Map()
   for(const {id,token} of anchors){
     const walker=doc.createTreeWalker(holder,win.NodeFilter.SHOW_TEXT)
     let node=null
     while(walker.nextNode()){
       if(walker.currentNode.nodeValue.includes(token)){node=walker.currentNode;break}
     }
     if(!node)continue
     const block=node.parentElement?.closest('p,li,td,th,blockquote,h1,h2,h3,h4,h5,h6')
     if(block&&block.textContent.trim()===token){
       const previous=block.previousElementSibling
       block.remove()
       if(previous)targets.set(id,previous)
     }else{
       const at=node.nodeValue.indexOf(token)
       node.nodeValue=node.nodeValue.slice(0,at).replace(/[ \t]*$/,'')+node.nodeValue.slice(at+token.length).replace(/^[ \t]*/,'')
       if(block){
         if(block.textContent.trim())targets.set(id,block)
         else block.remove()
       }
     }
   }
   return targets
 }
 function findTextAnchor(holder,anchor){
   const wanted=String(anchor).trim()
   for(const node of holder.querySelectorAll('p,h1,h2,h3,h4,h5,h6,li,blockquote')){
     if(node.textContent.trim()===wanted)return node
   }
   return null
 }
 function decoratePreviewBlocks(holder){
   for(const child of holder.children){
     if(/^(P|BLOCKQUOTE)$/.test(child.tagName))child.classList.add('line')
   }
 }
 async function renderMarkdownRaw(source,{anchors='none',d,scope=null}){
   const prepared=prepareMarkdown(source,anchors)
   const holder=el('div')
   if(typeof api.renderMarkdown==='function'){
     try{await api.renderMarkdown(prepared.text,holder)}
     catch(error){holder.replaceChildren();fallbackMarkdown(prepared.text,holder)}
   }else fallbackMarkdown(prepared.text,holder)
   convertMarkdownLinks(holder,prepared.links,d,scope)
   sanitizeMarkdownDom(holder)
   for(const strong of [...holder.querySelectorAll('strong')]){
     const bold=doc.createElement('b')
     for(const attribute of strong.attributes)bold.setAttribute(attribute.name,attribute.value)
     while(strong.firstChild)bold.append(strong.firstChild)
     strong.replaceWith(bold)
   }
   return {holder,anchors:prepared.anchors}
 }
 async function markdown(body,d,scope){
   const {holder,anchors}=await renderMarkdownRaw(d.text,{anchors:'markers',d,scope})
   normalizePreviewHeadings(holder)
   const targets=resolvePreviewAnchors(holder,anchors)
   decoratePreviewBlocks(holder)
   let target=d.anchor?targets.get(d.anchor):null
   if(d.anchor&&!target)target=findTextAnchor(holder,d.anchor)
   body.classList.add('md-preview')
   for(const child of [...holder.childNodes])body.append(child)
   if(d.anchor){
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
     const top=box.scrollTop
     const part=el('div','', '正在读取…')
     content.replaceChildren(part)
     try{await load(part,top)}catch(e){part.textContent=e.message||String(e)}
   }
   return box
 }
 // Display the author's own headings and quotes. No inferred decisions or required template.
 function markStoryBlock(node){
   if(/^(P|BLOCKQUOTE)$/.test(node.tagName))node.classList.add('line')
   else if(/^(UL|OL)$/.test(node.tagName)){
     for(const item of node.children)if(item.tagName==='LI')item.classList.add('line')
   }
 }
 async function story(host,d){
   if(d.kind!=='md'){host.append(el('div','line',d.text));return}
   const {holder}=await renderMarkdownRaw(d.text,{anchors:'blank',d,scope:null})
   host.classList.add('md-story')
   let block=host
   for(const node of [...holder.childNodes]){
     if(node.nodeType!==1)continue
     if(/^H[1-6]$/.test(node.tagName)){
       const level=Number(node.tagName[1])
       const journal=(level===2||level===3)&&/^(\d{4}-\d\d-\d\dT\S+|\d+ 月 \d+ 日)/.exec(node.textContent)
       if(level===2||journal){
         block=el('section','turn')
         if(journal)block.dataset.record=journal[1]
         host.append(block)
       }
       block.append(renameMarkdownTag(node,level===1?'h2':'h3'))
       continue
     }
     block.append(node)
   }
   for(const heading of [...host.querySelectorAll('h1,h2,h3,h4,h5,h6')]){
     if(heading.tagName==='H2'||heading.tagName==='H3')continue
     renameMarkdownTag(heading,heading.tagName==='H1'?'h2':'h3')
   }
   for(const child of host.children){
     if(child.classList.contains('turn')){
       for(const inner of child.children)markStoryBlock(inner)
     }else markStoryBlock(child)
   }
 }
 async function readDraft(host,doc){
   const draft=await api.ask('preview',{pid:doc.pid,ref:doc.url})
   host.replaceChildren()
   if(draft.text==null){host.textContent='原稿已迁移，可在下方查交付时的原文。';return}
   await story(host,draft)
 }
 // Keep the author's order across channels. Expand an explicit board reference
 // where it was cited. Never infer which response belongs to a prompt by time.
 function placePrompts(group,author){
   const remaining=new Map((author.comments||[]).map(c=>[c.id,c]))
   if(!remaining.size)return
   function quote(c){
     const row=el('div','prompt')
     row.dataset.at=c.at
     row.append(el('small','','你 · '+c.at.slice(0,19).replace('T',' ')),el('blockquote','line',c.text))
     return row
   }
   for(const line of group.querySelectorAll('.story .line')){
     for(const id of line.textContent.match(/board-[a-f0-9]{32}/g)||[]){
       if(!remaining.has(id))continue
       const comment=remaining.get(id)
       const prompt=quote(comment)
       remaining.delete(id)
       line.before(prompt)
       if(/^[-*]?\s*来源[：:]/.test(line.textContent)){
         // Retain a verbatim duplicate in the source fold. Keep any author additions visible.
         const next=line.nextElementSibling
         const same=next?.textContent.match(/^[-*]?\s*[^：:]*原话[：:]\s*“(.*)”[。]?$/)
         const source=el('details')
         line.replaceWith(source)
         source.append(el('summary','','来源'),line)
         if(same&&same[1]===comment.text)source.append(next)
         source.after(el('small','response-author',author.staff))
       }
     }
   }
   // Keep fresh prompts visible before the author has updated the draft.
   group.firstElementChild.after(...[...remaining.values()].reverse().map(quote))
 }
 // Group only current manuscripts, never tasks or recipients. The reader has
 // already resolved each local path. File URLs escape literal '#' and '?'.
 function draftKey(draft){return draft.url.split(/[?#]/,1)[0]}
 function manuscripts(authors){
   const groups=new Map()
   for(const a of authors){
     const current=a.drafts.at(-1)
     const key=current?draftKey(current):a
     if(!groups.has(key))groups.set(key,[])
     groups.get(key).push(a)
   }
   return groups.values()
 }
 async function intent(body,source){
   const authors=await api.ask('intent',source)
   body.replaceChildren()
   if(!authors.length)body.append(el('p','',source.task?'这项任务已退出当前待办。':'当前没有任务关联这件作品。'))
   for(const contributors of manuscripts(authors)){
     const a=contributors[0]
     const staff=[...new Set(contributors.map(c=>c.staff))].join(' · ')
     const titles=[...new Set(contributors.map(c=>c.title))].join(' · ')
     const group=el('section','intent')
     group.dataset.author=contributors.map(c=>c.staff+'/'+c.task).join(' · ')
     group.dataset.title=titles
     body.append(group)
     group.append(el('div','byline',staff+'　/　'+titles))
     const missing=new Set(contributors.flatMap(c=>c.unreadable_projects||[]))
     if(missing.size)group.append(el('p','quiet','以下项目的批注暂时无法读取：'+[...missing].join('、')))
     const current=a.drafts.at(-1)
     if(current){
       const main=el('div','story','正在读取原稿…')
       group.append(main)
       await readDraft(main,current).catch(e=>{main.textContent=e.message})
     }else{
       if(a.body){
         const body=el('div')
         group.append(body)
         await story(body,{kind:'md',text:a.body,pid:contributors[0].drafts.at(-1)?.pid})
       }
       if(a.plan)group.append(el('div','quiet','当前打算'),el('div','line',a.plan))
       group.append(el('p','quiet','作者尚未关联独立稿。'))
     }
     const comments=contributors.flatMap(c=>c.comments||[]).sort((l,r)=>l.at.localeCompare(r.at))
     placePrompts(group,{staff,comments})
     const earlier=new Map()
     for(const c of contributors)for(const draft of c.drafts.slice(0,-1)){
       if(draftKey(draft)!==draftKey(current))earlier.set(draftKey(draft),draft)
     }
     for(const draft of earlier.values())fold(group,draft.name.split('/').pop(),part=>readDraft(part,draft))
     for(const c of contributors)if(c.stages.length)fold(group,contributors.length===1?'交付时的原文':c.staff+'/'+c.task+' · 交付时的原文',part=>{
       part.replaceChildren()
       for(const {snapshot,result,file} of c.stages){
         fold(part,result,async text=>{
           const saved=await api.ask('intent',{...source,snapshot})
           text.replaceChildren(el('small','',file))
           const content=el('div')
           text.append(content)
           if(/\.(?:md|markdown)$/i.test(file)){
             const known=[...c.drafts].at(-1)?.pid
             await story(content,{kind:'md',text:saved.text,pid:known})
           }else content.append(el('div','line',saved.text))
         })
       }
     })
   }
 }
 function showIntent(source,name){
   const view=overlay('意图稿 · '+name,true)
   view.body.textContent='正在读取…'
   return intent(view.body,source)
 }
 // Navigate within the selected manuscript in source order. Archived
 // deliveries are separate and never determine the most recent exchange.
 function comparison(reading,source){
   let initial=true
   const box=fold(reading,'意图稿',async (part,top)=>{
     await intent(part,source)
     if(!box.open||!box.contains(part))return
     const previous=author.value
     author.replaceChildren()
     for(const group of part.querySelectorAll('.intent')){
       const option=el('option','',group.dataset.author+' · '+group.dataset.title)
       option.value=group.dataset.author
       author.append(option)
     }
     const firstDraft=part.querySelector('.intent:has(.story)')
     author.value=previous||firstDraft?.dataset.author||author.value
     if(author.selectedIndex<0&&author.length)author.selectedIndex=0
     author.hidden=author.length<2
     controls.hidden=!author.length
     if(initial&&author.length)jump(true)
     else box.scrollTop=top
     initial=false
   })
   const summary=box.querySelector('summary'),controls=el('span','jumps'),author=el('select')
   author.setAttribute('aria-label','选择作者和任务')
   author.onchange=()=>jump(true)
   controls.hidden=true
   controls.append(author,button('最初',()=>jump(false)),button('最近',()=>jump(true)))
   summary.append(controls)
   function jump(latest){
     const group=box.querySelectorAll('.intent')[author.selectedIndex]
     if(!group)return
     const story=group.querySelector(':scope > .story')
     const prompt=group.querySelector(':scope > .prompt')
     const records=story?.querySelectorAll(':scope > .turn[data-record]')
     const record=records?.[records.length-1]
     const section=record||story?.querySelector(':scope > .turn:last-of-type')
     const recent=prompt&&record&&Date.parse(prompt.dataset.at)>Date.parse(record.dataset.record)?prompt:record
     // Without section headings the end of the text is the only known boundary.
     const target=latest?(recent||prompt||section||story||group):group
     const rect=target.getBoundingClientRect()
     if(latest&&!prompt&&!section&&rect.height>box.clientHeight-summary.offsetHeight)
       box.scrollTop+=rect.bottom-box.getBoundingClientRect().bottom+6
     else box.scrollTop+=rect.top-summary.getBoundingClientRect().bottom-6
   }
   return box
 }
 async function preview(pid,ref,base='',scope=null,compare=false){
   // These buttons are explicit user clicks. Vault navigation is not a Works file.
   if(/^obsidian:/i.test(ref))return api.open({url:ref})
   const d=await api.ask('preview',{pid,ref,base})
   const view=overlay((d.pid||'外部')+' · '+(d.name||ref),true)
   let onRecorded
   if(scope){
     // Keep the original preview and comment form mounted while comparing.
     const reading=el('div',compare?'reading compare':'reading')
     const source=scope.task?{task:scope.task}:{work:scope.work}
     const draft=comparison(reading,source)
     view.body.replaceWith(reading)
     reading.append(view.body)
     draft.open=compare
     onRecorded=()=>{
       if(draft.open)draft.ontoggle()
     }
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
   if(d.kind==='md')await markdown(view.body,d,scope)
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
   if(scope&&api.annotate)api.annotate({view,d,onRecorded,source:{pid,ref,base},scope,people,projects:Object.keys(data.roots),api,el,button,error,showDelivery})
 }
 function taskIntent(p,t){
   return button('意图稿',()=>showIntent({task:p.id+'/'+t.id},t.title))
 }
 function detail(c,p){
   const box=el('div','detail')
   for(const task of p.tasks){
     const section=el('section','entry')
     section.dataset.task=task.id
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
 function status(p){
   if(p.error)return '不可读'
   if(p.presence==='ended_error')return '异常结束'
   if(p.presence==='active')return '活跃'
   if(p.presence==='sleeping')return p.tasks.some(t=>t.waiting)?'休眠 · 等待':'休眠'
   return '暂无记录'
 }
 // Keep idle people without work off the canvas. They remain searchable in
 // Members, including the outcome of an interrupted session.
 function onCanvas(p){
   return p.tasks.length>0||p.presence==='active'||Boolean(p.error)||pinned.has(p.id)
 }
 function signature(p){return JSON.stringify([p,open.has(p.id)])}
 function presence(changes){
   let membershipChanged=false
   for(const p of people){
     if(!Object.hasOwn(changes,p.id))continue
     const before=onCanvas(p)
     p.presence=changes[p.id]
     if(before!==onCanvas(p))membershipChanged=true
     const card=cards.get(p.id)
     if(card){
       card.node.querySelector('.identity small').textContent=status(p)
       card.signature=signature(p)
     }
   }
   for(const label of panel.querySelectorAll('[data-person-state]')){
     const person=people.find(p=>p.id===label.dataset.personState)
     if(person)label.textContent=' · '+status(person)
   }
   if(membershipChanged)render()
 }
 function person(p){
   const node=el('section','node'),main=el('div','main'),art=el('div','art'),content=el('div')
   art.innerHTML=api.cat(p.staff)
   const identity=el('div','identity'),label=el('span')
   const role=[p.pid||'System',p.role].filter(Boolean).join(' · ')
   label.append(el('b','',p.staff),el('i','role',role));label.title=role
   identity.append(label,el('small','',status(p)))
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
   const width=400,groups=new Map(),used=[]
   const boxes=Array.from(cards.values(),c=>({left:c.x,right:c.x+width,top:c.y,bottom:c.y+c.node.offsetHeight}))
   const overlap=(a,b,lo,hi)=>Math.max(0,Math.min(Math.max(a,b),hi)-Math.max(Math.min(a,b),lo))

   // Keep the existing right-angle shape. Compare bends by how much line a
   // card would hide or another wire would cover. A single crossing costs zero.
   function route(x,y,endX,endY,lane){
     return [[x,y,lane,y],[lane,y,lane,endY],[lane,endY,endX,endY]]
   }
   function covered(segments){
     let length=0
     for(const [x,y,X,Y] of segments){
       const horizontal=y===Y
       for(const b of boxes){
         if(horizontal&&b.top<=y&&y<=b.bottom)length+=overlap(x,X,b.left,b.right)
         if(!horizontal&&b.left<=x&&x<=b.right)length+=overlap(y,Y,b.top,b.bottom)
       }
       for(const [u,v,U,V] of used){
         if(horizontal&&v===V&&Math.abs(y-v)<3)length+=overlap(x,X,Math.min(u,U),Math.max(u,U))
         if(!horizontal&&u===U&&Math.abs(x-u)<3)length+=overlap(y,Y,Math.min(v,V),Math.max(v,V))
       }
     }
     return length
   }
   function draw(segments,weight,dashed){
     const path=doc.createElementNS(wire.namespaceURI,'path')
     const [x,y,lane]=segments[0],[,,endX,endY]=segments[2]
     path.setAttribute('d',`M${x} ${y}H${lane}V${endY}H${endX}`)
     path.setAttribute('stroke-width',weight)
     if(dashed)path.setAttribute('stroke-dasharray','5 4')
     wire.append(path);used.push(...segments)
   }
   // Member links use the center pins. Work links always start at the author.
   for(const [a,b,dashed] of graph){
     const owner=cards.get(a),target=cards.get(b)
     if(!owner||!target||a===b)continue
     if(b.startsWith('work:')){
       const dir=target.x>=owner.x?1:-1,key=a+'|'+dir
       if(!groups.has(key))groups.set(key,{owner,dir,works:[]})
       groups.get(key).works.push(target)
       continue
     }
     const [l,r]=owner.x<target.x?[owner,target]:[target,owner]
     const x=l.x+width,across=x<r.x
     draw(route(x,l.y+l.anchor,across?r.x:r.x+width,r.y+r.anchor,
       across?(x+r.x)/2:r.x+width+16),2.4,dashed)
   }
   // Spread ports in destination order, leaving the collaboration pin free.
   // Candidate lanes depend on visible gaps, never on the canvas travel distance.
   for(const {owner,dir,works} of groups.values()){
     works.sort((a,b)=>a.y+a.anchor-b.y-b.anchor||a.x-b.x)
     const x=owner.x+(dir>0?width:0),center=owner.y+owner.anchor
     const half=Math.ceil(works.length/2),step=Math.min(14,84/half)
     const above=Math.min(half,Math.max(works.length-half,works.filter(w=>w.y+w.anchor<center).length))
     works.forEach((work,i)=>{
       const y=center+(i-above+(i>=above?1:0))*step
       const across=Math.abs(work.x-owner.x)>=width+16
       // Face the author across a gap, or use the outer edge in the same column.
       const useLeft=across?dir>0:dir<0
       const endX=useLeft?work.x:work.x+width,endY=work.y+work.anchor
       const lanes=[across?(x+endX)/2:endX+dir*16]
       for(let k=0;k<=works.length;k++){
         const inset=12+k*8
         if(!across)lanes.push(endX+dir*inset)
         else if(inset<Math.abs(endX-x)-5)lanes.push(x+dir*inset,endX-dir*inset)
       }
       let best,cost=Infinity
       for(const lane of lanes){
         const path=route(x,y,endX,endY,lane),hidden=covered(path)
         if(hidden<cost){best=path;cost=hidden}
         if(!cost)break
       }
       draw(best,1.1,false)
     })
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
   const docs=new Map(),active=people.filter(onCanvas)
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
   // Keep collaborators together in a row, with work below its first author.
   // Size the row for the viewport aspect ratio instead of stacking projects.
   // Only new cards use proposed coordinates. Existing positions win in put().
   const pitch=475,aspect=stage.clientWidth/stage.clientHeight
   const area=pitch*(active.length*255+docs.size*122)
   const columns=Math.max(cols,Math.round(Math.sqrt(area*aspect)/pitch))
   let line=0,bottom=0,column=0
   function group(members){
     if(column+members.length>columns){column=0;line=bottom+42}
     for(const key of members){
       const left=column++*pitch
       let y=line
       proposed.set(key,{left,y})
       y+=255
       for(const [k,d] of docs){
         if(byStaff.get([...d.people][0])!==key)continue
         proposed.set(k,{left,y});y+=122
       }
       bottom=Math.max(bottom,y)
     }
   }
   for(const p of active){
     if(proposed.has(p.id))continue
     const peers=active.filter(a=>a.id!==p.id&&!proposed.has(a.id)&&graph.some(e=>e[0]===p.id&&e[1]===a.id))
     if(!peers.length)continue
     group(peers.length>1&&columns>=3?[peers[0].id,p.id,peers[1].id]:[p.id,peers[0].id])
   }
   for(const p of active)if(!proposed.has(p.id))group([p.id])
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
   for(const p of active)put(p.id,person(p),p.staff,signature(p))
   for(const [id,d] of docs){
     const node=el('section','node work')
     const label=[...d.people].join(' · ')
     const work=id.slice(5),name=d.ref.split('/').pop(),pid=d.pid||work.match(/^([0-9]+)\//)?.[1]||''
     const head=el('div','work-head')
     head.append(el('small','clip',pid?label+'　／　'+pid:label),
       button('意图稿',()=>showIntent({work},name)),
       button('对照',()=>preview(d.pid,d.ref,'',{pid,work},true)))
     node.append(head,button(name+' ↗',()=>preview(d.pid,d.ref,'',{pid,work})),el('i','pin west'),el('i','pin east'))
     put(id,node,label,d.ref)
   }
   if(old)for(const [id,c] of old)if(!cards.has(id))c.node.remove()
   applyHighlight()
   position(data.layout)
   for(const [id,c] of cards){
     const row={id,x:c.x,y:c.baseY,width:c.node.offsetWidth,height:c.node.offsetHeight,label:c.label,
       links:[...new Set(graph.filter(e=>e[0]===id||e[1]===id).map(e=>e[0]===id?e[1]:e[0]))]}
     const prev=data.layout[id]
     if(!prev||['label','height','width','links'].some(k=>JSON.stringify(prev[k])!==JSON.stringify(row[k])))measure.push(row)
   }
   if(measure.length)api.ask('measure',measure).then(rows=>{if(!dead)position(rows)}).catch(error)
   const projects=Object.keys(data.roots)
   count.textContent=projects.length+' 个项目　／　'+active.length+' 位成员　／　'+docs.size+' 件成果'
   count.title=projects.join(' · ')
   if(first&&cards.size){first=false;scale=Math.min(1,(stage.clientWidth-30)/400);x=(stage.clientWidth-((cols-1)*475+400)*scale)/2;transform()}
 }
 function update(snapshot){
   data=snapshot;people=data.people
   alert.textContent=Object.entries(data.errors).map(([id,v])=>id+' · '+v).join('　')
   showHighlight(data.highlight)
   render()
 }
 // A drag over the file name selects text. Only a click opens the work.
 stage.addEventListener('click',e=>{
   const selection=root.getSelection()
   if(e.detail&&e.target.closest('.work>button')&&!selection.isCollapsed&&e.target.contains(selection.anchorNode))
     e.stopPropagation()
 },true)
 stage.onpointerdown=e=>{
   if(e.button===0)tap={id:e.pointerId,x:e.clientX,y:e.clientY,moved:false}
   if(e.button!==0||e.target.closest('button,details,.detail'))return
   const n=e.target.closest('[data-node]'),key=n?.dataset.node,c=cards.get(key)
   if(c&&!e.ctrlKey&&!e.metaKey&&win.getComputedStyle(e.target).userSelect==='text')return
   if(c)select(key,e.ctrlKey||e.metaKey)
   drag={key,c,ox:e.clientX,oy:e.clientY,x:c?c.x:x,y:c?c.y:y,multi:e.ctrlKey||e.metaKey}
   stage.setPointerCapture(e.pointerId)
 }
 stage.onpointermove=e=>{
   if(tap&&tap.id===e.pointerId&&!tap.moved&&Math.hypot(e.clientX-tap.x,e.clientY-tap.y)>=4)tap.moved=true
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
 stage.onpointerup=async e=>{
   const press=tap;tap=null
   // A plain click on a card or free canvas dismisses the focus without changing selection or drag behavior.
   if(press&&press.id===e.pointerId&&!press.moved)clearHighlight()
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
 stage.onpointercancel=()=>{tap=null;drag=null;position(data.layout)}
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
 return {update,presence,focusTarget,highlight:showHighlight,error,position,dispose(){dead=true;close();shell.remove()}}
}
