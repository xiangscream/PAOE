import assert from 'node:assert/strict'
import test from 'node:test'
import { setImmediate as nextTick } from 'node:timers/promises'
import { registerContextHooks } from '../code/paoe/adapters/dsh/session.mjs'

function harness() {
  const hooks = new Map(), observed = [], stops = [], followups = [], steering = [], warnings = []
  const marked = new WeakSet()
  const surface = []
  const signal = new AbortController().signal
  let serial = 0
  const createUserMessage = value => ({ ...value, id: 'm' + ++serial, role: 'user' })
  const checkpoint = compactionId => createUserMessage({
    source: { kind: 'compact-checkpoint', compactionId },
    content: [{ type: 'text', text: 'Native summary' }],
  })
  const fixture = {
    phaseReads: 0, turnReads: 0, taskReads: 0, nativeCalls: 0, compactions: 0, total: 30, window: 100, selectedCost: 5,
    version: '1:12', task: 'T1', stopFile: false, modelReplied: false,
  }
  const agent = { session: { id: 'own-session', deriveMessages: () => surface }, status: 'running',
    followup: message => followups.push(message), steer: message => steering.push(message) }
  const ctx = {
    get: key => ctx[key],
    on: (event, listener) => hooks.set(event, listener),
    effect: init => { fixture.dispose = init() },
    logger: { warn: (...args) => warnings.push(args) },
    llm: { resolveModelInfo: async () => ({ context: { contextWindow: fixture.window }, defaultMaxTokens: 2 }) },
    tokenMeter: { measure: () => ({ totalTokens: fixture.total, nodes: surface.map(() => ({ tokens: fixture.selectedCost })) }) },
    compaction: { compactNow: async actual => {
      assert.equal(actual, agent)
      assert.equal(agent.status, 'idle')
      fixture.compactions++
      surface.splice(0, surface.length, checkpoint('recovery-27'))
      return { summarySeq: 27 }
    } },
  }
  fixture.presence = []
  fixture.sharedReads = 0
  fixture.sharedChecks = 0
  const core = {
    sharedTurn: async (target, id, runtime) => {
      assert.equal(id, agent.session.id)
      assert.equal(runtime, 'dsh')
      fixture.sharedReads++
      if (fixture.shared) return { text: fixture.shared, confirm: async () => { fixture.sharedChecks++ } }
    },
    presence: async (target, id, state, turnId) => {
      assert.equal(id, agent.session.id)
      fixture.presence.push([state, turnId])

    },
    contact: async (target, id) => {
      assert.equal(id, agent.session.id)
      assert.equal(target.home, 'S841')
      if (fixture.unbound) throw new Error('Contact does not match')
      return { stopped: fixture.stopFile, stopFile: 'stop' }
    },
    currentVersion: async path => { assert.equal(path, 'TODO.md'); return fixture.version },
    currentTask: async () => { fixture.taskReads++; return fixture.task },
    stopped: async () => fixture.stopFile,
    phase: async (_target, reason, _signal, options) => {
      const current = { kind: 'current', path: 'TODO.md', version: fixture.version,
        body: 'Original work ' + fixture.task + ' · ' + (fixture.doing || 'old action') }
      const role = fixture.role ? [{ kind: 'active_role', path: 'cat-role:room-1', version: fixture.role,
        body: 'Role ' + fixture.role }] : []
      if (reason === 'turn') {
        fixture.turnReads++
        return { task_id: fixture.task, authority: 'Latest Current and Task are authoritative.', documents: [current, ...role,
          { kind: 'work_guidance', path: 'Guide.md', version: '1', body: 'CLI and library practices' }] }
      }
      assert.equal(options.stable, true)
      fixture.phaseReads++
      if (fixture.missing) throw new Error('required approval.md missing')
      return { task_id: '', documents: [
        { kind: 'background', path: 'context.md', version: '1', body: 'background tail marker' },
      ] }
    },
    rolesChanged: async () => assert.fail('ordinary steps must not recheck role versions'),
    stop: async (_target, event, task, flags) => {
      stops.push({ event, task, flags })
      return { action: flags.length ? 'stop' : 'continue', next_action: 'Finish the original work' }
    },
    input: async (target,session,runtime,id) => fixture.received.push([target.home,session,runtime,id]),
    observe: async (_target, record) => { observed.push(record) },
  }
  registerContextHooks(ctx, { 'own-session': { project: '3997', home: 'S841' } }, core,
    { createUserMessage, isAgentLoopRequest: request => marked.has(request) })
  hooks.get('agent/created')({ agent, source: 'startup' })
  const direct = createUserMessage({ source: { kind: 'user' }, content: [{ type: 'text', text: 'Do the original task' }] })
  async function enter(messages, turn = 1, step = 1) {
    const decision = await hooks.get('agent/pre-step')({ agent, messages, turn, step, signal },
      async () => ({ kind: 'enter', messages }))
    surface.push(...decision.messages)
    return decision.messages
  }
  async function request({ messages = surface, purpose, loop = true, id = agent.session.id } = {}) {
    const options = Object.freeze({ messages: Object.freeze([...messages]), sessionId: id, purpose,
      provider: 'test', model: 'current-model', signal })
    if (loop) marked.add(options)
    const stream = hooks.get('llm/stream')(options, async function* () { fixture.nativeCalls++; yield 'model' })
    return Array.fromAsync(stream)
  }
  return { ctx, fixture, hooks, agent, signal, surface, direct, checkpoint, createUserMessage,
    observed, stops, followups, steering, warnings, enter, request }
}

