export function caption(entry){
 const link=entry.blocks.find(b=>b.kind==='link')
 const type=link||entry.blocks.find(b=>b.ref)
 const kind=type?.folder?'目录':type?.ref.split('#')[0].split('.').pop().toUpperCase()||'文字'
 const review=entry.review===true
 return {kind,review,name:entry.label||entry.version||entry.title,desc:entry.blocks.find(b=>b.kind==="text")?.text||link?.text||entry.title}
}
