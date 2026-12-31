import test from 'node:test'
import assert from 'node:assert/strict'
import { validateContact } from '../code/paoe/adapters/opencode/index.mjs'

const target = { project: '3004', home: 'S042' }
const base = { configured: true, runtime: 'opencode', native_session_id: 'ses_ok' }

test('only admitted native prompts for the selected seat record activity', async t => {
  const {default: plugin} = await import('../code/paoe/adapters/opencode/index.mjs')
  const {PaosCore} = await import('../code/paoe/adapters/dsh/paos-core.mjs')
  const calls=[]
  t.mock.method(PaosCore.prototype,'input',async (who,sid,runtime,id)=>calls.push([who.home,sid,runtime,id]))
  const type='session.inbox.enqueued'
  let finish
  const done=new Promise(resolve=>{finish=resolve})
  const dispose=await plugin.setup({
    options:{installation:process.cwd(),sessions:{ses_test:{project:'3002',home:'S901'}}},
    storage:{get:async k=>k.endsWith(':automatic')?{id:'automatic'}:null},
    session:{hook:async()=>({dispose(){}})},
    event:{async *subscribe({types}){
      assert.ok(types.includes(type))
      for(const [sessionID,inboxID,kind] of [
        ['ses_other','other','user'],['ses_test','automatic','user'],['ses_test','tool','shell'],
        ['ses_test','compact','compaction'],['ses_test','first','user'],['ses_test','second','user'],
      ])yield {type,data:{sessionID,inboxID,item:{type:kind}}}
      finish()
    }},
  })
  await done
  await new Promise(resolve=>setImmediate(resolve))
  dispose()
  assert.deepEqual(calls,[['S901','ses_test','opencode','first'],['S901','ses_test','opencode','second']])
})

test('normal OpenCode Contact accepts a nullable STOP path when not stopped', () => {
  const row = validateContact({ ...base, stop_present: false, stop_file: null }, target, 'ses_ok')
  assert.equal(row.stop_file, null)
  assert.equal(validateContact({ ...base, stop_present: false, stop_file: '' }, target, 'ses_ok').stop_file, null)
})

test('a registered STOP path is preserved', () => {
  const row = validateContact({ ...base, stop_present: false, stop_file: '/tmp/STOP' }, target, 'ses_ok')
  assert.equal(row.stop_file, '/tmp/STOP')
})

test('stopped without a locator and uncertain values are rejected', () => {
  assert.throws(() => validateContact({ ...base, stop_present: true, stop_file: null }, target, 'ses_ok'))
  assert.throws(() => validateContact({ ...base, stop_present: 'yes', stop_file: null }, target, 'ses_ok'))
  assert.throws(() => validateContact({ ...base, stop_present: false, stop_file: 7 }, target, 'ses_ok'))
})

test('wrong session and runtime are rejected', () => {
  assert.throws(() => validateContact({ ...base, native_session_id: 'ses_other', stop_present: false }, target, 'ses_ok'))
  assert.throws(() => validateContact({ ...base, runtime: 'dsh', stop_present: false }, target, 'ses_ok'))
})

test('native execution pairs survive fast endings, interruption and model failure without CAT', async () => {
  const { executionPresence } = await import('../code/paoe/adapters/opencode/index.mjs')
  const calls = []
  const core = { presence: async (...args) => { calls.push(args) } }
  const state = { target }
  for (const outcome of ['succeeded', 'interrupted', 'failed']) {
    executionPresence(core, state, 'ses_ok', 'session.execution.started')
    executionPresence(core, state, 'ses_ok', 'session.compaction.ended')
    executionPresence(core, state, 'ses_ok', 'session.execution.' + outcome)
  }
  await executionPresence(core, state, 'ses_ok', 'session.execution.succeeded')
  assert.equal(calls.length, 6)
  assert.equal(new Set(calls.map(args => args[3])).size, 3)
  for (let i = 0; i < calls.length; i += 2) {
    assert.equal(calls[i][2], 'active')
    assert.deepEqual(calls[i + 1].slice(0,5), [target, 'ses_ok', i === 0 ? 'sleeping' : 'ended_error', calls[i][3], 'opencode'])
  }
})

