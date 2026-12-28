// Only local packages listed by this installation can register UI. The host
// manages their lifetime. A panel failure never blocks the workspace startup.
(function(){
  'use strict'
  function pluginHost(ctx,{rail,navigate}) {
    const {api,root,el,icon,button,stage,focusTarget,preview,overlay,error,loading}=ctx
    const {request,onEvent}=api.desktop
    const entries=new Map(), views=new Map()
    const corner=el('div','plugin-corners')
    for(const name of ['wheel','pointerdown','pointerup','pointercancel','contextmenu'])
      corner.addEventListener(name,e=>e.stopPropagation())
    stage.append(corner)
    let catalog=[],ready,finished=false,pageLife=new AbortController()

    function read(text,target) {
      return api.read(target,{kind:'md',text},null,{el,button,render:api.renderMarkdown})
    }
    async function openDoc(doc,owner) {
      if(typeof doc==='string')doc={ref:doc}
      if(doc.ref){
        // Plugin-owned originals are opaque IDs, never filesystem grants.
        const route=/^plugin:([a-z0-9-]+)\/(.+)$/.exec(doc.ref)
        if(route){
          if(!views.has(route[1]))throw Error('请先在工作区设置启用对应插件。')
          return navigate('plugin:'+route[1],route[2])
        }
        if(/^https:\/\//i.test(doc.ref))return api.open({url:doc.ref},{mode:'browser'})
        return preview(doc.pid||ctx.project(),doc.ref)
      }
      const view=overlay(doc.title||'查看原件',true)
      view.body.dataset.extension=owner
      if(doc.path)view.body.append(el('p','path muted',doc.path))
      if(doc.memory){
        const data=await loading(view.body,request('memory/read?file='+encodeURIComponent(doc.memory)))
        if(view.valid())await read(data.text,view.body)
      }else if(doc.text!==undefined)await read(doc.text,view.body)
      return view
    }
    function render(entry,slot,parent,signal,ref) {
      const item=entry.slots[slot]
      const node=el('div','plugin-'+slot)
      node.dataset.extension=entry.spec.id
      parent.append(node)
      const prefix='plugins/'+entry.spec.id+'/'
      const host={
        readonly:api.readonly,signal,el,button,icon,loading,openDoc:doc=>openDoc(doc,entry.spec.id),
        focusNode:focusTarget,renderMarkdown:read,
        fetchPlugin(path,{body}={}){
          if(!/^[a-z0-9-]+(?:\/[a-z0-9-]+)*(?:\?[^#]*)?$/.test(path))throw Error('插件请求地址无效')
          if(api.readonly&&body!==undefined)throw Error('只读预览不能保存修改。')
          return request(prefix+path,body)
        },
        onEvent(name,listener,refresh){
          return onEvent('plugin:'+entry.spec.id+':'+name,listener,signal,refresh)
        },
      }
      Promise.resolve().then(()=>item.render(node,host,ref)).catch(e=>{
        if(signal.aborted)return
        node.replaceChildren(el('p','muted',item.title+' · '+e.message))
      })
    }
    async function enable(spec) {
      const {id,frontend,styles}=spec
      // One contribution of each declared type per package. Register first,
      // then mount, so a failed import leaves no partial controls behind.
      const slots={}
      function add(slot,view){
        if(!spec.slots.includes(slot)||slots[slot]||typeof view.render!=='function')
          throw Error('请核对插件清单中的扩展位置')
        slots[slot]=view
      }
      const [module,...sheets]=await Promise.all([
        import('/plugins/'+id+'/'+frontend),
        ...styles.map(name=>api.asset('plugins/'+id+'/'+name)),
      ])
      await module.default({
        registerRailView:view=>add('rail',view),
        registerCornerWidget:view=>add('corner',view),
        registerSettingsSection:view=>add('settings',view),
      })
      if(finished)return
      const style=el('style')
      style.textContent='@scope ([data-extension="'+id+'"]) {\n'+sheets.join('\n')+'\n}'
      root.append(style)
      const life=new AbortController(),entry={spec,slots,life,style}
      entries.set(id,entry)
      if(slots.rail){
        entry.removeRail=rail('plugin:'+id,slots.rail.title,slots.rail.icon)
        views.set(id,entry)
      }
      if(slots.corner)render(entry,'corner',corner,life.signal)
    }
    function disable(id){
      const entry=entries.get(id)
      if(!entry)return
      entry.life.abort()
      entry.style.remove()
      entry.removeRail?.()
      corner.querySelector('[data-extension="'+id+'"]')?.remove()
      views.delete(id)
      entries.delete(id)
    }
    async function apply(list) {
      catalog=list
      const wanted=new Set(list.filter(x=>x.enabled&&x.frontend).map(x=>x.id))
      for(const key of entries.keys())if(!wanted.has(key))disable(key)
      for(const spec of list){
        if(finished)return
        if(!wanted.has(spec.id)||entries.has(spec.id))continue
        try{await enable(spec)}
        catch(e){disable(spec.id);spec.error=e.message}
      }
    }
    async function settings(box){
      await ready
      if(!box.isConnected)return
      const title=el('h2','','插件管理')
      box.replaceChildren(title)
      if(!catalog.length)box.append(el('p','muted','当前工作区没有安装插件。'))
      for(const spec of catalog){
        const item=el('div','settings-row'),info=el('div')
        info.append(el('strong','',spec.name),el('small','muted','　'+(spec.version||'')),
          el('p',spec.error?'plugin-fault':'muted',spec.error||spec.description))
        item.append(info)
        if(api.readonly)item.append(el('span','muted',spec.enabled?'已启用':'已关闭'))
        else {
          const toggle=button(spec.enabled?'关闭':'启用',async()=>{
            const controls=box.querySelectorAll('button')
            controls.forEach(b=>b.disabled=true)
            try{
              const result=await request('plugins/'+spec.id+'/toggle',{enabled:!spec.enabled})
              await apply(result.plugins)
              if(box.isConnected){leave();await settings(box)}
            }finally{controls.forEach(b=>b.disabled=false)}
          },'secondary')
          toggle.setAttribute('aria-label',(spec.enabled?'关闭':'启用')+spec.name)
          toggle.setAttribute('role','switch')
          toggle.setAttribute('aria-checked',String(spec.enabled))
          item.append(toggle)
        }
        box.append(item)
        const entry=entries.get(spec.id)
        if(entry?.slots.settings)render(entry,'settings',box,pageLife.signal)
      }
    }
    function leave(){pageLife.abort();pageLife=new AbortController()}
    return {
      start(){ready??=request('plugins').then(data=>apply(data.plugins)).catch(error)},
      leave,settings,
      show(key,pages,ref){
        const entry=views.get(key.slice(7))
        if(!entry)throw Error('此插件已停用。')
        pages.replaceChildren()
        render(entry,'rail',pages,pageLife.signal,ref)
      },
      dispose(){finished=true;leave();for(const id of entries.keys())disable(id);corner.remove()},
    }
  }
  window.Paoe.pluginHost=pluginHost
})()
