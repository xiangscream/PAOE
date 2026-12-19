<script setup lang="ts">
import {computed,ref,nextTick,watch} from 'vue'
import {methods,registeredTools} from './methods.mjs'
import DocView from 'ui/components/DocView.vue'
import {resolveDocPath} from 'ui/lib/markdown'
import {toolsFromCatalog,type Reference} from './toolCatalog'

defineProps<{open:boolean,agentName:string}>()
const emit=defineEmits<{(e:'close'):void,(e:'attach',item:Reference):void}>()
const tabs={workflow:'Workflow',skill:'Skill',tool:'Tool 说明',local:'本机登记'}
const kind=ref<keyof typeof tabs>('workflow')
const query=ref(''),body=ref(''),error=ref(''),copied=ref(''),linkedPath=ref('')
const selected=ref<Reference|null>(null),entries=ref<Reference[]>([])
const loading=ref(false),list=ref<HTMLElement>(),reader=ref<HTMLElement>()
let token=0,offset=0
const filtered=computed(()=>{
 const q=query.value.trim().toLowerCase()
 if(!q)return entries.value
 return entries.value.filter(t=>[t.id,t.title,t.description,t.path,t.content].join(' ').toLowerCase().includes(q))
})
function clear(){
 token++
 selected.value=null
 body.value=error.value=copied.value=linkedPath.value=''
 loading.value=false
}
function back(){
 clear()
 nextTick(()=>{if(list.value)list.value.scrollTop=offset})
}
watch(query,()=>{
 if(selected.value)clear()
 if(list.value)list.value.scrollTop=0
})
async function setKind(next:keyof typeof tabs){
 clear()
 kind.value=next
 query.value=''
 if(list.value)list.value.scrollTop=0
 entries.value=[]
 const request=++token
 loading.value=true
 try{
  const rows=next==='local'?toolsFromCatalog(await registeredTools()):await methods(next)
  if(request===token)entries.value=rows
 }catch(problem){
  if(request===token)error.value=String(problem)
 }finally{if(request===token)loading.value=false}
}
setKind('workflow')
async function preview(item:Reference){
 if(list.value?.clientHeight)offset=list.value.scrollTop
 clear()
 const request=++token
 selected.value=item
 nextTick(()=>{if(reader.value)reader.value.scrollTop=0})
 if(item.content){body.value=item.content;return}
 loading.value=true
 try{
  const source=await item.original!()
  if(request===token)body.value=source.replace(/<!--[\s]*paoe:[\s\S]*?-->/g,'').replace(/^>\s*\[![^\]]+\][ \t]*/gm,'> ')
 }catch(problem){
  if(request===token)error.value=String(problem)
 }finally{if(request===token)loading.value=false}
}
async function copy(path:string){
 try{await navigator.clipboard.writeText(path);copied.value='已复制路径'}
 catch{copied.value='请手动复制 '+path}
}
function navigateReference(href:string){
 linkedPath.value=resolveDocPath((selected.value?.path||'').replace(/\\/g,'/'),href).path
}
</script>
<template>
 <aside v-if="open" class="library-panel" aria-label="选择参考" :class="{reading:selected}" @keydown.esc.stop="selected?back():emit('close')">
  <header>
   <strong>选择参考</strong>
   <span v-if="agentName">给 {{agentName}}</span>
   <button class="dismiss" @click="emit('close')">关闭　×</button>
  </header>
  <div class="library-filter">
   <button v-for="(label,key) in tabs" :key="key" :aria-pressed="kind===key" @click="setKind(key)">{{label}}</button>
   <label><input type="search" v-model="query" placeholder="搜索名称、用途或路径" aria-label="搜索参考"><span>{{filtered.length}} 项</span></label>
  </div>
  <p v-if="kind==='tool'||kind==='local'" class="scope">{{kind==='tool'?'共享工具说明 · 安装位置和调用入口见「本机登记」':'本机登记 · 使用前请核实可用状态，画板不运行工具'}}</p>
  <div class="library-grid">
   <div ref="list" class="library-list" aria-label="可选参考">
    <div v-if="!selected&&error" role="alert">{{error}} <button @click="setKind(kind)">重试</button></div>
    <p v-else-if="!filtered.length">{{loading?'正在读取目录…':'没有匹配项'}}</p>
    <button v-for="item in filtered" :key="kind+item.id" class="list-item" :data-ref="item.id"
     :aria-pressed="selected?.id===item.id" @click="preview(item)">
     <strong>{{item.title||item.id}}</strong>
     <span class="hint">{{item.description||item.id}}</span>
    </button>
   </div>
   <div class="library-preview">
    <template v-if="selected">
     <button class="back-list" @click="back">← 返回列表</button>
     <div class="ref-reader" ref="reader">
      <p role="status" v-if="copied">{{copied}}</p>
      <p v-if="loading">读取中…</p>
      <div v-else-if="error" role="alert">
       <p>{{error}}</p><p>{{selected.path}}</p>
       <button @click="copy(selected.path||selected.id)">复制路径</button>
       <button @click="preview(selected)">重试</button>
      </div>
      <DocView v-else :key="kind+selected.id" :body="body" :path="selected.path" @copy="copy" @navigate="navigateReference"/>
      <p v-if="linkedPath">{{linkedPath}} <button @click="copy(linkedPath)">复制路径</button></p>
     </div>
     <div class="ref-action">
      <span>{{selected.title||selected.id}}</span>
      <button class="primary" :disabled="loading||!!error" @click="emit('attach',selected)">{{agentName?'给 '+agentName+' 附参考':'带入协作草稿'}}</button>
     </div>
    </template>
    <div v-else class="empty">选择一项查看{{kind==='local'?'登记信息与使用条件':'用途与原文'}}</div>
   </div>
  </div>
 </aside>
