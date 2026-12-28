// Run with node --test tests/clipper/extension.test.mjs. No network or user profile.
import assert from 'node:assert/strict'
import {readFileSync} from 'node:fs'
import test from 'node:test'
import {runInNewContext} from 'node:vm'
import {atTime, connect, deliver, parsePair, receiptTitle} from '../../Core/extension/paoe-clipper/client.mjs'

const source = name => readFileSync(new URL('../../Core/extension/paoe-clipper/' + name, import.meta.url))
const manifest = JSON.parse(source('manifest.json'))

function extract(href, videos = [], selected = '', description = '') {
  return runInNewContext(source('content/extract.js').toString(), {
    URL, location: new URL(href), window: {getSelection: () => selected},
    document: {
      title: '  户外   拍摄  ',
      querySelector: selector => selector.startsWith('meta') ? {content: description} : selector.endsWith(' p') ? {innerText:'  第一 段  '} : null,
      querySelectorAll: selector => {
        return selector === 'video' ? videos : []
      }
    }
  })
}

test('MV3 reads only on a user gesture, with loopback-only host access', () => {
  assert.equal(manifest.manifest_version, 3)
  assert.deepEqual(manifest.host_permissions, ['http://127.0.0.1/*'])
  assert.deepEqual(manifest.permissions.sort(), ['activeTab','contextMenus','scripting','storage','tabs'])
  assert.equal(manifest.content_scripts, undefined)
  assert.equal(manifest.externally_connectable, undefined)
  assert.equal(manifest.commands['send-to-guapi'].suggested_key.default, 'Alt+Shift+P')
  assert.equal(manifest.commands['send-to-guapi'].suggested_key.windows, 'Alt+Shift+J')
  for (const [size, filename] of Object.entries(manifest.icons)) {
    const png = source(filename)
    assert.deepEqual([png.readUInt32BE(16), png.readUInt32BE(20)], [Number(size), Number(size)])
  }
})

test('retain the quote verbatim, collapse title whitespace and use the first paragraph without a description', () => {
  const result = extract('https://example.org/article', [], ' 我说的原话。\n第二行 ')
  assert.equal(result.selection_text, '我说的原话。\n第二行')
  assert.equal(result.title, '户外 拍摄')
  assert.equal(result.excerpt, '第一 段')
  assert.equal('timestamp_sec' in result, false)
  assert.equal(extract(result.input, [], '', '摘要优先').excerpt, '摘要优先')
})

test('choose the playing video, preserve other query fields, support paused and zero seconds', () => {
  const yt = extract('https://www.youtube.com/watch?v=abc&t=3s#text', [
    {paused: true, currentTime: 4.5}, {paused: false, currentTime: 82.9}
  ])
  assert.equal(yt.timestamp_sec, 82)
  assert.equal(atTime(yt.input, yt.timestamp_sec), 'https://www.youtube.com/watch?v=abc&t=82s#text')
  const bili = extract('https://www.bilibili.com/video/BVabc?p=2', [{paused:true, currentTime: 57.2}])
  assert.equal(atTime(bili.input, bili.timestamp_sec), 'https://www.bilibili.com/video/BVabc?p=2&t=57')
  assert.equal(atTime('https://youtu.be/a', 0), 'https://youtu.be/a?t=0s')
  assert.equal('timestamp_sec' in extract('https://notyoutube.com/x', [{currentTime:3}]), false)
})

test('only a local PAOE pairing string can supply the destination', () => {
  const prefix = 'paoe-clipper://'
  assert.deepEqual(parsePair(' ' + prefix + '127.0.0.1:18421/a-b_C9 '), {port:18421, token:'a-b_C9'})
  for (const tail of ['example.com:80/x', '127.0.0.1:0/abc', '127.0.0.1:70000/x',
    '127.0.0.1:80/', '127.0.0.1:80/key#data', '127.0.0.1:80/key/another']) {
    assert.throws(() => parsePair(prefix + tail))
  }
})

test('the note retains its original address for the desktop only', () => {
  const link = 'https://www.xiaohongshu.com/discovery/item/abcdef123456'
  assert.equal(atTime(link + '?xsec_token=placeholder&source=home'), link)
  assert.equal(atTime('https://example.org/a?p=2'), 'https://example.org/a?p=2')
})

