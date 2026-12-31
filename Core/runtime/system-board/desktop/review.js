// The reader, outstanding opinion, and editor have separate lifetimes. A disk
// notification marks a version as stale; it never replaces a mounted document.
(function(){
  'use strict'
  function review({view,d,reader,draftBox,scope,source,api,compare,doc,win,icon,panel,
                   el,button,people,error,loading,render,showDelivery,reopen}) {
    const note=d.kind==='md'
    const textual=note || d.kind==='txt'
    const canEdit=textual && !!api.save && !api.readonly && !!d.sha256
    const comment=reader.querySelector('.comment')
    const summary=el('div','doc-status'),live=el('div','collaborators')
    const tools=el('div','review-tools'),warning=el('div','warning')
    const edit=el('div','editor'),receipts=el('div','receipts')
    const notes=el('aside','annotations')
    let revision=0, pending=false, mode, changedDuringSave=false, readSeq=0
    const authors=people.filter(p=>scope && p.tasks.some(t=>t.work===scope.work))
    const active=new Set(d.active_collaborators || authors.filter(p=>p.presence==='active').map(p=>p.staff))
    const holder=panel
    holder.style.removeProperty('--review-size')
    const separator=el('div','gutter')
    separator.tabIndex=0
    separator.setAttribute('role','separator')
    separator.setAttribute('aria-orientation','vertical')
    separator.setAttribute('aria-label','调整审阅栏宽度')
    // The panel is reused for other views. Bind its width to the active reader,
    // not to the container that will later hold an unrelated contact form.
    function width(value) {
      const max=holder.parentNode.clientWidth
      const px=Math.round(Math.min(max,Math.max(380,value)))
      holder.style.setProperty('--review-size',px+'px')
      separator.setAttribute('aria-valuenow',String(px))
      separator.setAttribute('aria-valuemin',String(Math.min(380,max)))
      separator.setAttribute('aria-valuemax',String(max))
    }
    separator.onpointerdown=e=>{
      if(e.button!==0) return
      separator.setPointerCapture(e.pointerId)
      e.preventDefault()
    }
    separator.onpointermove=e=>{
      if (separator.hasPointerCapture(e.pointerId)) width(holder.getBoundingClientRect().right-e.clientX)
    }
    separator.onkeydown=e=>{
      if (['ArrowLeft','ArrowRight'].includes(e.key)) {
        e.preventDefault()
        width(holder.clientWidth+(e.key==='ArrowLeft'?32:-32))
      }
    }
    separator.ondblclick=()=>holder.style.removeProperty('--review-size')
    tools.setAttribute('role','group')
    tools.setAttribute('aria-label','文档操作')
    warning.setAttribute('role','status')
    warning.hidden=edit.hidden=notes.hidden=true
    view.bar.classList.add('doc-heading')
    view.bar.after(summary,warning)
    summary.append(live,tools)
    holder.append(edit,separator)
    if (scope) {
      notes.setAttribute('aria-label','批注与回执')
      notes.append(receipts)
      if (comment) notes.append(comment)
      reader.append(notes)
    }
    const caption=view.bar.querySelector('strong')
    caption.textContent=d.name?.split('/').pop()||d.url
    caption.prepend(icon('file'))
    function showActive() {
      live.replaceChildren()
      live.hidden=!active.size
      if(active.size) {
        live.title=[...active].join('、')+' 活跃中'
        live.append(icon('active'),el('span','clip',live.title))
      }
    }
    function stale(label='原稿已更新 · 点击刷新'){
      warning.hidden=false
      warning.replaceChildren(button(label,reload))
      if (canEdit && mode==='edit') warning.append(el('small','','保留你的草稿'))
    }
    reader.review={
      changed(change) {
        if (!d.pid || (change.pid && change.pid!==d.pid)) return
        if (change.ref && change.ref!==d.url && change.ref!==d.name &&
          decodeURIComponent(change.ref)!==d.name) return
        if (pending) { changedDuringSave=true; return }
        if (!textual) stale()
        else reconcile().catch(error)
      },
      reconcile,
      recorded(){if(mode==='history')history().catch(error)},
      presence(changes) {
        for(const author of authors) {
          const state=changes[author.id]
          if (state==='active') active.add(author.staff)
          else if (Object.hasOwn(changes,author.id)) {active.delete(author.staff);active.delete(author.id)}
        }
        showActive()
      },
    }
    showActive()
    function tool(key,title,glyph) {
      const btn=button(title,()=>select(mode===key?'read':key))
      btn.dataset.tool=key
      btn.prepend(icon(glyph))
      tools.append(btn)
    }
    if (draftBox) {
      tool('compare','对照','review')
      draftBox.addEventListener('toggle',()=>{
        if (!draftBox.open && mode==='compare') select('read')
      })
    }
    if (canEdit) tool('edit','编辑','edit')
    if (scope) tool('history','批注','comment')
    tools.hidden=!tools.childElementCount

    // One mounted source. Toggling a tool off returns to the same article.
    // The input and receipt controls belong to the work, not to the intent.
    let editingFrom, bookmark
    function select(key) {
      // Capture the location before hiding the article. A draft already has
      // its own selection and may no longer match this version of the source.
      const area=view.body
      if(mode!=='edit'&&textual&&(!bookmark||bookmark.scroll!==area.scrollTop||bookmark.width!==area.clientWidth))
        bookmark=readingPoint()
      if(key==='edit'&&!dirty()){
        const offset=bookmark?.offset??0
        if(offset!==editingFrom)input.setSelectionRange(offset,offset)
        editingFrom=offset
      }
      mode=key
      for (const b of tools.children)
        b.setAttribute('aria-pressed',String(b.dataset.tool===key))
      reader.dataset.mode=key
      reader.classList.toggle('compare',key==='compare')
      reader.hidden=key==='edit'
      if(draftBox) {
        draftBox.hidden=key!=='compare'
        if(key==='compare') draftBox.open=true
      }
      edit.hidden=key!=='edit'
      notes.hidden=key!=='history'
      if (key==='history') history().catch(error)
      if (key==='edit') input.focus()
      else if(bookmark){
        // The same pixel offset can point to a very different paragraph
        // after the paper reflows into one of two columns.
        area.scrollTop+=bookmark.box.getBoundingClientRect().top-area.getBoundingClientRect().top-bookmark.y
        // Retain the original fractional offset across repeated toggles.
        // Quantized scrollTop must not become a new bookmark on each switch.
        bookmark.scroll=area.scrollTop
        bookmark.width=area.clientWidth
      }
    }
    // Preview blocks follow source order. Only measure the boxes needed to
    // locate the viewport edge, even in long notes with thousands of rows.
    function lowerBound(count,before) {
      let low=0, high=count
      while(low<high){
        const mid=Math.floor((low+high)/2)
        if(before(mid))low=mid+1
        else high=mid
      }
      return low
    }
    function readingPoint() {
      const area=view.body
      if(!area.scrollTop)return
      const top=area.getBoundingClientRect().top
      if(note){
        const blocks=area.querySelectorAll('[data-source-offset]')
        const i=lowerBound(blocks.length,n=>blocks[n].getBoundingClientRect().top<=top)
        const previous=blocks[i-1]
        const block=previous?.getBoundingClientRect().bottom>top?previous:blocks[i]
        if(!block)return
        const offset=Number(block.dataset.sourceOffset)
        if(block.tagName==='CODE')return textPoint(block.firstChild,top,offset)
        return {box:block,y:block.getBoundingClientRect().top-top,offset}
      }
      return textPoint(area.querySelector('pre').firstChild,top,0)
    }
    function textPoint(text,top,offset) {
      // Plain text and fenced code use a single text node. Locate its first visible
      // character using the actual line boxes, including wrapped lines.
      if(!text)return
      const range=doc.createRange()
      const index=lowerBound(text.length,i=>{
        range.setStart(text,i)
        range.setEnd(text,i+1)
        return range.getBoundingClientRect().bottom<=top
      })
      if(index===text.length)return
      range.setStart(text,index)
      range.setEnd(text,index+1)
      return {box:range,y:range.getBoundingClientRect().top-top,offset:offset+normalize(text.data.slice(0,index)).length}
    }
    async function history() {
      const token=++revision
      const pid=scope.pid||d.pid
      const entries=await loading(receipts,api.ask('history',{pid,work:scope.work}))
      if(token!==revision)return
      receipts.replaceChildren(el('h3','','批注与回执'))
      if(!entries.length)receipts.append(el('p','quiet','还没有批注。'))
      for(const item of entries.slice().reverse()) {
        const row=el('div','receipt-entry'),state=el('div','line')
        const label=(item.to?.length?'发给 '+item.to.join('、'):'仅记录')+' · '+item.at.replace('T',' ').slice(0,16)
        row.append(el('small','muted',label),el('p','line',item.text))
        if(item.to?.length && !api.readonly) {
          const req={pid,work:scope.work,id:item.id}
          const show=async op=>{
            const result=await api.ask(op,req)
            showDelivery(state,result.deliveries,remind=>show(remind?'remind':'resend'))
          }
          row.append(button('查看回执',()=>show('receipt')),state)
        }
        receipts.append(row)
      }
    }
    // The version saved with a draft is immutable until the user compares
    // a newer revision. Just refreshing the reading pane never rebases edits.
    const input=el('textarea'),local=el('div','edit-local'),disk=el('div','edit-disk')
    const msg=el('span','muted'),controls=el('div','edit-actions')
    const columns=el('div','edit-columns')
    const save=button('保存原稿',saveDraft,'primary')
    let base=d.sha256
    const key='paoe.system.edit.'+JSON.stringify([d.pid,d.name])
    const normalize=text=>text.replace(/\r\n?/g,'\n')
    const dirty=()=>input.value!==normalize(d.text)
    const updateSave=()=>{save.disabled=pending||!disk.hidden||!dirty()}
    function persist() {
      const previous=api.drafts.getItem(key)
      if (dirty()) api.drafts.setItem(key,JSON.stringify({text:input.value,base}))
      else {
        if(previous) api.drafts.removeItem(key)
        base=d.sha256
      }
      updateSave()
      msg.textContent=dirty()?'草稿已保留在此窗口':'与原稿一致'
    }
    // Locate the first difference in a single pass. This is a reading aid,
    // never an attempted merge. The user keeps full control of their draft.
    function showDifference(text) {
      const left=input.value, right=normalize(text)
      const pre=el('pre'), caption=el('strong','','磁盘上的最新原稿')
      const heading=el('div','row')
      heading.append(caption)
      let line=1, start=0
      for(let i=0; i<Math.min(left.length,right.length) && left[i]===right[i]; i++) {
        if(left[i]==='\n') {line++;start=i+1}
      }
      if (left===right) {
        pre.textContent=right
        heading.append(el('small','muted','文字相同'))
      } else {
        const end=right.indexOf('\n',start)
        const mark=el('mark','',right.slice(start,end<0?right.length:end))
        pre.append(right.slice(0,start),mark,end<0?'':right.slice(end))
        const jump=button('首处差异 · 第 '+line+' 行',()=>{
          const last=left.indexOf('\n',start)
          input.setSelectionRange(start,last<0?left.length:last)
          input.focus()
          mark.scrollIntoView({block:'center'})
        })
        heading.append(jump)
      }
      return {heading,pre}
    }
    function compareCurrent(text,hash) {
      const {heading,pre}=showDifference(text)
      disk.hidden=false
      const actions=el('div','row')
      async function resolve(useDisk) {
        if (pending || (useDisk&&!win.confirm('放弃左侧修改，采用右侧原稿？')))return
        const latest=await readCurrent()
        if (!latest) return
        if (latest.sha256!==hash) {
          compareCurrent(latest.text,latest.sha256)
          msg.textContent='原稿又有改动，请重新核对'
          return
        }
        if (useDisk)input.value=latest.text
        base=hash
        disk.hidden=warning.hidden=true
        Object.assign(d,latest)
        persist()
        if (dirty())msg.textContent='已按新版核对，点击保存才会写入'
        await replaceRead()
      }
      actions.append(button('采用右侧原稿',()=>resolve(true)),
        button('已核对，保留左侧修改',()=>resolve(false),'secondary'))
      disk.replaceChildren(heading,pre,actions)
      msg.textContent='两份内容有差异，原稿未覆盖'
      save.disabled=true
      stale()
    }
    if (canEdit) {
      const saved=JSON.parse(api.drafts.getItem(key)||'null')
      input.setAttribute('aria-label','编辑原稿')
      input.spellcheck=false
      input.value=saved?.text??d.text
      base=saved?.base||d.sha256
      input.oninput=()=>{
        try {persist()} catch(e) {error(e)}
      }
      input.onkeydown=e=>{
        if((e.ctrlKey||e.metaKey)&&e.key.toLowerCase()==='s') { e.preventDefault();save.click() }
      }
      local.append(el('strong','','你的草稿'),input)
      disk.hidden=true
      columns.append(local,disk)
      controls.append(msg,save)
      edit.append(columns,controls)
      if (saved)persist()
      else {save.disabled=true;msg.textContent='与原稿一致'}
      if (base!==d.sha256)compareCurrent(d.text,d.sha256)
    }
    async function replaceRead() {
      const tmp=el('article')
      if(note)await render(tmp,d)
      else tmp.append(el('pre','',d.text))
      const y=view.body.scrollTop
      view.body.replaceChildren(...tmp.childNodes)
      editingFrom=bookmark=undefined
      view.body.scrollTop=y
    }
    async function readCurrent() {
      if (pending) return
      const seq=++readSeq
      const next=await api.ask('preview',source)
      if (seq!==readSeq || !view.valid() || pending)return
      if (next.active_collaborators) {
        active.clear()
        for(const who of next.active_collaborators)active.add(who)
        showActive()
      }
      return next
    }
    // Reconnect, back navigation and file events can all arrive after a save.
    // Compare the visible version, without touching either unsubmitted field.
    async function reconcile() {
      if(!textual||!d.pid)return
      let next
      try {next=await readCurrent()}
      catch(e) {stale('原稿暂不可读 · 点击重试');throw e}
      if (!next) return
      if ((next.sha256||next.version)!==(d.sha256||d.version))stale()
      else if (disk.hidden||!canEdit)warning.hidden=true
    }
    async function reload() {
      if(pending)return
      if(!textual){await reopen(mode==='compare');return}
      const next=await readCurrent()
      if (!next)return
      const preserve=canEdit&&dirty()
      Object.assign(d,next)
      warning.hidden=true
      if (canEdit) {
        if (!preserve)input.value=d.text
        if (dirty() && base!==d.sha256)compareCurrent(d.text,d.sha256)
        else {disk.hidden=true;persist()}
      }
      await replaceRead()
    }
    async function saveDraft() {
      if(pending||save.disabled)return
      ++readSeq
      pending=input.readOnly=save.disabled=true
      msg.textContent='正在保存…'
      try {
        const result=await api.save(d,input.value,base)
        base=result.sha256
        Object.assign(d,{text:input.value,sha256:base,version:result.version,mtime_ns:result.mtime_ns})
        disk.hidden=warning.hidden=true
        const saved=JSON.parse(api.drafts.getItem(key)||'null')
        if (saved?.text===input.value)api.drafts.removeItem(key)
        msg.textContent='已保存'
      } catch(e) {
        msg.textContent='未保存，请核对原稿'
        if(e.status===409 && typeof e.detail.current_text==='string') {
          compareCurrent(e.detail.current_text,e.detail.current_sha256)
          return
        }
        throw e
      } finally {
        pending=input.readOnly=false
        updateSave()
        if (changedDuringSave) {
          changedDuringSave=false
          reconcile().catch(error)
        }
      }
      await replaceRead()
    }
    select(compare&&draftBox?'compare':'read')
  }
  if(typeof module==='object')module.exports=review
  else window.Paoe.review=review
})()
