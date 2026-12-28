// Checking a home never sends a wake-up. Show the service's result, not
// what might have happened after the user copied an instruction.
(function () {
  'use strict'
  const names={codex:'Codex', antigravity:'Antigravity', opencode:'OpenCode', dsh:'DS-H'}
  function client(doc,parent,api,initial=false,person) {
    const {state,request}=api.desktop
    const el=(tag,cls='',text='')=>{
      const node=doc.createElement(tag)
      node.className=cls
      node.textContent=text
      return node
    }
    const form=el('div','wake-form')
    const home=el('select'), label=el('label','field','工位')
    for (const p of state.projects) for (const id of p.homes) {
      const item=el('option','',p.name+' · '+id)
      item.value=id
      item.dataset.pid=p.id
      home.append(item)
      if(person && p.id===person.pid && id===person.staff)item.selected=true
    }
    if (!home.length) {
      parent.append(el('p','muted','请先在工作区设置中添加工位。'))
      return
    }
    const target=()=>({home:home.value,project_id:home.selectedOptions[0].dataset.pid})
    const call=(action,fields={})=>request('setup/wake',{action,...target(),...fields})
    const hosts=el('div','clients'), status=el('div','wake-health row')
    const details=el('p','muted'), controls=el('div','row'), result=el('p','muted wake-result')
    const alternative=el('div'),advanced=el('div')
    result.setAttribute('role','status')
    hosts.setAttribute('role','group')
    hosts.setAttribute('aria-label','客户端')
    let driver='', info, busy=false
    async function perform(run) {
      if (busy) return
      form.inert=busy=true
      form.setAttribute('aria-busy','true')
      result.textContent='正在处理…'
      alternative.replaceChildren()
      try {
        await run()
      } catch (err) {
        result.textContent=err.message
      } finally {
        form.inert=busy=false
        form.removeAttribute('aria-busy')
      }
    }
    function action(title,run,kind='secondary') {
      const btn=el('button',kind,title)
      btn.type='button'
      btn.onclick=()=>perform(run)
      return btn
    }
    function select(id) {
      driver=id
      for (const btn of hosts.children) btn.setAttribute('aria-pressed',String(btn.dataset.driver===id))
      result.textContent=''
      alternative.replaceChildren()
      render()
    }
    async function copy() {
      const {prompt}=await call('onboard_prompt',{driver})
      if (!prompt) throw Error('未取得初始化指令，请重新检查工位。')
      if (!parent.isConnected) return
      try {
        await doc.defaultView.navigator.clipboard.writeText(prompt)
        result.textContent='已复制。请发给 '+names[driver]+' 中负责 '+home.value+' 的 Agent，完成后点「验证连通」。'
      } catch (error) {
        if (error.name!=='NotAllowedError') throw error
        const text=el('textarea','wake-copy')
        text.readOnly=true
        text.value=prompt
        text.setAttribute('aria-label','初始化指令')
        alternative.append(text)
        result.textContent='剪贴板不可用，请手动复制下方指令。'
      }
    }
    async function inspect(repair=false) {
      const {items,repaired}=await call(repair?'repair':'health')
      const item=items.find(i=>i.home===home.value && i.project_id===target().project_id)
      if (!item) throw Error('未查到该工位的连接情况。')
      info=item
      select(names[info.driver]?info.driver:driver)
      result.textContent=repaired?.join(' · ')||''
    }
    function render() {
      controls.replaceChildren()
      status.replaceChildren()
      advanced.replaceChildren()
      const stopped=!!info?.stopped
      const ready=info?.state==='ready', broken=info?.state==='needs_repair'&&!stopped
      const same=ready&&info.driver===driver
      if (info) {
        const mark=el('i','lamp'+(ready?' live':broken?' attention':''))
        status.append(mark,el('strong','',stopped?'已暂停':ready?'自动维护中':broken?'连接需处理':'尚未绑定'))
        if(names[info.driver])status.append(el('span','muted',names[info.driver]))
      }
      details.textContent=stopped?'已保留你的暂停选择。':ready?'本机连接检查已通过。未发送测试消息。':broken?info.reason:''
      hosts.hidden=!!same||stopped
      if (broken && info.auto_repairable && !api.readonly)
        controls.append(action('一键自动修复',()=>inspect(true),'primary'))
      if (!same&&!stopped) {
        const copyBtn=action(broken?'复制续绑指令':'复制初始化指令',copy,controls.children.length?'secondary':'primary')
        copyBtn.disabled=!driver
        controls.append(copyBtn)
      }
      controls.append(action('验证连通',()=>inspect()))
      if (!initial && !api.readonly && !stopped) {
        const options=el('details','wake-advanced')
        options.append(el('summary','','更多操作'))
        advanced.append(options)
        if (same) options.append(action('更换客户端',()=>select('')))
        if (ready) {
          const msg=window.Paoe.field(doc,options,'给 '+home.value+' 的提醒','','填写要继续的工作或原件位置')
          options.append(action('发送提醒',async ()=>{
            if(!msg.value.trim())throw Error('请填写提醒内容。')
            const r=await call('trigger',{prompt:msg.value.trim()})
            result.textContent=home.value+' · '+(r.reason||r.state||'已提交，请到原会话确认。')
          }))
        }
        if (driver) manual(doc,options,driver,call,action,inspect)
      }
    }
    for(const [id,name] of Object.entries(names)) {
      const btn=el('button','',name)
      btn.type='button'
      btn.dataset.driver=id
      btn.onclick=()=>select(id)
      hosts.append(btn)
    }
    label.append(home)
    form.append(label,hosts,status,details,controls,result,alternative,advanced)
    parent.append(form)
    home.onchange=()=>{info=null;select('');perform(inspect)}
    select('')
    if (!initial) perform(inspect)
  }

  // The manual path is intentionally separate. It uses only the session
  // supplied by the user, never one inferred from an account or a folder.
  function manual(doc,parent,driver,call,action,inspect) {
    const field=(title,hint)=>window.Paoe.field(doc,parent,title,'',hint)
    const session=field('手动登记 '+names[driver]+' 会话','原会话 ID')
    const inputs={}
    if(driver==='opencode'){
      inputs.base_url=field('本机服务地址','http://127.0.0.1:端口')
      inputs.auth_file=field('凭据文件路径','不要在此输入密码')
    }
    if(driver==='dsh') inputs.receiver_file=field('接收配置文件路径','本机配置')
    if(driver==='antigravity') inputs.runtime_file=field('运行文件路径','本机配置')
    parent.append(action('登记原会话',async()=>{
      if(!session.value.trim())throw Error('请填写原会话 ID。')
      const driver_config={}
      for(const [key,input] of Object.entries(inputs)){
        if(!input.value.trim())throw Error('请填写客户端的本机配置。')
        driver_config[key]=input.value.trim()
      }
      if(driver==='opencode')driver_config.api_version=2
      await call('bind',{driver,session_id:session.value.trim(),driver_config})
      await inspect()
    }))
  }
  window.Paoe.client=client
})()
