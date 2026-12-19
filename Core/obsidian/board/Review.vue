<script setup>
import {ref,computed,onMounted,shallowRef,nextTick} from 'vue'
import {avatar} from './avatar'
import css from './publisher.css?inline'
const props=defineProps(['opened','entries','issue','source','project','revised'])
const emit=defineEmits(['leave','updated'])
const prefix='paoe-board:'+props.project+':publishers:'
const write=(k,v)=>localStorage.setItem(prefix+k,JSON.stringify(v))
const current=computed(()=>props.opened.entry)
const publisher=computed(()=>({id:current.value.home,image:avatar(current.value.home)}))
const receipts=ref(JSON.parse(localStorage.getItem(prefix+'reviews')||'{}'))
const receipt=computed(()=>receipts.value[current.value.reviewId])
const changed=computed(()=>!props.entries.some(e=>e.reviewId===current.value.reviewId&&e.review===current.value.review))
const draft=ref(receipt.value?.note||localStorage.getItem(prefix+current.value.reviewId)||'')
const sending=ref(false),message=ref(''),confirming=ref(''),mount=ref(),shadow=shallowRef(),detail=ref(),opinion=ref()
onMounted(async()=>{
 const s=mount.value.attachShadow({mode:'open'})
 const style=document.createElement('style');style.textContent=css;s.append(style)
 shadow.value=s;await nextTick();detail.value?.focus({preventScroll:true})
})
function leave(){if(!sending.value)emit('leave')}
function escape(){
 if(confirming.value)confirming.value=''
 else leave()
}
async function open(b){
 try{await props.source.open(b)}
 catch(e){message.value=e.message}
}
function saveNote(value){localStorage.setItem(prefix+current.value.reviewId,value)}
function choose(decision){
 if(decision==='请修改'&&!draft.value.trim()){message.value='请填写修改意见';opinion.value.focus();return}
 message.value='';confirming.value=decision
}
async function submit(){
 if(sending.value||!current.value||receipt.value?.ok)return
 const {reviewId:id,key}=current.value
 const req=receipt.value?.request||{id,key,note:draft.value,decision:confirming.value}
 if(!req.decision)return
 sending.value=true;message.value=''
 const record={request:req,version:current.value.version,note:req.note,decision:req.decision,ok:false}
 const op=receipt.value?'status':'submit'
 try{
  // Persist the exact request first. An uncertain return must only trigger a status check.
  receipts.value[id]=record;write('reviews',receipts.value)
  const reply=await props.source.review({...req,op})
  if(reply.ok&&reply.id===id&&reply.state==='delivered'){
   receipts.value[id]={...record,ok:true}
   localStorage.removeItem(prefix+id)
  }else{
   if(reply.state==='rejected'&&op==='submit')delete receipts.value[id]
   message.value=reply.error||'未核实送达'
  }
  write('reviews',receipts.value)
  emit('updated',receipts.value)
 }catch(e){message.value=e.message}
 finally{sending.value=false;confirming.value=''}
}
</script>
<template>
<div ref="mount" class="item-review"></div>
<Teleport v-if="shadow" :to="shadow">
<div class="desk" @keydown.esc.stop="escape">
 <div v-if="opened" class="focus" tabindex="-1" ref="detail">
  <div class="node who" v-if="publisher"><div class="cat"><img :src="publisher.image" alt=""></div><div><small>{{publisher.id}}</small><strong>{{publisher.name}}</strong><small>发布人</small></div></div>
  <div class="stub" v-if="publisher"></div>
  <article>
   <div class="head row"><span>{{current.home}}　{{publisher?.name}} 发布</span><button class="light" id="exit" :disabled="sending" @click="leave">× 收起</button></div>
   <div class="body">
    <h2>{{opened.name}}</h2><div class="sub">{{current.title}}</div>
    <small v-if="current.version">{{current.version}}</small>
    <template v-for="b in current.blocks">
     <blockquote v-if="b.kind==='quote'">{{b.text}}</blockquote>
     <p v-if="b.kind==='text'">{{b.text}}</p>
     <img v-if="b.preview" :src="b.preview" class="preview" :alt="b.text">
     <div v-if="b.ref"><button class="light" :disabled="!!b.issue||changed" :title="b.ref" @click="open(b)">{{b.kind==='link'?b.text:'查看出处'}} ↗</button>
      <small v-if="b.issue">{{b.issue}}</small><small v-if="b.path">{{b.path}}</small>
     </div>
    </template>
   </div>
   <p v-if="revised&&current.review" class="notice">稿件有变。原决定仅对原稿有效，需要再审时请发布人明确更新版本。</p>
   <section v-else-if="current.review===true&&current.canReview">
    <label for="opinion">给 {{current.home}} 的审阅意见</label>
    <textarea id="opinion" ref="opinion" v-model="draft" placeholder="可以直接通过，或写下需要调整的地方。" :disabled="!!receipt||sending||!!confirming" @input="e=>{saveNote(e.target.value);message=''}"></textarea>
    <div class="notice" role="status">{{message||issue}}</div>
    <div v-if="receipt?.ok" class="actions"><span>{{receipt.decision}} · 已送达 {{current.home}}，不代表已读</span><button @click="leave">返回画板</button></div>
    <div v-else-if="sending">正在核对回执…</div>
    <div v-else-if="receipt"><small>{{receipt.request.id}}</small><button class="light" @click="submit">按原号查询</button></div>
    <div v-else-if="changed||current.unavailable||current.blocks.some(b=>b.issue)" class="notice">版本变化或原件不可用，请收起后重新核对。</div>
    <div v-else-if="confirming" class="actions"><span>以 Human 身份发送「{{confirming}}」给 {{current.home}}</span><button @click="confirming=''">返回修改</button><button class="black" id="send-review" :disabled="!!issue" @click="submit">确认发送</button></div>
    <div v-else class="actions"><span>只审阅本件当前版本</span><button id="revise" @click="choose('请修改')">请修改</button><button id="pass" class="black" @click="choose('通过')">直接通过</button></div>
   </section>
  </article>
 </div>
</div>
</Teleport>
</template>