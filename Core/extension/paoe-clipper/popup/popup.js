import {atTime, receiptTitle} from '../client.mjs'

const el = id => document.getElementById(id)
let page

async function ask(action, args = {}) {
  const reply = await chrome.runtime.sendMessage({action, ...args})
  if (reply.error) throw new Error(reply.error)
  return reply.value
}

function showError(message) {
  el('error').hidden = !message
  el('error').textContent = message
}

function configure(open) {
  el('connection').hidden = !open
  el('status').setAttribute('aria-expanded', String(open))
  if (open) el('pair-key').focus()
}

function connected(state) {
  el('status').textContent = state ? '连接设置' : '连接桌面'
  // Pairing belongs to one workspace. Show the familiar project names so the
  // reader can spot the demo immediately, even when both windows are open.
  const projects = state?.projects || []
  el('workspace').hidden = !state
  el('workspace').textContent = projects.length
    ? projects[0].name + (projects.length > 1 ? ' 等 ' + projects.length + ' 个项目' : '')
    : '尚未添加项目'
  el('workspace').title = projects.map(p => p.name).join('、')
  el('status').title = state ? '更换接收摘录的工作区' : '打开桌面连接设置'
  el('send').disabled = !state
  el('project').length = 1
  for (const {id, name} of projects) {
    el('project').add(new Option('关联 ' + name, id))
  }
  labelAction()
  configure(!state)
}

function readPage(clip) {
  page = clip
  el('title').textContent = clip.title
  const url = atTime(clip.input, clip.timestamp_sec)
  const host = new URL(url).hostname.replace(/^(www|m)\./, '')
  el('url').href = url
  el('url').title = url
  el('url').textContent = host === 'xiaohongshu.com' ? '小红书' : host === 'bilibili.com' ? '哔哩哔哩' : host
  const parts = [clip.author]
  if (clip.part) parts.push('第 ' + clip.part + ' 集')
  if (clip.images?.length) parts.push(clip.images.length + ' 张图')
  const quote = clip.selection_text || clip.excerpt
  const tags = clip.tags?.map(tag => '#' + tag).filter(tag => !quote?.includes(tag))
  if (tags?.length) parts.push(tags.join(' '))
  el('byline').textContent = parts.filter(Boolean).join('  ·  ')
  el('byline').hidden = !el('byline').textContent
  if (clip.images && !clip.excerpt) {
    el('missing').textContent = '未读到笔记正文。可等页面加载后再打开。'
    el('missing').hidden = false
  }
  if (clip.timestamp_sec != null) {
    const minutes = Math.floor(clip.timestamp_sec / 60)
    const seconds = String(clip.timestamp_sec % 60).padStart(2, '0')
    el('time').textContent = minutes + ':' + seconds
    el('time').hidden = false
  }
  el('quote').textContent = quote
  el('quote').hidden = !quote
  el('preview').hidden = false
}

function destination(receipt) {
  return '素材\n' + receipt.asset_dir + '\n\nEXM\n' + receipt.exm_file
}

el('status').onclick = () => configure(el('connection').hidden)
function labelAction() {
  const automatic = el('route').checked
  el('project').hidden = automatic
  el('note').placeholder = automatic ? '给瓜皮的一句话（选填）' : '给自己的备注（选填）'
  el('send').textContent = automatic ? '保存并交给瓜皮' : el('project').value ? '归档并关联项目' : '仅归档'
}
el('route').onchange = el('project').onchange = labelAction

el('pairing').onsubmit = async event => {
  event.preventDefault()
  showError('')
  try {
    connected(await ask('pair', {value: el('pair-key').value}))
    el('pair-key').value = ''
    el('forget').hidden = false
  } catch (error) {
    showError(error.message)
  }
}

el('forget').onclick = async () => {
  await ask('forget')
  el('forget').hidden = el('previous').hidden = true
  connected(null)
  showError('')
}

el('editor').onsubmit = async event => {
  event.preventDefault()
  if (el('send').disabled) return
  const clip = {...page, note: el('note').value.trim(), route_to_guapi: el('route').checked}
  if (!clip.route_to_guapi && el('project').value) clip.project_hint = el('project').value
  el('send').disabled = true
  showError('')
  try {
    const sent = await ask('send', {clip})
    el('editor').hidden = true
    el('what').textContent = receiptTitle(sent)
    el('what').classList.toggle('incomplete', sent.requested && !sent.routed)
    el('where').textContent = destination(sent)
    el('receipt').hidden = false
  } catch (error) {
    showError(error.message)
    el('send').disabled = false
  }
}

// Read the page immediately, before checking the desktop. A long pairing
// operation must never move the timestamp or discard the selected passage.
async function start() {
  const capture = ask('capture').then(readPage, error => showError(error.message))
    .finally(() => { el('loading').hidden = true })
  const cmd = (await chrome.commands.getAll()).find(item => item.name === 'send-to-guapi')
  el('shortcut').textContent = cmd.shortcut.replaceAll('+', ' + ') || '在扩展管理中设置快捷键'
  const {last, pair} = await chrome.storage.local.get(['last', 'pair'])
  el('forget').hidden = !pair
  if (last) {
    el('previous').hidden = false
    el('previous').open = !!last.error
    el('previous').querySelector('p').textContent =
      last.error || [receiptTitle(last), last.title, destination(last)].join('\n')
  }
  try {
    connected(await ask('status'))
  } catch (error) {
    connected(null)
    showError(error.message)
  }
  await capture
}
start()
