// Both shells supply the same board capabilities. Only platform-specific
// services live on api.desktop. The canvas never opens a socket or a file.
(function () {
  'use strict'
  // The editable skin folder can supply drawings, never scripts, links,
  // event handlers or remote paint servers. Parse once and clone the shapes.
  function drawing(doc, text) {
    const svg = new doc.defaultView.DOMParser().parseFromString(text,'image/svg+xml').documentElement
    const tags = new Set(['svg','g','path','rect','circle','ellipse','line','polygon','polyline','title','desc'])
    const attrs = new Set('xmlns viewBox class shape-rendering aria-hidden fill stroke stroke-width stroke-linecap stroke-linejoin fill-rule opacity x y x1 y1 x2 y2 width height d rx ry cx cy r points transform transform-origin'.split(' '))
    if (svg.localName!=='svg') throw Error('头像不是有效的 SVG 图像')
    for (const node of [svg,...svg.querySelectorAll('*')]) {
      if (node.namespaceURI!=='http://www.w3.org/2000/svg' || !tags.has(node.localName) ||
          Array.from(node.attributes).some(a=>!attrs.has(a.name) || /url\s*\(|\\/i.test(a.value)))
        throw Error('头像仅支持静态 SVG 图形。复杂图像请导出为 PNG 或 WebP。')
    }
    svg.setAttribute('aria-hidden','true')
    return doc.importNode(svg,true)
  }
  function connect(root, host, modules) {
    const doc = root.ownerDocument
    const layers = doc.createElement('style')
    const tokens = doc.createElement('style')
    root.append(layers, tokens)
    const api = {
      ...host, cat: modules.cat, annotate: modules.opinion, read: modules.read, paths: modules.paths, dock: modules.dock,
      keyboard: modules.keyboard,
      workspace: modules.workspace, review: modules.review, rooms: modules.rooms,
      panels: modules.panels, list: modules.list, icons: modules.icons,
      changeSkin, swatch, skins: [], skin: null,
    }
    // Share a parsed template across cards, member search and CAT messages.
    // Each mounted portrait owns its paw state.
    const portraits = new Map()
    function portrait(number, detail) {
      const key = number + ':' + detail
      if (!portraits.has(key)) portraits.set(key,drawing(doc,modules.pixelCat(number,detail)))
      return portraits.get(key).cloneNode(true)
    }
    const drawings = new Map()
    let request = 0, closed = false
    // Only a local file under the chosen skin is a valid texture. User text
    // and document links never enter a style sheet.
    async function palette(id) {
      const choice = api.skins.find(item => item.id === id)
      if (!choice || !/^[a-z0-9][a-z0-9-]*$/.test(id) || choice.schema !== 'paoe-skin/v1')
        throw Error('无法识别此皮肤')
      const folder = 'skins/' + id + '/'
      const css = await host.asset(folder + 'tokens.css')
      const rules = new doc.defaultView.CSSStyleSheet()
      rules.replaceSync(css)
      const rule = rules.cssRules[0]
      if (rules.cssRules.length !== 1 || rule.selectorText !== ':host' ||
          Array.from(rule.style).some(key => !key.startsWith('--paoe-')) ||
          /url\s*\(|@import|image-set\s*\(/i.test(css))
        throw Error('皮肤仅接受 :host 下的设计变量，图片请在 skin.json 指定')
      return {choice, folder, rule}
    }
    // A sample reuses the actual palette. It never loads images, changes
    // the board, or saves a preference while the menu is being explored.
    async function swatch(id, node) {
      const {rule} = await palette(id)
      for (const key of ['paper','ink','rail','action','positive']) {
        const name = '--paoe-' + key
        node.style.setProperty(name, rule.style.getPropertyValue(name))
      }
    }
    async function changeSkin(id, persist = true) {
      const serial = ++request
      const {choice, folder, rule} = await palette(id)
      const variables = rule.style
      const resolve = file => {
        if (!file) return 'none'
        if (!/^assets\/[a-zA-Z0-9_-]+\.(svg|png|webp|jpe?g)$/.test(file)) throw Error('贴图路径无效')
        return 'url("' + host.texture(folder + file) + '")'
      }
      for (const [key, name] of Object.entries({
        canvasPattern: 'canvas-image', cardTexture: 'card-image', panelTexture: 'panel-image',
        nodeBorder: 'node-border-image', statusIcon: 'status-image',
      })) variables.setProperty('--paoe-' + name, resolve(choice.surfaces?.[key]))
      for (const type of ['agent', 'work']) {
        const width = Number(choice.wires[type + 'Width'])
        if (!(width > 0 && Number.isFinite(width))) throw Error('无效的连线宽度')
        variables.setProperty('--paoe-' + type + '-width', String(width))
      }
      const variants = choice.avatars.variants
      const urls = variants.map(resolve)
      const faces = await Promise.all(variants.map(async (file,i)=>{
        if (!file.endsWith('.svg')) return urls[i]
        const path = folder + file
        if (!drawings.has(path)) drawings.set(path,drawing(doc,await host.asset(path)))
        return drawings.get(path)
      }))
      const roster = !variants.length && choice.avatars.strategy === 'staff-catalog'
      const examples = variants.length ? urls : (choice.avatars.samples || []).map(resolve)
      examples.forEach((url,i)=>variables.setProperty('--paoe-face-'+i,url))
      if (closed || serial !== request) return
      if (persist) await host.rememberSkin(id)
      if (closed || serial !== request) return
      tokens.textContent = rule.cssText
      root.host.dataset.skin = id
      root.host.dataset.tone = choice.mode
      root.host.dataset.card = choice.card || 'plain'
      api.portrait = roster ? portrait : null
      api.skin = choice
      api.faces = faces
      board.skinChanged?.()
    }
    const board = modules.mount(root, api)
    const ready = Promise.all([
      host.asset('styles/layout.css'), host.asset('styles/components.css'), host.skins(),
    ]).then(async ([layout, components, catalog]) => {
      if (closed) return
      layers.textContent = layout + '\n' + components
      api.skins = catalog.skins
      const selected = api.skins.find(s => s.id === catalog.active) || api.skins[0]
      if (!selected) throw Error('未找到可用皮肤')
      await changeSkin(selected.id, false)
    })
    return { board, ready, dispose() {
      closed = true
      board.dispose()
      layers.remove()
      tokens.remove()
    }}
  }
  if (typeof module === 'object') module.exports = connect
  else window.Paoe = { connect }
})()
