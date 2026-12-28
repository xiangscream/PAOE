// Local paths come only from the registered reader. Unlike openExternal,
// openPath resolves with an error string on failure.
module.exports=shell=>async function open(doc,options={}){
  const address=new URL(doc.url)
  const {mode='default',whole=options===true}=options
  const local=address.protocol==='file:'&&doc.path
  if(mode==='folder'&&local)return shell.showItemInFolder(doc.path)
  if(mode==='browser'&&(address.protocol==='https:'||(local&&/\.html?$/i.test(doc.path))))
    return shell.openExternal(doc.url)
  if(mode!=='default')throw Error('此原件不支持该打开方式')
  if(address.protocol==='obsidian:'){
    // Keep encoded paths and focus intact. Never forward other plugin commands.
    if(!/^obsidian:\/\/(?:open|system-board|paoe-lite)(?:\?|$)/i.test(doc.url))throw Error('不支持此链接类型')
    return shell.openExternal(doc.url)
  }
  if(address.protocol==='https:')return shell.openExternal(doc.url)
  if(address.protocol!=='file:'||!doc.path)throw Error('原件没有可用的本机地址')
  if((address.search||address.hash)&&!whole)throw Error('请复制完整链接，或明确选择仅打开文件')
  const problem=await shell.openPath(doc.path)
  if(problem)throw Error('外开失败 · '+problem)
}