test('only the attached session user append records a fresh input', async () => {
  const h=harness()
  h.fixture.received=[]
  const append=(message,session=h.agent.session)=>h.hooks.get('session/event')(session,{type:'user/message',data:message})
  await append(h.direct) // not admitted by the selected session yet
  await h.enter([h.direct])
  await h.request()
  await append(h.direct,{id:h.agent.session.id})
  for(const kind of ['retry','paoe-context','paoe-turn','paoe-continuation','paoe-recovery','compact-checkpoint']){
    await append(h.createUserMessage({source:{kind},content:[]}))
  }
  assert.deepEqual(h.fixture.received,[])
  await append(h.direct)
  assert.deepEqual(h.fixture.received,[['S841','own-session','dsh',h.direct.id]])
  h.hooks.get('agent/disposed')({agent:h.agent})
  await append(h.direct)
  assert.equal(h.fixture.received.length,1)
})

test('one generation through steps, steering, late and duplicate ends', async () => {
  const h = harness()
  const end = turn => h.hooks.get('session/event')(h.agent.session,
    { type: 'turn/end', data: { turn, reason: { kind: 'completed' } } })
  await h.enter([h.direct])
  await h.request()
  await h.hooks.get('agent/turn-stopping')({ agent: h.agent, turn: 1, signal: h.signal })
  await h.enter([], 1, 2)
  await h.request()
  assert.deepEqual(h.fixture.presence.map(row => row[0]), ['active'])
  await h.enter([h.direct], 2)
  await h.request()
  await end(1)
  await Promise.all([end(2), end(2)])
  const [first, second] = h.fixture.presence
  assert.notEqual(first[1], second[1])
  assert.deepEqual(h.fixture.presence, [first, second, ['sleeping', second[1]]])
})

test('failed or interrupted work and STOP do not release the queue', async () => {
  for (const kind of ['aborted', 'interrupted', 'blocked', 'error', 'completed']) {
    const h = harness()
    await h.enter([h.direct])
    await h.request()
    if (kind === 'completed') h.fixture.stopFile = true
    await h.hooks.get('session/event')(h.agent.session, { type: 'turn/end', data: { turn: 1, reason: { kind } } })
    const [start] = h.fixture.presence
    const failed = ['aborted', 'interrupted', 'error'].includes(kind)
    assert.deepEqual(h.fixture.presence, failed ? [start, ['ended_error', start[1]]] : [start])
  }
})

test('keeps the complete original and reuses a single frame on successive steps', async () => {
  const h = harness()
  const entered = await h.enter([h.direct])
  assert.match(entered[1].content[0].text, /background tail marker$/)
  assert.doesNotMatch(entered[1].content[0].text, /old action/)
  assert.match(entered[2].content[0].text, /Latest Current and Task are authoritative.*old action/s)
  assert.match(entered[3].content[0].text, /CLI and library practices/)
  assert.deepEqual(await h.request(), ['model'])
  assert.deepEqual(await h.enter([], 1, 2), [])
  assert.equal(h.fixture.phaseReads, 1)
  assert.equal(h.fixture.turnReads, 1)
  assert.deepEqual(await h.request(), ['model'])
  assert.equal(h.observed.at(-1).frameId, entered[1].id)
  assert.equal(JSON.stringify(h.observed).includes('Do the original task'), false)
  assert.deepEqual(h.observed.at(-1).inputIds, [h.direct.id])
})

