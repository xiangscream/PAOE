// Actual Cordis publication and SessionStore append; pre-step is driven locally
// with the host SDK, without starting a provider, real session or terminal.
import assert from 'node:assert/strict'
import {createRequire} from 'node:module'
import {join} from 'node:path'
import {pathToFileURL} from 'node:url'
import {readFile, writeFile} from 'node:fs/promises'
import {apply} from '../code/paoe/adapters/dsh/index.mjs'
import {PaosCore} from '../code/paoe/adapters/dsh/paos-core.mjs'

const [installation, python, folder] = process.argv.slice(2)
const host=createRequire(join(process.env.DSH_INSTALL_DIR,'package.json'))
const sdk=name=>import(pathToFileURL(host.resolve('@deepseek-ai/'+name)).href)
const {SessionStore}=await sdk('dsh-session')
const {Context}=await sdk('cordis')
const {createUserMessage,markAgentLoopRequest}=await sdk('dsh-llm')
const live=new Context()
await live.plugin(SessionStore)
try {
  const session=live.sessions.create('fixture-dsh-session',{meta:{cwd:folder}})
  const other=live.sessions.create('other-session',{meta:{cwd:folder}})
  const agent={session,status:'running'}
  const signal=new AbortController().signal
  const hooks=new Map(), writes=[]
  const ctx={
    get(name){return this[name]},
    on(name,fn){
      hooks.set(name,fn)
      if(name==='session/event')live.on(name,(s,e)=>{writes.push(fn(s,e))})
    },
    effect(fn){return fn()},
    logger:{warn(...args){throw Error(args.join(' '))}},
    compaction:{},
    llm:{resolveModelInfo:async()=>({context:{contextWindow:32000}})},
    tokenMeter:{measure:()=>({totalTokens:100})},
  }
  const options={installation,python,sessions:{[session.id]:{project:'3997',home:'S841'}}}
  const core=new PaosCore(options)
  const summary=async()=>(await core.cli(['task','activity','--summary','--project','3997'])).members[0]
  await apply(ctx,options)
  hooks.get('agent/created')({agent,source:'resume',signal})
  const message=(kind='user')=>createUserMessage({content:[{type:'text',text:'SYNTHETIC-PRIVATE-INPUT'}],source:{kind}})
  const original=message()
  const event=await hooks.get('agent/pre-step')({agent,messages:[original],turn:1,step:1,signal},
    async()=>({kind:'enter',messages:[original]}))
  assert.equal((await summary()).last_input_at,null)
  const append=async(s,item)=>{
    s.append('user/message',item,{surfaceOp:'append'})
    await Promise.all(writes.splice(0))
  }
  await append(other,message())
  for(const item of event.messages.filter(m=>m.source.kind!=='user'))await append(session,item)
  assert.equal((await summary()).last_input_at,null)
  await append(session,original)
  const initial=await summary()
  assert.ok(initial.last_input_at)
  assert.equal(initial.confirmed_task,null)
  assert.equal(initial.state,'active')
  await append(session,message('retry'))
  await append(session,message('paoe-recovery'))
  assert.equal((await summary()).last_input_at,initial.last_input_at)
  // The fixture supplies only the session marker set by the DSH terminal.
  delete process.env.CODEX_THREAD_ID
  delete process.env.OPENCODE_SESSION_ID
  process.env.DSH_SESSION_ID=session.id
  await core.cli(['task','update','S841','T2','--focus','--plan','previous execution'])
  assert.equal((await summary()).confirmed_task,null)
  const request=markAgentLoopRequest(Object.freeze({sessionId:session.id,
    messages:Object.freeze([...event.messages]),signal,provider:'fixture',model:'fixture'}))
  const stream=hooks.get('llm/stream')(request,async function*(){yield 'verified'})
  assert.deepEqual(await Array.fromAsync(stream),['verified'])
  await core.cli(['task','update','S841','T2','--focus','--plan','current operation'])
  assert.equal((await summary()).confirmed_task,'T2')
  await append(session,message())
  const next=await summary()
  assert.notEqual(next.last_input_at,initial.last_input_at)
  assert.equal(next.confirmed_task,null)
  const stop=join(folder,'STOP')
  await writeFile(stop,'STOP')
  await append(session,message())
  const stopped=await summary()
  assert.equal(stopped.last_input_at,null)
  const rows=(await readFile(join(folder,'Data/runtime/dsh-context/S841/events.jsonl'),'utf8'))
    .trim().split('\n').map(line=>JSON.parse(line)).filter(r=>r.action==='work_input')
  assert.equal(rows.length,2)
  for (const secret of [session.id,original.id,'SYNTHETIC-PRIVATE-INPUT']) assert.ok(!JSON.stringify(rows).includes(secret))
  console.log(JSON.stringify({sdk:'SessionStore',accepted:2,unselected:0,auto:0,stopped:0,focus:'T2',cleared:true}))
} finally {
  await live.fiber.dispose()
}
