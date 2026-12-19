import {createApp,ref,computed,nextTick,onMounted,onBeforeUnmount} from 'vue'
import {VueFlow,useVueFlow,Handle,Position,BaseEdge} from '@vue-flow/core'
import '@vue-flow/core/dist/style.css'
import 'ui/styles.css'
import 'desk/shared/host.css'
import './deck.css'
import {avatar} from './avatar'
import {Operations} from './operations'
import Pages from './Pages.vue'
import './wire.css'
import Review from './Review.vue'
import History from './History.vue'
import {carryPositions,compose,elbow} from './unified-layout'
import './unified.css'
export const css="WIRE_CSS"

function signal(r,state){
 if(r.paused)return '暂停'
 if(state==='active')return '活跃'
 if(state==='sleeping')return '休眠'
 return state==='offline'?'离线':'未知'
}
function status(r){
 if(r.error)return '待核'
 const label={done:'已办',doing:'进行中',waiting:'等待',open:'待办',todo:'待办',cancelled:'已取消',
  invited:'待接手',retired:'已退场',unverified:'待核对',needs_review:'需复核'}
 const current=label[r.state]||r.state
 if(r.state==='cancelled')return current
 if(r.delivery==='accepted')return '已验收'
 if(r.delivery==='delivered')return r.state==='done'?'已交付':current+' · 阶段已交付'
 return current
}
function bounds(n){
 const {x,y}=n.position
 return {x,y,w:n.dimensions?.width||300,h:n.dimensions?.height||200}
}
// Graph identity belongs to a member on one mainline, not to any single task.
function projectNodes(s,layout){
 const people=new Map(s.people.map(p=>[p.who,p]))
 const grouped=new Map(),assigned=new Set()
 const live=new Set(s.rows.filter(r=>r.lead&&r.state!=='done'&&r.state!=='cancelled').map(r=>r.main))
 for(const row of s.rows){
  if(!live.has(row.main))continue
  const id=row.id.slice(0,row.id.lastIndexOf('/'))
  if(!grouped.has(id))grouped.set(id,[])
  grouped.get(id).push(row)
  assigned.add(row.who)
 }
 const rows=[]
 for(const [id,tasks] of grouped){
  const {who,main}=tasks[0]
  const person=people.get(who)
  const original=tasks.find(t=>layout.points[t.id])
  if(!layout.points[id]&&original){
   layout.points[id]=layout.points[original.id]
   layout.fold[id]=layout.fold[original.id]||false
  }
  const rank={doing:0,todo:1,waiting:2,done:3,'已回件':3}
  tasks.sort((a,b)=>(rank[a.state]??2)-(rank[b.state]??2))
  rows.push({...tasks[0],id,who,main,tasks,external:!person,paused:person?.paused,
    lead:tasks.some(t=>t.lead),verified:tasks.some(t=>t.verified&&!t.error)})
 }
 for(const person of s.people){
  if(assigned.has(person.who))continue
  const id=s.project+'/team/'+person.who
  rows.push({...person,id,member:true,main:null,tasks:[],key:id})
 }
 return rows
}
export function mount(root,read,openFile,invoke,subscribe,documentHost){
 const project=documentHost.project
 const prefix='paoe-board:'+project+':publishers:'
 const saved=k=>JSON.parse(localStorage.getItem(prefix+k)||'{}')
 const app=createApp({components:{VueFlow,Handle,BaseEdge,Operations,Pages,Review,History},setup(){
  const {getSelectedNodes,getNodes,getViewport,setViewport,fitView,viewport,zoomIn,zoomOut,zoomTo,
   setCenter,dimensions,addSelectedNodes,removeSelectedElements}=useVueFlow()
  const nodes=ref([]),edges=ref([]),time=ref(''),error=ref(''),busy=ref(false),panel=ref(null)
  const offers=ref([]),publicationError=ref('')
  const presence=ref({})
  const statusFor=r=>signal(r,presence.value[r.home||r.who]||r.presence)
  const historyRev=ref(0)
  const ops=ref(),pages=ref(),tab=ref('画板'),opened=ref(null)
  const closed=ref(saved('closed')),receipts=ref(saved('reviews')),only=ref(false),tray=ref(false)
  const works=computed(()=>nodes.value.filter(n=>n.type==='work').map(n=>n.data))
  const state=d=>receipts.value[d.entry.reviewId]
  // A decision for the same publishing request never applies to a subsequent edit.
  const revised=d=>!state(d)&&Object.values(receipts.value).some(r=>r.ok&&r.request?.key===d.entry.key&&r.version===d.entry.version)
  const waiting=d=>d.review&&d.entry.canReview&&!state(d)?.ok&&!revised(d)
  const statusText=d=>state(d)?.ok?state(d).decision:state(d)?'待核对':d.review&&revised(d)?'稿件有变':d.review?(d.entry.canReview?'待审':'只读'):''
  const owned=id=>works.value.filter(d=>d.ownerId===id)
  const shown=computed(()=>{
   const active=new Set(works.value.filter(d=>!d.ownerId&&!closed.value[d.id]).map(d=>d.id))
   for(const r of roster.value){
    const candidates=owned(r.id).filter(d=>!closed.value[d.id])
    candidates.sort((a,b)=>Number(!!layout.fixed[b.id])-Number(!!layout.fixed[a.id]))
    for(const d of candidates.slice(0,4))active.add(d.id)
   }
   return active
  })
  const count=who=>owned(who).filter(d=>shown.value.has(d.id)).length
  const hidden=computed(()=>works.value.filter(d=>!shown.value.has(d.id)))
  const visible=d=>shown.value.has(d.id)&&(!only.value||waiting(d))
  const wire=edge=>elbow(edge,getNodes.value.filter(n=>n.type==='person'||visible(n.data)))
  function setClosed(items,hide){
   for(const d of items)closed.value[d.id]=hide
   localStorage.setItem(prefix+'closed',JSON.stringify(closed.value))
  }
  function restore(d){
   const group=owned(d.ownerId).filter(p=>shown.value.has(p.id))
   if(group.length>=4){
    const last=group.findLast(p=>!layout.fixed[p.id])
    if(!last){trayNotice.value='请先收起一件已固定的材料';return}
    setClosed([last],true)
   }
   only.value=false;setClosed([d],false);tray.value=false
   const n=getNodes.value.find(n=>n.data.id===d.id)
   if(n)centerGroup([n])
  }
  const trayNotice=ref('')
  function toggleDocs(who){
   only.value=false
   setClosed(owned(who),count(who)>0)
  }
  let opening=false
  async function openEntry(d){
   if(!visible(d))return
   panel.value=null;tray.value=false
   const [link]=d.entry.blocks
   if(d.entry.blocks.length===1&&link.folder){
    if(opening)return
    opening=true
    try{
     await documentHost.displays.open(link)
     const doc=root.ownerDocument
     doc.defaultView.setTimeout(()=>{
      if(!disposed&&doc.hasFocus())documentHost.problem('已请求打开目录。若未看到资源管理器，请检查窗口或路径 · '+link.folder)
     },1200)
    }
    catch(e){documentHost.problem('打开失败 · '+e.message)}
    finally{opening=false}
    return
   }
   opened.value=d
  }
  function leave(){opened.value=null;nextTick(()=>root.querySelector('.wire')?.focus({preventScroll:true}))}
  function follow(){
   for(const n of getNodes.value.filter(n=>n.type==='work')){
    const origin=layout.points[n.id]
    if(!origin||layout.fixed[n.data.id])continue
    const owner=getNodes.value.find(p=>p.type==='person'&&p.id===n.data.ownerId)
    if(!owner)continue
    const start=layout.points[owner.id]
    n.position={x:origin.x+owner.position.x-start.x,y:origin.y+owner.position.y-start.y}
   }
  }
  function dragMove(e){if(e.node.type==='person')follow()}
  function drop(e){
   if(e.node.type==='work')layout.fixed[e.node.data.id]=true
   else follow()
   save()
  }
  function go(name,person){panel.value=null;searching.value=false;if(name==='INDEX')pages.value.index();else pages.value.go(name,person)}
  function attach({who,item}){
   const row=roster.value.find(r=>r.who===who)
   if(row?.external){documentHost.problem('外部协作方仅展示本库分工');return}
   ops.value.start(row?[row]:selected.value, [item.title,item.toolId?'工具 ID · '+item.toolId:'',item.path||item.id].filter(Boolean).join('\n'))
  }
  function step(r,n){choose(r.id,r.tasks[(r.tasks.findIndex(t=>t.key===r.key)+n+r.tasks.length)%r.tasks.length].key)}
  const name=r=>r.role||r.who
  const roster=computed(()=>nodes.value.filter(n=>n.type==='person').map(n=>n.data))
  function connect({source,target}){
   const from=roster.value.find(r=>r.id===source),to=roster.value.find(r=>r.id===target)
   if(from?.external||to?.external){documentHost.problem('外部协作方仅展示本项目分工');return}
   if(from&&to&&from.who!==to.who)ops.value.connect(from,to)
  }
  // Live plans come from the exact member task. Never borrow Current from a different task.
  const assignments=computed(()=>roster.value.filter(p=>!p.lead&&p.main===panel.value?.row?.main)
    .flatMap(person=>person.tasks.map(task=>({person,task}))))
  const active=computed(()=>assignments.value.filter(({task})=>!['done','cancelled'].includes(task.state)))
  const history=computed(()=>assignments.value.filter(({task})=>['done','cancelled'].includes(task.state)))
  const selected=computed(()=>getSelectedNodes.value.filter(n=>n.type==='person'&&!n.data.external).map(n=>n.data))
  const key='paoe-board-readonly:'+project+':layout:v2'
  const query=ref(''),searching=ref(false),previous=ref(null),hovered=ref(null)
  const layout=JSON.parse(localStorage.getItem(key)||'{"points":{},"fold":{},"fixed":{}}')
  const initial=localStorage.getItem(key)?{}:{all:saved('layout').all,order:JSON.parse(localStorage.getItem('paoe-board-readonly:'+project+':layout:v1')||'{}').points}
  const fold=ref(layout.fold),sources=ref({}),teamSize=ref(0)
  const rowFor=({id,tasks,external,paused,lead},task)=>({...task,id,tasks,external,paused,lead})
  function choose(id,key){
   const n=nodes.value.find(n=>n.id===id)
   const t=n.data.tasks.find(t=>t.key===key)
   if(t){
    n.data=rowFor(n.data,t)
    n.data.expanded=true
    fold.value[id]=false
    save()
   }
  }

  const matches=computed(()=>roster.value.filter(r=>[r.who,name(r),r.role,...r.tasks.map(t=>t.title)].join(' ').toLowerCase().includes(query.value.trim().toLowerCase())))
  function savePoints(){localStorage.setItem(key,JSON.stringify(layout))}
  function save(){
   if(!getNodes.value.length)return
   for(const n of getNodes.value)layout.points[n.id]={...n.position}
   layout.viewport=getViewport();layout.fold=fold.value
   localStorage.setItem(key,JSON.stringify(layout))
  }
  let disposed=false,lastContent,snapshot
  // Coalesce per source. A newer file event invalidates an in-flight result
  // immediately, including its approved paths, without cancelling the other lane.
  const lanes={team:{version:0},offers:{version:0}}
  async function load(kind){
   const lane=lanes[kind]
   if(lane.running){lane.again=true;return}
   lane.running=true
   busy.value=true
   try{
    do{
     lane.again=false
     const version=lane.version
     try{
      const result=await (kind==='team'?read():documentHost.displays.read())
      if(disposed||version!==lane.version)continue
      if(kind==='team'){
       result.approve()
       presence.value=result.presence
       snapshot=result
       error.value=''
      }else{
       offers.value=result()
       publicationError.value=''
      }
      if(snapshot)paint(snapshot)
     }catch(e){
      if(disposed||version!==lane.version)continue
      if(kind==='team')error.value='读取失败 · '+e.message+(time.value?'。当前仍为上次成功读数。':'')
      else publicationError.value='展示未刷新 · '+e.message
     }
    }while(lane.again&&!disposed)
   }finally{
    lane.running=false
    busy.value=lanes.team.running||lanes.offers.running
   }
  }
  function refresh(kind){
   if(disposed)return
   if(kind==='team'||kind==='offers')return load(kind)
   if(kind?.type==='click')refresh.document()
   for(const name of Object.keys(lanes)){
    refresh.invalidate(name)
    load(name)
   }
  }
  refresh.invalidate=kind=>{lanes[kind].version++}
  refresh.pause=()=>{
   for(const lane of Object.values(lanes)){
    lane.version++
    lane.again=false
   }
  }
  function paint(s){
    const content=JSON.stringify([s.people,s.rows,s.sources,offers.value.map(t=>[t.key,t.revision])])
    if(content===lastContent){
     time.value=s.time;sources.value=s.sources;return
    }
    const rows=projectNodes(s,layout)
    const current=getNodes.value
    const before=new Map(current.map(n=>[n.id,n]))
    for(const n of current)layout.points[n.id]={...n.position}
    for(const r of rows){
     const was=before.get(r.id)?.data
     if(was&&!r.member){
      const t=r.tasks.find(t=>t.key===was.key)
      if(t)Object.assign(r,rowFor(r,t))
     }
    }
    carryPositions(rows,layout,project)
    const cards=compose(rows,offers.value,layout,project,initial)
    initial.all=null
    const people=rows.map(r=>({id:r.id,type:'person',position:{...layout.points[r.id]},data:r,selected:before.get(r.id)?.selected||false}))
    const next=people.concat(cards)
    const same=next.length===current.length&&next.every(n=>before.has(n.id))
    // Preserve the actual Vue Flow nodes during a click, drag or an open review.
    if(same){
     for(const n of next){
      const prior=before.get(n.id)
      const changed=n.type==='work'?prior.data.entry.revision!==n.data.entry.revision||
       prior.data.ownerId!==n.data.ownerId:JSON.stringify(prior.data)!==JSON.stringify(n.data)
      if(changed)prior.data=n.data
     }
    }else nodes.value=next
    const leaders=new Map(rows.filter(r=>r.lead).map(r=>[r.main,r.id]))
    const lines=rows.filter(r=>!r.member&&!r.lead&&r.verified&&leaders.has(r.main)).map(r=>({
      id:r.id,source:leaders.get(r.main),target:r.id,type:'cable'}))
    for(const w of nodes.value.filter(n=>n.type==='work')){
     const a=rows.find(r=>r.id===w.data.ownerId)
     if(a)lines.push({id:'published:'+w.id,source:a.id,target:w.id,type:'published',selectable:false})
    }
    if(!same||lines.length!==edges.value.length||lines.some((e,i)=>e.source!==edges.value[i].source||e.target!==edges.value[i].target))edges.value=lines
    if(!same){savePoints();previous.value=null}
    if(panel.value?.row){
     const r=rows.find(r=>r.id===panel.value.row.id)
     // A member can have many assignments. Keep the exact selected task or close.
     panel.value=r?.tasks.length&&r.key===panel.value.row.key?{row:r}:null
    }
    sources.value=s.sources
    teamSize.value=s.people.length
    time.value=s.time
    lastContent=content
  }
  refresh.document=file=>{
   if(!file||file==='HISTORY.md')historyRev.value++
   pages.value?.reread(file)
  }
  const detach=subscribe(refresh)
  onBeforeUnmount(()=>{disposed=true;detach()})
  function centerGroup(group){
   if(!group.length)return
   const x=Math.min(...group.map(n=>n.position.x)),y=Math.min(...group.map(n=>n.position.y))
   const w=Math.max(...group.map(n=>n.position.x+234))-x,h=Math.max(...group.map(n=>n.position.y+108))-y
   const zoom=Math.min(1.25,(dimensions.value.width-38)/w,(dimensions.value.height-38)/h)
   return setCenter(x+w/2,y+h/2,{zoom:Math.max(.12,zoom)})
  }
  function overview(){return centerGroup(getNodes.value.filter(n=>n.type==='person'||visible(n.data)))}
  function focusPublications(){
   const docs=getNodes.value.filter(n=>n.type==='work'&&visible(n.data))
   const people=getNodes.value.filter(n=>n.type==='person'&&docs.some(d=>d.data.ownerId===n.id))
   centerGroup([...docs,...people])
  }
  let initialized=false
  function init(){
   if(initialized)return
   initialized=true
   if(layout.viewport)setViewport(layout.viewport)
   else if(dimensions.value.width<730&&works.value.some(visible)){
    const item=works.value.find(d=>visible(d)&&waiting(d))||works.value.find(visible)
    const owner=getNodes.value.find(n=>n.id===item.ownerId)
    centerGroup([owner,getNodes.value.find(n=>n.data.id===item.id)].filter(Boolean))
   }else overview()
  }
  function toggle(id){fold.value[id]=!fold.value[id];save()}
  function focus(id,key){
   if(!roster.value.some(r=>r.id===id))return
   if(key)choose(id,key)
   const n=getNodes.value.find(n=>n.id===id)
   if(!n)return
   removeSelectedElements();addSelectedNodes([n])
   const {x,y,w,h}=bounds(n)
   setCenter(x+w/2,y+h/2,{zoom:Math.min(1.27,dimensions.value.width/(w+48),(dimensions.value.height-28)/Math.min(h,690)),duration:220})
   searching.value=false;query.value=''
  }
  function arrange(){
   if(previous.value){
    layout.points=previous.value.points;layout.fixed=previous.value.fixed;previous.value=null
   }else{
    previous.value={points:layout.points,fixed:layout.fixed}
    layout.points={};layout.fixed={}
   }
   compose(roster.value,offers.value,layout,project)
   for(const n of getNodes.value)if(layout.points[n.id])n.position={...layout.points[n.id]}
   savePoints()
   nextTick(overview)
  }
  function shortcut(e){
   if(opened.value)return
   if(e.target.closest('.work-proof')&&e.key.toLowerCase()!=='f')return
   if(ops.value?.escape(e)||tab.value!=='画板')return
   if(e.key==='Escape'){tray.value=false;searching.value=false;panel.value=null;removeSelectedElements();return}
   if(e.ctrlKey||e.metaKey||e.target.matches('input,textarea,select,[contenteditable]'))return
   if(e.key==='/'){e.preventDefault();root.querySelector('input[type=search]')?.focus()}
   if(e.key.toLowerCase()==='f')overview()
  }
  onMounted(()=>root.addEventListener('keydown',shortcut))
  onBeforeUnmount(()=>root.removeEventListener('keydown',shortcut))
  function show(row){
   panel.value={row}
   nextTick(()=>{const aside=root.querySelector('aside.review');if(aside)aside.scrollTop=0})
  }
  function openAssignment(person,task){
   choose(person.id,task.key)
   show(nodes.value.find(n=>n.id===person.id).data)
  }
  function openLead(row){
   const lead=roster.value.find(p=>p.lead&&p.main===row.main)
   if(lead)show(lead)
  }
  // Ctrl+左键点卡片增减多人：不开资料、不跳页、不变排布；链接与连线柄保持原生行为。
  let press=null
  function cardDown(e){press=[e.clientX,e.clientY]}
  function cardClick(e,id){
   if(!(e.ctrlKey||e.metaKey))return
   if(e.target.closest('a,.vue-flow__handle'))return
   if(press&&Math.hypot(e.clientX-press[0],e.clientY-press[1])>5)return
   e.preventDefault();e.stopPropagation()
   const n=getNodes.value.find(n=>n.id===id)
   if(!n)return
   if(getSelectedNodes.value.some(s=>s.id===id))removeSelectedElements([n])
   else addSelectedNodes([...getSelectedNodes.value,n])
  }
  return {historyRev,opened,openEntry,revised,leave,avatar,project,only,tray,trayNotice,hidden,waiting,works,shown,receipts,statusText,visible,count,owned,
   setClosed,restore,toggleDocs,dragMove,drop,follow,focusPublications,offers,publicationError,ops,invoke,roster,connect,nodes,edges,selected,Position,save,init,overview,time,error,busy,refresh,show,panel,sources,openAssignment,openLead,
   active,history,status,statusFor,wire,focus,overview,arrange,previous,viewport,zoomIn,zoomOut,zoomTo,query,searching,matches,
   pages,tab,go,documentHost,openFile,attach,name,step,cardDown,cardClick}
 },template:`
 <div class="wire" tabindex="0" @pointerdown="e=>{if(!e.target.closest('.finder'))searching=false}">
  <Review :project="project" v-if="opened" :revised="revised(opened)" :opened="opened" :entries="offers" :source="documentHost.displays" :issue="publicationError||error" @updated="value=>receipts=value" @leave="leave"/>
  <header v-if="tab==='画板'" class="screen" :inert="!!opened">
   <strong>{{project}}　项目画板</strong>
   <button class="wait" :aria-pressed="only" @click="only=!only">只看待审 {{works.filter(waiting).length}}</button>
   <button class="hide-doc" @click="tray=!tray;trayNotice=''">已收起 {{hidden.length}}</button>
   <div class="stash" v-if="tray"><button @click="tray=false">× 关闭</button><span>{{trayNotice||(!hidden.length?'没有收起的呈现物':'')}}</span>
    <button v-for="d in hidden" :key="d.id" @click="restore(d)">{{d.owner}}　{{d.name}}　{{waiting(d)?'待审 · ':''}}恢复</button>
   </div>
   <span v-if="sources.issues?.length" role="status" :title="sources.issues.map(i=>i.locator).join('、')">{{sources.issues.length===1&&sources.issues[0].state==='section_missing'?'INDEX 未设「当前主线」':'请核对 INDEX · '+sources.issues.length+' 项'}}</span>
   <span v-else-if="sources.empty" role="status">当前没有主线分工</span>
   <span v-if="publicationError" role="alert">{{publicationError}}</span>
   <span class="selection" aria-live="polite">{{selected.length?'已选 '+selected.map(r=>r.who).join('、'):'Ctrl + 点按多选'}}</span>
   <div class="finder">
    <input type="search" v-model="query" placeholder="找成员或任务" aria-label="找成员或任务" @input="searching=true" @focus="searching=true" @keydown.enter="matches.length&&focus(matches[0].id)">
    <div class="results" v-if="searching&&query"><button v-for="r in matches" :key="r.id" @click="focus(r.id)">{{r.who}}　{{name(r)}}</button><p v-if="!matches.length">未找到</p></div>
   </div>
  </header>
  <div class="notice" v-if="error">{{error}} <button @click="refresh">重试</button></div>
  <div class="graph" :class="{away:tab!=='画板'}" :inert="tab!=='画板'||!!opened">
  <span v-if="!nodes.length&&busy">读取中…</span>
  <VueFlow v-if="nodes.length" v-model:nodes="nodes" v-model:edges="edges" :delete-key-code="null" :min-zoom=".12" :max-zoom="2.4" :zoom-on-double-click="false" :selection-key-code="false" :multi-selection-key-code="['Control','Meta']" :node-drag-threshold="4"
    :pan-on-drag="true" :pan-activation-key-code="'Space'" :connection-line-style="{stroke:'black',strokeWidth:1}" connection-mode="loose"
    @nodes-initialized="init" :nodes-connectable="!error" :connect-on-click="false" @connect="connect" :connection-radius="28" :edges-updatable="false" @node-drag="dragMove" @node-drag-stop="drop" @selection-drag="follow" @selection-drag-stop="save" @viewport-change-end="save" @edge-click="$event.edge.type==='cable'&&show(nodes.find(n=>n.id===$event.edge.target).data)" @node-double-click="$event.node.type==='person'?focus($event.node.id):openEntry($event.node.data)">

   <template #edge-cable="edge"><BaseEdge :path="wire(edge)" :interaction-width="18"/></template>
   <template #edge-published="edge"><BaseEdge v-if="visible(edge.targetNode.data)" :path="wire(edge)" :interaction-width="0"/></template>
   <template #node-work="{data:d}">
    <div class="doc" :class="{unseen:!visible(d),pending:waiting(d)}" :data-key="d.id" :tabindex="visible(d)?0:-1" @keydown.enter.self="openEntry(d)" @dblclick.stop="openEntry(d)">
     <Handle type="target" class="pub-port" :position="Position.Left" :connectable="false"/>
     <div class="format"><svg viewBox="0 0 16 16"><path :d="d.kind==='HTML'?'M5 5L2 8L5 11M11 5L14 8L11 11M9 2L7 14':'M3 1H10L14 5V15H3ZM10 2V5H13M6 8H11M6 11H10'"/></svg>{{d.kind}}　{{d.owner}}{{d.ownerId?"":" · 未关联"}} <em v-if="statusText(d)">{{statusText(d)}}</em></div>
     <strong :title="d.name">{{d.name}}</strong><button v-if="d.kind==='目录'" class="sub nodrag nopan folder-link" @pointerdown.stop @mousedown.stop @click.stop="$event.detail<2&&openEntry(d)" @dblclick.stop>{{d.desc}} ↗</button><span v-else class="sub" :title="d.desc">{{d.desc}}</span>
     <button title="收起这件呈现物" class="close nodrag" @dblclick.stop @click.stop="setClosed([d],true)">×</button>
    </div>
   </template>
   <template #node-person="{data:r,id}">
    <div class="wire-node" :class="{minor:r.member,boss:r.lead,author:owned(r.id).length}" :data-id="r.who" @pointerdown.capture="cardDown" @click.capture="cardClick($event,id)" @dblclick.ctrl.stop @contextmenu.prevent="go('方法',r)">
     <Handle type="target" :position="Position.Left"/>
     <button class="cat nodrag" :title="'查看 '+r.who" @click.stop="go('成员',r)"><img :src="avatar(r.who)" draggable="false" :alt="r.who"></button>
     <div class="identity">
      <div class="num">{{r.who}}<span class="signal">{{statusFor(r)}}</span></div>
      <button class="person nodrag" @click.stop="go('成员',r)" :title="r.role">{{r.title||name(r)}}</button>
      <div v-if="!r.member" class="task-brief" :title="r.waiting||r.result||r.plan">{{r.waiting?'等 · '+r.waiting:r.result||r.plan||status(r)}}</div>
      <div class="person-actions">
       <a v-if="r.proof?.present" class="nodrag" :href="r.proof.present" @click.stop="openFile">成果 ↗</a>
       <button v-if="r.tasks.length" :title="r.waiting||r.result||r.plan" class="detail nodrag" @click.stop="show(r)">{{r.lead?'主线':'分工'}} {{r.tasks.length}}</button>
       <button v-if="owned(r.id).length" class="works-toggle nodrag" @click.stop="toggleDocs(r.id)" title="收放本人的呈现物">材料 {{count(r.id)}}/{{owned(r.id).length}}</button>
       <span v-else-if="r.member">{{r.membership?.split('。')[0]}}</span>
      </div>
     </div>
     <Handle type="source" :position="Position.Right"/>
    </div>
   </template>
  </VueFlow>

  <aside class="review" v-if="panel?.row">
   <button class="close" @click="panel=null">关闭</button>
   <h2>{{panel.row.who}} · {{name(panel.row)}}</h2>
   <div v-for="r in [panel.row]">
    <small v-if="r.lead">{{r.locator}}</small>
    <History :locator="r.locator" :documents="documentHost" :revision="historyRev"/>
    <div v-if="r.tasks.length>1"><button @click="step(r,-1);show(nodes.find(n=>n.id===r.id).data)">上一项</button> {{r.tasks.findIndex(t=>t.key===r.key)+1}}/{{r.tasks.length}} <button @click="step(r,1);show(nodes.find(n=>n.id===r.id).data)">下一项</button></div>
    <button v-if="!r.lead" class="to-main" @click="openLead(r)">返回主线 · {{r.main}}</button>
    <h3>{{r.title}}</h3><small>{{r.key}} · {{status(r)}}</small>
    
    <p v-if="r.objective">目标　{{r.objective}}</p>
    <p v-if="r.plan">打算　{{r.plan}}</p><p v-if="r.doing">在做　{{r.doing}}</p><p v-if="r.waiting">等待　{{r.waiting}}</p>
    <p v-if="r.result">{{r.result}}</p><p v-if="r.proof.present"><a :href="r.proof.present">打开成果 ↗</a></p>
    <p v-else-if="r.proof.missing">成果入口不可用，请核对原件</p>
    <a v-if="r.proof.artifact&&r.proof.artifact!==r.proof.present" :href="r.proof.artifact">本次交付 ↗</a>
    <p><button @click="go('成员',r)">个人页</button>　<button @click="go('方法',r)">引用方法</button></p>
    <template v-if="r.lead"><h3>当前分工 · {{active.length}}</h3>
     <button class="assignment" v-for="{person,task:t} in active" :key="t.id" @click="openAssignment(person,t)">
      <b>{{t.who}} · {{status(t)}}</b>　{{t.title}}
      <span v-if="t.doing">在做　{{t.doing}}</span>
      <span v-if="t.waiting">等待　{{t.waiting}}</span>
      <span v-if="t.plan">下一步　{{t.plan}}</span>
     </button>
     <details v-if="history.length"><summary>已办或取消 · {{history.length}}</summary>
      <button class="assignment" v-for="{person,task:t} in history" :key="t.id" @click="openAssignment(person,t)">{{t.who}} · {{status(t)}}　{{t.title}}</button>
     </details>
     <div v-for="w in sources.waits.filter(w=>w.main===r.main)">
      <p>等待 {{w.who}} / {{w.key}}　{{w.conditions.join('、')}}<b v-if="w.state!=='linked'"> · {{status(w)}}</b></p>
     </div>
     <p v-for="l in sources.unlinked.filter(l=>l.main===r.main)">{{l.staff}} · {{status(l)}}　{{l.task}}</p>
    </template>
    
   </div>
  </aside>
  </div>
  <Pages @assign="id=>ops.start(roster.filter(r=>r.who===id))" ref="pages"  :tab="tab" :roster="roster" :documents="documentHost" @change="tab=$event" @attach="attach"/>
  <footer :inert="!!opened" class="bar" :class="{darkbar:tab==='INDEX'}" v-if="tab!=='成员'">
   <nav aria-label="工作台"><button v-for="p in ['画板','INDEX','CAT','搜索','方法']" :key="p" :aria-current="tab===p?'page':null" @click="go(p)">{{p}}</button></nav>
   <div v-if="tab==='画板'" class="tools">
    <button aria-label="缩小" @click="zoomOut()">−</button><button title="恢复原始比例" @click="zoomTo(1)">{{Math.round(viewport.zoom*100)}}%</button><button aria-label="放大" @click="zoomIn()">+</button>
    <button class="fit" aria-label="画板全景" title="画板全景 · F" @click="overview"><svg width="15" height="15" viewBox="0 0 16 16" fill="none" stroke="currentColor" aria-hidden="true"><path d="M1 6V1h5m4 0h5v5m0 4v5h-5m-4 0H1v-5"/><rect x="5" y="6" width="6" height="4"/></svg></button>
    <button :disabled="!works.some(visible)" class="locate-works" @click="focusPublications" title="缩放到已展开的材料，保留全部成员">定位材料</button>
    <button @click="arrange">{{previous?'撤销整理':'整理'}}</button>
    <button class="refresh" :title="'上次读取 '+time" @click="refresh" :disabled="busy">{{busy?'读取中':'刷新'}}</button>
   </div>
   <button v-if="tab==='画板'" class="history" @click="ops.history()">回执</button>
   <button v-if="tab==='画板'" class="start" @click="ops.start(selected)" :disabled="!nodes.length||!!error">发起协作{{selected.length?' · '+selected.length:''}}</button>
  </footer>
  <Operations :project="project" ref="ops" :roster="roster" :invoke="invoke" :blocked="!!error" @locate="go('画板');overview()" @start="panel=null;searching=false"/>
 </div>`})
 app.mount(root)
 return ()=>app.unmount()
}
