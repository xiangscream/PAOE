// A suggestion is never a message. The user's draft lives only in this
// mounted widget and must survive incoming briefs, collapse and navigation.
export default function register({registerCornerWidget}){
  registerCornerWidget({title:'瓜皮',render})
}
const levels={decision:'待判断',milestone:'可体验',blocker:'需协助',pulse:'动态'}

async function render(root,host){
  const {button,el,icon,fetchPlugin,readonly}=host
  const card=el('aside','brief'),head=el('div','brief-head')
  const feed=el('div','brief-feed'),reply=el('div','reply-box')
  const writer=el('textarea'),hint=el('small','muted'),line=el('div','suggestion-meta')
  const label=el('strong','','瓜皮'),indicator=el('span','brief-total')
  const toggle=button('',()=>{expand(true);power.focus()},'brief-handle')
  const minimize=button('',()=>{expand(false);toggle.focus()},'icon-button')
  minimize.setAttribute('aria-label','收起建议')
  minimize.append(icon('down'))
  const drafts=new Map(),ignored=new Set()
  const focus=el('section','brief-focus'),content=el('div','brief-copy')
  const badge=el('span','brief-kind'),title=el('h2'),summary=el('p')
  const actions=el('div','brief-actions'),queue=el('div','brief-queue')
  const rest=el('h3','brief-group'),others=el('div','brief-rows')
  const empty=el('p','brief-empty muted','暂时没有新建议。')
  const locate=button('定位节点',()=>host.focusNode(selected().focus_node),'secondary')
  const original=button('查看原稿 ↗',()=>host.openDoc(selected().doc_ref),'primary')
  title.tabIndex=-1
  content.append(badge,title,summary)
  actions.append(locate,original)
  focus.append(content,actions)
  queue.append(rest,others)
  feed.append(focus,queue,empty)
  let items=[],current='',full=false,localChoice=false,initialized=false,revision=0
  toggle.append(icon('active'),el('span'))
  const power=button('火力全开',async e=>{
    const btn=e.currentTarget
    btn.disabled=true
    try{
      if(readonly){
        full=!full
        btn.setAttribute('aria-pressed',String(full))
      }else {
        const result=await fetchPlugin('brief',{body:{enabled_full_power:!full}})
        update(result)
      }
      expand(true)
    }finally{btn.disabled=false}
  },'mode')
  power.title=readonly?'仅本窗口预览':'打开画板时直接展开建议'
  head.append(label,indicator,power,minimize)
  card.setAttribute('aria-label','瓜皮的建议')
  writer.setAttribute('aria-label','下一句话草稿')
  writer.rows=3
  const copy=button('复制草稿',async()=>{
    const id=current,text=writer.value
    await navigator.clipboard.writeText(text)
    if(current===id&&writer.value===text)hint.textContent='已复制，未发送'
  })
  hint.setAttribute('role','status')
  line.append(hint,copy)
  reply.append(writer,line)
  card.append(head,feed,reply)
  root.append(toggle,card)
  toggle.hidden=card.hidden=true

  function expand(open){
    localChoice=true
    card.hidden=!open
    toggle.hidden=open
    toggle.setAttribute('aria-expanded',String(open))
  }
  function selected(){return items.find(item=>item.id===current)}
  function editor(){
    const item=selected(),suggestion=item&&!ignored.has(current)?item.suggested_reply:''
    writer.placeholder=suggestion||'写下你的想法…'
    copy.disabled=!writer.value.trim()
    reply.hidden=!item&&!writer.value
    if(suggestion&&!writer.value)
      hint.replaceChildren(el('kbd','','Tab'),' 采纳　',el('kbd','','Esc'),' 略过')
    else hint.textContent=!item?'原建议已撤下，草稿仍在':writer.value?'仅本窗口，未发送':''
  }
  writer.oninput=()=>{
    if(writer.value)drafts.set(current,{title:title.textContent,text:writer.value})
    else drafts.delete(current)
    if(!writer.value&&!selected())choose(items[0]?.id||'')
    else editor()
  }
  writer.onkeydown=e=>{
    if(e.isComposing||e.ctrlKey||e.altKey||e.metaKey||e.shiftKey)return
    const suggestion=selected()?.suggested_reply
    if(!suggestion||writer.value||ignored.has(current))return
    if(e.key==='Tab'){
      e.preventDefault()
      writer.setRangeText(suggestion,0,0,'end')
      writer.oninput()
    }else if(e.key==='Escape'){
      e.stopPropagation()
      ignored.add(current)
      editor()
    }
  }
  function choose(id){
    current=id
    writer.value=drafts.get(id)?.text||''
    display()
    content.scrollTop=0
  }
  function row(item){
    const entry=button('',()=>{
      choose(item.id)
      feed.scrollTop=0
      title.focus({preventScroll:true})
    },'brief-select')
    const kind=el('span','brief-kind',levels[item.level]||'草稿')
    kind.dataset.level=item.level||'draft'
    entry.title=item.title
    entry.append(kind,el('span','clip',item.title),el('span','brief-next','›'))
    entry.lastChild.setAttribute('aria-hidden','true')
    return entry
  }
  function display(){
    const item=selected()
    empty.hidden=!!current
    focus.hidden=!current
    badge.textContent=item?levels[item.level]:'草稿'
    badge.dataset.level=item?.level||'draft'
    title.textContent=item?.title||drafts.get(current)?.title||''
    summary.textContent=item?.summary||''
    locate.hidden=!item?.focus_node
    original.hidden=!item?.doc_ref
    actions.hidden=locate.hidden&&original.hidden
    // Keep withdrawn drafts reachable without keeping stale actions or links.
    const pending=items.filter(x=>x.id!==current)
    for(const [id,draft] of drafts){
      if(id!==current&&!items.some(x=>x.id===id))pending.push({id,title:draft.title})
    }
    queue.hidden=!pending.length
    rest.textContent='其余动态 · '+pending.length
    const previous=others.querySelector(':focus')?.dataset.id
    others.replaceChildren(...pending.map(x=>{
      const control=row(x)
      control.dataset.id=x.id
      return control
    }))
    if(previous)Array.from(others.children).find(e=>e.dataset.id===previous)?.focus({preventScroll:true})
    editor()
  }
  function update(data){
    revision++
    if(!readonly||!initialized)full=!!data.enabled_full_power
    power.setAttribute('aria-pressed',String(full))
    if(!localChoice) {
      card.hidden=!full
      toggle.hidden=full
      toggle.setAttribute('aria-expanded',String(full))
    }
    initialized=true
    items=data.items
    toggle.lastChild.textContent='瓜皮 · '+items.length+' 条建议'
    indicator.textContent=String(items.length)
    if(!selected()&&!writer.value)choose(items[0]?.id||'')
    else display()
  }
  // Bind before reading. A slower initial read cannot undo a later event.
  async function refresh(){
    const before=revision
    const data=await fetchPlugin('brief')
    if(!host.signal.aborted&&revision===before)update(data)
  }
  host.onEvent('brief',update,refresh)
  await refresh()
}