test('checks the actual loop request and distinguishes native compaction from other calls', async () => {
  const h = harness()
  await h.enter([h.direct])
  await assert.rejects(h.request({ messages: [h.direct] }), /lacks current PAOE originals/)
  assert.equal(h.fixture.nativeCalls, 0)
  await assert.rejects(h.request({ messages: [], loop: false, purpose: 'title' }), /task is blocked/)
  assert.deepEqual(await h.request({ messages: [], loop: false, purpose: 'compaction' }), ['model'])
  await assert.rejects(h.request({ messages: [], loop: false }), /Unmarked/)
  assert.deepEqual(await h.request({ messages: [], id: 'other-session' }), ['model'])
  assert.equal(h.observed.filter(x => x.action === 'native_compaction_request').length, 1)
})

test('reads a new stage after compaction and restores the original input as attributed context', async () => {
  const h = harness()
  await h.enter([h.direct])
  h.hooks.get('session/event')(h.agent.session, { type: 'compaction/summary', data: {} })
  assert.deepEqual(await h.enter([], 1, 2), [])
  h.surface.splice(0, h.surface.length, h.checkpoint('native-1'))
  const added = await h.enter([], 1, 3)
  assert.equal(h.fixture.phaseReads, 2)
  assert.equal(added[0].source.kind, 'paoe-context')
  assert.equal(added.at(-1).source.originalId, h.direct.id)
  await h.request()
  h.fixture.version = '2:13'
  h.fixture.missing = true
  assert.deepEqual(await h.enter([], 1, 4), [])
  assert.equal(h.fixture.phaseReads, 2)
  h.surface.unshift(h.checkpoint('manual-2'))
  await assert.rejects(h.enter([], 1, 5), /approval.md/)
})

test('recovery only runs at idle once and retains the same task and model selection', async () => {
  const h = harness()
  await h.enter([h.direct])
  h.fixture.task = 'T2'
  h.fixture.total = 150
  await assert.rejects(h.request(), /after idle/)
  assert.equal(h.fixture.compactions, 0)
  const stopping = h.hooks.get('agent/turn-stopping')
  await stopping({ agent: h.agent, turn: 1, signal: h.signal })
  assert.deepEqual(h.stops, [{ event: 'dsh:own-session:1', task: '', flags: ['--presence-only'] }])
  assert.equal(h.steering.length, 0)
  h.agent.status = 'idle'
  h.hooks.get('agent/status')({ agent: h.agent, status: 'idle' })
  await nextTick()
  assert.equal(h.fixture.compactions, 1)
  assert.equal(h.followups.length, 1)
  assert.match(h.followups[0].content[0].text, /T2/)
  await h.enter(h.followups, 2)
  await assert.rejects(h.request(), /recovery: owner/)
  h.hooks.get('agent/status')({ agent: h.agent, status: 'idle' })
  await nextTick()
  assert.equal(h.fixture.compactions, 1)
})

test('an idle recovery is cancelled if current responsibility has moved', async () => {
  const h = harness()
  await h.enter([h.direct])
  h.fixture.total = 150
  await assert.rejects(h.request(), /after idle/)
  h.fixture.task = 'T2'
  h.agent.status = 'idle'
  h.hooks.get('agent/status')({ agent: h.agent, status: 'idle' })
  await nextTick()
  assert.equal(h.fixture.compactions, 0)
  assert.equal(h.followups.length, 0)
  assert.equal(h.fixture.phaseReads, 1)
})

test('a Web agent uses its retained preset compactor, independently of the Host service', async () => {
  const h = harness()
  const engine = h.ctx.compaction
  delete h.ctx.compaction
  h.ctx.agentPresets = { composedPreset: () => 'standard', serviceFor: (agent, name) => {
    assert.equal(agent, h.agent)
    assert.equal(name, 'compaction')
    return engine
  } }
  await h.enter([h.direct])
  h.fixture.total = 150
  await assert.rejects(h.request(), /after idle/)
  h.agent.status = 'idle'
  h.hooks.get('agent/status')({ agent: h.agent, status: 'idle' })
  await nextTick()
  assert.equal(h.fixture.compactions, 1)
  assert.equal(h.followups.length, 1)
})

