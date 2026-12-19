<script setup>
import {computed,ref,nextTick} from 'vue'
import {setApiTransport} from 'ui/api'
import {normalizeSettings,resolveBridge} from 'desk/shared/settings'
import {bridgeTransport} from 'desk/shared/bridge'
import {nativeEventSource} from 'desk/shared/stream'
import ProjectMarkdown from './ProjectMarkdown.vue'
import ProjectSearch from './ProjectSearch.vue'
import CatPanel from './CatPanel.vue'
import LibraryPanel from './LibraryPanel.vue'
import ProjectRoles from './ProjectRoles.vue'
const props=defineProps(['tab','roster','documents'])
const emit=defineEmits(['change','attach','assign'])
let transport
const project=props.documents.project
const options=normalizeSettings()
function setup(){
 const config=resolveBridge(options)
 transport=bridgeTransport({...config,vaultRoot:props.documents.root})
 setApiTransport(transport)
}
async function read(url){
 const response=await transport(url)
 const data=await response.json()
 if(!response.ok||!data.ok)throw Error(data.error||'读取失败')
 return data
}
const search=(q,mode)=>read('/api/search?'+new URLSearchParams({q,mode,scope:'project',limit:'8'}))
const eventUrl=(id,cursor)=>options.catUrl+'/api/rooms/'+encodeURIComponent(id)+'/events?after='+cursor
const detail=ref('')
const todoBody=computed(()=>{
 const raw=record.value?.todo||''
 const pinned=raw.indexOf('# Pinned\n'),current=raw.indexOf('# Current\n')
 return pinned>=0&&current>pinned ? raw.slice(current)+'\n\n'+raw.slice(pinned,current) : raw
})
const roles=ref(),mapping=ref('')
const origin=ref('画板'),who=ref(''),record=ref(null),rooms=ref([]),current=ref(''),seenSearch=ref(false)
const loading=ref(false),problem=ref(''),cat=ref(null),view=ref(null)
const member=computed(()=>props.roster.find(r=>r.id===mapping.value)||
 props.roster.find(r=>r.who===who.value))

