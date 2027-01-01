// The catalog and original records are authoritative. A topic is a reading
// filter; changing a filter never resolves a report or promotes a method.
export default function register({registerRailView}){
  registerRailView({title:'方法与演进',icon:'library',render})
}

const sections={workflow:'工作流',skill:'技能',tool:'工具',friction:'摩擦与改进'}
const states={open:'待处理',resolved:'已解决',unknown:'未标状态'}
const label=value=>states[value]||value||states.unknown

async function render(root,host){
  const {el,button,icon,fetchPlugin,openDoc}=host
  const page=el('div','overview methods-page'),head=el('div','method-heading')
  const nav=el('div','method-tabs'),tools=el('div','method-tools'),list=el('div')
  const report=button('＋ 记一条摩擦',form,'primary')
  const query=el('input'),filter=el('select'),totals=el('div','status-totals')
  const tabs=new Map()
  let data,kind='workflow',group=''
  root.append(page)
  const title=el('h1','','方法库')
  head.append(title)
  if(!host.readonly)head.append(report)
  query.type='search'
  query.setAttribute('aria-label','查找方法或摩擦')
  filter.setAttribute('aria-label','按状态筛选')
  query.oninput=filter.onchange=draw
  tools.append(icon('search'),query,filter)
  nav.setAttribute('role','group')
  nav.setAttribute('aria-label','方法分类')
  for(const [key,name] of Object.entries(sections)){
    const tab=button(name,()=>switchTo(key))
    tabs.set(key,tab)
    nav.append(tab)
  }
  page.append(head,nav,tools,totals,list)
  list.className='method-list'
  totals.hidden=true
  page.inert=true
  data=await host.loading(list,fetchPlugin('overview'),5)
  page.inert=false
  switchTo(kind)
  // Counts and search use the same active catalog. Tool status is free text.
  function catalog(key){
    const items=data[key+'s']
    return key==='tool'?items:items.filter(item=>item.status==='active')
  }
  function switchTo(key){
    kind=key
    group=query.value=''
    const log=key==='friction',tool=key==='tool'
    for(const [id,tab] of tabs){
      const count=id==='friction'?data.frictions.total:catalog(id).length
      tab.replaceChildren(sections[id],el('span','code',String(count)))
      tab.setAttribute('aria-label',sections[id])
      tab.setAttribute('aria-description',count+' 项'+(id==='workflow'||id==='skill'?'在用':''))
      tab.setAttribute('aria-pressed',String(key===id))
    }
    title.textContent=log?'摩擦与改进':'方法库'
    query.placeholder=log?'查找问题':tool?'查找工具':'查找方法'
    query.title=log?'按问题、工位或主题查询':tool?'按名称、用途或维护者查询':'按名称、标签或用途查询'
    filter.replaceChildren()
    filter.hidden=!log&&!tool
    // A tool's status is a verification note. Keep the entire note on its
    // original, never use it as an inferred state or a list of options.
    filter.setAttribute('aria-label',tool?'按维护者筛选':'按状态筛选')
    const values=log?['open','resolved','unknown']:tool?[...new Set(data.tools.map(r=>r.maintainer))]:[]
    for(const id of ['',...values.filter(Boolean)]){
      const item=el('option','',tool?(id||'全部维护者'):(id?label(id):'全部状态'))
      item.value=id
      filter.append(item)
    }
    totals.hidden=!log
    totals.replaceChildren()
    if(log)for(const state of ['open','resolved','unknown']){
      const tab=button(label(state)+' '+data.frictions[state+'_count'],()=>{
        filter.value=filter.value===state?'':state
        draw()
      })
      tab.dataset.status=state
      totals.append(tab)
    }
    draw()
  }
  function draw(){
    if(!data)return
    const term=query.value.toLowerCase().trim()
    const matches=item=>(!filter.value||(kind==='tool'?item.maintainer:item.status)===filter.value)&&
      [item.title,item.id,item.section,item.tags,item.source,item.purpose,item.summary,item.entry,item.maintainer]
        .join(' ').toLowerCase().includes(term)
    for(const tab of totals.children)tab.setAttribute('aria-pressed',String(tab.dataset.status===filter.value))
    list.replaceChildren()
    if(kind==='friction'){
      const sidebar=el('div','topics'),rows=el('section','issues')
      const all=data.frictions.items.filter(matches)
      const topics=[{theme:'',items:all},...data.frictions.clusters.map(c=>({theme:c.theme,items:c.items.filter(matches)}))]
      if(!topics.find(c=>c.theme===group)?.items.length)group=''
      for(const topic of topics){
        if(topic.theme&&!topic.items.length)continue
        const control=button(topic.theme||'全部主题',()=>{group=topic.theme;draw()})
        control.append(el('span','code',String(topic.items.length)))
        control.setAttribute('aria-pressed',String(group===topic.theme))
        sidebar.append(control)
      }
      list.className='evolution'
      list.append(sidebar,rows)
      show(rows,topics.find(t=>t.theme===group).items)
    }else{
      list.className='method-list'
      show(list,catalog(kind).filter(matches))
    }
  }
  function show(box,items){
    if(!items.length)box.append(el('p','muted','当前分类和筛选下没有记录。'))
    for(const item of items){
      const type=kind
      const row=button('',async()=>{
        const view=await openDoc({title:item.title||item.id})
        const doc=await host.loading(view.body,fetchPlugin('doc?'+new URLSearchParams({kind:type,id:item.id})))
        if(!view.valid())return
        view.body.replaceChildren(el('p','muted path',doc.path))
        if(type==='tool'){
          const info=el('dl','tool-fields')
          for(const [field,caption] of Object.entries({purpose:'用途',entry:'调用入口',io:'输入与输出',location:'安装位置',environment:'环境',maintainer:'维护者'}))
            info.append(el('dt','muted',caption),el('dd','path',item[field]))
          const notes=el('details','tool-note'),raw=el('details','tool-note')
          notes.append(el('summary','','核验说明'),el('p','path',item.status))
          raw.append(el('summary','','目录原文'),el('pre','',doc.text))
          view.body.append(info,notes,raw)
        }else await host.renderMarkdown(doc.text,view.body)
      },'method-row')
      const info=el('div','method-copy')
      info.append(el('strong','',item.title||item.id))
      if(type==='skill'){
        const usage=el('span','method-usage muted')
        for(const value of ['近 30 天 '+item.uses_30d+' 次','累计 '+item.uses+' 次',item.projects+' 个项目'])
          usage.append(el('span','',value))
        info.append(usage)
      }
      if(type==='tool')info.append(el('span','muted',item.purpose))
      if(type==='workflow')info.append(el('span','muted',[item.section,...item.tags].filter(Boolean).join('　·　')||item.id))
      if(type==='friction'){
        info.append(el('span','muted',[item.source,item.date,...item.tags].filter(Boolean).join('　·　')))
        const text=item.summary.startsWith(item.title+'\n')?item.summary.slice(item.title.length+1):item.summary
        if(text&&text!==item.title)info.append(el('span','issue-summary',text))
      }
      row.append(info)
      if(type==='tool')row.append(el('span','method-state',item.maintainer))
      if(type==='friction'){
        const state=el('span','method-state',label(item.status))
        state.dataset.status=item.status
        row.append(state)
      }
      row.append(icon('next'))
      box.append(row)
    }
  }
  function form(){
    const dialog=el('dialog','issue-form')
    const title=el('input'),detail=el('textarea'),source=el('input'),problem=el('p','plugin-fault')
    const submit=button('记入摩擦表',async()=>{
      if(!title.reportValidity()||!detail.reportValidity())return
      submit.disabled=true
      try{
        const {entry}=await fetchPlugin('friction',{body:{title:title.value.trim(),detail:detail.value.trim(),source_ref:source.value.trim()}})
        dialog.close()
        data=await fetchPlugin('overview')
        switchTo('friction')
        group=entry.tags[0]
        draw()
        list.scrollIntoView({block:'nearest'})
      }catch(e){
        if(!dialog.open)throw e
        problem.textContent=e.message
      }finally{submit.disabled=false}
    },'primary')
    dialog.setAttribute('aria-label','记一条摩擦')
    dialog.append(el('h2','','记一条摩擦'))
    for(const [field,caption,example] of [[title,'标题','在哪一步卡住了？'],[detail,'经过','你做了什么，预期和实际有什么不同？'],[source,'出处（选填）','文稿或讨论地址']]){
      const label=el('label','field',caption)
      field.placeholder=example
      field.required=field!==source
      label.append(field)
      dialog.append(label)
    }
    const buttons=el('div','row')
    buttons.append(button('取消',()=>dialog.close()),submit)
    dialog.append(problem,buttons)
    dialog.onclose=()=>dialog.remove()
    page.append(dialog)
    dialog.showModal()
  }
}