test('a preset without native compaction reports its own scope before the provider runs', async () => {
  const h = harness()
  h.ctx.agentPresets = { composedPreset: () => 'minimal-custom', serviceFor: () => undefined }
  await assert.rejects(h.enter([h.direct]), /compaction is unavailable in minimal-custom for S841/)
  assert.equal(h.observed.at(-1).action, 'compaction_unavailable')
  assert.equal(h.observed.at(-1).scope, 'minimal-custom')
  assert.equal(h.fixture.compactions, 0)
  assert.equal(h.fixture.nativeCalls, 0)
})

test('a headless host missing the compaction capability stops before the provider runs', async () => {
  const h = harness()
  delete h.ctx.compaction
  await assert.rejects(h.enter([h.direct]), /compaction is unavailable in host for S841/)
  assert.equal(h.observed.at(-1).action, 'compaction_unavailable')
  assert.equal(h.fixture.nativeCalls, 0)
})

test('an interrupted or oversized current task never schedules a new turn', async () => {
  for (const state of ['interrupted', 'selected-too-large', 'stopped']) {
    const h = harness()
    await h.enter([h.direct])
    h.fixture.total = 150
    if (state === 'selected-too-large') h.fixture.selectedCost = 60
    await assert.rejects(h.request(), /exceeds capacity/)
    if (state === 'interrupted') {
      h.hooks.get('session/event')(h.agent.session, { type: 'turn/end', data: { turn: 1, reason: { kind: 'aborted' } } })
    }
    if (state === 'stopped') h.fixture.stopFile = true
    h.agent.status = 'idle'
    h.hooks.get('agent/status')({ agent: h.agent, status: 'idle' })
    await nextTick()
    assert.equal(h.fixture.compactions, 0)
    assert.equal(h.followups.length, 0)
  }
})

test('one normal stop can steer once; a second stop, unregistered session and STOP preserve original control', async () => {
  const h = harness()
  await h.enter([h.direct])
  await h.request()
  const handle = h.hooks.get('agent/turn-stopping'), event = { agent: h.agent, turn: 1, signal: h.signal }
  h.fixture.task = 'T2'
  await handle(event)
  await handle(event)
  assert.equal(h.steering.length, 1)
  assert.deepEqual(h.stops.map(s => s.flags), [[], ['--reentry']])
  assert.deepEqual(h.stops.map(s => s.task), ['T2', 'T2'])
  assert.equal(h.fixture.phaseReads, 1)
  h.fixture.stopFile = true
  await handle(event)
  assert.deepEqual(h.stops.at(-1).flags, ['--presence-only'])
  assert.equal(h.steering.length, 1)
  const changed = harness()
  changed.fixture.unbound = true
  await assert.rejects(changed.enter([changed.direct]), /Contact/)
})

test('a missing original or initially stopped Home leaves once without starting business work', async () => {
  for (const mode of ['missing', 'stopFile']) {
    const h = harness()
    h.fixture[mode] = true
    if (mode === 'missing') await assert.rejects(h.enter([h.direct]), /approval.md/)
    else await h.enter([h.direct])
    const stop = h.hooks.get('agent/turn-stopping')
    const event = { agent: h.agent, turn: 1, signal: h.signal }
    await stop(event)
    await stop(event)
    h.hooks.get('session/event')(h.agent.session, { type: 'turn/end', data: { turn: 1, reason: { kind: 'interrupted' } } })
    await nextTick()
    assert.deepEqual(h.stops, [{ event: 'dsh:own-session:1', task: '', flags: ['--presence-only'] }])
    assert.equal(h.steering.length, 0)
    assert.equal(h.followups.length, 0)
  }
})

test('unknown model capacity stays unknown and does not manufacture a threshold', async () => {
  const h = harness()
  h.fixture.window = undefined
  await h.enter([h.direct])
  await h.request()
  assert.equal(h.observed.at(-1).contextWindow, null)
})

