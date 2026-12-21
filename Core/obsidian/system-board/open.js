// Open only an address returned by the registered reader. Electron openPath
// resolves with an error string on failure, unlike openExternal.
module.exports=shell=>async function open(doc,whole=false){
  const address=new URL(doc.url)
  if(address.protocol==='https:')return shell.openExternal(doc.url)
  if(address.protocol!=='file:'||!doc.path)throw Error('原件没有可用的本机地址')
  if((address.search||address.hash)&&!whole)throw Error('请复制完整链接，或明确选择仅打开文件')
  const problem=await shell.openPath(doc.path)
  if(problem)throw Error('外开失败 · '+problem)
}