const path=computed(()=>props.tab==='INDEX'?'INDEX.md':'Workstations/'+member.value?.home+'/TODO.md')
let serial=0
let fromRole=false
function closeReferences(){
 if(fromRole)go('成员',{...member.value,catDetail:detail.value})
 else go('画板')
}
async function go(page,row){
 const n=++serial
 const prev=props.tab
 if(page==='方法')fromRole=prev==='成员'&&!!row
 if(page!=='方法'||!fromRole)detail.value=row?.catDetail||''
 if(page==='成员'&&prev!=='成员'&&prev!=='方法')origin.value=prev
 if(page==='方法'||page==='成员'){who.value=row?.who||'';mapping.value=row?.id||''}
 emit('change',page)
 nextTick(()=>{if(view.value)view.value.scrollTop=0})
 problem.value='';record.value=null;loading.value=false
 if(page==='画板'||page==='方法')return
 try{
  setup()
  if(page==='搜索'){seenSearch.value=true;return}
  if(page==='CAT'&&current.value)return
  loading.value=true
  if(page==='成员'){
   if(!row||!member.value)throw Error('此成员未登记在本项目，无法从本库打开其 TODO。')
   if(!row.external){
    const data=await props.documents.member(row.home)
    if(n===serial)record.value=data
   }
  }else if(page==='INDEX'){
   const doc={body:await props.documents.text('INDEX.md')}
   if(n===serial)record.value=doc
  }else if(page==='CAT'){
   const data=await read('/api/cat/rooms')
   if(n===serial)rooms.value=data.rooms
  }
 }catch(e){if(n===serial)problem.value=e.message}
 finally{if(n===serial)loading.value=false}
}
async function original(file,line){
 try{await props.documents.open(file,line)}catch(e){problem.value=e.message}
}
function fromRoom(home,catDetail){
 const r=props.roster.find(r=>r.who===home||r.home===home)
 if(!r){props.documents.problem('该工位未登记在本项目');return}
 go('成员',{...r,who:r?.who||home,catDetail})
}
function attach(item){emit('attach',{who:who.value,item})}
// Refresh the open original without navigating away or resetting its scroll position.
async function reread(file){
 const index=props.tab==='INDEX'
 if(!index&&(props.tab!=='成员'||!member.value||member.value.external))return
 if(file&&file!==path.value&&!(file==='TEAM.md'&&!index))return
 const n=++serial
 try{
  const data=await (index?props.documents.text('INDEX.md').then(body=>({body})):props.documents.member(member.value.home))
  if(n===serial){record.value=data;problem.value=''}
 }catch(e){if(n===serial)problem.value=e.message}
 finally{if(n===serial)loading.value=false}
}
function index(){roles.value.index();go('INDEX')}
defineExpose({go,origin,reread,index})
</script>
<template>
 <div ref="view" class="pages" v-show="tab!=='画板'">
  <ProjectRoles ref="roles" live :tab="tab" :who="who" :origin="origin" :project="project" :roster="roster"
   @member="id=>go('成员',roster.find(r=>r.who===id))" @back="go(origin)" @reference="go('方法',member)" @assign="id=>emit('assign',id)">
   <template #index>
    <div class="actions">
     <button class="top" @click="original('INDEX.md')">INDEX.md ↗</button>
     <button class="top" @click="original('TEAM.md')">TEAM.md ↗</button>
     <button class="top" @click="go('搜索')">搜索当前项目库</button>
     <button class="top" @click="go('CAT')">CAT 房间</button>
    </div>
    <p v-if="problem" role="alert">{{problem}}</p><p v-else-if="loading">读取中…</p>
    <ProjectMarkdown v-else-if="record" :body="record.body" :path="path" :render-markdown="documents.render"/>
   </template>
   <template #role>
    <section v-if="member">
     <p v-if="detail">{{detail}}</p>
     <h2 v-if="member.external">本主线分工</h2>
     <button v-else class="top" @click="original(path)">本人 TODO ↗</button>
     <p v-if="record?.role">{{record.role}}</p>
     <details v-for="t in member.tasks" :key="t.id"><summary>{{t.title}}</summary>
      <p v-if="t.plan">{{t.plan}}</p><p>{{t.doing||t.result||t.waiting}}</p>
     </details>
     <p v-if="problem" role="alert">{{problem}}</p><p v-else-if="loading">读取中…</p>
     <ProjectMarkdown v-else-if="record" :body="todoBody" :path="path" :render-markdown="documents.render"/>
    </section>
   </template>
  </ProjectRoles>
  <header class="screen" v-if="tab==='搜索'"><strong>搜索当前项目库</strong></header>
  <header class="screen" v-if="tab==='CAT'&&!current"><strong>{{project}}　项目讨论</strong></header>
  <p v-if="loading&&!['成员','INDEX'].includes(tab)" role="status">读取中…</p>
  <p v-if="problem&&!['成员','INDEX'].includes(tab)" role="alert">{{problem}}</p>
  <ProjectSearch v-if="seenSearch" v-show="tab==='搜索'" :search="search" :open-document="original"/>
  <div class="room-picker sheet" v-if="tab==='CAT'&&!current&&!loading">
   <button v-for="room in rooms" :key="room.id" @click="current=room.id">{{room.title}} <small>{{room.member_count}} 人　{{room.message_count}} 条</small></button>
   <p v-if="!rooms.length&&!problem">当前项目暂无房间</p>
  </div>
  <div class="cat-view" v-if="current&&tab==='CAT'">
   <button class="back" @click="current='';go('CAT')">← 全部房间</button>
   <CatPanel ref="cat" @room-selected="id=>{if(id)current=id}" :project="project" :initial-room="current" source-vault="" :return-to-project="()=>go('画板')" :open-member-todo="fromRoom" :event-url="eventUrl" :stream-factory="nativeEventSource" />
  </div>
  <LibraryPanel v-if="tab==='方法'" open :agent-name="who" @close="closeReferences" @attach="attach"/>
 </div>
</template>