<script setup>
import {ref,watch,onBeforeUnmount} from 'vue'
import {chapter} from './history'
const props=defineProps(['locator','documents','revision'])
const expanded=ref(false),record=ref(''),problem=ref(''),loading=ref(false),content=ref()
let clean
watch(()=>props.locator,()=>{expanded.value=false;record.value=''})
watch(()=>[props.locator,expanded.value,props.revision],async ([locator,open],_,invalidate)=>{
 let stale=false
 invalidate(()=>{stale=true})
 if(!open)return
 loading.value=true
 problem.value=''
 try{
  const text=await props.documents.text('HISTORY.md')
  if(!stale)record.value=chapter(text,locator)
 }catch(e){if(!stale){problem.value=e.message;record.value=''}}
 finally{if(!stale)loading.value=false}
})
watch([record,content],([body,el])=>{
 clean?.()
 clean=null
 el?.replaceChildren()
 if(body&&el){
  const node=el.ownerDocument.createElement('div')
  el.append(node)
  clean=props.documents.render(node,body,'HISTORY.md')
 }
},{flush:'post'})
onBeforeUnmount(()=>clean?.())
</script>
<template>
 <section class="turns">
  <button class="turn-toggle" :aria-expanded="expanded" @click="expanded=!expanded">
   <b>分工与裁决</b><span>HISTORY　{{expanded?'−':'＋'}}</span>
  </button>
  <div v-if="expanded">
   <p v-if="loading">读取中…</p>
   <p v-else-if="problem" role="alert">{{problem}}</p>
   <p v-else-if="!record">这条主线还没有历史记录。</p>
   <div class="turn-body" ref="content"></div>
   <button @click="documents.open('HISTORY.md').catch(e=>problem=e.message)">打开 HISTORY.md ↗</button>
  </div>
 </section>
</template>