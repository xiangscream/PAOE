// Run once after a click, shortcut or context-menu action. Only read the open
// article/player. Never read the browser's account, cookies or saved history.
(() => {
  const compact = text => (text || '').replace(/\s+/g, ' ').trim()
  const text = node => node?.innerText?.trim() || ''
  const limit = value => Array.from(value).slice(0, 4000).join('')
  const tags = (root, selector) => [...new Set([...root.querySelectorAll(selector)]
    .map(node => compact(text(node)).replace(/^#\s*/, '')).filter(Boolean))]
  const url = new URL(location.href)
  const clip = {
    input: url.href, title: compact(document.title) || url.hostname,
    selection_text: document.activeElement?.matches('input,textarea,[contenteditable]') ?
      '' : window.getSelection()?.toString().trim() || ''
  }

  // A favorite can open in the profile route. The profile itself has no
  // second identifier and should still behave like an ordinary web page.
  const notePath = /^\/(?:explore|discovery\/item|user\/profile\/[\w-]+)\/[\w-]{6,64}\/?$/
  if (/(^|\.)xiaohongshu\.com$/.test(url.hostname) && notePath.test(url.pathname)) {
    // A detail view can sit above a feed of unrelated posts. The surrounding
    // feed, comments and author avatar are not part of this note.
    const shown = node => node.getClientRects().length && getComputedStyle(node).visibility !== 'hidden'
    const modal = [...document.querySelectorAll('.note-detail-mask')].find(shown)
    const detail = [...(modal || document).querySelectorAll('#noteContainer, .note-container')].find(shown) || modal
    const note = detail || document
    const content = note.querySelector('.note-content') || note
    const desc = [...content.querySelectorAll('#detail-desc, .note-text, .note-content .desc')]
      .find(node => shown(node) && !node.closest('.comments, .comment-item'))
    clip.title = compact(text(note.querySelector('#detail-title, .note-content .title'))) || clip.title
    clip.author = compact(text(note.querySelector('.author-wrapper .username, .author-container .username, .author .username')))
    clip.excerpt = limit(text(desc))
    clip.tags = tags(content, ':is(#hash-tag, #detail-desc a.tag, .note-text a.tag, .tag-list .tag):not(.comments *, .comment-item *)')
    const images = new Set()
    const gallery = detail ? '.swiper-slide img, .note-slider img, .media-container img, .note-images img' : '.note-slider img'
    for (const img of note.querySelectorAll(gallery)) {
      // Looping galleries put the last slide's clone before the first page.
      // Removing duplicate URLs alone would give the images the wrong order.
      if (img.closest('.swiper-slide-duplicate, .comments, .comment-item')) continue
      // Lazy slides often display a placeholder until the user swipes. Save
      // one public image URL per slide without causing a request or a swipe.
      for (const src of [img.currentSrc, img.getAttribute('src'), img.getAttribute('data-src')]) {
        if (!src || !URL.canParse(src, url)) continue
        const image = new URL(src, url)
        if (image.protocol !== 'https:' || !/(^|\.)xhscdn\.com$/.test(image.hostname)) continue
        if (image.username || image.password || image.port || image.searchParams.has('xsec_token')) continue
        images.add(image.href)
        break
      }
      if (images.size === 64) break
    }
    clip.images = [...images]
    return clip
  }

  const bili = /(^|\.)bilibili\.com$/.test(url.hostname) && url.pathname.startsWith('/video/')
  if (bili) {
    clip.title = compact(text(document.querySelector('h1.video-title, #viewbox_report h1, .video-title'))) || clip.title
    clip.author = compact(text(document.querySelector('.up-info-container .up-name, #v_upinfo .up-name, .up-name')))
    clip.excerpt = limit(text(document.querySelector('.basic-desc-info, .desc-info-text')))
    clip.tags = tags(document, '.tag-panel .tag-link, .video-tag-container .tag-link, #v_tag .tag-link, .tag .tag-link, a.tag-link')
    const part = url.searchParams.get('p')
    if (/^[1-9][0-9]{0,4}$/.test(part)) clip.part = Number(part)
  } else {
    const description = document.querySelector('meta[name="description" i]')?.content
    const first = document.querySelector('article p, main p') || document.querySelector('p')
    clip.excerpt = compact(description || text(first)).slice(0, 400)
  }

  if (/(^|\.)(youtube\.com|youtu\.be|bilibili\.com|b23\.tv)$/.test(url.hostname)) {
    // Prefer the main player's paused frame over a playing recommendation.
    const player = document.querySelector('#bilibili-player, .bpx-player-video-wrap, #movie_player') || document
    const videos = [...player.querySelectorAll('video')]
    const video = videos.find(v => !v.paused && !v.ended) || videos.find(v => v.currentTime > 0) || videos[0]
    if (video && Number.isFinite(video.currentTime)) clip.timestamp_sec = Math.floor(video.currentTime)
  }
  return clip
})()
