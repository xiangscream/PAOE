(function(){
// Obsidian renders both the work and its history. The board owns just the
// association with the source project, the requested block and the author.
const heading=/^H[1-6]$/
const date=/^(\d{4}-\d\d-\d\dT\S+|\d+ 月 \d+ 日)/

// A cross-vault preview is read-only. Turn embeds into links before rendering:
// loading an image, opening a project or executing a code block is not a read.
function prepare(source,anchor,offsets){
  const output=[]
  let fence='',quoted=false,next=0
  for(const line of source.split(/\r\n?|\n/)){
    // Textarea offsets use LF even when the original uses CRLF. Synthetic
    // separators and hidden block IDs must not shift the following lines.
    const start=next
    next+=line.length+1
    const marker=line.match(/^ {0,3}(\x60{3,}|~{3,})(.*)$/)
    if(fence||marker){
      if(offsets)offsets[output.length]=start
      if(!fence){
        fence=marker[1]
        output.push(fence)
      }else{
        if(marker&&marker[1].startsWith(fence)&&!marker[2].trim())fence=''
        output.push(line)
      }
      quoted=false
      continue
    }
    // Older notes put the answer on the next line with no blank paragraph.
    // CommonMark would otherwise quote the author's reply as the user's words.
    const quote=/^ {0,3}>/.test(line)
    if(quoted&&!quote&&line.trim())output.push('')
    quoted=quote
    if(/^ {0,3}\^[a-zA-Z0-9-]+[ \t]*$/.test(line)){
      // The native renderer consumes block IDs. Keep only this jump location.
      if(line.trim()===anchor)output.push('',anchorMarker(anchor))
      output.push('')
      continue
    }
    if(offsets)offsets[output.length]=start
    // Leave inline code, autolinks and <paths with spaces> in Markdown intact.
    output.push(line.replace(/(\x60+)[^\x60]*\1|\]\(<[^>\n]+>\)|!\[|<(?=\/?[A-Za-z][\w-]*(?:\s|\/?>))/g,
      token=>token==='!['?'[':token==='<'?'&lt;':token))
  }
  return output.join('\n')
}

function anchorMarker(id){return 'PAOE'+id+'-jump'}

async function read(body,note,scope,{el,button,preview,render},history=false){
  if(note.kind!=='md'){body.append(el('div','line',note.text));return}
  const holder=el('div')
  const offsets=!history&&note.sha256?[]:undefined
  await render(prepare(note.text,note.anchor,offsets),holder,offsets)
  // Let the current project's reader resolve the file, never the System vault.
  for(const link of holder.querySelectorAll('a')){
    const href=link.getAttribute('data-href')||link.getAttribute('href')
    if(!href||!note.pid||link.classList.contains('tag')){
      link.replaceWith(link.textContent)
      continue
    }
    const open=button('',()=>preview(note.pid,href,note.name,scope),'md-link')
    open.title=href
    open.append(...link.childNodes)
    link.replaceWith(open)
  }
  for(const field of holder.querySelectorAll('input'))field.disabled=true
  for(const control of holder.querySelectorAll('.copy-code-button'))control.remove()
  body.classList.add(history?'md-story':'md-preview')
  let target,group=body
  for(let node of [...holder.children]){
    const text=node.textContent.trim()
    if(note.anchor&&text===anchorMarker(note.anchor)){
      target=group.lastElementChild
      if(target)target.dataset.blockId=note.anchor.slice(1)
      continue
    }
    if(heading.test(node.tagName)){
      const level=Number(node.tagName[1])
      const turn=(level===2||level===3)&&date.exec(text)
      if(history&&(level===2||turn)){
        group=el('section','turn')
        if(turn)group.dataset.record=turn[1]
        body.append(group)
      }
      const title=el(history&&level===1?'h2':'h3')
      if(node.dataset.sourceOffset)title.dataset.sourceOffset=node.dataset.sourceOffset
      title.append(...node.childNodes)
      if(history && turn && /^\d{4}-/.test(turn[1]) && title.firstChild?.nodeType===3){
        const raw=turn[1],time=el('time','',raw.slice(0,16).replace('T',' '))
        time.dateTime=time.title=raw
        title.firstChild.textContent=title.firstChild.textContent.replace(raw,'').replace(/^\s*·\s*/,'')
        title.prepend(time)
      }
      node=title
    }else if(node.matches('p,blockquote')){
      node.classList.add('line')
    }else if(node.matches('ol,ul')){
      for(const item of node.children)item.classList.add('line')
    }
    group.append(node)
    if(!target&&note.anchor===text)target=node
  }
  if(note.anchor&&!history){
    if(target)target.scrollIntoView({block:'nearest'})
    else body.prepend(el('p','','未找到原章节 · '+note.anchor))
  }
}
if(typeof module==='object')module.exports=read
else window.Paoe.read=read
})()
