// Small offline Markdown reader. It builds inert DOM nodes, never HTML from
// a note. reading.js turns data-href into an explicit, project-scoped action.
(function () {
  'use strict'
  function renderMarkdown(text, target, offsets) {
    const doc = target.ownerDocument
    const make = tag => doc.createElement(tag)
    const decode = value => value.replace(/&(lt|gt|amp|quot|apos);/g,
      (_, key) => ({lt:'<', gt:'>', amp:'&', quot:'"', apos:"'"})[key])
    function link(parent, label, href, depth) {
      const value = href.trim()
      // Links stay inert even during parsing. Never fetch content on render.
      if (!value || /[\x00-\x1f\\]/.test(value) || value.startsWith('//') ||
          (/^[a-z][\w+.-]*:/i.test(value) && !/^(https:\/\/|file:\/\/\/|project:|obsidian:\/\/open\?)/i.test(value))) {
        parent.append(label)
        return
      }
      const item = make('a')
      item.dataset.href = value
      inline(item, label, depth+1)
      parent.append(item)
    }
    function inline(parent, value, depth=0) {
      if (depth > 6) { parent.append(value); return }
      const token = /\\[\\\x60*_\[\]~|#]|(\x60+)|\[\[([^\]\n]+)\]\]|\[([^\]\n]*)\]\((<[^>\n]+>|(?:[^()\n]|\([^()\n]*\))+)\)|<(https:\/\/[^<>\s]+)>|\*\*|__|~~|==|\*|_/g
      let pos=0, found
      while ((found=token.exec(value))) {
        const [mark, ticks, wiki, label, address, external] = found
        if (found.index > pos) parent.append(decode(value.slice(pos,found.index)))
        pos = token.lastIndex
        if (mark[0]==='\\') { parent.append(mark.slice(1)); continue }
        if (wiki) {
          const [ref, caption] = wiki.split('|')
          link(parent,caption || ref,ref,depth)
          continue
        }
        if (address) {
          const href = address[0]==='<' ? address.slice(1,-1) : address.replace(/\s+"[^"]*"\s*$/, '')
          link(parent,label || href,href,depth)
          continue
        }
        if (external) { link(parent,external,external,depth); continue }
        const end = value.indexOf(mark,pos)
        if (end<=pos || (!ticks && (/\s/.test(value[pos]||'') ||
              (mark[0]==='_' && /[a-z0-9]/i.test(value[found.index-1]||''))))) {
          parent.append(mark)
          continue
        }
        const item=make(ticks?'code':({'**':'strong','__':'strong','~~':'del','==':'mark'})[mark]||'em')
        const content = value.slice(pos,end)
        if (ticks) item.textContent = content
        else inline(item,content,depth+1)
        parent.append(item)
        pos=token.lastIndex=end+mark.length
      }
      if (pos<value.length) parent.append(decode(value.slice(pos)))
    }

    const fence = /^ {0,3}(\x60{3,}|~{3,})/
    const heading = /^ {0,3}(#{1,6})[ \t]+(.+)$/
    const list = /^(\s*)([-+*]|\d+[.)])\s+(.*)$/
    const quote = /^ {0,3}>\s?/
    const divider = /^ {0,3}(?:-{3,}|\*{3,}|_{3,})\s*$/
    // Only one complete comment on its own line. Stop at the first --> so
    // prose between comments stays visible. Fenced code consumes raw lines.
    const comment = /^ {0,3}<!--(?:(?!-->).)*-->[ \t]*$/
    const cells = line => line.trim().replace(/^\||\|$/g,'').split(/(?<!\\)\|/).map(v=>v.trim())
    function mark(element,index) {
      if(offsets?.[index]!==undefined)element.dataset.sourceOffset=offsets[index]
    }
    function blocks(lines, parent, depth, first=0) {
      if (depth > 10) { parent.append(lines.join('\n')); return }
      const table = i => lines[i].includes('|') && lines[i+1]?.includes('|') &&
        cells(lines[i+1]).every(t=>/^:?-{3,}:?$/.test(t))
      let i=0
      while (i<lines.length) {
        const line = lines[i]
        if (!line.trim() || comment.test(line)) { i++; continue }
        const start=first+i
        const open = line.match(fence), title=line.match(heading), bullet=line.match(list)
        let node
        if (open) {
          const raw=[], code=make('code')
          i++
          while (i<lines.length) {
            const next=lines[i++]
            if (next.trim().startsWith(open[1]) && !next.trim().replaceAll(open[1][0],'')) break
            raw.push(next)
          }
          node=make('pre')
          code.textContent=raw.join('\n')
          if(!depth&&code.firstChild)mark(code,start+1)
          else mark(node,start)
          node.append(code)
        } else if (title) {
          node=make('h'+title[1].length)
          inline(node,title[2].replace(/\s+#+\s*$/,''))
          i++
        } else if (divider.test(line)) {
          node=make('hr')
          i++
        } else if (quote.test(line)) {
          const paragraph=[]
          while (i<lines.length && quote.test(lines[i])) paragraph.push(lines[i++].replace(quote,''))
          node=make('blockquote')
          blocks(paragraph,node,depth+1,start)
        } else if (table(i)) {
          node=make('table')
          const body=make('tbody')
          function addRow(section, index, tag) {
            const tr=make('tr')
            mark(tr,first+index)
            for (const item of cells(lines[index])) {
              const cell=make(tag)
              inline(cell,item)
              tr.append(cell)
            }
            section.append(tr)
          }
          const head=make('thead')
          addRow(head,i,'th')
          i+=2
          while (i<lines.length && lines[i].includes('|') && !comment.test(lines[i])) addRow(body,i++,'td')
          node.append(head,body)
        } else if (bullet) {
          const ordered=/^\d/.test(bullet[2]), indent=bullet[1].length
          node=make(ordered?'ol':'ul')
          if (ordered) node.start=parseInt(bullet[2],10)
          while (i<lines.length) {
            const part=lines[i].match(list)
            if (!part || part[1].length!==indent || /^\d/.test(part[2])!==ordered) break
            const item=make('li')
            mark(item,first+i)
            const task=part[3].match(/^\[([ xX/?])\]\s+/)
            if (task) {
              const input=make('input')
              input.type='checkbox'
              input.checked=task[1].toLowerCase()==='x'
              input.disabled=true
              item.append(input,' ')
              if (task[1]==='/' || task[1]==='?') item.append(task[1]==='/'?'进行中 · ':'等待 · ')
            }
            inline(item,part[3].slice(task?.[0].length||0))
            i++
            const children=[]
            while (i<lines.length && lines[i].trim() && lines[i].search(/\S/)>indent)
              children.push(lines[i++].slice(indent+1))
            if (children.length) blocks(children,item,depth+1,first+i-children.length)
            node.append(item)
          }
        } else {
          node=make('p')
          do {
            if (comment.test(lines[i])) { i++; continue }
            let run=node
            if (node.childNodes.length) {
              node.append(make('br'))
              if (offsets) {
                run=make('span')
                mark(run,first+i)
                node.append(run)
              }
            }
            inline(run,lines[i++])
          } while (i<lines.length && lines[i].trim() && ![heading,fence,list,quote,divider].some(re=>re.test(lines[i])) && !table(i))
        }
        if(offsets&&!node.matches('ul,ol,table,blockquote,pre'))mark(node,start)
        parent.append(node)
      }
    }
    blocks(text.split(/\r?\n/),target,0)
  }
  if (typeof module === 'object') module.exports = renderMarkdown
  else window.Paoe.renderMarkdown = renderMarkdown
})()
