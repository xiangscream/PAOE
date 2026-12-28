// Only the extension worker knows the local address and pairing key.
// A web page supplies plain text. It cannot choose a request target or headers.
export function parsePair(value) {
  const match = /^paoe-clipper:\/\/127\.0\.0\.1:(\d{1,5})\/([A-Za-z0-9_-]+)$/.exec(value.trim())
  if (!match || Number(match[1]) === 0 || Number(match[1]) > 65535) {
    throw new Error('请从桌面「收藏与路由」复制完整配对串。')
  }
  return {port: Number(match[1]), token: match[2]}
}

async function request(pair, path, payload) {
  if (!pair) throw new Error('先在下方连接 PAOE 桌面。')
  const options = {
    cache: 'no-store', credentials: 'omit', redirect: 'error',
    signal: AbortSignal.timeout(8000)
  }
  if (payload) {
    // Chromium sends the extension Origin on POST. A GET from its service worker
    // may omit Origin, so even the project picker uses a read-only POST.
    options.method = 'POST'
    options.headers = {'Content-Type': 'application/json', 'X-PAOE-Extension-Token': pair.token}
    options.body = JSON.stringify(payload)
  }
  let response
  try {
    response = await fetch('http://127.0.0.1:' + pair.port + path, options)
  } catch (error) {
    if (path.endsWith('/add')) {
      throw new Error('还没收到投递回执。请先检查桌面收藏，避免重复投递。')
    }
    if (error.name === 'TimeoutError') throw new Error('等待桌面连接超时，请检查桌面窗口。')
    throw new Error('请打开 PAOE 桌面。若本机端口有变化，请重新配对。')
  }
  if (response.status === 401 || response.status === 403) {
    throw new Error('请在接收摘录的工作区启用「收藏与路由」。若已启用，请从该窗口重新配对。')
  }
  if (response.status === 404) throw new Error('请在 PAOE 桌面启用「收藏与路由」插件。')
  const result = await response.json()
  if (!response.ok || result.ok !== true) {
    const message = result.message || result.error || '桌面未确认这次操作。'
    throw new Error(String(message).replace(/https?:\/\/\S+/g, '当前页'))
  }
  return result
}

export async function connect(pair) {
  const health = await request(pair, '/api/health')
  if (health.readonly) throw new Error('这是只读预览。保存到已有工作区请从 Live 窗口复制配对串。')
  if (!health.initialized) throw new Error('请先在 PAOE 桌面完成首次设置。')
  const state = await request(pair, '/api/plugins/paoe-intake/state', {})
  return {port: pair.port, projects: state.projects}
}

export async function deliver(pair, clip) {
  const result = await request(pair, '/api/plugins/paoe-intake/add', clip)
  const {exm_file, asset_dir, added, excerpt_added, routed} = result
  return {title: clip.title, exm_file, asset_dir, added, excerpt_added,
    requested: clip.route_to_guapi, routed}
}

export function receiptTitle(result) {
  const action = result.added ? '已归档' : result.excerpt_added ? '已补充摘录' : '已在收藏中'
  if (!result.requested) return action
  return action + (result.routed ? ' · 已加入瓜皮线索' : ' · 未加入瓜皮线索')
}

export function atTime(url, seconds) {
  const link = new URL(url)
  // The local archive receives the original article address for reopening.
  // Never display its signed query in the extension, tooltip or last receipt.
  if (/(^|\.)xiaohongshu\.com$/.test(link.hostname)) return link.origin + link.pathname
  if (seconds == null) return url
  const yt = /(^|\.)(youtube\.com|youtu\.be)$/.test(link.hostname)
  link.searchParams.set('t', seconds + (yt ? 's' : ''))
  return link.href
}
