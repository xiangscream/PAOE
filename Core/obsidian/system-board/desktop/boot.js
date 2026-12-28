// Start only after exchanging the fragment. No installation is inferred from
// the browser profile. A closed stream never causes a mutation to be replayed.
(async function () {
  'use strict'
  const start = document.getElementById('startup')
  const app = document.getElementById('app')
  const root = app.attachShadow({mode:'open'})
  const host = Paoe.standalone(window)
  let board, ui, running=false, off
  function fail(error) {
    start.hidden=false
    app.hidden=true
    start.textContent=error.message || String(error)
    const retry=document.createElement('button')
    retry.textContent='重新连接'
    retry.onclick=()=>window.location.reload()
    start.append(retry)
  }

  // Serialize incremental reads: a partial read is relative to the last
  // completed one. Merge events received while a snapshot is on the wire.
  let reading, queued, livePresence, focus, focusUpdate=0
  function refresh(changed=null) {
    if (changed===null) queued=null
    else if (queued!==null) queued=new Set([...(queued||[]),...changed])
    if (!reading) reading=drain().finally(()=>{reading=null})
    return reading
  }
  async function drain() {
    while (queued!==undefined) {
      const changed=queued===null?null:[...queued]
      queued=undefined
      livePresence={}
      const previous=focusUpdate
      try {
        const [snap,highlight]=await Promise.all([
          host.ask('snapshot',changed), changed===null?host.desktop.request('highlight'):focus,
        ])
        if (previous===focusUpdate) focus=highlight
        for(const p of snap.people) if(Object.hasOwn(livePresence,p.id)) p.presence=livePresence[p.id]
        board.update({...snap,highlight:focus},changed)
      } finally { livePresence=null }
    }
  }
  async function reconcile() {
    const state=await host.desktop.request('setup/state')
    host.desktop.configure(state)
    board.services(state.services)
    await refresh()
    await board.reconcile()
  }
  function listen() {
    const error=err=>board.error(err.message||String(err))
    off=host.desktop.subscribe({
      refresh:reconcile,error,
      online:()=>board.connected(true),
      offline:()=>board.connected(false),
      snapshot:({changed})=>changed===null?reconcile():refresh(changed),
      presence:changes=>{
        if (livePresence) Object.assign(livePresence,changes)
        board.presence(changes)
      },
      highlight:value=>{focusUpdate++;focus=value;board.highlight(value)},
      service:items=>board.services(items.items),
      file_changed:value=>board.fileChanged(value),
    })
  }
  async function enter(state) {
    host.desktop.configure(state)
    if (!running) {
      running=true
      listen()
    }
    board.configured()
    await refresh()
  }
  try {
    const state=await host.desktop.start()
    ui=Paoe.connect(root,{
      ...host,refresh:reconcile,
      wizard:()=>Paoe.wizard(root,host,enter),
      memory:()=>board.navigate('memory'),
    },Paoe)
    board=ui.board
    await ui.ready
    start.hidden=true
    if (state.initialized) await enter(state)
    else if (host.readonly) throw Error('只读工作区尚未初始化，请先通过正式入口完成配置。')
    else Paoe.wizard(root,host,enter)
    window.addEventListener('pagehide',()=>off?.())
    window.addEventListener('pageshow',e=>{
      if (e.persisted && running) {
        listen()
        reconcile().catch(board.error)
      }
    })
  } catch (e) { fail(e) }
})()