test('a fresh OpenCode input polls Mint independently of the cached frame, tools do not', async t => {
  const { default: plugin } = await import('../code/paoe/adapters/opencode/index.mjs')
  const { PaosCore } = await import('../code/paoe/adapters/dsh/paos-core.mjs')
  const { mkdtemp, rm, readFile } = await import('node:fs/promises')
  const { tmpdir } = await import('node:os')
  const { join } = await import('node:path')
  const data = await mkdtemp(join(tmpdir(),'paoe-oc-original-'))
  t.after(() => rm(data,{recursive:true,force:true}))
  const hooks = new Map(), calls = []
  const ctx = {
    options: { installation: join(data,'installation.json'), sessions: { ses_ok: target } },
    storage: { get: async () => null },
    session: { hook: async (type,fn) => { hooks.set(type,fn); return { dispose() {} } } },
    event: { async *subscribe() {} },
  }
  t.mock.method(PaosCore.prototype, 'descriptor', async () => ({data_root:data}))
  t.mock.method(PaosCore.prototype, 'currentVersion', async () => 'same')
  let count=0, stopped=false
  t.mock.method(PaosCore.prototype, 'cli', async args => {
    calls.push(args)
    if (args[0] === 'wake') return {...base, stop_file: join(data,'STOP'), stop_present:stopped}
    if (args[0] === 'context') return {schema:'paoe-context/v1',home_id:target.home,task_id:'T1',
      documents:[{kind:'current',path:'TODO.md',body:'same TODO',version:'same'}]}
    assert.deepEqual(args.slice(0,7), ['mint','shared-turn',target.home,'--runtime','opencode','--session','ses_ok'])
    if (args.includes('--shown')) return {ok:true}
    count++
    return {home:target.home,text:'MARKER_'+count,points:[['T1','previous','to'+count]]}
  })
  t.mock.method(PaosCore.prototype,'stopped',async () => stopped)
  const dispose = await plugin.setup(ctx)
  t.after(dispose)
  const check = async (id,system=[]) => {
    await hooks.get('context')({sessionID:'ses_ok',system,messages:[{role:'user',id}]})
    return system[0]?.text
  }
  assert.match(await check('first'), /MARKER_1/)
  assert.doesNotMatch(await check('first'), /MARKER_/)
  assert.equal(count,1)
  assert.match(await check('second'), /MARKER_2/)
  assert.equal(calls.filter(a=>a[0]==='context').length,1)
  assert.equal(calls.filter(a=>a.includes('--shown')).length,2)
  await assert.rejects(check('third',{push(){},includes(){return false}}),/missing/)
  assert.equal(calls.filter(a=>a.includes('--shown')).length,2)
  assert.match(await check('third'), /MARKER_4/)
  stopped=true
  assert.equal(await check('fourth'), undefined)
  assert.equal(count,4)
  const log=await readFile(join(data,'runtime/opencode-context',target.home,'events.jsonl'),'utf8')
  assert.doesNotMatch(log,/MARKER_/)
})

test('adapter children inherit only the current host identity', async t => {
  const {childEnvironment} = await import('../code/paoe/adapters/dsh/paos-core.mjs')
  const env = {CODEX_THREAD_ID:'parent',CODEX_APP_TOOLS_PIPE_PATH:'pipe',DSH_SESSION_ID:'ds',OPENCODE_SESSION_ID:'oc'}
  const prior = process.env
  process.env = {...prior,...env}
  try {
    for (const host of ['opencode','dsh']) {
      const child=childEnvironment(host)
      assert.equal(child.CODEX_THREAD_ID,undefined)
      assert.equal(child.CODEX_APP_TOOLS_PIPE_PATH,undefined)
      assert.equal(child.OPENCODE_SESSION_ID,host==='opencode'?'oc':undefined)
      assert.equal(child.DSH_SESSION_ID,host==='dsh'?'ds':undefined)
    }
    assert.equal(process.env.CODEX_THREAD_ID,'parent')
  } finally { process.env=prior }
})

test('presence timeout releases the queue and invalid protocol is not retried', async t => {
  const {executionPresence}=await import('../code/paoe/adapters/opencode/index.mjs')
  const errors=[]
  t.mock.method(console,'error',(...args)=>errors.push(args.at(-1)))
  const realTimer=globalThis.setTimeout
  t.mock.method(globalThis,'setTimeout',(cb,ms)=>realTimer(cb,ms===8000?10:ms))
  const state={target}
  const calls=[]
  const core={presence:async (_,sid,edge,key,host,signal)=>{
    calls.push(edge)
    if(edge==='active') await new Promise(()=>{}) // even a hung adapter cannot stall the next edge
    else throw new SyntaxError('not JSON')
  }}
  executionPresence(core,state,'ses_ok','session.execution.started')
  await executionPresence(core,state,'ses_ok','session.execution.succeeded')
  assert.deepEqual(calls,['active','sleeping'])
  assert.deepEqual(errors,['timeout','protocol_error'])
})
