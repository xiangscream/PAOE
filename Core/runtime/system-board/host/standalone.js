// Browser transport. One-shot mutations are never retried. EventSource
// reconnects after a dropped stream, then reconciles the current view.
(function () {
  'use strict'
  const readOps = new Set(['snapshot','presence','member','preview','intent','contact_status',
    'history','receipt','cat','layout'])
  const errors = {
    unauthorized: '本次连接已失效，请从桌面入口重新打开。',
    readonly: '当前是只读预览，不能保存修改。',
    conflict: '原稿已更新，请先核对两份内容。',
    not_initialized: '请先配置工作区。',
  }

  function standalone(win) {
    let events, services=[], state, readonly=false
    async function request(path, body, method = body === undefined ? 'GET' : 'POST') {
      const response = await win.fetch('/api/'+path, {
        method, credentials:'same-origin', redirect:'error', cache:'no-store',
        headers: body === undefined ? {} : {'Content-Type':'application/json'},
        body: body === undefined ? undefined : JSON.stringify(body),
      })
      const result = await response.json()
      if (!response.ok || result.ok===false) {
        const message = errors[result.error] || result.message || result.error || '请求失败'
        const error = new Error(message)
        error.status = response.status
        error.detail = result
        throw error
      }
      return result
    }
    function configure(snapshot) {
      state=snapshot
      services=state.services || []
      return state
    }
    async function start() {
      const fragment = new URLSearchParams(win.location.hash.slice(1))
      if (fragment.has('token')) {
        const token = fragment.get('token')
        win.history.replaceState(null,'',win.location.pathname)
        await request('auth/session',{token})
      }
      readonly = !!(await request('health')).readonly
      return configure(await request('setup/state'))
    }

    async function ask(op,value) {
      if (readonly && !readOps.has(op)) throw Error(errors.readonly)
      // Both hosts take a room id from the canvas. The desktop server owns
      // the local CAT endpoint and adds it to the request object.
      if (op==='cat')value={room:value}
      return (await request('rpc',{op,value:value??null})).value
    }
    // All plugin subscriptions share the desktop stream. A re-opened page
    // gets a fresh EventSource, while each mounted view keeps its listener.
    const subscriptions=new Set()
    function onEvent(name,listener,signal,refresh) {
      const run=event=>{
        Promise.resolve().then(()=>listener(JSON.parse(event.data))).catch(actionsError)
      }
      const sub={name,run,refresh}
      subscriptions.add(sub)
      events?.addEventListener(name,run)
      const remove=()=>{
        events?.removeEventListener(name,run)
        subscriptions.delete(sub)
      }
      signal.addEventListener('abort',remove,{once:true})
      return remove
    }
    let actionsError
    function subscribe(actions) {
      actionsError=actions.error
      events?.close()
      const stream=events=new win.EventSource('/api/events')
      for(const {name,run} of subscriptions)stream.addEventListener(name,run)
      let reconnect=false
      stream.onerror=()=>{
        reconnect=true
        actions.offline()
      }
      stream.onopen=()=>{
        actions.online()
        if (reconnect) {
          actions.refresh(null).catch(actions.error)
          // Request the current value after a gap. Never replay writes.
          for(const sub of subscriptions)if(sub.refresh)
            Promise.resolve().then(sub.refresh).catch(actions.error)
        }
        reconnect=false
      }
      for (const name of ['snapshot','presence','file_changed','highlight','service']) {
        stream.addEventListener(name, ev=>{
          if (stream!==events) return
          try {
            const value=JSON.parse(ev.data)
            if (name==='service') services=value.items
            Promise.resolve(actions[name](value)).catch(actions.error)
          } catch (error) { actions.error(error) }
        })
      }
      return ()=>{ stream.close(); if (events===stream) events=null }
    }
    const desktop={
      request, start, subscribe, configure, onEvent,
      previewHTML(doc){
        const query=new URLSearchParams({pid:doc.pid,ref:doc.url,version:doc.version})
        return '/api/preview/html?'+query+new URL(doc.url).hash
      },
      get state(){return state},
      get services(){return services},
      set services(items){services=items},
    }
    async function asset(file) {
      const response=await win.fetch('/'+file,{credentials:'same-origin',redirect:'error'})
      if (!response.ok) throw Error('无法加载界面文件 · '+file)
      return response.text()
    }
    return {
      desktop, ask, asset, texture:file=>'/'+file,
      get readonly(){return readonly},
      drafts:win.localStorage,
      skins:()=>request('skins'),
      rememberSkin:id=>readonly ? undefined : request('skins/active',{id}),
      open:(d,{whole=false,mode='default'}={})=>request('open',{url:d.url,path:d.path,whole,mode}),
      highlightClear:()=>readonly ? undefined : request('highlight',undefined,'DELETE'),
      renderMarkdown:win.Paoe.renderMarkdown,
      async mediaBytes(_,doc) {
        const query=new URLSearchParams({pid:doc.pid,ref:doc.url})
        const response=await win.fetch('/api/media?'+query,{redirect:'error'})
        if (!response.ok) throw Error('无法读取媒体')
        return response.arrayBuffer()
      },
      requireCat(){
        if (!services.some(item=>item.key==='cat' && item.running)) throw Error('请先在本地服务中启动 CAT。')
      },
      methods(){
        return {
          async methods(kind) {
            const {items}=await request('methods?kind='+kind)
            return items.map(item=>({...item,original:async()=>(await request('methods?kind='+kind+'&id='+encodeURIComponent(item.id))).body}))
          },
          registeredTools:()=>request('methods?kind=registered'),
        }
      },
      save:(doc,content,base_sha256)=>request('file/save',{
        pid:doc.pid,ref:doc.url,content,base_sha256,
      }),
    }
  }
  if (typeof module === 'object') module.exports=standalone
  else window.Paoe.standalone=standalone
})()
