// Read exact section metadata, never names in the narrative or code examples.
export function chapter(text,locator){
 const records=[]
 let rows=[],active=false,fence=''
 for(const line of text.split(/\r?\n/)){
  const trimmed=line.trim()
  if(fence){
   if(trimmed.startsWith(fence)&&!trimmed.split(fence[0]).join(''))fence=''
  }else{
   fence=trimmed.match(/^(?:\x60{3,}|~{3,})/)?.[0]||''
   if(/^#{1,2}\s/.test(trimmed)){
    if(active)records.push(rows.join('\n').trim())
    active=false
    rows=[]
    if(/^##\s/.test(trimmed))rows.push(trimmed)
    continue
   }
   if(!rows.length)continue
   if(/^\*\*主线\*\*\s+/.test(trimmed)){
    active=trimmed.replace(/^\*\*主线\*\*\s+/,'')===locator
    continue
   }
  }
  if(rows.length)rows.push(line)
 }
 if(active)records.push(rows.join('\n').trim())
 return records.join('\n\n')
}