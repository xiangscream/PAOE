// The server owns item identity, login sessions and filing. This view never
// polls a platform, stores pairing secrets, or treats a suggestion as delivery.
export default function register({registerRailView}){
  const session={check:null,last:null}
  registerRailView({title:'收藏与路由',icon:'archive',
    render:(root,host,selected)=>render(root,host,selected,session)})
}

const platforms={bilibili:'B 站',xiaohongshu:'小红书',youtube:'YouTube',web:'网页',local:'本地视频'}
// Transport errors can contain a local path or a login ticket. Only show
// the collection service's public diagnostics, never the raw exception.
const publicHints=new Set([
  '正在采集，请稍后再试','桌面或命令行正在采集，请等本次完成','正在同步，请等本次完成',
  '小红书专窗未就绪，请稍后再试','小红书专窗被占用，请关闭专用窗口后重试',
  '专用窗口没有响应，请回到原窗口后再检查登录','请先安装 Edge 或 Chrome',
])
const biliHint=/^B 站(?:登录检查|收藏列表|稍后再看|扫码|内容|媒体)：(?:访问受限|请求过多|需要验证|网络连接失败|响应异常|未登录)(?:（(?:HTTP \d{3}|-\d+)）)?$/u
function loginError(body,otherwise){
  return [body?.error,body?.message].find(text=>typeof text==='string'&&
    (publicHints.has(text)||biliHint.test(text)))||otherwise
}
const candidate=item=>item.intake_stage==='candidate'
const imageIssues={protected:'受保护',missing:'文件缺失',unsupported:'格式不支持',unavailable:'暂不可读'}
const date=value=>value?value.slice(0,10).replaceAll('-','.'):''
async function render(root,host,selected,session){
  const {el,button,icon,openDoc,fetchPlugin,readonly}=host
  const page=el('div','overview intake-page'),head=el('div','intake-head')
  const channels=el('section','channels'),feedback=el('p','intake-feedback')
  const list=el('div','asset-list'),query=el('input'),filter=el('select'),count=el('span','muted')
  const post=(route,body)=>fetchPlugin(route,{body})
  const chosen=new Set(),selection=el('div','intake-selection'),summary=el('span','muted')
  const pending=button('只看待选',()=>{
    pending.setAttribute('aria-pressed',String(pending.getAttribute('aria-pressed')!=='true'))
    draw()
  },'secondary')
  const approve=button('读取正文并归档',()=>transfer(),'primary')
  const choices=new Map()
  const selectAll=button('全选当前待选',()=>setSelection(true),'secondary')
  const reset=button('清空选择',()=>setSelection(false))
  summary.setAttribute('role','status')
  pending.setAttribute('aria-pressed','false')
  selection.append(pending)
  if(!readonly)selection.append(selectAll,summary,reset,approve)
  selection.hidden=true
  let data,submitting=false
  root.append(page)
  head.append(el('h1','','我的收藏'))
  if(!readonly)head.append(action('绑定浏览器插件',pair),button('＋ 手动投递',add,'primary'))
  query.type='search'
  query.setAttribute('aria-label','查找收藏')
  query.placeholder='查找收藏'
  query.title='按标题、作者、收藏夹或标签查找'
  query.oninput=filter.onchange=draw
  filter.setAttribute('aria-label','按来源筛选')
  for(const [id,title] of Object.entries({'':'全部来源',...platforms})){
    const opt=el('option','',title)
    opt.value=id
    filter.append(opt)
  }
  const bar=el('div','asset-search')
  bar.append(icon('search'),query,filter,count)
  const imagesNote=el('div','image-notice row muted'),imagesCount=el('span')
  imagesCount.setAttribute('role','status')
  imagesNote.hidden=true
  imagesNote.append(imagesCount,action('重新检查',async()=>{
    await load()
    if(imagesNote.hidden)query.focus({preventScroll:true})
  },'image-recheck'))
  let repairIds=[]
  const repair=action('从小红书补封面',restoreCovers)
  repair.title='从已登录专窗的最近 100 条收藏中，只补当前列表的封面，不读正文、不归档'
  if(!readonly)imagesNote.append(repair)
  feedback.setAttribute('role','status')
  page.append(head,channels,feedback,bar,selection,imagesNote,list)
  head.inert=true
  channels.hidden=readonly
  if(!readonly){
    channels.classList.add('skeleton')
    for(const name of ['B 站','小红书']){
      const channel=el('div','channel')
      channel.append(el('h2','',name),el('span','channel-loading'))
      channels.append(channel)
    }
  }
  // Only a deliberate login can arm one return. Focus and visibility
  // often arrive together, and either may precede the launch response.
  let inconclusive=false,launching=false,waitingForReturn=false,returned=false,accountNote=''
  const doc=root.ownerDocument
  if(!readonly){
    doc.defaultView.addEventListener('focus',onReturn,{signal:host.signal})
    doc.addEventListener('visibilitychange',onReturn,{signal:host.signal})
  }
  function onReturn(){
    if(!waitingForReturn||doc.hidden||host.signal.aborted)return
    if(launching){returned=true;return}
    checkLogin()
  }
  async function openLogin(){
    if(launching||session.check)return
    const account=data.accounts.xiaohongshu
    const known=account.logged_in&&!account.needs_login
    launching=true;waitingForReturn=!known;returned=false;accountNote=''
    showChannels()
    try{
      const opened=await post('login',{platform:'xiaohongshu'})
      if(!opened.launched){
        waitingForReturn=false
        accountNote=loginError(opened,'未打开专窗，请稍后重试。')
      }else if(known){
        accountNote='小红书专窗已打开。'
      }else{
        accountNote='在专用窗口完成登录，返回这里会自动检查一次。'
      }
    }catch(error){
      waitingForReturn=false
      accountNote=loginError(error.detail,'未能打开小红书专窗，请稍后重试。')
    }finally{launching=false}
    if(host.signal.aborted)return
    if(returned&&waitingForReturn&&!doc.hidden)return checkLogin()
    showChannels()
  }
  async function checkLogin(){
    if(launching||session.check||host.signal.aborted)return
    waitingForReturn=false;accountNote=''
    // A pending confirmation belongs to this plugin instance. A newly
    // mounted view can observe the answer without posting a second check.
    session.check=post('xiaohongshu/confirm',{}).then(result=>{
      if(result.confirmed===false)return result
      if(result.logged_in||result.needs_login){
        session.last={logged_in:result.logged_in,needs_login:result.needs_login}
      }
      return result
    },err=>{
      // The desktop returns busy as a 400 with a reason. Preserve the last confirmed state.
      return {message:loginError(err.detail,'暂时无法检查登录，请稍后重试。')}
    })
      .finally(()=>{session.check=null})
    showChannels()
    await showResult(session.check)
  }
  async function showResult(check){
    const result=await check
    if(host.signal.aborted)return
    inconclusive=result.confirmed===false
    if(!inconclusive&&(result.logged_in||result.needs_login))data.accounts.xiaohongshu=session.last
    accountNote=inconclusive?'本次未确认，请在专窗查看「我」或完成安全验证后再检查。':
      result.logged_in?'':result.message||'还未确认登录，请在专用窗口查看。'
    showChannels()
  }
  await load()
  head.inert=false
  if(selected&&!host.signal.aborted)await inspect(selected)

  function action(title,run,cls='secondary'){
    return button(title,async e=>{
      const control=e.currentTarget
      control.disabled=true
      try{await run()}finally{control.disabled=false}
    },cls)
  }
  async function load(){
    const prior=session.last
    const request=fetchPlugin('state')
    data=await (data?request:host.loading(list,request,5))
    if(host.signal.aborted)return
    // An earlier state read cannot overrule a later explicit confirmation.
    if(session.last!==prior)data.accounts.xiaohongshu=session.last
    if(!readonly)showChannels()
    draw()
    if(session.check)await showResult(session.check)
  }
  function showChannels(){
    channels.classList.remove('skeleton')
    channels.replaceChildren()
    for(const platform of ['bilibili','xiaohongshu']){
      const account=data.accounts[platform],b=platform==='bilibili'
      const card=el('div','channel')
      const row=el('div','channel-title')
      // The saved file permits an attempt, not a claim that login is valid.
      // A rejected session must take precedence even if the file remains.
      const expired=account.needs_login
      const ready=!expired&&(account.logged_in||(b&&account.has_saved_login))
      const state=expired?(b?'需要重新登录':'登录未确认'):account.logged_in?(b&&account.user?'已登录 · '+account.user:'已登录'):
        ready?'已登录 · 本机记录':'登录待确认'
      row.append(el('h2','',platforms[platform]))
      const status=el('span',ready?'muted':'account-attention',!b&&inconclusive&&ready?'上次检查已登录':state)
      status.setAttribute('role','status')
      row.append(status)
      const count=account.selected_folders?.length||0
      if(b&&count)row.append(el('span','muted','已选 '+count+' 个收藏夹'))
      card.append(row)
      const actions=el('div','row')
      const sync=action(b?'同步 B 站收藏':'抓取小红书收藏',()=>
        b&&!count?folders(true):transfer(platform))
      sync.title=b?'「吃的」直接归档，其他收藏待选':'读取本人近期收藏，登录或验证时暂停'
      if(b){
        const login=button(ready?'重新扫码':'扫码登录 B 站',signIn,'secondary')
        const choose=action('选择收藏夹',folders)
        if(ready)actions.append(sync,choose,login)
        else actions.append(login,choose,sync)
      }else{
        const login=button(ready?'打开小红书窗口':'打开小红书登录',openLogin,'secondary')
        const check=button(session.check?'检查中…':'检查登录',checkLogin,'secondary')
        if(launching)login.textContent='正在打开…'
        // Never move a new action under a second click on “检查登录”.
        actions.append(login,check)
        if(ready)actions.append(sync)
        actions.inert=launching||!!session.check
      }
      card.append(actions)
      if(!b&&accountNote){
        const hint=el('span','login-note',accountNote)
        hint.setAttribute('role','status')
        card.append(hint)
      }
      channels.append(card)
    }
  }
  function report(result,counts){
    const problem=result.needs_login||result.needs_selection||result.interrupted
    feedback.classList.toggle('attention',!!problem||!!result.warnings?.length)
    const pieces=result.needs_login&&!result.added&&!result.skipped&&!result.promoted?[]:[counts]
    if(result.candidates)pieces.push(result.candidates+' 条待选')
    if(result.pending_ids?.length)pieces.push(result.pending_ids.length+' 条仍待选')
    if(result.already_archived_ids?.length)pieces.push(result.already_archived_ids.length+' 条此前已归档')
    // Keep login advice on its channel so a later confirmation clears it
    // without discarding a partial batch count or unrelated warnings.
    if(result.needs_login&&result.platform==='xiaohongshu')accountNote=result.message
    else if(problem)pieces.push(result.message)
    feedback.textContent=pieces.filter(Boolean).join('　·　')
    if(result.warnings?.length){
      const notes=el('details')
      notes.append(el('summary','',result.warnings.length+' 条提示'))
      for(const w of result.warnings)notes.append(el('span','',w.item_id+' · '+w.message))
      feedback.append(notes)
    }
  }
  // Only change visible checkboxes. Reading the originals requires a separate action.
  function setSelection(checked){
    chosen.clear()
    for(const [id,field] of choices){
      field.checked=checked
      if(checked)chosen.add(id)
    }
    updateSelection()
  }
  function updateSelection(){
    selectAll.disabled=chosen.size===choices.size||submitting
    summary.textContent=chosen.size>100?'已选 '+chosen.size+' 条，单次最多 100 条':chosen.size?'已选 '+chosen.size+' 条':''
    summary.classList.toggle('pending-badge',chosen.size>100)
    reset.hidden=!chosen.size
    approve.disabled=!chosen.size||chosen.size>100||submitting
    approve.textContent=submitting?'正在归档…':'读取正文并归档'
  }
  // Both operations persist per item. A failure on a later page must not
  // hide earlier writes. Reconcile once from local state, never replay POST.
  async function transfer(platform){
    if(submitting)return
    const promoting=!platform
    submitting=true
    head.inert=channels.inert=selection.inert=imagesNote.inert=true
    bar.inert=list.inert=promoting
    const busy=el('span','muted',promoting?'正在归档…':'正在读取'+platforms[platform]+'收藏…')
    feedback.classList.remove('attention')
    feedback.replaceChildren(busy)
    if(promoting)updateSelection()
    try{
      let failure
      try{
        const result=promoting
          ?await post('hydrate',{asset_ids:[...chosen]})
          :await post('sync',{platform})
        if(promoting){
          const remaining=new Set(result.pending_ids)
          for(const id of chosen)if(!remaining.has(id))chosen.delete(id)
        }
        report(result,promoting?'本次归档 '+result.promoted+' 条':
          platforms[platform]+' · 新增 '+result.added+' 条，跳过 '+result.skipped+' 条')
      }catch(e){
        failure=e
        feedback.classList.add('attention')
        feedback.textContent=(promoting?'归档':platforms[platform]+'同步')+'中断 · '+
          (platform==='bilibili'&&!promoting?loginError(e.detail,'请稍后再试。'):e.message)
      }
      if(host.signal.aborted)return
      try{
        await load()
      }catch(e){
        feedback.classList.add('attention')
        feedback.append('　·　本机列表未更新，刷新后再核对。')
        throw e
      }
      if(failure)feedback.append('　·　已重读本机收藏，共 '+data.items.length+' 条')
      feedback.scrollIntoView({block:'nearest'})
    }finally{
      selection.inert=list.inert=bar.inert=channels.inert=head.inert=imagesNote.inert=false
      submitting=false
      updateSelection()
    }
  }
  async function restoreCovers(){
    if(submitting||!repairIds.length)return
    submitting=true
    head.inert=channels.inert=selection.inert=imagesNote.inert=bar.inert=list.inert=true
    feedback.textContent='正在从小红书收藏卡片补封面，不读取正文…'
    try{
      const result=await post('xiaohongshu/covers',{asset_ids:repairIds})
      if(host.signal.aborted)return
      const left=result.requested-result.restored
      const reason=result.message||(left?'最近 100 条收藏中未找到可用封面':'')
      if(result.needs_login)accountNote=reason
      feedback.classList.toggle('attention',!!left)
      feedback.textContent='已补 '+result.restored+' 张封面'+(left?'，还有 '+left+' 张未补齐。'+reason:'')
    }catch(e){
      feedback.classList.add('attention')
      feedback.textContent=loginError(e.detail,'补封面中断，请检查小红书专窗和本机缓存。')
    }finally{
      submitting=false
      head.inert=channels.inert=selection.inert=imagesNote.inert=bar.inert=list.inert=false
      if(!host.signal.aborted)await load()
    }
    if(!host.signal.aborted&&repair.hidden)query.focus({preventScroll:true})
  }
  function draw(){
    if(!data)return
    const term=query.value.trim().toLowerCase()
    selection.hidden=!data.items.some(candidate)
    if(selection.hidden)pending.setAttribute('aria-pressed','false')
    const matches=data.items.filter(item=>(!filter.value||filter.value===item.platform)&&
      [item.title,item.author,item.folder_name,item.url,...item.tags].join(' ').toLowerCase().includes(term))
    const candidates=matches.filter(candidate)
    pending.textContent='只看待选 · '+candidates.length
    const items=pending.getAttribute('aria-pressed')==='true'?candidates:matches
    repairIds=items.filter(item=>item.platform==='xiaohongshu'&&
      ['protected','missing'].includes(item.image_issues?.[item.cover_file]))
      .slice(0,100).map(item=>item.asset_id)
    repair.hidden=!repairIds.length
    choices.clear()
    count.textContent=items.length+' 条'
    list.replaceChildren()
    if(!items.length)list.append(el('p','muted',data.items.length?'没有相符的收藏。':
      readonly?'当前工作区还没有收藏。':'添加一条链接或本地视频路径，之后的摘录会留在同一份笔记里。'))
    for(const item of items){
      const row=el('div','asset-row')
      if(candidate(item)&&!readonly){
        const label=el('label','asset-check')
        const field=el('input')
        field.type='checkbox'
        choices.set(item.asset_id,field)
        field.checked=chosen.has(item.asset_id)
        field.setAttribute('aria-label','选择 '+item.title)
        field.onchange=()=>{
          if(field.checked)chosen.add(item.asset_id)
          else chosen.delete(item.asset_id)
          updateSelection()
        }
        label.append(field)
        row.append(label)
      }
      const main=button('',()=>inspect(item.asset_id),'asset-main')
      const copy=el('div','asset-copy')
      const title=el('strong','',item.title)
      title.title=item.title
      copy.append(title,el('span','muted',byline(item)))
      const uses=candidate(item)?[]:item.suggested_uses.map(u=>u.label)
      const info=el('div','tags')
      if(uses.length){
        const suggestion=el('span','asset-target clip','可能用于 '+uses[0]+(uses.length>1?' +'+(uses.length-1):''))
        suggestion.title=uses.join('、')
        info.append(suggestion)
      }
      info.append(statuses(item))
      main.append(cover(item),copy,info,icon('next'))
      row.append(main)
      list.append(row)
    }
    showImageCount()
    // A filter must never leave hidden rows included in an approval.
    for(const id of chosen)if(!choices.has(id))chosen.delete(id)
    updateSelection()
  }
  function byline(item){
    return [...new Set([platforms[item.platform],item.author,item.folder_name,date(item.collected_at)].filter(Boolean))].join(' · ')
  }
  // A legacy "complete" can mean text and cover only. Never infer video from it.
  function hasVideo(item){
    return item.video_status==='ready'&&item.video_file==='derived/video.mp4'
  }
  function videoLabel(item){
    if(item.platform!=='xiaohongshu'||candidate(item))return ''
    if(hasVideo(item))return '视频已保存'
    return {no_video:'图文帖',forbidden:'无视频访问权限',expired:'视频链接已过期',
      unavailable:'未取得视频'}[item.video_status]||'视频未核实'
  }
  function statuses(item){
    const line=el('div','asset-state')
    if(candidate(item))line.append(el('span','pending-badge','待选'))
    else {
      const text={ready:'已含字幕',text_ready:'已含正文'}[item.transcript_status]
      const read={pending:'待深读',distilled:'已深读'}[item.distill_status]
      if(item.transcript_status==='unverified'){
        const badge=el('span','pending-badge','字幕待核')
        badge.title=item.transcript_reason||''
        line.append(badge)
      }
      for(const tag of [text,videoLabel(item),read])if(tag)line.append(el('span','derived',tag))
      if(!text&&item.body_status==='excerpt')line.append(el('span','derived','仅摘录'))
    }
    if(item.clip_count)line.append(el('span','derived',item.clip_count+' 条摘录'))
    return line
  }
  function showImageCount(){
    const blocked=list.querySelectorAll('.asset-cover[role=img]').length
    imagesNote.hidden=!blocked
    imagesCount.textContent=blocked?blocked+' 张封面暂不可读':''
  }
  function localImage(frame,item,file,description,loading='lazy'){
    // A blocked image is not an empty slot. Only an explicit refresh or a
    // new local listing should try that file again, never a redraw or filter.
    function unavailable(reason){
      const message=(description||'封面')+' · '+imageIssues[reason]
      frame.removeAttribute('aria-hidden')
      frame.setAttribute('role','img')
      frame.setAttribute('aria-label',message)
      frame.title=message
      frame.replaceChildren(icon('imageOff'))
      if(description)frame.append(el('span','muted',message))
    }
    const issue=item.image_issues?.[file]
    if(issue)return unavailable(issue)
    const image=el('img')
    image.alt=description
    image.loading=loading
    image.decoding='async'
    image.onerror=()=>{
      item.image_issues??={}
      item.image_issues[file]='unavailable'
      unavailable('unavailable')
      if(list.contains(frame))showImageCount()
    }
    image.src=item.cover_preview&&file===item.cover_file
      ?'/api/plugins/paoe-intake/cover-preview?'+new URLSearchParams({asset_id:item.asset_id})
      :'/api/plugins/paoe-intake/media?'+new URLSearchParams({asset_id:item.asset_id,file})
    frame.append(image)
  }
  function cover(item,loading='lazy'){
    const frame=el('span','asset-cover')
    frame.setAttribute('aria-hidden','true')
    frame.append(icon(item.platform==='local'?'file':'archive'))
    // Cover art is a private local derivative. Never load a third-party
    // thumbnail or a signed source link just because a row became visible.
    if(item.cover_file)localImage(frame,item,item.cover_file,'',loading)
    return frame
  }
  function trajectory(item){
    const entry=button('学习轨迹 ↗',()=>openDoc({memory:item.exm_ref,title:'学习轨迹 · '+date(item.collected_at)}),'secondary trajectory')
    entry.title='EXM · '+item.exm_ref
    return entry
  }
  function copy(label,value){
    const control=action(label,async()=>{
      await navigator.clipboard.writeText(value)
      control.textContent='已复制 · '+label.replace(/^复制/,'')
    },'')
    control.title=value
    return control
  }
  async function inspect(id){
    const view=await openDoc({title:'收藏原件'})
    const {body,bar}=view
    const result=await host.loading(body,fetchPlugin('item?asset_id='+encodeURIComponent(id)))
    if(!view.valid())return
    const {item,asset_dir,note,derived}=result
    const title=bar.querySelector('strong')
    title.title=title.textContent=item.title
    const jump=url=>openDoc({ref:url})
    const top=el('div','asset-hero'),info=el('div','asset-info'),actions=el('div','row asset-actions')
    info.append(el('strong','',byline(item)),statuses(item))
    top.append(cover(item,'eager'),info)
    if(item.exm_ref)actions.append(trajectory(item))
    const source=item.xsec_url||item.url
    if(/^https:\/\//i.test(source))actions.append(button('浏览器打开',()=>jump(source),'secondary'))
    if(!readonly)actions.append(action('所在文件夹',()=>post('folder',{asset_id:id})))
    if(item.platform==='local')actions.append(copy('复制视频位置',item.original_ref))
    const video=videoLabel(item)
    if(video&&hasVideo(item))actions.append(copy('复制视频位置',asset_dir+'/'+item.video_file))
    else if(video&&item.video_status!=='no_video'&&!readonly){
      const hint=el('span','muted')
      hint.setAttribute('role','status')
      actions.append(action('补采视频',async()=>{
        hint.textContent='正在读取这条收藏…'
        let result
        try{result=await post('refresh-video',{asset_ids:[id]})}
        catch(error){hint.textContent=error.message;return}
        if(host.signal.aborted)return
        await load()
        if(!view.valid())return
        const updated=data.items.find(entry=>entry.asset_id===id)
        if(updated)info.lastChild.replaceWith(statuses(updated))
        if(updated&&hasVideo(updated))return inspect(id)
        hint.textContent=result.message||result.warnings?.[0]?.message||
          (updated?.video_status==='no_video'?'这条笔记是图文帖。':'未取得视频，请检查原帖。')
      }),hint)
    }
    if(readonly)actions.append(copy(candidate(item)?'复制候选位置':'复制母本位置',asset_dir))
    body.replaceChildren(top,actions)
    const issue=item.image_issues?.[item.cover_file]
    if(issue)body.append(el('p','muted','封面'+imageIssues[issue]+'。可在收藏列表重新检查本地文件。'))
    if(item.transcript_status==='unverified')
      body.append(el('p','intake-feedback attention',item.transcript_reason||'字幕与本集尚未核对，请先查看原视频。'))
    const location=el('details','asset-dir')
    location.append(el('summary','',candidate(item)?'候选目录':'母本目录'),el('p','muted path',asset_dir))
    if(candidate(item)){
      body.append(el('p','muted','尚未归档到学习轨迹。'))
      if(item.summary)body.append(el('p','candidate-text',item.summary))
      if(item.tags.length)body.append(el('p','muted',item.tags.join(' · ')))
    }
    if(item.platform==='local')body.append(el('p','path','视频原件　'+item.original_ref))
    if(item.suggested_uses.length){
      const uses=candidate(item)?el('details'):body
      if(uses!==body){
        uses.append(el('summary','','查看可能的用途'))
        body.append(uses)
      }else body.append(el('h3','','可能的用途'))
      for(const use of item.suggested_uses)uses.append(el('p','',use.label+' · '+use.reason))
    }
    body.append(location)
    const images=derived.filter(file=>/^derived\/images\/[^/]+\.(?:png|webp|jpe?g)$/i.test(file))
    if(images.length){
      const album=el('details','attachments'),grid=el('div','asset-gallery')
      album.append(el('summary','','图集 · '+images.length),grid)
      album.ontoggle=()=>{
        if(album.open&&!grid.children.length)images.forEach((file,index)=>{
          const cell=el('div','gallery-cell')
          localImage(cell,item,file,'图 '+(index+1))
          grid.append(cell)
        })
      }
      body.append(album)
    }
    if(derived.length){
      location.firstChild.append('　/　衍生文件 · '+derived.length)
      for(const file of derived)location.append(el('p','path',file))
    }
    if(item.clips.length){
      body.append(el('h3','','摘录与想法'))
      for(const clip of item.clips){
        const block=el('blockquote','saved-clip')
        for(const text of new Set([clip.selection_text,clip.excerpt,clip.note].filter(Boolean)))
          block.append(el('p','',text))
        const sec=clip.timestamp_sec
        const time=sec==null?'打开原文':Math.floor(sec/60)+':'+String(sec%60).padStart(2,'0')
        if(item.platform==='local'&&sec!=null&&clip.url.startsWith('file:')){
          block.append(copy('复制 '+time+' 定位链接',clip.url),el('small','clip-location',clip.url))
        }else if(/^https:\/\//i.test(clip.url))
          block.append(button((clip.part?'P'+clip.part+' · ':'')+time+' ↗',()=>jump(clip.url)))
        body.append(block)
      }
    }
    // Before approval the server projects title, author and summary only.
    // Those already appear above. There is no original note to render yet.
    if(!candidate(item)){
      const document=el('div')
      body.append(document)
      await host.renderMarkdown(note,document)
    }
  }
  function popup(title){
    const dialog=el('dialog','intake-form')
    dialog.setAttribute('aria-label',title)
    const head=el('div','intake-head')
    head.append(el('h2','',title),button('关闭',()=>dialog.close()))
    const content=el('div'),actions=el('div','row'),error=el('p','plugin-fault')
    dialog.append(head,content,error,actions)
    dialog.onclose=()=>dialog.remove()
    page.append(dialog)
    dialog.showModal()
    async function prepare(request,diagnose){
      try{
        const result=await host.loading(content,request,2)
        return dialog.open?result:null
      }catch(e){
        if(dialog.open)error.textContent=diagnose?diagnose(e):e.message
        return null
      }
    }
    return {content,actions,dialog,prepare,confirm(label,run){
      actions.append(action(label,async()=>{
        try{await run()}
        catch(e){
          if(!dialog.open)throw e
          error.textContent=e.message
        }
      },'primary'))
    }}
  }
  function signIn(){
    const {dialog,content}=popup('扫码登录 B 站')
    dialog.classList.add('intake-login')
    const frame=el('div','qr-frame'),status=el('p')
    const retry=button('刷新二维码',start,'secondary')
    status.setAttribute('role','status')
    content.append(frame,status,el('p','muted','确认后，登录状态仅保存在本机。'))
    const open=()=>dialog.open&&!host.signal.aborted
    let current,tick,deadline
    function clear(){
      clearTimeout(tick)
      clearTimeout(deadline)
      current=null
      frame.replaceChildren()
      frame.classList.remove('skeleton')
    }
    function stop(){
      clear()
      host.signal.removeEventListener('abort',stop)
    }
    dialog.addEventListener('close',stop,{once:true})
    host.signal.addEventListener('abort',stop,{once:true})
    function pause(text){
      clear()
      status.textContent=text
      frame.append(retry)
    }
    const expire=()=>pause('二维码已失效，请刷新后再扫。')
    async function start(){
      frame.replaceChildren()
      frame.classList.add('skeleton')
      status.textContent='正在获取二维码…'
      try{
        const {encode}=await import('/desktop/uqr.mjs')
        if(!open())return
        status.textContent='正在连接 B 站…'
        const {url,login_id,expires_in}=await post('bilibili/qr/start',{})
        if(!open())return
        if(!login_id||!url||!(expires_in>0))return expire()
        // The URL is a temporary ticket. Only draw it on this local canvas.
        const {data,size}=encode(url,{ecc:'M',border:4})
        const canvas=el('canvas')
        canvas.setAttribute('role','img')
        canvas.setAttribute('aria-label','B 站登录二维码')
        canvas.width=canvas.height=size*6
        const ctx=canvas.getContext('2d')
        ctx.fillStyle='white'
        ctx.fillRect(0,0,canvas.width,canvas.height)
        ctx.fillStyle='black'
        data.forEach((row,y)=>row.forEach((dark,x)=>{if(dark)ctx.fillRect(x*6,y*6,6,6)}))
        frame.classList.remove('skeleton')
        frame.append(canvas)
        status.textContent='请用哔哩哔哩 App 扫码'
        current=login_id
        deadline=setTimeout(expire,Math.min(expires_in,180)*1000)
        tick=setTimeout(check,2000)
      }catch(e){
        if(open())pause(loginError(e.detail,'二维码获取失败，请检查连接后重试。'))
      }
    }
    async function check(){
      if(!current||!open())return
      const id=current
      let response
      try{
        response=await post('bilibili/qr/poll',{login_id:id})
      }catch(e){
        if(open()&&current===id)pause(loginError(e.detail,'登录状态查询中断，请刷新二维码。'))
        return
      }
      // A late response cannot confirm a replacement code or restart a closed dialog.
      if(!open()||current!==id)return
      if(response.status==='expired')return expire()
      if(response.status==='confirmed'){
        clear()
        dialog.close()
        feedback.classList.remove('attention')
        feedback.textContent='B 站已登录。'
        try{await load()}catch{
          feedback.classList.add('attention')
          feedback.textContent+='列表未更新，请刷新收藏。'
        }
        return
      }
      if(response.status==='scanned')status.textContent='已扫码，请在手机上确认。'
      else if(response.status!=='waiting')return pause('未能确认登录，请刷新二维码。')
      tick=setTimeout(check,2000)
    }
    start()
  }
  async function folders(syncAfter=false){
    const {content,confirm,dialog,prepare}=popup('选择 B 站收藏夹')
    const result=await prepare(fetchPlugin('bilibili/folders'),e=>loginError(e.detail,'无法读取收藏夹，请稍后重试。'))
    if(!result)return
    if(result.needs_login||!result.folders.length){
      content.append(el('p','muted',result.message||'没有可选的收藏夹。'))
      if(result.needs_login){
        // Dismissing the chooser must not leave a stale login label behind it.
        data.accounts.bilibili.needs_login=true
        showChannels()
        content.append(button('扫码登录 B 站',()=>{
          dialog.close()
          signIn()
        },'secondary'))
      }
      return
    }
    const fields=result.folders.map(f=>{
      const row=el('label','check')
      const field=el('input')
      field.type='checkbox'
      field.value=f.id
      field.checked=f.selected
      row.append(field,el('span','',f.title))
      if(f.title==='吃的')row.append(el('small','pending-badge','同步即归档'))
      if(f.media_count!=null)row.append(el('small','muted',f.media_count+' 条'))
      content.append(row)
      return field
    })
    confirm(syncAfter?'保存并同步':'保存选择',async()=>{
      const ids=fields.filter(x=>x.checked).map(x=>x.value)
      if(syncAfter&&!ids.length)throw Error('请先选择收藏夹。')
      await post('config',{bilibili_folders:ids})
      await load()
      const saved=data.accounts.bilibili.selected_folders
      if(saved.length!==ids.length||ids.some(id=>!saved.includes(id)))
        throw Error('未能确认保存的收藏夹，请重新选择。')
      if(!dialog.open)return
      dialog.close()
      if(syncAfter)return transfer('bilibili')
      feedback.classList.remove('attention')
      feedback.textContent=ids.length?'已选择 '+ids.length+' 个收藏夹。':'已取消选择，本次不再同步收藏夹。'
    })
  }
  async function pair(){
    const {content,confirm,dialog,prepare}=popup('绑定浏览器插件')
    const result=await prepare(post('extension-pair',{}))
    if(!result)return
    const token=el('input')
    token.readOnly=true
    token.type='password'
    token.value=result.pairing_uri
    token.setAttribute('aria-label','本机配对串')
    content.append(el('p','','在本机浏览器中打开 PAOE Clipper，粘贴配对串。不要转发给他人。'),token)
    const status=el('p','muted')
    content.append(status)
    confirm('复制配对串',async()=>{
      await navigator.clipboard.writeText(token.value)
      status.textContent='已复制。请在扩展中完成配对。'
    })
    dialog.addEventListener('close',()=>{token.value=''})
  }
  function add(){
    const {content,confirm,dialog}=popup('手动投递')
    function field(title,control=el('input')){
      const label=el('label','field',title)
      label.append(control)
      content.append(label)
      return control
    }
    const input=field('链接或本地视频路径')
    input.required=true
    const title=field('标题（选填）'),note=field('想法或摘录（选填）',el('textarea'))
    const project=field('关联项目',el('select'))
    const item=el('option','','暂不关联')
    item.value=''
    project.append(item)
    for(const p of data.projects){
      const option=el('option','',p.name||p.id)
      option.value=p.id
      project.append(option)
    }
    const row=el('label','check'),route=el('input')
    route.type='checkbox'
    row.append(route,'同时加入建议列表')
    content.append(row)
    confirm('保存到收藏',async()=>{
      if(!input.reportValidity())return
      const result=await post('add',{input:input.value.trim(),title:title.value.trim(),note:note.value.trim(),
        project_hint:project.value,route_to_guapi:route.checked})
      dialog.close()
      const saved=result.added?'已收录。':result.excerpt_added?'已补入原笔记。':'已在收藏中。'
      feedback.classList.toggle('attention',route.checked&&!result.routed)
      feedback.textContent=route.checked&&!result.routed?
        result.route_error||saved+'未加入建议列表。':saved+(result.routed?'已列为建议，待查看。':'')
      filter.value=query.value=''
      await load()
    })
    input.focus()
  }
}
