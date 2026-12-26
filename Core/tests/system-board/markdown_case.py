"""Offline UI checks for Markdown in the work reader and intent drafts."""
from pathlib import Path
from playwright.sync_api import expect


def check_markdown(p, reader, root, capture):
    folder = root / '项目 2101/Works'
    work = folder / 'topic.md'
    draft = root / '项目 2102/Works/意图.md'
    work.write_text(
        '# 排版核对\n\n'
        '**粗体段落** 和普通文字。[打开原稿](obsidian://open?vault=Demo%20Project&file=Works%2F%E8%AF%95.md)\n\n'
        '- 第一项 **重点** 与 `inline-code`\n'
        '- 第二项 [跳到笔记](obsidian://paoe-lite?vault=Demo-Lite&focus=S901%2FT1)\n\n'
        '| 列一 | 列二 |\n'
        '| --- | --- |\n'
        '| **值** | `code` |\n\n'
        '> 引用里的 **重点**\n\n'
        '```js\nconst raw = "<script>window.__markdownExecuted=1</script>"\n```\n\n'
        '<script>window.__markdownExecuted=1</script>\n\n'
        '![远程图片](https://example.invalid/remote.png)\n\n'
        '[跳到锚点](topic.md#^mk-anchor)\n\n'
        '^mk-anchor\n\n'
        '锚点后的正文。\n',
        encoding='utf8')
    draft.write_text(
        '# 共同稿\n\n'
        '**当前共识已确认** 与正文。\n\n'
        '- 列表一\n'
        '- 列表二 `inline-code`\n\n'
        '| 字段 | 值 |\n'
        '| --- | --- |\n'
        '| 状态 | **清楚** |\n\n'
        '> 留在原稿里的引用\n\n'
        '<script>window.__draftExecuted=1</script>\n\n'
        '![远程图](https://example.invalid/draft.png)\n\n'
        '## 2026-12-26T10:00:00+08:00 · 核稿\n\n'
        '正文包含 `code` 与 [回链](obsidian://open?vault=Demo%20Project&file=Works%2F%E8%AF%95.md)。\n\n'
        '^mk-draft\n',
        encoding='utf8')
    remote = []
    p.on('request', lambda request: remote.append(request.url) if 'example.invalid' in request.url else None)
    if p.locator('.panel').is_visible():
        p.get_by_text('关闭', exact=True).click()
    p.evaluate('data=>board.update(data)', reader.snapshot())
    card = p.locator('[data-node="work:2101/Works/topic.md"]')
    expect(card).to_have_count(1)
    card.get_by_text('对照', exact=True).click()
    article = p.locator('.reading>article')
    story = p.locator('.reading>details .intent .md-story')
    expect(p.locator('.reading>article.md-preview')).to_be_visible()
    expect(story).to_be_visible()
    expect(article.locator('strong', has_text='粗体段落')).to_be_visible()
    expect(article.locator('ul li')).to_have_count(2)
    expect(article.locator('ul li code', has_text='inline-code')).to_have_count(1)
    expect(article.locator('table th')).to_have_count(2)
    expect(article.locator('table td code', has_text='code')).to_have_count(1)
    expect(article.locator('table td strong', has_text='值')).to_have_count(1)
    expect(article.locator('blockquote')).to_contain_text('重点')
    expect(article.locator('pre code')).to_contain_text('window.__markdownExecuted')
    expect(article.locator('script,img,iframe')).to_have_count(0)
    article_text = article.inner_text()
    assert '**' not in article_text, article_text
    assert '| 列一' not in article_text and '^mk-anchor' not in article_text, article_text
    assert p.evaluate('window.__markdownExecuted') is None

    expect(story.locator('strong', has_text='当前共识')).to_be_visible()
    expect(story.locator('ul li')).to_have_count(2)
    expect(story.locator('ul li code', has_text='inline-code')).to_have_count(1)
    expect(story.locator('table th')).to_have_count(2)
    expect(story.locator('table td strong', has_text='清楚')).to_have_count(1)
    expect(story.locator('blockquote')).to_contain_text('留在原稿里的引用')
    expect(story.locator('script,img,iframe')).to_have_count(0)
    assert p.evaluate('window.__draftExecuted') is None
    expect(story.locator('.turn[data-record]')).to_have_count(1)
    expect(story.locator('.turn code', has_text='code')).to_have_count(1)
    story_text = story.inner_text()
    assert '**' not in story_text, story_text
    assert '| 字段' not in story_text and '^mk-draft' not in story_text, story_text
    assert not remote, remote
    assert article.evaluate('n=>getComputedStyle(n).userSelect') != 'none'
    assert story.evaluate('n=>getComputedStyle(n).userSelect') != 'none'
    capture(p, 'markdown-compare')
    selected = story.locator('strong', has_text='当前共识')
    selected.scroll_into_view_if_needed()
    x,y,end,text = selected.evaluate("""el=>{
      const range=document.createRange(),node=el.firstChild
      range.setStart(node,0);range.setEnd(node,Math.min(4,node.length))
      const r=range.getBoundingClientRect()
      window.copied=''
      document.addEventListener('copy',event=>{
        event.preventDefault();window.copied=window.getSelection().toString()
      },{once:true})
      return [r.left+1,r.top+r.height/2,r.right-1,range.toString()]
    }""")
    p.mouse.move(x,y);p.mouse.down();p.mouse.move(end,y,steps=6);p.mouse.up()
    p.keyboard.press('Control+c')
    assert text in p.evaluate('window.copied'),(text,p.evaluate('window.copied'))
    p.evaluate('window.getSelection().removeAllRanges()')

    before = p.evaluate('window.opened.length')
    article.get_by_text('打开原稿', exact=True).click()
    p.wait_for_timeout(80)
    opened = p.evaluate('window.opened')
    assert len(opened) == before + 1 and opened[-1].startswith('obsidian://open?'), opened
    expect(p.locator('.alert')).to_be_empty()
    article.get_by_text('跳到锚点', exact=True).click()
    anchored = p.locator('.reading>article')
    expect(anchored.locator('[data-block-id="mk-anchor"]')).to_be_in_viewport()
    expect(anchored).not_to_contain_text('未找到原章节')
    expect(anchored).not_to_contain_text('^mk-anchor')
    expect(anchored.locator('table th')).to_have_count(2)
    p.get_by_text('关闭', exact=True).click()
