import {computed,ref,nextTick} from 'vue'
const valid=id=>/^board-[0-9a-f]{32}$/.test(id)

const state={doing:'进行中',waiting:'等待',done:'已办',todo:'待办',cancelled:'已取消'}
const fact={binding_lost:'绑定已失效',missing:'未送达',not_submitted:'未提交',uncertain:'结果未知',not_observed:'暂无记录',notified:'已通知',submitted:'已提交',queued:'已排队',sent:'已发送',delivered:'已送达',persisted:'已落信',unknown:'待核',failed:'失败',accepted:'已受理',pending:'待核',skipped:'未提醒',blocked:'受限',not_sent:'未发出'}
const readFact=v=>fact[v]||v||'待核'
export const Operations={
 props:['project','roster','invoke','blocked'],emits:['locate','start'],
 setup(props,{emit,expose}){
  const store='paoe-board-readonly:'+props.project+':receipts:'
  const name=who=>props.roster.find(r=>r.who===who)?.role||who
  const page=ref(''),drawer=ref(),people=ref([]),lead=ref(''),text=ref(''),line=ref(null)
  const armed=ref(null),preview=ref(null),working=ref(false),note=ref(''),receipt=ref(null)
  const ids=ref([]),lookup=ref(''),repairText=ref('')
  const pendingText=new Map()
  const repairable=computed(()=>{
   const r=receipt.value
   return r?.can_repair===true&&r.sender==='human'&&r.state==='partial'&&r.deliveries.some(d=>d.delivery==='missing')
  })
  function reviewRepair(){
   repairText.value=pendingText.get(receipt.value.id)||''
   view('repair')
  }
  function repair(){
   if(!repairable.value||working.value||page.value!=='repair'||!repairText.value.trim())return
   const {id,kind,lead,main,parent,deliveries}=receipt.value
   const members=ids.value.find(r=>r.id===id)?.members||deliveries.map(d=>d.staff).filter(w=>w!==lead)
   run({op:'send',id,kind,lead,members,main:kind==='start'?'':main,...(parent?{parent}:{}),text:repairText.value,repairMissing:true})
   repairText.value=''
  }
  const options=computed(()=>[...new Map(props.roster.filter(r=>!r.external).map(r=>[r.who,r])).values()].map(r=>({...r,label:r.who+' · '+name(r.who)})))
  const person=who=>options.value.find(r=>r.who===who)
  const unavailable=who=>!person(who)||person(who).paused
  const invalid=computed(()=>props.blocked||!text.value.trim()||!lead.value||unavailable(lead.value)
   ||people.value.some(unavailable)||(line.value&&!others.value.length)||(!line.value&&!people.value.includes(lead.value)))
  const others=computed(()=>people.value.filter(p=>p!==lead.value))
  function view(value){
   note.value='';page.value=value
   if(value)emit('start')
   nextTick(()=>{if(drawer.value){drawer.value.scrollTop=0;drawer.value.focus()}})
  }
  function close(){
   if(working.value)return
   drawer.value?.closest('.wire')?.focus({preventScroll:true})
   view('');preview.value=null;armed.value=null;text.value=''
  }
  function escape(e){
   if(e.key==='Escape'&&(armed.value||page.value)){close();return true}
   return !!page.value
  }
  function compose(who,main=null){
   armed.value=null;line.value=main;people.value=[...new Set(who)]
   lead.value=main?.lead||'';text.value='';preview.value=null
   view('edit')
  }
  function start(selected,body=''){compose(selected.map(r=>r.who));text.value=body;if(people.value.length===1)lead.value=people.value[0]}
  function connect(a,b){
   if(page.value||props.blocked)return
   if(armed.value){
    const l=armed.value
    const target=[a,b].find(p=>p.who!==l.lead)
    if(![a,b].some(p=>p.who===l.lead)||l.existing.includes(target.who)||target.paused){
     note.value='请从 '+l.lead+' 拉向一名可加入的新成员';return
    }
    compose([target.who],l);return
   }
   const linked=a.member?b:a,other=a.member?a:b
   if(linked.main&&other.member){
    const owner=props.roster.find(r=>r.lead&&r.main===linked.main)
    if(owner){
     compose([other.who],{lead:owner.who,main:owner.main,existing:props.roster.filter(r=>r.main===owner.main).map(r=>r.who)})
     return
    }
   }
   compose([a.who,b.who])
  }
  function prepare(){
   if(invalid.value||page.value!=='edit')return
   const l=line.value
   preview.value={op:'send',id:'board-'+crypto.randomUUID().replaceAll('-',''),
     kind:l?'join':'start',lead:lead.value,members:others.value,text:text.value,main:l?.main||'',
     ...(l?.parent?{parent:l.parent}:{})}
   view('preview')
  }
  function loadIds(){
   ids.value=Object.keys(localStorage).filter(k=>k.startsWith(store)).map(k=>k.slice(store.length))
     .filter(valid).map(id=>JSON.parse(localStorage.getItem(store+id))).sort((a,b)=>b.at-a.at)
  }
  async function run(request){
   if(working.value)return
   working.value=true;receipt.value=null;lookup.value=request.id
   view('history')
   try{
    const response=await props.invoke(request)
    receipt.value=response
    if(response.can_repair&&request.op==='send')pendingText.set(request.id,request.text)
    if(response.ok)pendingText.delete(request.id)
    if(!response.ok)note.value=response.error||(response.can_repair?'部分成员未收到。恢复收件箱后可按原号补缺。':'请按原号核实逐人回执')
   }catch(e){note.value='未确认结果，请按原号查询。'+e.message}
   finally{working.value=false}
  }
  function submit(){
   if(page.value!=='preview'||working.value||invalid.value)return
   const request=preview.value
   try{
    localStorage.setItem(store+request.id,JSON.stringify({id:request.id,at:Date.now(),lead:request.lead,kind:request.kind,members:request.members}))
    loadIds()
   }catch(e){note.value='无法保存操作号，未发送。'+e.message;return}
   preview.value=null
   run(request)
  }
  function check(id){
   if(!valid(id)){note.value='请填写完整的 board 操作号';return}
   run({op:'status',id})
  }
  function history(){
   armed.value=null;receipt.value=null;loadIds()
   lookup.value=ids.value[0]?.id||''
   view('history')
   if(lookup.value)check(lookup.value)
  }
  const branch=computed(()=>{
   const r=receipt.value
   if(!r?.id||r.state==='unknown'||r.kind!=='start'||!r.deliveries)return null
   const owner=r.deliveries.find(d=>d.staff===r.lead)
   if(unavailable(r.lead)||!owner?.task||!owner.claimed||owner.issue||r.main!==r.lead+'/'+owner.task||['done','cancelled'].includes(owner.state))return null
   return {main:r.main,sender:r.sender,lead:r.lead,parent:r.id,existing:r.deliveries.map(d=>d.staff)}
  })
  function arm(){
   armed.value=branch.value;view('');emit('locate')
  }
  function invite(){compose([],armed.value)}
  expose({start,history,connect,escape})
  return {drawer,options,page,people,lead,line,text,invalid,others,prepare,preview,submit,
    repairText,repairable,reviewRepair,repair,name,state,readFact,note,close,view,working,receipt,lookup,ids,check,branch,arm,armed,invite}
 },template:`
 <div v-if="armed" class="armed">
  <b>从 {{armed.lead}} 拉线到新成员</b><span>{{note||armed.main}}</span>
  <button @click="invite">选人</button><button @click="close">取消</button>
 </div>
 <div v-if="page" class="shade">
 <aside class="ops" ref="drawer" tabindex="-1" role="dialog" aria-modal="true" aria-label="画板协作">
  <button class="close" :disabled="working" @click="close">{{page==='history'?'关闭':'取消'}}</button>
  <template v-if="page==='edit'">
   <h2>{{line?'邀请加入主线':'发起协作'}}</h2>
   <div v-if="line" class="summary"><b>负责人　{{lead}}</b><small>{{line.main}}</small>邀请同时送给新人和负责人。</div>
   <small v-else>所有人收到同一段原话。</small>
   <h3>{{line?'新成员':'参与者'}} · {{people.length}}</h3>
   <div class="roster">
    <label v-for="p in options.filter(p=>!line?.existing.includes(p.who))" :key="p.who" :class="{chosen:people.includes(p.who)}" :title="p.role">
     <input type="checkbox" :value="p.who" v-model="people" :disabled="!!p.paused&&!people.includes(p.who)">
     <span>{{p.label}}{{p.paused?' · 暂停':''}}</span>
    </label>
   </div>
   <label v-if="!line" class="owner">负责人
    <select v-model="lead" aria-label="负责人"><option value="" disabled>从参与者中选择</option>
     <option v-for="p in options.filter(p=>people.includes(p.who))" :key="p.who" :value="p.who">{{p.label}}</option>
    </select>
   </label>
   <label class="message">{{line?'请对方做什么':'委托原话'}}
    <textarea v-model="text" :placeholder="line?'写下希望新成员参与的部分':'写下要一起完成的事'"></textarea>
   </label>
   <div class="controls">
    <button class="start prepare" :disabled="invalid" @click="prepare()">预览委托</button>
   </div>
  </template>
  <template v-if="page==='preview'">
   <h2>核对{{line?'邀请':'委托'}}</h2>
   <div class="summary">
    <b>Human 本人发起</b>
    <p>负责人　{{preview.lead}} · {{name(preview.lead)}}</p>
    <p v-if="others.length">{{line?'新成员':'参与者'}}　{{others.join('、')}}</p>
    <small v-if="line">{{line.main}}</small>
   </div>
   <p class="quote">{{preview.text}}</p>
   <small>{{preview.id}}</small>
   <small>发送后分别查看送达和接手情况。只有已核实的任务关联才显示为分工。</small>
   <div class="controls"><button @click="view('edit')">返回修改</button>
    <button class="start submit" :disabled="invalid||working" @click="submit">确认以 Human 发送</button>
   </div>
  </template>
  <template v-if="page==='repair'">
   <h2>核对补缺</h2>
   <small>{{receipt.id}}</small>
   <p>只补给 {{receipt.deliveries.filter(d=>d.delivery==='missing').map(d=>d.staff).join('、')}}，已送达的人不会再收到提醒。</p>
   <label>提交时的原话<textarea v-model="repairText" placeholder="请粘贴完整原话，包括空格和换行"></textarea></label>
   <small>系统会核对原号和原文。内容有变化时不发送。</small>
   <div class="controls"><button @click="view('history')">返回</button>
    <button class="start confirm-repair" :disabled="working||!repairText.trim()||blocked" @click="repair">确认只补缺件</button>
   </div>
  </template>
  <template v-if="page==='history'">
   <h2>协作回执</h2>
   <div class="controls"><input class="lookup" aria-label="操作号" placeholder="粘贴 board 操作号" v-model.trim="lookup" :disabled="working" @keydown.enter="check(lookup)">
    <button class="check" :disabled="working||!lookup" @click="check(lookup)">查原号</button>
   </div>
   <small v-if="working">正在等待逐人回执…</small>
   <p v-if="note" role="status" class="problem">{{note}}</p>
   <div v-if="receipt" class="report">

    <small v-if="receipt.main">主线　{{receipt.main}}</small>
    <p v-if="receipt.lead">发起人　{{receipt.sender==='human'?'Human':receipt.sender}}　·　负责人　{{receipt.lead}}</p>
    <button v-if="repairable" class="repair" @click="reviewRepair">按原号补缺</button>
    <button class="start branch" v-if="branch" @click="arm">从 {{branch.lead}} 的任务拉线加人</button>
    <div class="recipient" v-for="d in receipt.deliveries" :key="d.home">
     <strong>{{d.staff}} · {{name(d.staff)}}</strong>
     <span>{{d.claimed?'已接手':'未确认接手'}}</span>
     <p>投递　{{readFact(d.delivery)}}　·　提醒　{{readFact(d.reminder)}}</p>
     <small v-if="d.task">{{d.staff}}/{{d.task}}　{{state[d.state]||d.state}}</small>
     <p v-if="d.result">{{d.result}}</p>
     <small v-if="d.issue">{{d.issue==='todo_unavailable'?'无法读取本人 TODO':'未核实本人任务与原号的关联'}}</small>
     <a v-if="d.artifact" :href="d.artifact">查看成果 ↗</a>
     <p v-if="d.error" class="problem">{{d.error}}</p>
    </div>
   </div>
   <details v-if="ids.length" :open="ids.length>1"><summary>本机提交记录 · {{ids.length}}</summary>
    <button class="past" v-for="entry in ids" :key="entry.id" :disabled="working" @click="check(entry.id)">
     {{entry.kind==='join'?'邀请':'发起'}} · {{entry.lead}}　{{entry.members.join('、')}} <small>{{entry.id}}</small>
    </button>
   </details>
   <p v-else-if="!lookup">本机暂无记录。可用原操作号查询。</p>
  </template>
  <p v-if="note&&page!=='history'" role="status" class="problem">{{note}}</p>
  <p v-if="blocked&&page!=='history'" class="problem">刷新项目成功后再提交。</p>
 </aside>
 </div>`
}