test('pair by reading projects, transmit exactly one user-selected route, never send the key to health', async t => {
  const requests = []
  t.mock.method(globalThis, 'fetch', async (url, options) => {
    requests.push({url, options})
    return Response.json({ok: true, initialized:true, projects:[{id:'1',name:'一号'}], added:1, routed:false, asset_dir:'Assets', exm_file:'EXM'})
  })
  const pair = {port:18421, token:'dummy'}
  const {projects} = await connect(pair)
  assert.equal(projects[0].name, '一号')
  const clip = {input:'https://example.org', title:'片头', route_to_guapi:false, project_hint:'1'}
  const receipt = await deliver(pair, clip)
  assert.equal(receiptTitle(receipt), '已归档')
  assert.equal(receiptTitle({...receipt, requested:true}), '已归档 · 未加入瓜皮线索')
  assert.equal(receiptTitle({...receipt, requested:true, routed:true}), '已归档 · 已加入瓜皮线索')
  assert.deepEqual(requests.map(r => new URL(r.url).pathname), [
    '/api/health','/api/plugins/paoe-intake/state','/api/plugins/paoe-intake/add'
  ])
  assert.equal(requests[0].options.headers, undefined)
  for (const {options, url} of requests.slice(1)) {
    assert.equal(new URL(url).origin, 'http://127.0.0.1:18421')
    assert.equal(options.method,'POST')
    assert.equal(options.credentials,'omit')
    assert.equal(options.redirect,'error')
    assert.equal(options.headers['X-PAOE-Extension-Token'], 'dummy')
  }
  assert.deepEqual(JSON.parse(requests[2].options.body), clip)
})

test('an unpaired, disabled or unavailable desktop cannot yield an optimistic delivery receipt or a retry', async t => {
  const network = t.mock.method(globalThis, 'fetch', async () => Response.json({ok:false},{status:404}))
  await assert.rejects(deliver(null, {}), /连接/)
  assert.equal(network.mock.callCount(), 0)
  const pair = {port: 18421, token:'dummy'}
  await assert.rejects(deliver(pair, {}), /启用/)
  network.mock.mockImplementation(async () => Response.json({ok:false}, {status:403}))
  await assert.rejects(deliver(pair, {}), /配对/)
  network.mock.mockImplementation(async () => { throw new DOMException('', 'TimeoutError') })
  await assert.rejects(deliver(pair, {}), /先检查桌面收藏/)
  assert.equal(network.mock.callCount(), 3)
})

test('a read-only or unconfigured host never sees the pairing key', async t => {
  let readonly = true
  const probe = t.mock.method(globalThis, 'fetch', async (url, options) => {
    assert.equal(options.headers, undefined)
    assert.equal(new URL(url).pathname, '/api/health')
    return Response.json({ok:true, readonly, initialized:false})
  })
  const pair = {port:18421, token:'example'}
  await assert.rejects(connect(pair), /只读预览/)
  readonly = false
  await assert.rejects(connect(pair), /首次设置/)
  assert.equal(probe.mock.callCount(),2)
})

test('shortcut and menu each take one snapshot. Nothing is collected on registration', async t => {
  const events = {}
  const on = name => ({addListener(listener) { events[name] = listener }})
  const requests = []
  const state = {pair: {port:18421, token:'dummy'}}
  const snapshots = []
  const badges = []
  globalThis.chrome = {
    commands: {onCommand: on('key')},
    contextMenus: {onClicked: on('menu')},
    runtime: {onInstalled: on('installed'), onMessage: on('popup')},
    scripting: {async executeScript({target, files}) {
      snapshots.push([target.tabId, files[0]])
      return [{result:extract('https://example.org/source', [], '第一页')}]
    }},
    storage: {local: {get: async key => ({[key]:state[key]}), set: async v => Object.assign(state,v)}},
    action: {async setTitle(){}, async setBadgeBackgroundColor(){}, async setBadgeText({text}) {badges.push(text)}}
  }
  t.after(() => { delete globalThis.chrome })
  t.mock.timers.enable({apis:['setTimeout']})
  t.mock.method(globalThis, 'fetch', async (url, options) => {
    requests.push(JSON.parse(options.body))
    return Response.json({ok:true,added:1,routed:true})
  })
  await import('../../Core/extension/paoe-clipper/worker.js')
  const tab = {id:18,url:'https://example.org/source'}
  assert.deepEqual(snapshots, [])
  await events.key('send-to-guapi', tab)
  await events.menu({menuItemId:'send-to-guapi', selectionText:'选区原文'}, tab)
  assert.deepEqual(snapshots, [[18,'content/extract.js'], [18,'content/extract.js']])
  assert.deepEqual(requests.map(c=>[c.selection_text,c.route_to_guapi]), [['第一页',true],['选区原文',true]])
  assert.equal(state.last.routed, true)
  await events.key('send-to-guapi',{id:19,url:'chrome://extensions/'})
  assert.deepEqual(badges, ['✓','✓','!'])
  assert.equal(snapshots.length,2)
  assert.equal(requests.length,2)
  assert.match(state.last.error,/普通网页/)
  chrome.scripting.executeScript = async () => {
    throw new Error('Cannot access contents of url "https://www.xiaohongshu.com/explore/a?xsec_token=sample-only"')
  }
  await events.key('send-to-guapi',tab)
  assert.match(state.last.error, /不允许摘录/)
  assert.doesNotMatch(JSON.stringify(state.last), /xsec_token|sample-only/)
})
