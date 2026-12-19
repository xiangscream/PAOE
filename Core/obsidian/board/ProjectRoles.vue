<script setup>
import {ref,computed,onMounted,nextTick,watch,shallowRef} from 'vue'
import {avatar} from './avatar'
import css from './roles.css?inline'
const props=defineProps({project:String,live:Boolean,tab:String,who:String,roster:Array,origin:String})
const emit=defineEmits(['member','back','open','assign','reference'])
const mount=ref(),shadow=shallowRef(),scroll=ref(),query=ref(''),group=ref('全部'),selected=ref(''),page=ref(props.live?'index':'roles')
const draft=ref(''),copyResult=ref(''),input=ref(),focus=ref('')
const person=computed(()=>people.value.find(p=>p.id===props.who))
const role=computed(()=>props.live?props.tab==='成员':!!person.value)
const active=computed(()=>props.live?['INDEX','成员'].includes(props.tab):true)
const people=computed(()=>Array.from(new Map(props.roster.map(r=>[r.who,{
 id:r.who,name:r.role||r.who,job:r.role,group:r.external?'协作方':r.lead?'负责人':r.member?'成员':'有分工',
 status:r.paused?'暂停':r.external?'协作方':'',image:avatar(r.who),host:r.home,external:r.external
}])).values()))
const groups=computed(()=>['全部',...new Set(people.value.map(p=>p.group))])
const matches=computed(()=>people.value.filter(p=>(group.value==='全部'||group.value===p.group)&&[p.id,p.name,p.job,p.mark,p.host,p.status].join(' ').toLowerCase().includes(query.value.trim().toLowerCase())))
const nextPerson=computed(()=>person.value?.id)
const canAssign=computed(()=>person.value&&!person.value.external&&!person.value.status)
const from=computed(()=>({'画板':'画板','CAT':'讨论','INDEX':'项目'})[props.origin]||'项目')
let saved=0,last=''
onMounted(()=>{
 const s=mount.value.attachShadow({mode:'open'})
 const style=document.createElement('style')
 style.textContent=css
 s.append(style)
 shadow.value=s

})
function index(){
 page.value='index'
 if(scroll.value)scroll.value.scrollTop=0
}
defineExpose({index})
function list(){
 page.value='roles';group.value='全部';query.value=''
 if(scroll.value)scroll.value.scrollTop=0
}
function openRole(id){
 if(!role.value){saved=scroll.value.scrollTop;last=id}
 if(props.live)emit('member',id)
 else selected.value=id
}
function back(){
 if(props.live)emit('back')
 else selected.value=''
}
function desc(p){return p.host}
watch(()=>role.value?person.value?.id||'unknown':'',async yes=>{
 draft.value='';copyResult.value='';focus.value=''
 await nextTick()
 if(!scroll.value)return
 scroll.value.scrollTop=yes?0:saved
 if(!yes&&last)shadow.value.querySelector('[data-staff="'+last+'"]')?.focus({preventScroll:true})
})
function compose(){
 if(props.live){emit('assign',nextPerson.value);return}
 focus.value=focus.value==='draft'?'':'draft'
 nextTick(()=>input.value?.focus())
}
async function copy(){
 try{
  await navigator.clipboard.writeText(nextPerson.value+' · '+person.value.name+'\n'+draft.value.trim())
  copyResult.value='已复制到剪贴板'
 }catch{input.value?.select();copyResult.value='已选中文字，请手动复制'}
}
</script>
<template>
<div ref="mount" class="role-mount" v-show="active"></div>
<Teleport v-if="shadow" :to="shadow">
 <div class="vp" ref="scroll" :class="{live}">
  <header>
   <div class="brand"><svg viewBox="0 0 32 28" fill="currentColor" aria-hidden="true"><path d="m0 26 12-24h6L6 26Zm10 0L22 2h6L16 26Zm10 0 8-16 3 6-5 10Z"/></svg> PAOE</div>
   <span class="slash">/</span><span class="crumb">{{project}}</span>
   <template v-if="role"><span class="slash">/</span><span class="crumb">{{person?.id}}</span></template>
   <button class="top" v-if="role" @click="back"><svg viewBox="0 0 24 24"><path d="M20 12H4m7-7-7 7 7 7"/></svg>返回{{from}}</button>
   <button class="top" v-else @click="page=page==='roles'?'index':'roles'"><svg viewBox="0 0 24 24"><path d="M6 3h9l4 4v14H6zM9 12h7m-7 4h7M14 3v5h5"/></svg>{{page==='roles'?'项目说明':'团队分工'}}</button>
  </header>
  <main v-if="!role">
   <div class="intro">
    <div><h1>项目工作台</h1><p>Agent 在工位接手任务，决定和成果留在项目里。</p></div>
    <svg class="loom" viewBox="0 0 234 72" fill="none" aria-hidden="true">
     <g v-for="i in 11" :key="i" :opacity=".18+.068*i"><path :d="'M0 '+(8+i*5)+' C72 '+(8+i*5)+' 68 '+(69-i*5)+' 116 '+(69-i*5)+' S157 '+(i*5+8)+' 234 '+(i*5+8)" stroke="currentColor" stroke-width="1"/></g>
     <circle v-for="x in [37,116,194]" :key="x" :cx="x" cy="38" r="4" fill="#fafafa" stroke="#111" stroke-width="2"/>
    </svg>
   </div>
   <template v-if="page==='roles'">
    <div class="tools">
     <div class="heading"><h2>团队分工</h2><span class="count">{{matches.length}} / {{people.length}}</span></div>
     <label><svg viewBox="0 0 24 24"><circle cx="10" cy="10" r="7"/><path d="m16 16 5 5"/></svg><input type="search" v-model="query" placeholder="搜索成员或职责" aria-label="搜索成员或职责"></label>
    </div>
    <nav aria-label="分工筛选"><button v-for="g in groups" :key="g" :aria-pressed="g===group" @click="group=g">{{g}}</button></nav>
    <div class="catalog">
     <button class="staff" v-for="p in matches" :key="p.id" :data-staff="p.id" @click="openRole(p.id)">
      <span class="tube"><img :class="{classic:p.legacy}" :src="p.image" alt=""><i></i></span>
      <span class="caption"><span class="num">{{p.id}}<small v-if="p.status">{{p.status}}</small></span><strong>{{p.name}}</strong><span class="host">{{desc(p)}}</span></span>
      <svg class="arrow" viewBox="0 0 24 24"><path d="M6 18 18 6M7 6h11v11"/></svg>
     </button>
    </div>
    <div v-if="!matches.length" class="empty">没有匹配的成员。<button class="top" @click="list">清除筛选</button></div>
   </template>
   <section v-else class="overview">
    <h2>项目说明</h2>
    <slot name="index"><p>PAOE 把长期协作保存在本地文件里。项目库留下决定、分工和成果。每位成员有固定工位，接手时读自己的待办，再沿链接打开原件。</p>
     <h3>从职责找到人</h3><p>从团队分工选择成员，查看职责和交接要求。项目统筹负责协调，具体实施与独立复核由不同的成员承担。</p>
     <button class="primary" @click="list">查看团队分工 →</button>
    </slot>
   </section>
  </main>
  <main v-else-if="person" class="profile">
   <aside>
    <div class="portrait">
     <div class="tube"><img :class="{classic:person.legacy}" :src="person.image" alt=""><i></i></div>
     <div class="plate"><span>{{person.id}}</span><span>{{person.mark}}</span></div>
    </div>
    <dl><dt>所属项目</dt><dd>{{project}}</dd><dt>登记工位</dt><dd>{{person.host}}</dd><dt>分工</dt><dd>{{person.group}}</dd></dl>
   </aside>
   <article>
    <div class="num">{{person.id}}<small v-if="person.status">{{person.status}}</small></div>
    <h1>{{person.name}}</h1>
    <section>
    <div class="actions">
     <button v-if="canAssign" class="primary" @click="compose">{{live?'发起协作':focus==='draft'?'收起草稿':'写交接草稿'}}<svg viewBox="0 0 24 24"><path d="M4 12h16m-6-6 6 6-6 6"/></svg></button>
     <button v-if="live" class="top" @click="emit('reference')">选择参考</button>
    </div>
    <div v-if="focus==='draft'" class="compose">
     <div class="meta">给 {{nextPerson}} 的本地草稿 · 不发送</div>
     <textarea v-model="draft" ref="input" aria-label="交接草稿" rows="3" @input="copyResult=''" placeholder="写下目标、材料入口和验收要求"></textarea>
     <div class="actions"><button class="top" :disabled="!draft.trim()" @click="copy">复制草稿</button><span role="status">{{copyResult}}</span></div>
    </div></section>
    <slot name="role"><section><h2>接手路径</h2><p>{{person.route}}</p></section></slot>
   </article>
  </main>
  <div v-else class="empty" role="alert">此成员未登记在 {{project}}，无法从本库打开其 TODO。</div>
 </div>
</Teleport>
</template>