test('a new action, Task and role refresh current facts without repeating guidance or the whole frame', async () => {
  const h = harness()
  h.fixture.role = '1'
  await h.enter([h.direct])
  await h.request()
  assert.equal((await h.enter([], 1, 2)).length, 0)
  assert.equal(h.fixture.phaseReads, 1)
  h.fixture.role = '2'
  h.fixture.doing = 'new action'
  h.fixture.task = 'T2'
  h.fixture.version = '2:13'
  const [work] = await h.enter([], 1, 3)
  assert.equal(work.source.kind, 'paoe-turn')
  assert.match(work.content[0].text, /T2 · new action/)
  assert.match(work.content[0].text, /Role 2/)
  assert.deepEqual(await h.enter([], 1, 4), [])
  const input = h.createUserMessage({ source: { kind: 'user' }, content: h.direct.content })
  assert.deepEqual(await h.enter([input], 2, 1), [input])
  await h.request()
  assert.equal(h.observed.at(-1).task, 'T2')
  assert.equal(h.fixture.phaseReads, 1)
  assert.equal(h.fixture.taskReads, 0)
  h.surface.push(h.checkpoint('manual-with-old-frame'))
  const [updated] = await h.enter([], 2, 2)
  assert.doesNotMatch(updated.content[0].text, /Role 2/)
  assert.equal(h.fixture.phaseReads, 2)
  h.hooks.get('session/event')(h.agent.session, { type: 'compaction/summary', data: {} })
  assert.deepEqual(await h.enter([], 2, 3), [])
  assert.equal(h.fixture.phaseReads, 2)
})

test('resume uses a legacy visible frame and detects a later persisted compact checkpoint once', async () => {
  const h = harness()
  const [, frame] = await h.enter([h.direct])
  const { checkpoints: _, ...legacy } = frame.source
  h.surface.splice(1, 1, { ...frame, source: { ...legacy, task: 'RETIRED-TASK' },
    content: [{ type: 'text', text: 'Retired Current and Task stay in native history' }] })
  h.fixture.task = 'T2'
  const resume = () => {
    h.hooks.get('agent/disposed')({ agent: h.agent })
    h.hooks.get('agent/created')({ agent: h.agent, source: 'resume' })
  }
  resume()
  const [turn] = await h.enter([], 2, 2)
  assert.equal(turn.source.kind, 'paoe-turn')
  assert.match(turn.content[0].text, /Latest Current and Task are authoritative.*T2/s)
  assert.equal(h.surface[1].source.task, 'RETIRED-TASK')
  assert.equal(h.fixture.phaseReads, 1)
  await h.request()
  assert.equal(h.observed.at(-1).task, 'T2')
  h.surface.push(h.checkpoint('manual-1'))
  await h.enter([], 2, 3)
  assert.equal(h.fixture.phaseReads, 2)
  h.surface.unshift(h.checkpoint('manual-2'))
  resume()
  const [newFrame] = await h.enter([], 3, 2)
  assert.deepEqual(newFrame.source.checkpoints, ['manual-2', 'manual-1'])
  resume()
  assert.deepEqual(await h.enter([], 4, 2), [])
  assert.equal(h.fixture.phaseReads, 3)
})

test('a shared update is checked once in the real loop request, never on a tool or compaction call', async () => {
  const h = harness()
  h.fixture.shared = 'Mint-original-A'
  const first = await h.enter([h.direct])
  assert.equal(h.fixture.sharedReads, 1)
  assert.match(first.find(m => m.source?.kind === 'paoe-turn').content[0].text, /Mint-original-A/)
  assert.equal(h.fixture.sharedChecks, 0)
  await h.request({ messages: [], loop: false, purpose: 'compaction' })
  await assert.rejects(h.request({ messages: [h.direct] }), /lacks current PAOE originals/)
  assert.equal(h.fixture.sharedChecks, 0)
  await h.request()
  assert.equal(h.fixture.sharedChecks, 1)
  h.fixture.shared = 'Mint-original-B'
  h.fixture.version = '2:13'
  const step = await h.enter([], 1, 2)
  assert.doesNotMatch(JSON.stringify(step), /Mint-original/)
  await h.request()
  assert.deepEqual([h.fixture.sharedReads,h.fixture.sharedChecks], [1,1])
  const second = await h.enter([h.direct], 2)
  assert.match(JSON.stringify(second), /Mint-original-B/)
  assert.doesNotMatch(JSON.stringify(second), /Mint-original-A/)
  await h.request()
  assert.deepEqual([h.fixture.sharedReads,h.fixture.sharedChecks], [2,2])
  assert.doesNotMatch(JSON.stringify(h.observed), /Mint-original/)
})

test('a stopped or over-capacity DSH turn cannot confirm a shared update', async () => {
  const h = harness()
  h.fixture.shared = 'Mint-original-C'
  h.fixture.stopFile = true
  await h.enter([h.direct])
  assert.equal(h.fixture.sharedReads, 0)
  h.fixture.stopFile = false
  await h.enter([h.direct], 2)
  h.fixture.total = 150
  await assert.rejects(h.request(), /exceeds capacity/)
  assert.equal(h.fixture.sharedChecks, 0)
})
