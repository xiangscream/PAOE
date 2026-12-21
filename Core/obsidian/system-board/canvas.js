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
 top.append(brand,nav);panel.hidden=true;alert.onclick=()=>alert.textContent=''
 shell.append(top,stage,foot,panel,alert);root.append(shell)
 const cards=new Map(),open=new Set(),selected=new Set(),pinned=new Set()
 let data,graph=[],people=[],scale=1,x=34,y=56,first=true,drag,epoch=0,history=[],dead=false
 const zoom=button('100%',()=>magnify(1))
 nav.append(button('成员',team),button('CAT',rooms),button('旧版记录',legacy),button('刷新',async()=>api.refresh()),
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
 function overlay(title,wide=false,remember=true){
   const token=++epoch
   if(remember&&!panel.hidden)history.push({nodes:[...panel.childNodes],wide:panel.classList.contains('wide')})
   panel.hidden=false;panel.classList.toggle('wide',wide)
   const bar=el('div'),body=el('article')
   if(history.length)bar.append(button('←',()=>{
     ++epoch
     const last=history.pop();panel.replaceChildren(...last.nodes);panel.classList.toggle('wide',last.wide)
   }))
   const label=el('strong','clip',title);label.title=title
   bar.append(label,button('关闭',close))
   panel.replaceChildren(bar,body)
   return {bar,body,valid:()=>token===epoch}
 }
 function close(){++epoch;panel.hidden=true;panel.replaceChildren();history=[]}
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
     const reply=await api.ask('cat',room.id)
     if(!thread.valid())return
     for(const m of reply.messages){
       const block=el('section','entry')
       block.append(el('b','',m.sender_id+' · '+m.seq),el('div','line',m.body))
       thread.body.append(block)
     }
     if(!reply.messages.length)thread.body.textContent='暂无消息'
   }))
 }
 function legacy(){
   const {body}=overlay('旧版记录 · 只读')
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
 function markdown(body,d){
   const nodes=[]
   for(const line of d.text.split(/\r?\n/)){
     const row=el(/^#/.test(line)?'h3':'div','line')
     let end=0
     for(const m of line.matchAll(/\[([^\]]+)\]\((<[^>]+>|[^)]+)\)/g)){
       row.append(line.slice(end,m.index),button(m[1],()=>preview(d.pid,m[2].replace(/^<|>$/g,''),d.name)))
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
 async function preview(pid,ref,base=''){
   const d=await api.ask('preview',{pid,ref,base})
   const view=overlay((d.pid||'外部')+' · '+(d.name||ref),true)
   view.bar.insertBefore(button('外开 ↗',()=>api.open(d.url)),view.bar.lastChild)
   if(d.kind==='md')markdown(view.body,d)
   else if(d.kind==='txt')view.body.append(el('pre','',d.text))
   else if(d.kind==='url')view.body.append(button('在浏览器打开 '+d.url,()=>api.open(d.url)))
   else{
     const tag=['html','htm','pdf'].includes(d.kind)?'iframe':['mp4','webm'].includes(d.kind)?'video':['mp3','wav'].includes(d.kind)?'audio':'img'
     const media=el(tag);media.controls=true;media.title=d.name
     if(tag==='iframe')media.setAttribute('sandbox','allow-scripts')
     media.onerror=()=>error('预览失败，请核对原件或使用外开')
     media.src=d.url;view.body.append(media)
   }
   api.annotate?.(view,d,people,api)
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
     if(task.present)section.append(button('看成果 ↗',()=>preview(p.pid,task.present)))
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
   if(focus?.present)ops.append(button('成果 ↗',()=>preview(p.pid,focus.present)))
   else if(p.tasks.some(t=>t.waiting))ops.append(el('span','total','有等待'))
   content.append(identity,title,plan,ops)
   main.append(art,content,el('i','pin west'),el('i','pin east'));node.append(main)
   if(open.has(p.id))detail(node,p)
   return node
 }
 function paths(){
   wire.replaceChildren()
   for(const [a,b,dashed] of graph){
     const l=cards.get(a),r=cards.get(b)
     if(!l||!r||a===b)continue
     const from=l.x<r.x?l:r,to=l.x<r.x?r:l
     const x1=from.x+400,x2=to.x,y1=from.y+from.anchor,y2=to.y+to.anchor
     const mid=(x1+x2)/2
     const path=doc.createElementNS(wire.namespaceURI,'path')
     path.setAttribute('d',x2>x1?'M'+x1+' '+y1+'H'+mid+'V'+y2+'H'+x2:
       'M'+x1+' '+y1+'H'+(Math.max(x1,x2+400)+16)+'V'+y2+'H'+(x2+400))
     if(dashed)path.setAttribute('stroke-dasharray','5 4')
     wire.append(path)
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
   const docs=new Map(),active=people.filter(p=>p.tasks.length||p.error||pinned.has(p.id))
   const cols=Math.min(3,Math.max(1,Math.floor(stage.clientWidth/440)))
   const measure=[]
   graph=[]
   for(const p of active){
     for(const t of p.tasks){
       for(const edge of t.links)if(active.some(a=>a.id===edge.home&&a.tasks.some(q=>q.id===edge.task)))
         graph.push([p.id,edge.home,edge.kind==='wait'])
       if(!t.present)continue
       const key='work:'+(t.present.match(/^\d+\/Works\//)||t.present.startsWith('https://')?'':p.pid+'/')+t.present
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
     node.append(el('small','',label+'　／　'+d.pid),button(d.ref.split('/').pop()+' ↗',()=>preview(d.pid,d.ref)),el('i','pin west'),el('i','pin east'))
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
   drag={key,c,ox:e.clientX,oy:e.clientY,x:c?c.x:x,y:c?c.y:y}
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
   if(!move?.c||!move.moved)return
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
