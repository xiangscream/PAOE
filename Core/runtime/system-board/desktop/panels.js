// Desktop-only tools use the same operations as the existing companion
// plugins. Only a deliberate action can register a home or wake a client.
(function(){
  'use strict'
  function panels({el,button,api,tool,icon,loading,doc,win,overlay,close,updateState,showServices,navigate,snapshot,
                   shell,error,project,projectName,plugins}) {
    const {request}=api.desktop, desktop=api.desktop
    const {field,folder,client}=win.Paoe
    let serviceList
    const group=(...nodes)=>{
      const row=el('div','row')
      row.append(...nodes)
      return row
    }
    const action=(title,run,kind='secondary')=>button(title,async e=>{
      const control=e.currentTarget
      if (control.disabled)return
      control.disabled=true
      try{ await run() } finally{control.disabled=false}
    },kind)
    function options(select,pairs) {
      select.replaceChildren()
      for (const [id,caption] of pairs) {
        const opt=el('option','',caption)
        opt.value=id
        select.append(opt)
      }
    }
    function select(parent,title,pairs) {
      const label=el('label','field',title),control=el('select')
      label.append(control)
      options(control,pairs)
      parent.append(label)
      return control
    }
    function newPanel(title) {
      const view=overlay(title)
      view.body.classList.add('tool-form')
      return view
    }
    async function reload() {
      const state=await request('setup/state')
      await updateState(state)
      return state
    }
    function open(id,container){
      const page=el('div','overview tools-page')
      container.replaceChildren(page)
      return {settings,services,memory,mint}[id](page)
    }
    async function services(page) {
      page.append(el('h1','','服务状态'))
      serviceList=el('div','service-list')
      page.append(serviceList)
      servicesChanged(desktop.services)
      const data=await request('services')
      if(!page.isConnected)return
      desktop.services=data.items
      showServices(data.items)
      servicesChanged(data.items)
    }
    function servicesChanged(items) {
      if(!serviceList?.isConnected)return
      serviceList.replaceChildren()
      const rowFor=item=>{
        const row=el('div','service-row'),copy=el('div','service-text')
        const summary=el('div','row')
        summary.append(el('i',item.running?'lamp live':'lamp'),el('strong','',item.title),
          el('span','muted',item.running?'运行中':'未启动'))
        copy.append(summary)
        if(item.key==='watch') copy.append(el('p','muted','随 Mint 提醒一起启停。'))
        else if(item.detail)copy.append(el('p','muted',item.detail))
        row.append(copy)
        if(!api.readonly && item.key!=='core' && item.key!=='watch'){
          const change=async (action,data)=>{
            await request('services/'+item.key+'/'+action,data)
            const list=await request('services')
            desktop.services=list.items
            showServices(list.items)
            servicesChanged(list.items)
          }
          if(typeof item.background==='boolean'){
            const check=el('input'),label=el('label','check')
            check.type='checkbox'
            check.checked=item.background
            check.onchange=async()=>{
              check.disabled=true
              try {await change('config',{background:check.checked})}
              catch(e){check.checked=!check.checked;error(e)}
              finally{check.disabled=false}
            }
            label.append(check,'退出后保留')
            row.append(label)
          }
          if(item.key==='dot')row.append(action('连接设置',dot))
          row.append(action(item.running?'停止':'启动',()=>change(item.running?'stop':'start',{})))
        }
        serviceList.append(row)
      }
      if(!items.some(i=>i.key==='core'))rowFor({key:'core',running:true,title:'PAOE 主体',detail:'当前工作区的项目、工位和通信'})
      items.forEach(rowFor)
    }
    async function dot(){
      const view=newPanel('Dot 云桥')
      const config=async (action,values={})=>request('services/dot/config',{action,...values})
      const current=await config('profile')
      if (!view.valid())return
      const body=view.body
      const staff=field(doc,body,'本地工号',current.staff||'')
      const site=field(doc,body,'私有站点',current.site_url||'','https://…')
      const relay=field(doc,body,'桥接密钥','','已配置时可留空')
      const access=field(doc,body,'站点访问密钥','','仅需要时填写')
      for(const key of [relay,access]){key.type='password';key.autocomplete='off'}
      const status=el('p','muted','密钥由本机保存。')
      body.append(status,group(action('检查连接',async()=>{
        const result=await config('check')
        status.textContent=result.message||'已完成连接检查。'
      }),action('保存并连接',async()=>{
        await config('save',{staff:staff.value.trim(),site_url:site.value.trim(),relay:relay.value,access:access.value})
        access.value=relay.value=''
        status.textContent='已保存，正在连接…'
        if (desktop.services.find(s=>s.key==='dot')?.running) await request('services/dot/stop',{})
        await request('services/dot/start',{})
        status.textContent='已启动 Dot 云桥。'
      },'primary')))
    }
    function settings(page) {
      page.append(el('h1','','项目与连接'))
      const current=desktop.state
      const location=el('section','settings-section')
      location.append(el('h2','','本机工作区'),el('p','path',current.system_root),el('p','path',current.data_root))
      const addons=el('section','settings-section')
      page.append(location,addons)
      plugins.settings(addons).catch(error)
      const section=el('section','settings-section')
      const heading=group(el('h2','','项目与工位'))
      if (!api.readonly) heading.append(action('添加项目文件夹',addProject))
      section.append(heading)
      for(const p of current.projects){
        const row=el('div','settings-row'),copy=el('div')
        copy.append(el('strong','',p.name+' · '+p.id),el('p','muted path',p.path),el('p','muted',p.homes.join('、')||'未登记工位'))
        row.append(copy)
        if (!api.readonly) row.append(action('添加工位',()=>addHome(p)))
        section.append(row)
      }
      page.append(section)
      const controls=el('section','settings-section')
      controls.append(el('h2','','连接与服务'))
      const links=group(action('本地服务',()=>navigate('services')),action('客户端与会话',wake))
      if (!api.readonly) links.append(action('配置向导',api.wizard))
      controls.append(links)
      page.append(controls,action('退出桌面应用',shutdown))
    }
    function addProject() {
      const {body}=newPanel('添加项目文件夹')
      const path=folder(doc,body,api,'本地文件夹')
      const name=field(doc,body,'项目名称','','默认沿用文件夹名称')
      const options=el('details')
      options.append(el('summary','','指定项目号或首个工位'))
      const id=field(doc,options,'项目号','','自动分配')
      const staff=field(doc,options,'首个工号','','例如 S012')
      const role=field(doc,options,'职责','','例如 内容编辑')
      body.append(options,el('p','muted','已有项目沿用原登记，新项目会创建所需文件和首个工位。'))
      body.append(action('接入项目',async()=>{
        if(!path.value.trim())throw Error('请选择项目文件夹。')
        if(role.value.trim()&&!staff.value.trim()) throw Error('请指定新工位的工号。')
        const result=await request('setup/project',{path:path.value.trim().replace(/^"(.*)"$/,'$1'),
          name:name.value.trim()||undefined,id:id.value.trim()||undefined,
          create_home:staff.value.trim()?{staff:staff.value.trim(),role:role.value.trim()}:undefined})
        close()
        await updateState(result.state)
        await navigate('settings')
      },'primary'))
      path.focus()
    }
    function addHome(p) {
      const {body}=newPanel('添加工位 · '+p.name)
      const staff=field(doc,body,'工号','','例如 S012'),role=field(doc,body,'职责','','例如 插画设计')
      body.append(action('登记工位',async()=>{
        if(!staff.value.trim())throw Error('请填写工号。')
        await request('setup/workstation',{project_id:p.id,staff:staff.value.trim(),role:role.value.trim()})
        close()
        await reload()
        await navigate('settings')
      },'primary'))
    }
    function wake(person) {
      const {body}=newPanel('客户端与会话')
      client(doc,body,api,false,person)
    }
    async function mint(page) {
      page.append(el('h1','','提醒与等待'))
      const people=snapshot().people
      const homes=people.map(p=>[p.id,p.staff+' · '+projectName(p.pid)])
      if(!homes.length) {page.append(el('p','muted','请先从工作区设置添加工位。'));return}
      const home=select(page,'工位',homes),report=el('div','reminders')
      const first=people.find(p=>p.pid===project())
      if(first)home.value=first.id
      page.append(report)
      let seq=0
      async function read() {
        const stamp=++seq,who=home.value
        report.replaceChildren()
        const data=await request('mint/reminders?home='+encodeURIComponent(who))
        if (seq!==stamp || !page.isConnected)return
        const states={active:'活跃',sleeping:'休眠',ended_error:'异常结束'}
        report.append(el('p','muted',[
          data.bound?states[data.presence?.state]||'暂无会话记录':'尚未绑定会话',
          data.stopped?'唤醒已停止':'',data.mint_paused!=null?'提醒已暂停 '+data.mint_paused:'',
        ].filter(Boolean).join(' · ')))
        for (const entry of data.deferred) report.append(el('p','muted','忙时暂缓 · '+entry.reminder_key))
        for (const item of data.sleep_mail_pending) report.append(el('p','muted','静默待收 · '+item.sender+' · '+item.mid))
        const events=el('section','settings-section')
        events.append(el('h2','','有效预约'))
        const waiting=el('section','settings-section')
        waiting.append(el('h2','','等待与交接'))
        for (const task of data.tasks) {
          const title=task.title||task.id
          for (const point of task.checkpoints) {
            if(point.cancelled)continue
            const row=el('div','settings-row'),copy=el('div')
            copy.append(el('strong','',title),el('p','muted',[
              point.armed?'已预约':'待触发',point.at&&new Date(point.at).toLocaleString('zh-CN',
                {year:'numeric',month:'2-digit',day:'2-digit',hour:'2-digit',minute:'2-digit',hourCycle:'h23'}),point.note||point.source_ref].filter(Boolean).join(' · ')))
            row.append(copy)
            if(!api.readonly) row.append(action('取消预约',async()=>{
              await request('mint/cancel',{home:who,task:task.id,id:point.id})
              await read()
            }))
            events.append(row)
          }
          if(task.waiting)waiting.append(el('p','line',title+' · '+task.waiting))
          for(const item of task.notify_after) waiting.append(el('p','line',title+' · 交付后提醒 '+item.to))
          for(const ref of task.source_refs) {
            if(ref.startsWith('assign:')) waiting.append(el('p','line',title+' · 交给 '+ref.slice(7)))
            if(ref.startsWith('wait-for:')) waiting.append(el('p','line',title+' · 等待 '+ref.slice(9).split(' ')[0]))
          }
        }
        if(events.children.length===1)events.append(el('p','muted','暂无预约。'))
        if(waiting.children.length===1)waiting.append(el('p','muted','暂无等待。'))
        report.append(events,waiting)
        if (api.readonly||!data.tasks.length)return
        const form=el('section','settings-section')
        form.append(el('h2','','预约一次回看'))
        const task=select(form,'在办任务',data.tasks.map(t=>[t.id,t.title||t.id]))
        if(data.tasks.some(t=>t.id===data.focus)) task.value=data.focus
        const when=field(doc,form,'当地时间')
        when.type='datetime-local'
        const note=field(doc,form,'提醒内容','','到时检查什么？')
        form.append(action('预约回看',async()=>{
          if(!when.value||new Date(when.value)<=new Date())throw Error('请选择将来的时间。')
          const payload={home:who,task:task.value,id:'review-'+win.crypto.randomUUID().slice(0,12),
            at:new Date(when.value).toISOString(),note:note.value.trim()}
          await request('mint/arm',payload)
          await read()
        },'primary'))
        report.append(form)
      }
      home.onchange=()=>read().catch(error)
      await read()
    }
    async function memory(page) {
      page.append(el('h1','','查找原话和经历'))
      const q=el('input'),results=el('div','search-results')
      q.type='search'
      q.placeholder='关键词或记得的一句话'
      q.setAttribute('aria-label','检索记忆')
      const exact=el('input'),label=el('label','check')
      exact.type='checkbox'
      label.append(exact,'逐字找')
      let seq=0
      async function search() {
        const id=++seq
        const params=new URLSearchParams({q:q.value.trim(),exact:exact.checked?'1':'0'})
        const data=await loading(results,request('memory/search?'+params))
        if(id!==seq)return
        results.replaceChildren()
        for(const item of data.results||data.topics||[]) {
          const title=item.heading||item.headings?.[0]||item.file.split(/[\\/]/).pop()
          const row=button('',async()=>{
            const view=newPanel(title)
            const doc=await loading(view.body,request('memory/read?file='+encodeURIComponent(item.file)))
            if(!view.valid())return
            await api.read(view.body,{kind:'md',text:doc.text,anchor:item.heading},
              null,{el,button,render:api.renderMarkdown})
          },'search-hit')
          row.append(el('strong','',title),el('small','muted',item.file))
          if(item.excerpt)row.append(el('p','',item.excerpt))
          row.append(icon('next'))
          results.append(row)
        }
        if (!results.children.length) results.append(el('p','muted',q.value.trim()?'未找到相符的段落。':'还没有记忆主题。'))
      }
      q.onkeydown=e=>{if(e.key==='Enter'&&!e.isComposing)search().catch(error)}
      page.append(group(q,action('搜索',search,'primary')),group(label,action('看主题',()=>{q.value='';return search()})),results)
      q.focus()
      await search()
    }
    function shutdown() {
      const view=newPanel('退出桌面应用')
      view.body.append(el('p','','退出前请先保存编辑。退出桌面窗口后保留已启动的后台服务。'))
      const stop=el('input'),label=el('label','check')
      stop.type='checkbox'
      label.append(stop,'同时停止后台服务')
      if (!api.readonly)view.body.append(label)
      view.body.append(group(button('取消',close),action('确认退出',async()=>{
        await request('shutdown',{stop_background:stop.checked})
        shell.replaceChildren(el('p','muted','已退出工作区，可以关闭此窗口。'))
        win.close()
      },'primary')))
    }
    return {open,addProject,servicesChanged,shutdown,wake}
  }
  window.Paoe.panels=panels
})()