</template>
<style scoped>
.library-panel{height:100%;min-height:0;display:flex;flex-direction:column;container:refs / inline-size;font-size:14px;line-height:1.6}
.library-panel header,.library-filter,.library-filter label,.ref-action{display:flex;align-items:center;gap:12px;flex:none}
.library-panel header{padding:14px 20px;border-bottom:1px solid}
header strong{font-size:18px}header span,.empty,.hint,.library-filter span{font-size:13px}
.library-panel header .dismiss{margin-left:auto}
.scope{padding:0 18px 8px;margin:0;font-size:13px;color:#515151}
.library-filter{padding:12px 18px;gap:4px;flex-wrap:wrap}
.library-filter label{margin-left:auto;min-width:0;flex:1;max-width:360px;padding-left:12px}
.library-filter input{width:0;flex:1;min-width:0}
.library-filter span{white-space:nowrap}
.library-filter button[aria-pressed=true],.ref-action .primary{background:#151515!important;color:white!important;text-decoration:none!important}
.library-panel .library-grid{display:grid;grid-template-columns:minmax(242px,35%) minmax(0,1fr);min-height:0;flex:1;border-top:1px solid}
.library-list,.ref-reader{min-height:0;min-width:0;overflow:auto;overscroll-behavior:contain;scrollbar-gutter:stable;overflow-wrap:anywhere}
.library-list{border-right:1px solid}
.library-list>p,.library-list>[role=alert]{padding:12px}
/* Keep intrinsic row height even when the list exceeds the viewport. */
.library-panel .library-list button.list-item{display:block;width:100%;height:auto;min-height:max-content;max-height:none;text-align:left;white-space:normal;overflow-wrap:anywhere;line-height:1.55;padding:13px 16px;word-break:normal;border:0;border-bottom:1px solid #ccc!important;text-decoration:none}
.list-item strong,.list-item .hint{display:block;white-space:normal;overflow-wrap:anywhere}
.list-item strong{font-size:14px;line-height:1.55}
.library-panel .list-item .hint{font-weight:400;margin-top:4px;line-height:1.6;color:#515151!important}
.library-panel .library-list button.list-item:hover,.library-panel .library-list button.list-item[aria-pressed=true]{background:#f1f1f1!important}
.library-panel .list-item:is(:hover,[aria-pressed=true])>*{background-color:transparent!important}
.library-panel .library-list button.list-item[aria-pressed=true]{border-left:4px solid;padding-left:12px}
.library-preview{min-height:0;min-width:0;display:flex;flex-direction:column}
.ref-reader{flex:1;padding:12px 16px}
.ref-reader :deep(.markdown-body){padding:0;border:0;line-height:1.75}
.ref-reader :deep(.markdown-body h1){margin-top:8px}
.ref-reader :deep(.markdown-body table){display:block;overflow:auto;white-space:normal}
.ref-reader :deep(.markdown-body pre){overflow:auto}
.ref-reader :deep(.doc-toolbar){flex-wrap:wrap;gap:4px}
.ref-reader :deep(.doc-raw){max-height:none}
.ref-reader :deep(.doc-path){min-width:80px}
.ref-action{border-top:1px solid;padding:10px 14px;justify-content:space-between}
.ref-action span{min-width:0;overflow:hidden;white-space:nowrap;text-overflow:ellipsis;font-size:13px}
.ref-action .primary{flex:none}
.empty{padding:28px;text-align:center;margin:auto}
.library-preview .back-list{display:none}
@container refs (max-width:700px){
 .library-filter button{font-size:13px;padding:4px 6px}
 .library-panel header{padding:9px 12px}
 .library-filter{padding:8px 12px}
 .library-filter label{flex-basis:100%;max-width:none;padding:4px 0 0}
 .library-panel .library-grid{grid-template-columns:minmax(0,1fr)}
 .library-panel:not(.reading) .library-preview,.library-panel.reading .library-list{display:none}
 .library-panel .library-list{border:0}
 .library-preview .back-list{display:block;align-self:start;padding:8px 14px}
 .ref-action{padding:8px}
}
</style>
