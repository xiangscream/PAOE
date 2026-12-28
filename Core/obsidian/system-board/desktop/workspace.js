// One navigation model for the plugin and the desktop. Views never replace
// the scene or take ownership of the underlying tasks and their manuscripts.
(function () {
  'use strict'
  function workspace(ctx) {
    const {root,shell,doc,win,el,button,icon,api,top,nav,stage,foot,count,wireMode,zoom,panel,
      actions,close,overlay,error,taskOpen,project,selectProject,snapshot,focusTarget}=ctx
    const desktop=api.desktop
    const views={board:'协作画板',list:'任务清单',cat:'CAT 圆桌',mint:'Mint 提醒',memory:'记忆检索'}
    const sidebar=el('div','rail'), pages=el('div','pages'), empty=el('div','blank-canvas')
    const projects=el('div','project-list'), switches=new Map()
    const serviceBox=el('div','service-box'), footer=el('div','rail-footer')
    const appearance=el('label','rail-item appearance'),theme=el('select')
    const crumb=el('div','crumb'), actionsBox=el('div','toolbar'), zoomDock=el('div','zoom-dock')
    const header=el('strong'), name=el('span','clip muted'), badge=el('span','connection')
    const modal=el('dialog','jump'), picker=el('input'), results=el('div','results')
    const collapse=tool('panel','折叠导航',toggleRail)
    const cleanup=new win.AbortController()
    let active='board', currentResult=0, compact=false, lastView='', projectKey
    const plugins=desktop && win.Paoe.pluginHost(ctx,{rail,navigate})
    const panels=desktop && api.panels({...ctx,navigate,tool,projectName,updateState,showServices,plugins})
    const desktopPages=['mint','memory','settings','services']
    function tool(glyph,label,action,text=false,style='') {
      const control=button('',action,style+(text?' labeled':' icon-button'))
      control.setAttribute('aria-label',label)
      control.title=label
      control.append(icon(glyph))
      if (text) control.append(el('span','clip',label))
      return control
    }
    function toggleRail() {
      compact=!shell.classList.contains('compact')
      applyRail()
    }
    function applyRail() {
      shell.classList.toggle('compact',compact)
      collapse.title=compact?'展开导航':'折叠导航'
      collapse.setAttribute('aria-label',collapse.title)
      collapse.setAttribute('aria-expanded',String(!compact))
    }
    let narrow
    const resize=new win.ResizeObserver(()=>{
      const next=shell.clientWidth<1060
      if (narrow!==next) {
        narrow=compact=next
        applyRail()
      }
    })
    resize.observe(shell)
    const wordmark=tool('mark','PAOE',()=>navigate('board'),true,'wordmark')
    const logo=el('div','rail-logo')
    logo.append(wordmark,collapse)
    const search=tool('search','快速跳转',jump,true,'rail-item quick')
    search.append(el('kbd','','Ctrl K'))
    sidebar.append(logo,search)
    const group=el('nav','views')
    group.setAttribute('aria-label','工作区')
    function rail(id,title,glyph) {
      const control=tool(glyph,title,()=>navigate(id),true,'rail-item')
      control.dataset.icon=glyph
      control.setAttribute('aria-pressed',String(active===id))
      views[id]=title
      switches.set(id,control)
      group.append(control)
      return ()=>{control.remove();switches.delete(id);delete views[id]}
    }
    for(const [id,title] of Object.entries(views)) {
      if (desktop || id!=='mint') rail(id,title,id)
    }
    const caption=el('div','rail-caption')
    caption.append(el('span','','项目'))
    sidebar.append(group,caption,projects)
    if (desktop&&!api.readonly) sidebar.append(tool('new','添加项目文件夹',()=>panels.addProject(),true,'rail-item add-project'))
    if (desktop) footer.append(serviceBox)
    theme.setAttribute('aria-label','外观')
    // Keep the platform selector's Escape, arrow keys and outside dismissal.
    // Fetch the samples just once, when someone first reaches the control.
    function showSamples(){
      for(const option of theme.options) {
        if(option.firstElementChild)continue
        const sample=el('span','skin-chip')
        sample.setAttribute('aria-hidden','true')
        option.prepend(sample)
        api.swatch(option.value,sample).catch(e=>{
          option.title=e.message
          sample.remove()
        })
      }
    }
    appearance.onpointerenter=theme.onfocus=showSamples
    theme.onkeydown=e=>{if(e.key==='Escape')e.stopPropagation()}
    theme.onchange=async()=>{
      theme.disabled=true
      try{ await api.changeSkin(theme.value) }
      catch(e){theme.value=api.skin.id;error(e)}
      finally{theme.disabled=false}
    }
    appearance.title='切换外观'
    appearance.append(icon('skin'),theme,icon('down'))
    footer.append(appearance)
    if (desktop) footer.append(tool('settings','工作区设置',()=>navigate('settings'),true,'rail-item'))
    sidebar.append(footer)
    header.textContent=views.board
    crumb.append(header,name,badge)
    if(api.readonly) crumb.append(el('span','readonly','只读预览'))
    actionsBox.append(tool('refresh','刷新',()=>active==='board'||active==='list'?actions.refresh():navigate(active),false,'refresh-view'),
      tool('people','成员',actions.members,true),
      tool('more','更多操作',extras))
    top.replaceChildren(crumb,actionsBox)
    zoom.title='恢复 100%'
    zoom.setAttribute('aria-label','恢复 100%')
    zoomDock.append(tool('minus','缩小',actions.minus),zoom,tool('new','放大',actions.plus),tool('fit','全览 (F)',actions.fit))
    const hint=el('span','hint','Ctrl 多选　·　F 全览')
    foot.replaceChildren(count,hint,wireMode,zoomDock)
    shell.append(sidebar,pages,modal)
    stage.append(empty)
    empty.hidden=pages.hidden=true
    const emptyLabel=el('h2','','这个项目还没有在办任务')
    const emptyText=el('p','muted','成员接下任务后，画板会沿任务显示作品。')
    empty.append(icon('board'),emptyLabel,emptyText)
    const emptyAction=desktop&&!api.readonly ?
      tool('settings','配置项目与工位',()=>navigate('settings'),true,'primary') :
      tool('people','查看成员',actions.members,true)
    empty.append(emptyAction)
    for(const type of ['pointerdown','pointerup','wheel']) empty.addEventListener(type,e=>e.stopPropagation())
    function extras() {
      const {body}=overlay('更多操作')
      if(!api.readonly) body.append(tool('people','邀请所选成员协作',actions.contact,true))
      body.append(tool('search','快速跳转',()=>{close();jump()},true))
      if (desktop) {
        if(!api.readonly) body.append(tool('settings','配置向导',()=>{close();api.wizard()},true))
        body.append(tool('power','退出桌面应用',()=>panels.shutdown(),true))
      }
      body.append(el('p','muted','按住 Ctrl 点选多位成员。拖动空白处平移，Ctrl 加滚轮缩放。'))
    }
    const invite=tool('people','邀请协作',actions.contact,true,'primary multi-action')
    invite.hidden=true
    if (!api.readonly) stage.append(invite)
    invite.onpointerdown=e=>e.stopPropagation()
    function projectName(pid){
      if (!pid) return 'System'
      const item=desktop?.state.projects.find(p=>p.id===pid)
      const path=snapshot()?.roots[pid]
      return item?.name||path?.split(/[\\/]/).pop()||pid
    }
    function choose(id) {
      close()
      selectProject(id)
      projectKey=null
      showProjects()
      navigate(active==='list'?'list':'board')
      if (active==='board') actions.fit()
    }
    function showProjects() {
      const data=snapshot()
      if(!data) return
      const ids=Object.keys(data.roots)
      const names=ids.map(projectName)
      const key=JSON.stringify([project(),ids,names])
      if (projectKey===key) return
      projectKey=key
      projects.replaceChildren()
      for (const id of ['',...ids]) {
        const title=id?projectName(id):'全部项目'
        const row=tool(id?'folder':'grid',title,()=>choose(id),true,'rail-item project')
        row.setAttribute('aria-pressed',String(id===project()))
        if(id) {
          row.title=title+' · '+id+' · '+data.roots[id]
          row.append(el('small','code',id))
          row.dataset.short=id
        }
        projects.append(row)
      }
      name.textContent=project()?projectName(project()):'全部项目'
      name.title=name.textContent
    }
    function renderList() {
      const before=pages.scrollTop
      pages.replaceChildren(api.list({...ctx,people:snapshot()?.people||[],project:project(),projectName}))
      pages.scrollTop=before
    }
    function select(id) {
      if(plugins)plugins.leave()
      active=id
      for (const [key,item] of switches) {
        item.setAttribute('aria-pressed',String(id===key))
      }
      const onBoard=active==='board'
      shell.dataset.view=active
      pages.hidden=onBoard
      stage.inert=!onBoard
      foot.hidden=!onBoard
      header.textContent=views[active]||({settings:'工作区设置',services:'本地服务'})[id]
      name.hidden=!(onBoard||id==='list')
      if (lastView!==id) pages.scrollTop=0
      lastView=id
    }
    async function navigate(id,ref) {
      close()
      if (!desktop && id==='memory') return api.memory()
      if (!desktop && id==='cat') return actions.cat()
      select(id)
      if (id==='list') renderList()
      else if (id==='cat') await ctx.rooms(pages)
      else if (desktop && id.startsWith('plugin:')) plugins.show(id,pages,ref)
      else if (desktop && desktopPages.includes(id)) await panels.open(id,pages)
      else pages.replaceChildren()
    }
    function updateState(state) {
      desktop.configure(state)
      showServices(desktop.services)
      return actions.refresh()
    }
    function showServices(items) {
      if(!desktop)return
      const status=tool('services','本地服务',()=>navigate('services'),true,'rail-item')
      const list=el('div','lights')
      const all=[{key:'core',running:true},...items.filter(item=>item.key!=='core')]
      for (const item of all) {
        const lamp=el('i',item.running?'lamp live':'lamp')
        lamp.title=item.key+' · '+(item.running?'运行中':'未启动')
        list.append(lamp)
      }
      status.title=all.map(s=>s.key+' '+(s.running?'运行中':'未启动')).join('\n')
      status.append(list)
      serviceBox.replaceChildren(status)
    }

    picker.type='search'
    picker.placeholder='查找项目、成员、任务或作品'
    picker.setAttribute('aria-label','快速跳转')
    const searchRow=el('div','search-row')
    searchRow.append(icon('search'),picker,tool('close','关闭搜索',()=>modal.close()))
    modal.append(searchRow,results)
    modal.setAttribute('aria-label','快速跳转')
    function jump() {
      if (modal.open) {modal.close();return}
      picker.value=''
      modal.showModal()
      drawResults()
      picker.focus()
    }
    function drawResults() {
      currentResult=0
      const input=picker.value.trim().toLowerCase()
      results.replaceChildren()
      function add(glyph,label,hint,run) {
        if (!(label+' '+hint).toLowerCase().includes(input)) return
        const entry=tool(glyph,label,()=>{modal.close();return run()},true,'result')
        entry.append(el('small','muted clip',hint))
        results.append(entry)
      }
      for(const [id,item] of switches) add(item.dataset.icon,views[id],'视图',()=>navigate(id))
      for(const id of Object.keys(snapshot()?.roots||{}))
        add('folder',projectName(id),id,()=>choose(id))
      for(const person of snapshot()?.people||[]) {
        add('people',person.staff+' · '+(person.role||'成员'),projectName(person.pid),()=>focusTarget(person.id))
        for(const t of person.tasks) {
          const detail=person.staff+' / '+t.id
          add('list',t.title,detail,()=>focusTarget(person.id+'/'+t.id))
          if(t.present) add('file',t.present.split('/').pop(),detail,()=>taskOpen(person,t))
        }
      }
      if(!results.children.length) results.append(el('p','muted','未找到相符的项目或任务'))
      else results.firstElementChild.setAttribute('aria-current','true')
    }
    picker.oninput=drawResults
    picker.onkeydown=e=>{
      const entries=results.querySelectorAll('button')
      if (!entries.length) return
      if(e.key==='Enter'){ e.preventDefault();entries[currentResult].click();return }
      if(!['ArrowUp','ArrowDown'].includes(e.key))return
      e.preventDefault()
      entries[currentResult].removeAttribute('aria-current')
      currentResult=(currentResult+(e.key==='ArrowDown'?1:-1)+entries.length)%entries.length
      entries[currentResult].setAttribute('aria-current','true')
      entries[currentResult].scrollIntoView({block:'nearest'})
    }
    doc.addEventListener('keydown',e=>{
      // On a cold desktop launch focus starts on the document, outside
      // the board shell. Keep F available before the first pointer click.
      if(desktop&&active==='board'&&e.target===doc.body&&e.key.toLowerCase()==='f'&&
         !e.ctrlKey&&!e.metaKey&&!e.altKey&&!root.querySelector('dialog[open]')){
        actions.fit()
        return
      }
      if (e.key.toLowerCase()!=='k' || !(e.ctrlKey||e.metaKey) || !shell.clientWidth) return
      if (!desktop && !e.composedPath().includes(root) && !root.host.closest('.mod-active')) return
      if (root.querySelector('dialog[open]:not(.jump)')) return
      e.preventDefault()
      e.stopPropagation()
      jump()
    },{capture:true,signal:cleanup.signal})
    select('board')
    return {
      isBoard:()=>active==='board',
      projectName,
      navigate,
      wake:panels?.wake,
      reveal(pid){
        if (project() && project()!==pid) { selectProject(''); showProjects() }
        if(active!=='board') { select('board'); pages.replaceChildren() }
      },
      update(){
        showProjects()
        if(active==='list')renderList()
      },
      empty(value){
        empty.hidden=!value
        if(value) {
          const none=!Object.keys(snapshot().roots).length
          emptyLabel.textContent=none?'从第一个项目开始':'还没有在办任务'
          emptyText.textContent=none?'添加项目文件夹，就可以在这里查看成员和作品。':'成员接下任务后，画板会沿任务显示作品。'
        }
      },
      selection(n){invite.hidden=n<2},
      skinChanged(){
        if(!theme.options.length) {
          const order=s=>s.order??Number.MAX_SAFE_INTEGER
          const choices=[...api.skins].sort((a,b)=>order(a)-order(b))
          for (const s of choices) {
            const option=el('option','',s.name)
            option.value=s.id
            theme.append(option)
          }
        }
        theme.value=api.skin.id
        appearance.title='外观 · '+api.skin.name
      },
      configured(){showServices(desktop.services);plugins.start()},
      connected(on){
        badge.textContent=on?'':'连接中断，正在重连…'
        badge.hidden=on
      },
      services(items){ showServices(items);panels?.servicesChanged(items) },
      presence(changes){ panel.querySelector('.reading')?.review?.presence(changes) },
      fileChanged(change){panel.querySelector('.reading')?.review?.changed(change)},
      dispose(){cleanup.abort();resize.disconnect();if(plugins)plugins.dispose()}
    }
  }
  if(typeof module==='object')module.exports=workspace
  else window.Paoe.workspace=workspace
})()
