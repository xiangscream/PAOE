import {parsePair, connect, deliver, receiptTitle} from './client.mjs'

chrome.runtime.onInstalled.addListener(async () => {
  await chrome.storage.local.setAccessLevel({accessLevel: 'TRUSTED_CONTEXTS'})
  await chrome.contextMenus.removeAll()
  chrome.contextMenus.create({
    id: 'send-to-guapi', title: '投递给 PAOE 瓜皮', contexts: ['selection', 'page', 'video'],
    documentUrlPatterns: ['https://*/*', 'http://*/*']
  })
})

// Capture on an explicit gesture only. The popup keeps the exact text and
// playback position the user saw, even if playback continues while they type.
async function capture(tab, selection) {
  if (!tab?.id || !/^https?:/.test(tab.url)) throw new Error('请在普通网页中使用摘录。')
  let frames
  try {
    frames = await chrome.scripting.executeScript({
      target: {tabId: tab.id}, files: ['content/extract.js']
    })
  } catch (error) {
    // Chromium may include the signed address in the permission error.
    // The badge and last action must not keep a copy of that link.
    if (/Cannot access|permission|not allowed/i.test(error.message)) {
      throw new Error('当前页不允许摘录。请在普通网页中点扩展图标。')
    }
    throw new Error(error.message.replace(/https?:\/\/\S+/g, '当前页'))
  }
  const clip = frames[0]?.result
  if (!clip) throw new Error('页面已变化，请重新点扩展图标。')
  if (selection) clip.selection_text = selection
  return clip
}

async function badge(text, title) {
  await chrome.action.setTitle({title})
  await chrome.action.setBadgeBackgroundColor({color: text === '✓' ? '#14704b' : '#b73523'})
  await chrome.action.setBadgeText({text})
  if (text === '✓') {
    setTimeout(async () => {
      if (await chrome.action.getBadgeText({}) === text) await chrome.action.setBadgeText({text: ''})
    }, 2500)
  }
}

async function send(clip) {
  const {pair} = await chrome.storage.local.get('pair')
  const receipt = await deliver(pair, clip)
  await chrome.storage.local.set({last: receipt})
  await badge('✓', receiptTitle(receipt))
  return receipt
}

// Both direct actions intentionally mean "send now". The toolbar popup is
// the alternative for editing a note, naming a project or just archiving.
async function direct(tab, selection) {
  try {
    const clip = await capture(tab, selection)
    await send({...clip, note: '', route_to_guapi: true})
  } catch (error) {
    await chrome.storage.local.set({last: {error: error.message}})
    await badge('!', error.message)
  }
}

chrome.commands.onCommand.addListener((command, tab) => {
  if (command === 'send-to-guapi') return direct(tab)
})
chrome.contextMenus.onClicked.addListener((info, tab) => {
  if (info.menuItemId === 'send-to-guapi') return direct(tab, info.selectionText)
})

async function respond(message) {
  switch (message.action) {
    case 'capture': {
      const [tab] = await chrome.tabs.query({active: true, lastFocusedWindow: true})
      return capture(tab)
    }
    case 'status': {
      const {pair} = await chrome.storage.local.get('pair')
      return pair ? connect(pair) : null
    }
    case 'pair': {
      const pair = parsePair(message.value)
      const state = await connect(pair)
      await chrome.storage.local.set({pair})
      await chrome.action.setBadgeText({text: ''})
      await chrome.action.setTitle({title: '摘录到 PAOE'})
      return state
    }
    case 'forget':
      await chrome.storage.local.remove(['pair', 'last'])
      return null
    case 'send': return send(message.clip)
    default: throw new Error('未知的摘录动作。')
  }
}

chrome.runtime.onMessage.addListener((message, sender, reply) => {
  respond(message).then(value => reply({value}), error => reply({error: error.message}))
  return true
})
