(function(){
// System keeps only view state. No reading action changes Current or sends a message.
function mount(root,api){
 const doc=root.ownerDocument,win=doc.defaultView
 function el(tag,cls='',text=''){
   const e=doc.createElement(tag);e.className=cls;e.textContent=text;return e
 }
 // Loading rows never hold real text or focus. Give each request its own
 // placeholder so an out-of-order completion cannot clear newer results.
 async function loading(target,request,rows=3){
   const group=el('div','skeleton')
   group.setAttribute('role','status')
   group.setAttribute('aria-label','正在读取')
   for(let n=0;n<rows;n++){
     const line=el('div','skeleton-row')
     line.append(el('span'),el('span'))
     group.append(line)
   }
   target.replaceChildren(group)
   try{return await request}finally{group.remove()}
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
 let data,graph=[],people=[],scale=1,x=34,y=56,first=true,drag,tap,history=[],dead=false
 let signal={nodes:[],set:new Set(),note:''}
 let linked=null
 const zoom=button('100%',()=>magnify(1))
 nav.append(button('成员',team),button('协作',()=>contact([...selected])),button('CAT',rooms),button('记忆',()=>api.memory()),button('刷新',async()=>api.refresh()),
   button('−',()=>magnify(scale/1.16)),zoom,button('＋',()=>magnify(scale*1.16)),button('全览',fit))
 const modes=['focus','all','agents'],names=['聚焦','全部','隐藏细线']
 const wireMode=button('',()=>lineMode((modes.indexOf(wire.dataset.mode)+1)%modes.length),'wire-mode')
 function lineMode(index){
   wire.dataset.mode=modes[index]
   wireMode.textContent='连线：'+names[index]
   wireMode.title='切换到'+names[(index+1)%names.length]+'　·　粗线表示分工或等待，细线指向分开放置的作品'
 }
 lineMode(0)
 foot.append(count,el('span','hint','拖动留白平移　·　Ctrl 多选　·　F 全览'),wireMode)
 let project='', navigation=0
 const actions={members:team, contact:()=>contact([...selected].filter(id=>!id.startsWith('work:'))), cat:rooms, memory:()=>api.memory(),
   refresh:()=>api.refresh(), fit, minus:()=>magnify(scale/1.16),plus:()=>magnify(scale*1.16)}
 const icon=name=>api.icons(doc,name)
 const ui=api.workspace?.({
   root,shell,doc,win,el,button,icon,api,top,nav,stage,foot,count,wireMode,zoom,alert,panel,loading,
   actions,error,close,overlay,showIntent,taskOpen,focusTarget,rooms,contact,
   snapshot:()=>data,selectProject,project:()=>project,preview,
 })
 function selectProject(id){
   if(project===id)return
   project=id;selected.clear();linked=null;traced.clear();hovered=keyboard='';ui?.selection(0)
   if(data){render();fit()}
 }
 function taskOpen(person,t){
   if(t.id==='ONBOARD'&&ui?.wake)return ui.wake(person)
   const task=person.id+'/'+t.id
   const ref=t.present||t.artifact_ref
   if(!ref)return showIntent({task},t.title)
   const scope=t.present?{pid:person.pid,work:t.work,task}:null
   // Keep the recorded reference literal. Only a resolved preview can launch a file.
   return preview(person.pid,ref,'',scope,false,reason=>{
     const view=overlay(t.title,true)
     const location=el('code','path',ref)
     const copy=button('复制原位置',async()=>{
       await win.navigator.clipboard.writeText(ref)
       copy.textContent='已复制'
     },'secondary')
     const actions=el('div','row')
     actions.append(copy,button('查看任务正文',async()=>{
       // This entry is the TODO itself, even when it links a separate manuscript.
       const {body}=overlay('任务正文 · '+t.title,true)
       const [entry]=await loading(body,api.ask('intent',{task}))
       body.replaceChildren()
       if(!entry)return body.append(el('p','quiet','这项任务已退出当前待办。'))
       body.append(el('div','byline',entry.staff+' / '+entry.task))
       if(entry.body){
         const text=el('div','story')
         body.append(text)
         await story(text,{kind:'md',text:entry.body})
       }else body.append(el('p','quiet',entry.plan||'任务暂无正文。'))
     }))
     view.body.append(el('div','meta',person.staff+' · '+t.id),el('p','',reason),location,actions)
     view.body.classList.add('source-location')
   })
 }
 function transform(){
   scene.style.transform='translate('+x+'px,'+y+'px) scale('+scale+')'
   stage.style.backgroundPosition=x+'px '+y+'px'
   zoom.textContent=Math.round(scale*100)+'%'
 }
 function magnify(next,cx=stage.clientWidth/2,cy=stage.clientHeight/2){
   next=Math.max(.08,Math.min(2,next))
   scene.classList.add('zooming')
   x=cx-(cx-x)*next/scale;y=cy-(cy-y)*next/scale;scale=next;transform()
 }
 // Reserve the outermost wire track when framing the board. No camera
 // action changes a saved coordinate, including on very large canvases.
 function bounds(){
   const rows=[...cards.values()],pad=34
   return {
     pad,left:Math.min(...rows.map(c=>c.x))-pad,
     top:Math.min(...rows.map(c=>c.y))-pad,
     right:Math.max(...rows.map(c=>c.x+c.node.offsetWidth))+pad,
     bottom:Math.max(...rows.map(c=>c.y+c.node.offsetHeight))+pad,
   }
 }
 function fit(){
   if(!cards.size)return
   scene.classList.remove('zooming')
   stage.scrollTo(0,0)
   const {left,top,right,bottom}=bounds()
   const w=right-left,h=bottom-top
   scale=Math.min(1,stage.clientWidth/w,stage.clientHeight/h)
   x=(stage.clientWidth-w*scale)/2-left*scale
   y=(stage.clientHeight-h*scale)/2-top*scale
   transform()
 }
 function locate(key,choose=true){
   const c=cards.get(key)
   if(!c)throw Error('节点暂不可读')
   // Tab navigation can scroll the clipping viewport as well as the scene.
   scene.classList.remove('zooming')
   stage.scrollTo(0,0)
   const width=c.node.offsetWidth
   scale=Math.min(1,(stage.clientWidth-30)/width)
   x=(stage.clientWidth-width*scale)/2-c.x*scale
   y=Math.max(14,(stage.clientHeight-c.node.offsetHeight*scale)/2)-c.y*scale
   // At an edge, keep the neighbouring work in view instead of centring
   // an empty half-plane. A narrow pane still needs the whole target card.
   const {pad,left,top,right,bottom}=bounds()
   if((right-left)*scale>stage.clientWidth&&stage.clientWidth>=(c.node.offsetWidth+pad*2)*scale)
     x=Math.max(stage.clientWidth-right*scale,Math.min(x,-left*scale))
   if((bottom-top)*scale>stage.clientHeight&&stage.clientHeight>=(c.node.offsetHeight+pad*2)*scale)
     y=Math.max(stage.clientHeight-bottom*scale,Math.min(y,-top*scale))
   transform()
   if(choose)select(key,false)
 }
 // A shared link navigates only. Recipients, Current and saved CLI highlights
 // belong to their original actions and must survive a jump.
 function focusTarget(target){
   if(target.startsWith('work:')){
     const author=people.find(p=>p.tasks.some(t=>t.work===target.slice(5)))
     if(!author)throw Error('当前画板没有这件作品。')
     ui?.reveal(author.pid)
     if(!panel.hidden)close()
     linked={id:target};applyHighlight()
     locate(target,false)
     return
   }
   const [who,task,...extra]=target.split('/')
   const matches=people.filter(p=>p.id===who||p.staff===who)
   if(!who||matches.length!==1||matches[0].error)throw Error('无法定位成员 · '+who)
   const p=matches[0]
   if(extra.length||task!==undefined&&!p.tasks.some(t=>t.id===task))throw Error('未找到在办任务 · '+target)
   ui?.reveal(p.pid)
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
   traced=new Set(selected);light()
   ui?.selection([...selected].filter(id=>!id.startsWith('work:')).length)
 }
 function applyHighlight(){
   for(const [id,c] of cards){
     c.node.classList.toggle('highlighted',id===linked?.id||signal.set.has(id)||(!id.startsWith('work:')&&signal.set.has(c.label)))
     for(const row of c.node.querySelectorAll('.entry'))row.classList.toggle('linked-task',id===linked?.id&&row.dataset.task===linked.task)
   }
   highlightNote.textContent=signal.note
   highlightNote.hidden=!signal.note.trim()
   light()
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
   if(!api.readonly&&api.highlightClear)Promise.resolve().then(()=>api.highlightClear()).catch(error)
 }
 let mediaUrls=new Set()
 function releaseMedia(){
   for(const url of mediaUrls)win.URL.revokeObjectURL(url)
   mediaUrls.clear()
 }
 function overlay(title,wide=false,remember=true){
   ++navigation
   if(remember&&!panel.hidden){
     history.push({nodes:[...panel.childNodes],wide:panel.classList.contains('wide'),
       size:panel.style.getPropertyValue('--review-size'),mediaUrls})
     mediaUrls=new Set()
   }else releaseMedia()
   panel.style.removeProperty('--review-size')
   panel.hidden=false;panel.classList.toggle('wide',wide)
   const bar=el('div'),body=el('article')
   if(history.length)bar.append(button('←',()=>{
     ++navigation
     releaseMedia()
     const last=history.pop()
     mediaUrls=last.mediaUrls
     panel.replaceChildren(...last.nodes)
     panel.style.setProperty('--review-size',last.size)
     panel.classList.toggle('wide',last.wide)
     return panel.querySelector('.reading')?.review?.reconcile()
   }))
   const label=el('strong','clip',title);label.title=title
   bar.append(label,button('关闭',close))
   panel.replaceChildren(bar,body)
   return {bar,body,valid:()=>panel.contains(bar)}
 }
 function close(){
   ++navigation
   releaseMedia()
   for(const prior of history)for(const url of prior.mediaUrls)win.URL.revokeObjectURL(url)
   panel.hidden=true;panel.replaceChildren();history=[]
 }
 function showDelivery(status,rows,repair){
   const words={delivered:'已入箱',deleted:'已清理',archived:'已归档',missing:'缺件',unknown:'投递待核，不能补发'}
   const alerts={registered:'提醒已登记',missing:'提醒未登记',unknown:'提醒待核',closed:'无需再提醒'}
   const wakes={submitted:'原生已受理',deferred:'等待休眠',not_submitted:'提醒未提交',uncertain:'提醒结果待核',
     missing:'提醒已登记，尚未提交',binding_lost:'会话绑定失效',cancelled:'提醒已取消'}
   status.textContent=rows.map(r=>[r.home,words[r.state]||r.state,r.wake?(wakes[r.wake]||'提醒待核'):alerts[r.alert],
     ['claimed','resolved','transferred'].includes(r.handoff)?'已接手':''].filter(Boolean).join(' · ')).join('\n')
   if(api.readonly)return
   if(rows.some(r=>r.state==='missing')&&rows.every(r=>['delivered','missing','deleted','archived'].includes(r.state)))
     if(!api.readonly)status.append(button('原号补缺',()=>repair(false)))
   const missing=rows.filter(r=>r.alert==='missing'||r.wake==='missing').map(r=>r.home)
   if(!api.readonly&&missing.length)status.append(button('只补提醒 '+missing.join('、'),()=>repair(true)))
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
   if(api.readonly){body.textContent='只读预览中无法发送留言或邀请。';return}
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
   const draft=JSON.parse(api.drafts.getItem(draftKey)||'{}')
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
     api.drafts.setItem(draftKey,JSON.stringify({...request,ref:ref.value}))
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
       api.drafts.removeItem(draftKey)
   }
   input.oninput=ref.oninput=()=>api.drafts.setItem(draftKey,JSON.stringify({text:input.value,ref:ref.value}))
   if(draft.id){
     if(draft.lead)lead.value=draft.lead
     pid.value=draft.pid
     for(const [id,c] of targets)c.checked=draft.notify?.includes(id)||false
     freeze(draft)
     if(draft.kind)lookup(draft,'已有待核提交')
     else status.textContent='缺少收件人信息，请按原号核对 '+draft.id
   }
   body.append(el('p','',members.map(m=>m.staff).join(' · ')),el('p','',task),pid)
   if(members.length>1)body.append(lead)
   body.append(input,ref)
   if(!draft.id)references(body,ref)
   body.append(picks,send,status)
 }

 function activityLabel(item){
   if(!item)return '最近输入 · 未提供'
   if(item.error==='unreadable')return '最近输入 · 暂不可读'
   if(!item.at)return '最近输入 · 暂无记录'
   const when=new Date(item.at)
   const time=when.toLocaleTimeString('zh-CN',{hour:'2-digit',minute:'2-digit',hour12:false})
   const day=when.toDateString()===new Date().toDateString()?'':when.toLocaleDateString('zh-CN')+' '
   const focus=item.task?item.task+' '+item.title:'本轮未关联'
   return '最近输入 '+day+time+' · '+focus
 }
 function personState(label,p){
   label.textContent=status(p)
   label.dataset.presence=p.error?'ended_error':p.presence
 }
 function team(){
   const {body,bar}=overlay('成员')
   body.className='members'
   const field=el('label','member-filter'),q=el('input'),list=el('div','member-list')
   const total=el('span','muted')
   total.setAttribute('aria-live','polite')
   bar.insertBefore(total,bar.lastChild)
   q.type='search'
   q.placeholder='查工号、项目、职责或任务'
   q.setAttribute('aria-label',q.placeholder)
   field.append(icon('search'),q)
   // On a snapshot change keep the current filter, keyboard focus and scroll.
   // Presence-only changes update just the label on the affected row.
   function draw(){
     const before=list.scrollTop,focused=root.activeElement?.dataset.member
     const query=q.value.trim().toLowerCase()
     const rows=[]
     let count=0
     for(const p of people){
       if(project&&p.pid!==project)continue
       count++
       const group=ui?.projectName(p.pid)??(p.pid||'System')
       const caption=[p.pid,group!==p.pid?group:''].filter(Boolean).join(' · ')
       if(query&&![p.staff,p.role,caption,...p.tasks.map(t=>t.title)].join(' ').toLowerCase().includes(query))continue
       const row=button('',()=>{
         close();ui?.reveal(p.pid);pinned.add(p.id);open.add(p.id);render();locate(p.id)
       },'member-row')
       row.dataset.member=p.id
       const face=el('span','art member-face')
       face.setAttribute('aria-hidden','true')
       paintCat(face,portraitKey(p))
       const info=el('span','member-info'),head=el('span','member-head')
       const role=el('span','member-role',p.role||'成员')
       const state=el('small','member-state')
       state.dataset.personState=p.id
       personState(state,p)
       head.append(el('b','code',p.staff),state)
       const projectLabel=el('small','clip muted',caption+'　·　'+p.tasks.length+' 项')
       const activity=el('small','member-activity clip',activityLabel(p.activity))
       if(p.activity?.at)activity.dataset.at=p.activity.at
       activity.title=activity.textContent
       info.append(head,role,projectLabel,activity)
       row.title=[p.staff,role.textContent,caption,'查看待办'].join(' · ')
       row.append(face,info)
       rows.push(row)
     }
     list.replaceChildren(...rows)
     total.textContent=(query?rows.length+' / ':'')+count+' 人'
     if(!rows.length)list.append(el('p','muted',query?'未找到成员':'项目暂无成员'))
     if(focused)(rows.find(row=>row.dataset.member===focused)||q).focus({preventScroll:true})
     list.scrollTop=before
   }
   body.redraw=draw
   q.oninput=()=>{draw();list.scrollTop=0}
   q.onkeydown=e=>{
     if(e.isComposing)return
     if(e.key==='ArrowDown') {e.preventDefault();list.querySelector('button')?.focus()}
     if(e.key==='Enter'&&list.querySelectorAll('button').length===1)list.firstChild.click()
     if(e.key==='Escape'&&q.value){e.stopPropagation();e.preventDefault();q.value='';q.oninput()}
   }
   list.onkeydown=e=>{
     if(!['ArrowUp','ArrowDown'].includes(e.key))return
     e.preventDefault()
     if(e.key==='ArrowUp')(e.target.previousElementSibling||q).focus()
     else e.target.nextElementSibling?.focus()
   }
   body.append(field,list);draw();q.focus()
 }
 function rooms(page){
   return api.rooms({el,icon,button,win,api,overlay,loading,openServices:()=>ui.navigate('services'),
     portrait(face,sender){
       const person=people.find(p=>p.id===sender||p.staff===sender)
       if(!person)return false
       face.classList.add('art')
       paintCat(face,portraitKey(person))
       return true
     }
   },page)
 }
 // Keep navigation and the author history on the same native renderer.
 const reading={el,button,preview,render:api.renderMarkdown}
 function story(host,d){return api.read(host,d,null,reading,true)}
 // The side panel reads the authors' own sources only when opened.
 function fold(parent,label,load){
   const box=el('details'),content=el('div')
   box.append(el('summary','',label),content);parent.append(box)
   box.ontoggle=async()=>{
     if(!box.open)return
     const top=box.scrollTop
     const part=el('div')
     content.replaceChildren(part)
     try{await load(part,top)}catch(e){part.textContent=e.message||String(e)}
   }
   return box
 }
 async function readDraft(host,doc){
   const draft=await loading(host,api.ask('preview',{pid:doc.pid,ref:doc.url}))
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
   const authors=await loading(body,api.ask('intent',source))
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
       const main=el('div','story')
       group.append(main)
       await readDraft(main,current).catch(e=>{main.textContent=e.message})
     }else{
       if(a.body?.trim()){
         const body=el('div','story')
         group.append(body)
         await story(body,{kind:'md',text:a.body})
       }
       if(a.plan?.trim())group.append(el('div','quiet','当前打算'),el('div','line',a.plan))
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
     // The task body is a complete manuscript. Only a byline with no
     // accompanying text, feedback, error or delivery needs an empty state.
     if(group.children.length===1)group.append(el('p','quiet','暂无意图记录。'))
   }
 }
 function showIntent(source,name){
   const view=overlay('意图稿 · '+name,true)
   view.body.classList.add('intent-page')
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
     author.title=author.selectedOptions[0]?.textContent||''
     author.hidden=author.length<2
     controls.hidden=!author.length
     if(initial&&author.length)jump(true)
     else box.scrollTop=top
     initial=false
   })
   const summary=box.querySelector('summary'),controls=el('span','jumps'),author=el('select')
   author.setAttribute('aria-label','选择作者和任务')
   author.onchange=()=>{author.title=author.selectedOptions[0].textContent;jump(true)}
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
 // Cards know the reference, not the local path. Resolve on click only.
 function openActions(ref,resolve,compact=false){
   const remote=/^https:/i.test(ref), actions=[]
   const add=(mode,label)=>actions.push(button(label,async()=>api.open(await resolve(),{mode})))
   if(!remote)add('folder',compact?'文件夹':'所在文件夹')
   if(remote||/\.html?$/i.test(ref.split(/[?#]/)[0]))add('browser',compact?'浏览器':'浏览器打开')
   return actions
 }
 async function preview(pid,ref,base='',scope=null,compare=false,onUnavailable){
   // These buttons are explicit user clicks. Vault navigation is not a Works file.
   if(/^obsidian:/i.test(ref)){
     if(api.readonly)throw Error('只读预览不打开其他应用。')
     return api.open({url:ref})
   }
   const ticket=++navigation
   let d
   try{d=await api.ask('preview',{pid,ref,base})}
   catch(e){
     if(dead||ticket!==navigation)return
     if(onUnavailable && (e.status===400||e.status===404))return onUnavailable(e.message)
     throw e
   }
   if(dead||ticket!==navigation)return
   const view=overlay((d.pid||'外部')+' · '+(d.name||ref),true)
   let onRecorded,reader,draftBox
   if(scope){
     // Keep the original preview and comment form mounted while comparing.
     const reading=el('div',compare?'reading compare':'reading')
     const source=scope.task?{task:scope.task}:{work:scope.work}
     const draft=comparison(reading,source)
     reader=reading;draftBox=draft
     view.body.replaceWith(reading)
     reading.append(view.body)
     draft.open=compare
     onRecorded=()=>{
       if(draft.open)draft.ontoggle()
       reader.review?.recorded()
     }
   }
   if(!reader&&api.review){
     reader=el('div','reading')
     view.body.replaceWith(reader);reader.append(view.body)
   }
   const address=new URL(d.url)
   const positioned=address.protocol==='file:'&&(address.search||address.hash)
   const launch=()=>api.open(d,{whole:!!positioned})
   if(positioned){
     const line=el('div','line','此链接带有参数或章节。复制到浏览器可保留定位。仅打开文件会从文件默认位置开始。 ')
     line.append(button('复制完整链接',async e=>{
       const btn=e.currentTarget
       await win.navigator.clipboard.writeText(d.url)
       btn.textContent='已复制'
     }))
     view.body.append(line)
   }
   if(address.protocol==='https:'||(address.protocol==='file:'&&d.path))
     view.bar.lastChild.before(...openActions(d.url,()=>d))
   view.bar.insertBefore(button(positioned?'仅打开文件 ↗':'外开 ↗',launch),view.bar.lastChild)
   if(d.kind==='relocated'){
     view.body.append(el('p','','原入口已迁移。请外开原版，保留配套文件的相对位置。'),el('p','line',decodeURI(d.url)))
     return
   }
   if(d.kind==='md')await api.read(view.body,d,scope,reading)
   else if(d.kind==='txt')view.body.append(el('pre','',d.text))
   else if(d.kind==='url')view.body.append(api.readonly?el('p','line',d.url):button('在浏览器打开 '+d.url,launch))
   else if(d.kind==='pdf')view.body.append(el('p','line','请从上方打开 PDF'))
   else if(['html','htm'].includes(d.kind)){
     // Obsidian cannot frame file: URLs. Keep the page opaque, including its scripts.
     const frame=el('iframe')
     frame.title=d.name;frame.setAttribute('sandbox','allow-scripts')
     // srcdoc inherits the desktop policy. Only the versioned response may
     // run inline scripts. Both hosts keep an opaque, script-only frame.
     if(api.desktop){
       frame.referrerPolicy='no-referrer'
       frame.src=api.desktop.previewHTML(d)
     }else{
       const policy='<meta http-equiv="Content-Security-Policy" content="default-src \'none\'; script-src \'unsafe-inline\'; style-src \'unsafe-inline\'; img-src data: blob:; media-src data: blob:; font-src data:; base-uri \'none\'; form-action \'none\'">'
       const loc=JSON.stringify(d.anchor).replaceAll('<','\\u003c')
       const scroll=d.anchor?'<script>addEventListener("load",()=>document.getElementById('+loc+')?.scrollIntoView())</script>':''
       frame.srcdoc='<!doctype html>'+policy+d.text.replace(/^\s*<!doctype[^>]*>/i,'')+scroll
     }
     view.body.append(el('small','','单页预览 · 如需配套文件、网址参数或完整演示，请点外开'),frame)
   }else{
     const tag=['mp4','webm'].includes(d.kind)?'video':['mp3','wav'].includes(d.kind)?'audio':'img'
     const types={jpg:'image/jpeg',mp3:'audio/mpeg'}
     const type=types[d.kind]||(tag==='img'?'image':tag)+'/'+d.kind
     const media=el(tag);media.controls=true;media.title=d.name
     const hint=el('p','line','正在读取媒体，亦可直接外开')
     view.body.append(hint)
     let bytes
     try{bytes=await api.mediaBytes(d.path,d)}
     catch(e){hint.textContent='无法读取媒体，请核对原件或点外开';throw e}
     if(!view.valid())return
     const url=win.URL.createObjectURL(new win.Blob([bytes],{type}))
     d.fingerprint=async()=>Array.from(new Uint8Array(await win.crypto.subtle.digest('SHA-256',bytes)),v=>v.toString(16).padStart(2,'0')).join('')
     mediaUrls.add(url)
     media.onerror=()=>{hint.textContent='此媒体无法预览，请点外开';media.remove()}
     media.onload=media.onloadeddata=()=>hint.remove()
     media.src=url;view.body.append(media)
   }
   if(!view.valid())return
   const source={pid,ref,base}
   if(scope&&api.annotate&&!api.readonly)api.annotate({view,d,onRecorded,source,scope,people,projects:Object.keys(data.roots),api,el,button,error,showDelivery})
   if(api.review)api.review({view,d,reader,draftBox,scope,source,api,compare,doc,win,icon,panel,
     el,button,people,error,loading,reopen:mode=>preview(pid,ref,base,scope,mode),render:(body,note)=>api.read(body,note,scope,reading),showDelivery})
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
         ui?.reveal(target.pid);open.add(target.id);render();locate(target.id)
       }))
     }
     if(task.id==='ONBOARD'&&ui?.wake)section.append(button('查看接入',()=>ui.wake(p)))
     if(!api.readonly)section.append(button('留言',()=>contact([p.id],p.id+'/'+task.id)))
     if(!api.readonly)section.append(button('邀请加入',()=>{
       const ids=[...new Set([p.id,...selected].filter(id=>!id.startsWith('work:')))]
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
       card.node.dataset.presence=p.presence
       if(p.presence!=='active')endBurst(card.node)
       card.node.querySelector('.identity small').textContent=status(p)
       card.node.querySelector('.identity').dataset.presence=p.presence
       card.signature=signature(p)
     }
   }
   for(const label of panel.querySelectorAll('[data-person-state]')){
     const person=people.find(p=>p.id===label.dataset.personState)
     if(person&&Object.hasOwn(changes,person.id))personState(label,person)
   }
   if(membershipChanged)render()
   ui?.presence(changes)
 }
 function portraitKey(p){return p.id==='rooter-001'?p.id:p.staff}
 function catalogNumber(staff){
   if(staff==='rooter-001')return 35
   const number=Number(/^S(\d{3})$/.exec(staff)?.[1])
   if(number>0)return number
   // Non-staff labels live outside the numbered roster.
   let index=0
   for(const char of staff)index=(Math.imul(31,index)+char.codePointAt(0))>>>0
   return 1000+index%201
 }
 const keyboards=new WeakMap()
 function paintCat(art,staff){
   art.dataset.staff=staff
   if(api.portrait){
     const number=catalogNumber(staff)
     art.style.backgroundImage=''
     if(art.dataset.portrait===String(number))return
     art.dataset.portrait=number
     if(art.matches('.message-face,.member-face')){
       art.style.setProperty('--paoe-lit','var(--paoe-emitter-'+number+',var(--paoe-muted))')
       art.replaceChildren(api.portrait(number,art.matches('.member-face')?'head':'tiny'))
     }else{
       keyboards.set(art,api.keyboard(art,api.portrait(number,'card')))
     }
     return
   }
   keyboards.delete(art)
   delete art.dataset.portrait
   if(api.faces?.length){
     const variant=Number(staff.replace(/\D/g,''))%api.faces.length
     const face=api.faces[variant]
     art.style.backgroundImage=typeof face==='string'?face:''
     art.replaceChildren(...(typeof face==='string'?[]:[face.cloneNode(true)]))
   }else{
     art.style.backgroundImage=''
     art.innerHTML=api.cat(staff)
   }
 }
 function person(p){
   const node=el('section','node'),main=el('div','main'),art=el('div','art'),content=el('div')
   node.dataset.presence=p.presence
   const staff=portraitKey(p)
   paintCat(art,staff)
   node.style.setProperty('--paoe-lit','var(--paoe-emitter-'+catalogNumber(staff)+',var(--paoe-muted))')
   content.className='card-text'
   const identity=el('div','identity'),label=el('span')
   const role=[p.pid||'System',p.role].filter(Boolean).join(' · ')
   label.append(el('b','',p.staff),el('i','role',role));label.title=role
   identity.append(label,el('small','',status(p)))
   identity.dataset.presence=p.presence
   const focus=p.tasks.find(t=>t.id===p.focus)
   const title=el('h2','',focus?.title.replace(/^claim: /,'')||(p.tasks.length===1?p.tasks[0].title.replace(/^claim: /,''):p.tasks.length?p.tasks.length+' 项未完 · 未指定焦点':'暂无未完事项'))
   title.title=title.textContent
   const plan=el('p','summary',p.error||focus?.plan||focus?.waiting||(p.tasks.length===1?
     p.tasks[0].waiting||p.tasks[0].plan||'展开 TODO 查看任务内容':p.tasks.map(t=>t.title).join(' · '))||p.role)
   const current=focus||(p.tasks.length===1?p.tasks[0]:null)
   if(current?.id==='ONBOARD'&&ui?.wake){
     title.textContent='接入 '+p.staff+' 的客户端'
     plan.textContent=current.waiting||current.plan||'首次配置交给 Agent，之后由它维护。'
   }
   plan.title=plan.textContent
   const ops=el('div','ops')
   const expand=button((open.has(p.id)?'收起':'展开')+' TODO ('+p.tasks.length+')',()=>{
     if(open.has(p.id))open.delete(p.id);else open.add(p.id)
     render()
   })
   expand.setAttribute('aria-expanded',open.has(p.id));expand.append(el('i','chev'));ops.append(expand)
   if(current?.id==='ONBOARD'&&ui?.wake)ops.append(button('查看接入',()=>ui.wake(p),'primary'))
   else if(current)ops.append(taskIntent(p,current))
   if(current?.present)ops.append(button('成果 ↗',()=>preview(p.pid,current.present,'',
     {pid:p.pid,work:current.work,task:p.id+'/'+current.id})))
   else if(p.tasks.some(t=>t.waiting))ops.append(el('span','total','有等待'))
   content.append(identity,title,plan,ops)
   main.oncontextmenu=ev=>{ev.preventDefault();contact([p.id])}
   main.append(art,content,el('i','pin west'),el('i','pin east'));node.append(main)
   if(open.has(p.id))detail(node,p)
   return node
 }
 // Lighting is local to this view. Pointing never chooses a recipient,
 // re-routes an edge, writes layout or clears a stored CLI highlight.
 let drawn=[],geometry='',hovered='',keyboard='',traced=new Set(),docks=new Map()
 let dockBoxes=[],settling
 const landing=el('div','dock-preview')
 landing.append(el('span'))
 const nodeId=target=>target?.closest?.('[data-node]')?.dataset.node||''
 function light(){
   const over=hovered||keyboard||linked?.id
   const focus=over&&cards.has(over)?new Set([over]):traced
   wire.classList.toggle('tracking',focus.size>0)
   const related=new Set()
   for(const [id,{owners}] of docks){
     if(focus.has(id))for(const owner of owners)related.add(owner)
     if(owners.some(owner=>focus.has(owner)))related.add(id)
   }
   for(const [id,c] of cards)c.node.classList.toggle('related',related.has(id))
   for(const {group,source,targets} of drawn)
     group.classList.toggle('hot',focus.has(source)||targets.some(id=>focus.has(id)))
 }
 function point(id){
   if(id===hovered)return
   hovered=id;light()
 }
 scene.onpointerover=e=>point(nodeId(e.target))
 scene.onpointerout=e=>point(nodeId(e.relatedTarget))
 scene.addEventListener('focusin',e=>{
   if(e.target.matches(':focus-visible')){keyboard=nodeId(e.target);light()}
 })
 scene.addEventListener('focusout',()=>{keyboard='';light()})
 function paths(){
   const boxes=Array.from(cards,([id,c])=>({
     id,left:c.x,top:c.y,right:c.x+c.node.offsetWidth,bottom:c.y+c.node.offsetHeight,pin:c.y+c.anchor
   }))
   // A docked work keeps all its author links for selection and the CLI.
   const visible=graph.filter(([,to])=>!docks.has(to))
   const next=JSON.stringify([boxes,visible])
   if(next===geometry){light();return}
   function svg(name){
     return doc.createElementNS(wire.namespaceURI,name)
   }
   const layer=doc.createDocumentFragment()
   drawn=api.paths(boxes,visible).map(line=>{
     const {source,targets,points,work,dashed}=line
     const group=svg('g'),path=svg('path')
     group.classList.add(work?'work-link':'agent-link')
     group.dataset.source=source
     group.style.setProperty('--paoe-lit',cards.get(source).node.style.getPropertyValue('--paoe-lit'))
     path.setAttribute('d',line.d)
     path.classList.add(work?'work-wire':'agent-wire')
     if(dashed)path.setAttribute('stroke-dasharray','5 4')
     group.append(path)
     function mark([x,y]){
       const dot=svg('circle')
       dot.setAttribute('cx',x);dot.setAttribute('cy',y)
       dot.setAttribute('r',work?4:5)
       group.append(dot)
     }
     if(line.start)mark(points[0])
     if(line.end)mark(points.at(-1))
     layer.append(group)
     return {source,targets,group,line}
   })
   wire.replaceChildren(layer)
   geometry=next
   light()
 }
 function stretch(key,dx,dy){
   geometry=''
   for(const {source,targets,group,line} of drawn){
     const start=line.start&&source===key
     if(!start&&!(line.end&&targets.includes(key)))continue
     const dot=start?group.children[1]:group.lastChild
     dot.setAttribute('transform','translate('+dx+' '+dy+')')
     group.firstChild.setAttribute('d',api.paths.stretch(line.points,start,dx,dy))
   }
 }
 function position(rows){
   settling?.cancel()
   // A fresh layout may remove a coauthor or fill the slot. Never commit
   // a cached destination after a redraw.
   if(drag?.work)clearDrag()
   data.layout=rows
   const placed=[]
   for(const [key,c] of cards){
     const pos=rows[key]
     if(pos){c.baseX=pos.x;c.baseY=pos.y}
     c.x=c.baseX;c.y=c.baseY
     c.node.style.width=''
   }
   // Make room for expanded TODOs before deciding which works fit. Use
   // the original coordinates again on collapse or after a cancelled drag.
   const boxes=[]
   for(const [id,c] of [...cards].sort((a,b)=>a[1].baseY-b[1].baseY)){
     // Expanded text can end on a fractional pixel. Measure the border
     // box before the canvas transform so the two edges meet at any zoom.
     const width=c.node.offsetWidth,height=parseFloat(win.getComputedStyle(c.node).height)
     for(const other of placed){
       if(c.x<other.x+other.width&&other.x<c.x+width&&c.y<other.bottom+32)
         c.y=other.bottom+32
     }
     if(c.y!==c.baseY||open.has(id))placed.push({x:c.x,width,bottom:c.y+height})
     // Imported coordinates predate the automatic-placement flag. Keep
     // them as specified unless the saved row explicitly says automatic.
     boxes.push({id,x:c.x,y:c.y,width,height,fixed:!!rows[id]&&rows[id].fixed!==false})
   }
   dockBoxes=boxes
   const {mounted,loose}=api.dock(boxes,graph)
   docks=mounted
   const seated=new Set()
   for(const d of docks.values())for(const owner of d.owners)seated.add(owner)
   for(const [id,c] of cards){
     const d=docks.get(id),node=c.node
     node.classList.toggle('seated',seated.has(id))
     if(d){
       c.x=d.x;c.y=d.y
       node.dataset.owners=d.owners.join(' ')
       node.style.width=d.width+'px'
     }else{
       delete node.dataset.owners
       if(loose.has(id))c.y=loose.get(id).y
     }
     node.style.left=c.x+'px';node.style.top=c.y+'px'
   }
   paths()
 }
 function render(){
   const docs=new Map(),active=people.filter(p=>(!project||p.pid===project)&&onCanvas(p))
   const cols=Math.min(3,Math.max(1,Math.floor(stage.clientWidth/440)))
   const measure=[]
   graph=[]
   for(const p of active){
     for(const t of p.tasks){
       for(const edge of t.links)if(active.some(a=>a.id===edge.home&&a.tasks.some(q=>q.id===edge.task)))
         graph.push([p.id,edge.home,edge.kind==='wait'])
       if(!t.present)continue
       const key='work:'+t.work
       if(!docs.has(key))docs.set(key,{pid:p.pid,ref:t.present,people:new Map()})
       docs.get(key).people.set(p.id,p.staff)
       graph.push([p.id,key,false])
     }
   }
   graph=[...new Map(graph.map(e=>[JSON.stringify(e),e])).values()]
   // Filtering removes seats, not authors. Keep the original work's
   // byline even when the other contributor is in a different project.
   if(project)for(const p of people)if(p.pid!==project)
     for(const t of p.tasks)if(t.present)docs.get('work:'+t.work)?.people.set(p.id,p.staff)
   const old=cards.size?new Map(cards):null
   cards.clear()
   const proposed=new Map()
   // Keep collaborators together in a row, with work below its first author.
   // Size the row for the viewport aspect ratio instead of stacking projects.
   // Only new cards use proposed coordinates. Existing positions win in put().
   const pitch=475, order=new Set(), works=new Map()
   for(const [id,d] of docs){
     const owner=d.people.keys().next().value
     if(!works.has(owner))works.set(owner,[])
     works.get(owner).push(id)
   }
   // Place coauthors together before allocating the remaining new seats.
   // No assigned position changes when another member joins the work.
   for(const d of docs.values()){
     if(d.people.size>1)for(const id of d.people.keys())
       if(!project||active.some(p=>p.id===id))order.add(id)
   }
   for(const p of active){
     if(order.has(p.id))continue
     const peers=active.filter(a=>a.id!==p.id&&!order.has(a.id)&&graph.some(e=>e[0]===p.id&&e[1]===a.id))
     if(peers.length>1)order.add(peers.shift().id)
     order.add(p.id)
     for(const peer of peers)order.add(peer.id)
   }
   // Score complete rows, including their tallest stack of works. A pair
   // wrapping around a row stays adjacent because the next row runs back.
   const ids=[...order]
   let best=0,columns=1
   for(let n=1;n<=ids.length;n++){
     const width=(n-1)*pitch+460
     if(stage.clientWidth/width<best)break
     let height=0
     for(let i=0;i<ids.length;i+=n){
       const max=Math.max(...ids.slice(i,i+n).map(id=>works.get(id)?.length||0))
       height+=290+max*122
     }
     // fit() caps zoom at 100%. At that size prefer more columns so the
     // authors have room underneath for work they publish after setup.
     const score=Math.min(1,stage.clientWidth/width,stage.clientHeight/height)
     if(score>=best){best=score;columns=n}
   }
   let line=0,bottom=0
   ids.forEach((id,index)=>{
     if(index&&index%columns===0)line=bottom+42
     const col=index%columns
     const left=(Math.floor(index/columns)%2?columns-col-1:col)*pitch
     proposed.set(id,{left,y:line})
     bottom=Math.max(bottom,line+255+122*(works.get(id)?.length||0))
   })
   // A new work follows its author's real position, even if they dragged
   // the card. Find the closest free space in the same column or either
   // adjacent column. Existing coordinates are never recalculated.
   function placeWork(id,boxes){
     const author=docs.get(id).people.keys().next().value
     const owner=cards.get(author)
     const height=88, pad=30
     const center=owner.baseY+owner.node.offsetHeight/2
     let best
     for(const dx of [0,pitch,-pitch]){
       const left=owner.x+dx
       const neighbors=boxes.filter(b=>Math.abs(b.x-left)<400+pad)
       const intervals=neighbors.map(b=>{
         const top=b.baseY??b.y
         const h=b.height||b.node?.offsetHeight||214
         return [top-pad-height,top+h+pad]
       }).sort((a,b)=>a[0]-b[0])
       // Each occupied rectangle excludes a vertical interval of top
       // coordinates. Its two outer endpoints delimit the nearest gap.
       let below=center-height/2,above=below
       for(const [a,b] of intervals)if(a<below&&below<b)below=b
       for(const [a,b] of intervals.reverse())if(a<above&&above<b)above=a
       for(const y of [below,above]){
         const distance=Math.abs(dx)+Math.abs(y+height/2-center)
         if(!best||distance<best.distance)best={left,y,distance}
       }
     }
     return best
   }
   function put(id,node,label,index){
     const pos=data.layout[id]||old?.get(id)
     let left=pos?.baseX??pos?.x,upper=pos?.baseY??pos?.y
     if(left==null){
       const occupied=[...Object.values(data.layout),...cards.values()]
       const work=docs.has(id)
       const initial=work?placeWork(id,occupied):proposed.get(id)
       left=initial.left;upper=initial.y
       while(!work&&occupied.some(o=>
          Math.abs(o.x-left)<430&&upper<(o.baseY??o.y)+(o.height||o.node?.offsetHeight||214)+22&&
          upper+214+22>(o.baseY??o.y)))upper+=122
     }
     node.dataset.node=id;node.classList.toggle('selected',selected.has(id))
     const prior=old?.get(id)
     if(prior&&prior.label===label&&prior.signature===index)node=prior.node
     else if(prior){endBurst(prior.node);prior.node.replaceWith(node)}
     else scene.append(node)
     cards.set(id,{node,x:left,y:upper,baseX:left,baseY:upper,label,signature:index,anchor:node.classList.contains('work')?node.offsetHeight/2:107})
   }
   for(const p of active)put(p.id,person(p),p.staff,signature(p))
   for(const [id,d] of docs){
     const node=el('section','node work')
     const label=[...d.people.values()].sort().join(' · ')
     const work=id.slice(5),name=d.ref.split('/').pop()
     const origin=work.match(/^([0-9]+)\//)?.[1],pid=d.pid||origin||''
     const source=origin||pid
     const head=el('div','work-head')
     const byline=el('small','clip',(d.people.size>1?'共写 · ':'')+label+(source?'　／　'+source:''))
     byline.title=byline.textContent
     head.append(byline,
       button('意图稿',()=>showIntent({work},name)),
       button('对照',()=>preview(d.pid,d.ref,'',{pid,work},true)),
       ...openActions(work,()=>api.ask('preview',{pid:d.pid,ref:d.ref}),true))
     node.append(head,button(name+' ↗',()=>preview(d.pid,d.ref,'',{pid,work})),el('i','pin west'),el('i','pin east'))
     put(id,node,label,d.ref)
   }
   if(old)for(const [id,c] of old)if(!cards.has(id)){
     endBurst(c.node)
     c.node.remove()
     selected.delete(id);traced.delete(id)
     if(hovered===id)hovered=''
   }
   ui?.selection([...selected].filter(id=>!id.startsWith('work:')).length)
   applyHighlight()
   position(data.layout)
   for(const [id,c] of cards){
     const row={id,x:c.baseX,y:c.baseY,width:c.node.offsetWidth,height:c.node.offsetHeight,label:c.label,
       links:[...new Set(graph.filter(e=>e[0]===id||e[1]===id).map(e=>e[0]===id?e[1]:e[0]))]}
     const prev=data.layout[id]
     if(!prev||['label','height','width','links'].some(k=>JSON.stringify(prev[k])!==JSON.stringify(row[k])))measure.push(row)
   }
   if(!api.readonly&&!project&&measure.length)api.ask('measure',measure).then(rows=>{if(!dead)position(rows)}).catch(error)
   const projects=project?[project]:Object.keys(data.roots)
   count.textContent=projects.length+' 个项目　／　'+active.length+' 位成员　／　'+docs.size+' 件成果'
   count.title=projects.join(' · ')
   ui?.empty(!active.length)
   if(first&&cards.size&&api.workspace){
     first=false
     fit()
     // For a large saved graph, start at a readable card; F always fits all.
     if(scale<.75)locate(cards.keys().next().value,false)
   }
   if(first&&cards.size){first=false;scale=Math.min(1,(stage.clientWidth-30)/400);x=(stage.clientWidth-((cols-1)*475+400)*scale)/2;transform()}
 }
 // A short accent marks an observed change. A shared file alone does
 // not say which coauthor wrote it. Never guess who typed the change.
 const bursts=new Map()
 function endBurst(node){
   if(!bursts.has(node))return
   const {timer,keyboard}=bursts.get(node)
   win.clearTimeout(timer)
   keyboard.up('change')
   bursts.delete(node)
 }
 function burst(id,code){
   const node=cards.get(id)?.node
   if(node?.dataset.presence!=='active'||!api.workspace||!ui?.isBoard()||doc.hidden||
      win.matchMedia('(prefers-reduced-motion: reduce)').matches)return
   const keyboard=keyboards.get(node.querySelector('.art'))
   if(!keyboard)return
   endBurst(node)
   // A change has no physical key-up. Give it a single short accent.
   keyboard.down('change',code)
   bursts.set(node,{keyboard,timer:win.setTimeout(()=>endBurst(node),180)})
 }
 function fileChanged(change){
   ui?.fileChanged(change)
   if(!change.pid||!change.ref)return
   const key=change.pid+'/'+decodeURIComponent(change.ref)
   const owners=people.filter(p=>p.tasks.some(t=>t.work&&!t.work.startsWith('https:')&&
     decodeURIComponent(t.work.split(/[?#]/)[0])===key))
   if(owners.length===1)burst(owners[0].id,'ArrowUp')
 }
 function update(snapshot,changed){
   data=snapshot;people=data.people
   if(project&&!Object.hasOwn(data.roots,project))project=''
   alert.textContent=Object.entries(data.errors).map(([id,v])=>id+' · '+v).join('　')
   showHighlight(data.highlight)
   render()
   ui?.update(snapshot)
   panel.querySelector('.members')?.redraw()
   if(changed)for(const id of changed)burst(id,'KeyF')
 }
 // A drag over the file name selects text. Only a click opens the work.
 stage.addEventListener('click',e=>{
   const selection=root.getSelection()
   if(e.detail&&e.target.closest('.work>button')&&!selection.isCollapsed&&e.target.contains(selection.anchorNode))
     e.stopPropagation()
 },true)
 // Moving the board past a title cannot begin a text selection. Starting
 // on the title itself still allows normal selection and copying.
 function clearDrag(){
   landing.remove()
   drag?.c?.node.classList.remove('undocked')
   drag=null
   tap=null
 }
 function startWorkMove(move){
   const {key,c}=move
   // Ask the same layout pass that will run on reopen. Only this work
   // becomes automatic. Other people's positions and links are unchanged.
   move.slot=docks.get(key) || api.dock(dockBoxes.map(b=>b.id===key?{...b,fixed:false}:b),graph).mounted.get(key)
   c.node.classList.add('undocked')
   if(docks.delete(key)){
     for(const owner of move.slot.owners){
       if(![...docks.values()].some(d=>d.owners.includes(owner)))cards.get(owner).node.classList.remove('seated')
     }
     // If a shared shelf shrinks, keep the same part under the pointer.
     const width=c.node.offsetWidth
     delete c.node.dataset.owners
     c.node.style.width=''
     move.x+=move.grip*(width-c.node.offsetWidth)
     c.x=move.x
     paths()
   }
   move.width=c.node.offsetWidth
 }
 function showLanding(move){
   const {slot,c}=move
   if(!slot)return
   // Accept the card edge along a wide shelf or a corner held over its
   // top strip. The strip stops halfway down to keep stacked works distinct.
   const range=Math.min(36/scale,slot.height/2)
   const dx=Math.max(slot.x-c.x,c.x+move.width-slot.x-slot.width,0)
   const handX=c.x+move.grip*move.width,handY=c.y+move.gripY
   const over=handX>=slot.x&&handX<=slot.x+slot.width&&handY>=slot.y&&handY<=slot.y+range
   const near=over||Math.hypot(dx,c.y-slot.y)<=range
   if(near===!!move.snap)return
   move.snap=near?slot:null
   if(!near){landing.remove();return}
   Object.assign(landing.style,{left:slot.x+'px',top:slot.y+'px',width:slot.width+'px',height:slot.height+'px'})
   landing.firstChild.textContent=slot.owners.length>1?'松开吸附到共用底座':'松开吸附'
   scene.append(landing)
 }
 stage.addEventListener('selectstart',e=>{if(drag)e.preventDefault()})
 stage.onpointerdown=e=>{
   if(drag)return
   settling?.cancel()
   scene.classList.remove('zooming')
   if(e.button===0)tap={id:e.pointerId,x:e.clientX,y:e.clientY,moved:false,key:nodeId(e.target)}
   if(e.button!==0||e.target.closest('button,details,.detail'))return
   const n=e.target.closest('[data-node]'),key=n?.dataset.node,c=cards.get(key)
   if(c&&!e.ctrlKey&&!e.metaKey&&win.getComputedStyle(e.target).userSelect==='text')return
   if(c)select(key,e.ctrlKey||e.metaKey)
   if(c&&api.readonly)return
   drag={key,c,ox:e.clientX,oy:e.clientY,x:c?c.x:x,y:c?c.y:y,multi:e.ctrlKey||e.metaKey,pointer:e.pointerId}
   if(key?.startsWith('work:')){
     const rect=c.node.getBoundingClientRect()
     drag.work=true
     drag.grip=(e.clientX-rect.left)/rect.width
     drag.gripY=(e.clientY-rect.top)/scale
   }
   drag.attached=[]
   for(const [id,d] of docks){
     if(d.owners.length===1&&d.owners[0]===key){
       const child=cards.get(id)
       drag.attached.push({child,x:child.x,y:child.y})
     }
   }
   stage.setPointerCapture(e.pointerId)
 }
 stage.onpointermove=e=>{
   if(tap&&tap.id===e.pointerId&&!tap.moved&&Math.hypot(e.clientX-tap.x,e.clientY-tap.y)>=4)tap.moved=true
   if(!drag||drag.pointer!==e.pointerId)return
   const {c,ox,oy}=drag
   const dx=e.clientX-ox,dy=e.clientY-oy
   if(!drag.moved){
     if(Math.hypot(dx,dy)<(docks.has(drag.key)?12:4))return
     if(drag.work)startWorkMove(drag)
   }
   drag.moved=true
   if(c){
     c.x=drag.x+dx/scale;c.y=drag.y+dy/scale
     c.node.style.left=c.x+'px';c.node.style.top=c.y+'px'
     for(const item of drag.attached){
       const child=item.child
       child.x=item.x+dx/scale;child.y=item.y+dy/scale
       child.node.style.left=child.x+'px';child.node.style.top=child.y+'px'
     }
     stretch(drag.key,dx/scale,dy/scale)
     if(drag.work)showLanding(drag)
   }else{x=drag.x+dx;y=drag.y+dy;transform()}
 }
 stage.onpointerup=async e=>{
   if(drag&&drag.pointer!==e.pointerId)return
   const press=tap;tap=null
   // A plain click on a card or free canvas dismisses the focus without changing selection or drag behavior.
   if(press&&press.id===e.pointerId&&!press.moved){
     clearHighlight()
     if(!e.ctrlKey&&!e.metaKey){
       traced=new Set(press.key?[press.key]:[]);light()
     }
   }
   const move=drag
   clearDrag()
   if(!move)return
   // Pointer capture also sends node drags here. Only a plain tap on free space dismisses the panel.
   if(!move.c){
     if(!move.moved&&!move.multi&&!panel.hidden)close()
     return
   }
   if(!move.moved)return
   const {key,c,snap}=move
   const destination=snap||c
   const from={x:c.x,y:c.y}
   try{
     const request={id:key,x:destination.x,y:destination.y}
     if(snap)request.dock=true
     position(await api.ask('place',request))
     if(snap&&docks.has(key)&&!win.matchMedia('(prefers-reduced-motion: reduce)').matches){
       settling=c.node.animate([
         {translate:(from.x-c.x)+'px '+(from.y-c.y)+'px',width:move.width+'px'},
         {translate:'0 0',width:c.node.style.width}
       ],{duration:160,easing:'ease-out'})
     }
   }
   catch(e){position(data.layout);error(e)}
 }
 stage.onpointercancel=()=>{clearDrag();position(data.layout)}
 stage.onwheel=e=>{
   if(e.target.closest('.detail')&&!e.ctrlKey)return
   e.preventDefault()
   const rect=stage.getBoundingClientRect()
   if(e.ctrlKey||e.metaKey){
     magnify(scale*Math.exp(-e.deltaY*.003),e.clientX-rect.left,e.clientY-rect.top)
   }
   else{scene.classList.remove('zooming');x-=e.deltaX;y-=e.deltaY;transform()}
 }
 stage.tabIndex=0;shell.onkeydown=e=>{
   if(e.key==='Escape'&&drag?.work){clearDrag();position(data.layout);return}
   if(e.key==='Escape'&&!shell.querySelector('dialog[open]'))close()
   if(e.key.toLowerCase()==='f'&&!e.target.closest('input,textarea,select,dialog')&&!e.ctrlKey&&!e.metaKey&&(!ui||ui.isBoard()))fit()
 }
 return {update,presence,focusTarget,highlight:showHighlight,error,position,
   skinChanged(){
     for(const art of shell.querySelectorAll('.art[data-staff]'))paintCat(art,art.dataset.staff)
     if(cards.size)position(data.layout)
     ui?.skinChanged()
   },
   fileChanged,
   reconcile(){return panel.querySelector('.reading')?.review?.reconcile()},
   configured(){ui?.configured()},
   connected(value){ui?.connected(value)},
   services(items){ui?.services(items)},
   navigate(page){return ui?.navigate(page)},
   dispose(){dead=true;for(const node of bursts.keys())endBurst(node);ui?.dispose();close();shell.remove()}}
}
if(typeof module==='object')module.exports=mount
else window.Paoe.mount=mount
})()
