// Setup is explicit. Picking a directory never initializes it, and completing
// the last step never sends a prompt. Reopening setup preserves existing homes.
(function () {
  'use strict'
  function field(doc,parent,title,value='',placeholder='') {
    const label=doc.createElement('label'), input=doc.createElement('input')
    label.className='field'
    label.append(title,input)
    input.value=value
    input.placeholder=placeholder
    parent.append(label)
    return input
  }
  function folder(doc,parent,api,title,value='') {
    const input=field(doc,parent,title,value,'粘贴文件夹路径，或点右侧选择')
    const line=doc.createElement('span'), pick=doc.createElement('button')
    line.className='row folder-control'
    pick.type='button'
    pick.title=title
    pick.textContent='选择文件夹'
    const label=input.parentNode
    const control=doc.createElement('div')
    control.className=label.className
    label.removeAttribute('class')
    label.replaceWith(control)
    control.append(label,line)
    label.htmlFor=input.id='folder-'+doc.defaultView.crypto.randomUUID()
    line.append(input,pick)
    pick.onclick=async e=>{
      e.preventDefault()
      pick.disabled=true
      try {
        const {path}=await api.desktop.request('setup/pick',{title})
        if(path){
          input.value=path
          input.dispatchEvent(new doc.defaultView.Event('input',{bubbles:true}))
        }
      } catch(err){input.focus();input.setCustomValidity(err.message);input.reportValidity()}
      finally{pick.disabled=false}
    }
    input.oninput=()=>input.setCustomValidity('')
    return input
  }
  function wizard(root,api,enter) {
    const doc=root.ownerDocument
    const el=(tag,cls='',text='')=>{
      const node=doc.createElement(tag)
      node.className=cls;node.textContent=text
      return node
    }
    const {desktop}=api
    const existing=desktop.state.initialized
    const dialog=el('dialog','onboarding')
    dialog.setAttribute('aria-label','配置向导')
    const left=el('div','intro'), brand=el('div','wordmark')
    brand.append(window.Paoe.icons(doc,'mark'),'PAOE')
    const steps=el('ol','steps')
    const labels=['工作区','项目文件夹','连接客户端']
    for (const label of labels) {
      const li=el('li')
      li.append(el('span','code','0'+(steps.children.length+1)),label)
      steps.append(li)
    }
    const art=el('div','intro-sketch')
    const cats=el('div','sample-faces')
    for(const v of [0,1,2]) {
      const cat=el('i')
      cat.style.backgroundImage='var(--paoe-face-'+v+')'
      cats.append(cat)
    }
    art.append(cats)
    left.append(brand,steps,art)
    const main=el('div','setup'), meter=el('small','muted code'),title=el('h1'),hint=el('p','muted')
    const content=el('div','setup-fields'),error=el('p','form-error'),controls=el('div','controls')
    const back=el('button','','上一步'),next=el('button','primary')
    const cancel=el('button','cancel-setup','取消')
    cancel.onclick=()=>dialog.close()
    error.setAttribute('role','alert')
    controls.append(cancel,back,next)
    main.append(meter,title,hint,content,error,controls)
    dialog.append(left,main)
    root.append(dialog)
    dialog.onclose=()=>dialog.remove()
    let step=0, installed=existing, connecting=false, workspace
    const rows=[]
    const values=['']
    function row(value) {
      const line=el('div','project-input')
      const path=folder(doc,line,api,'项目 '+(rows.length+1),value)
      const remove=el('button','icon-button')
      remove.title='移除这个文件夹'
      remove.setAttribute('aria-label',remove.title)
      remove.append(window.Paoe.icons(doc,'close'))
      remove.onclick=()=>{
        values.splice(rows.indexOf(path),1)
        rows.splice(rows.indexOf(path),1)
        line.remove()
        adjust()
      }
      path.addEventListener('input',()=>{values[rows.indexOf(path)]=path.value})
      rows.push(path)
      line.append(remove)
      content.insertBefore(line,add)
      adjust()
    }
    function adjust() {
      add.hidden=rows.length>=3
      rows.forEach((input,i)=>{
        const line=input.closest('.project-input')
        line.querySelector('label').firstChild.textContent='项目 '+(i+1)
        line.lastElementChild.hidden=rows.length===1
      })
    }
    const add=el('button','secondary','＋ 添加另一个文件夹')
    add.onclick=()=>{values.push('');row('');rows.at(-1).focus()}
    function show() {
      error.textContent=''
      content.replaceChildren()
      meter.textContent='0'+(step+1)+'  /  03'
      Array.from(steps.children).forEach((li,i)=>li.setAttribute('aria-current',i===step?'step':'false'))
      back.hidden=!step||(!existing&&installed)
      cancel.hidden=!existing
      next.replaceChildren(step===2?'进入工作区':step===1&&!existing?'接入项目':'下一步',window.Paoe.icons(doc,'next'))
      if(step===0){
        title.textContent=existing?'当前工作区':'设置你的工作区'
        hint.textContent=existing?'保留当前工作区和项目文件。':'此处存放设置与工作记录，项目文件留在原处。'
        if (existing) content.append(el('p','path',desktop.state.system_root))
        else workspace=folder(doc,content,api,'工作区位置',workspace?.value || desktop.state.default_root || '')
      } else if(step===1){
        title.textContent=existing?'已连接的项目':'添加项目文件夹'
        hint.textContent=existing?'要添加项目，请打开工作区设置。':'可选 1–3 个文件夹。新项目会创建所需目录和首个工位。'
        if(existing) {
          for (const p of desktop.state.projects) content.append(el('p','path',p.name+' · '+p.path))
        } else {
          rows.length=0
          content.append(add)
          values.forEach(row)
        }
      } else {
        title.textContent='连接你的客户端'
        hint.textContent='指令只需发送一次。也可稍后在工作区设置中连接。'
        window.Paoe.client(doc,content,api,true)
      }
      main.scrollTop=0
    }
    back.onclick=()=>{ step--; show() }
    next.onclick=async()=>{
      if(connecting)return
      connecting=true
      content.inert=back.disabled=cancel.disabled=next.disabled=true
      error.textContent=''
      try {
        if(step===0 && !existing && !workspace.value.trim()) throw Error('请选择工作区位置。')
        if(step===1 && !installed) {
          const paths=rows.map(line=>line.value.trim().replace(/^"(.*)"$/,'$1'))
          if(paths.some(path=>!path))throw Error('请填写项目路径，或移除空行。')
          const unique=new Set(paths.map(p=>p.replaceAll('\\','/').replace(/\/+$/,'').toLowerCase()))
          if(unique.size!==paths.length) throw Error('同一个项目只需添加一次。')
          const projects=paths.map(path=>({path,name:path.replace(/[\\/]+$/,'').split(/[\\/]/).pop()}))
          const result=await desktop.request('setup/init',{system_root:workspace.value.trim(),projects})
          desktop.configure(result.state)
          installed=true
        }
        if(step===2){
          await enter(desktop.state)
          dialog.close()
        } else {step++;show()}
      } catch(e){error.textContent=e.message}
      finally{connecting=content.inert=back.disabled=cancel.disabled=next.disabled=false}
    }
    dialog.oncancel=e=>{if(!existing||connecting)e.preventDefault()}
    dialog.onkeydown=e=>{
      if (e.target.tagName==='INPUT' && e.key==='Enter'&&!e.isComposing) next.click()
    }
    show()
    dialog.showModal()
  }
  window.Paoe.wizard=wizard
  window.Paoe.field=field
  window.Paoe.folder=folder
})()
