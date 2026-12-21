// No application launches during this test.
const assert=require('node:assert/strict')
const calls=[]
const open=require('../../obsidian/system-board/open.js')({
  openExternal:async uri=>calls.push(['url',uri]),
  openPath:async file=>{calls.push(['file',file]);return file==='bad'?'0x2':''}
})
async function run(){
  const doc={url:'file:///test%20%E6%96%87.html',path:'/test 文.html'}
  await open(doc)
  await open({url:'https://example.org/a?q=1#b'})
  const positioned={...doc,url:doc.url+'?mode=show#part'}
  await assert.rejects(open(positioned),/完整链接/)
  await open(positioned,true)
  assert.deepEqual(calls,[['file',doc.path],['url','https://example.org/a?q=1#b'],['file',doc.path]])
  await assert.rejects(open({...doc,path:'bad'}),/0x2/)
  console.log('PASS local path, full HTTPS, explicit unpositioned open, failure display')
}
run().catch(e=>{console.error(e);process.exitCode=1})
