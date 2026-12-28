// The callbacks below are test-driven. Message objects and the request brand are the installed host's.
import assert from 'node:assert/strict'
import { createRequire } from 'node:module'
import { readFile, writeFile } from 'node:fs/promises'
import { join } from 'node:path'
import { pathToFileURL } from 'node:url'
import { apply } from '../code/paoe/adapters/dsh/index.mjs'

const [installation, python, todoPath] = process.argv.slice(2)
const host = createRequire(join(process.env.DSH_INSTALL_DIR, 'package.json'))
const loop = createRequire(host.resolve('@deepseek-ai/dsh-agent-loop'))
const sdk = await import(pathToFileURL(loop.resolve('@deepseek-ai/dsh-llm')).href)
const { compactCheckpointSource } = await import(pathToFileURL(host.resolve('@deepseek-ai/dsh-compaction/checkpoint')).href)
const hooks = new Map(), surface = []
const { PaosCore } = await import('../code/paoe/adapters/dsh/paos-core.mjs')
const core = new PaosCore({ installation, python })
const presence = async () => (await core.cli(['mint', 'presence-status', 'S841'])).presence
const ctx = {
  get(name) { return this[name] },
  on: (key, fn) => hooks.set(key, fn),
  effect: fn => fn(),
  logger: { warn: (...args) => { throw new Error(args.join(' ')) } },
  llm: { resolveModelInfo: async () => ({ context: { contextWindow: 32000 } }) },
  tokenMeter: { measure: () => ({ totalTokens: 100, nodes: surface.map(() => ({ tokens: 10 })) }) },
  compaction: { compactNow() { assert.fail('The under-capacity pair must not compact') } },
}
const agent = { session: { id: 'fixture-dsh-session', deriveMessages: () => surface }, status: 'running' }
const signal = new AbortController().signal
await apply(ctx, { installation, python, sessions: { 'fixture-dsh-session': { home: 'S841', project: '3997' } } })
hooks.get('agent/created')({ agent, source: 'resume', signal })
const input = sdk.createUserMessage({ content: [{ type: 'text', text: 'Synthetic job' }], source: { kind: 'user' } })
for (const step of [1, 2, 3, 4]) {
  if (step === 2) {
    const todo = await readFile(todoPath, 'utf8')
    await writeFile(todoPath, todo.replace('task:T1', 'task:T2').replace('Continue the original task', 'Check the changed action'))
  }
  if (step === 3) surface.unshift(sdk.createUserMessage({
    content: [{ type: 'text', text: 'Synthetic compacted history' }],
    source: compactCheckpointSource('fixture-compaction', 'fixture-manual-command'),
  }))
  const messages = step === 1 ? [input] : []
  const decision = await hooks.get('agent/pre-step')({ agent, turn: 1, step, messages, signal }, async () => ({ kind: 'enter', messages }))
  if (step === 2) assert.deepEqual(decision.messages.map(m => m.source.kind), ['paoe-turn', 'paoe-guidance'])
  if (step === 4) assert.equal(decision.messages.length, 0)
  if (step === 3) assert.deepEqual(decision.messages[0].source.checkpoints, ['fixture-compaction'])
  if (step === 1) assert.equal((await presence()).state, 'active')
  surface.push(...decision.messages)
  const frame = surface.findLast(m => m.source?.kind === 'paoe-context')
  assert.doesNotMatch(frame.content[0].text, /TASK-ORIGINAL-END|TASK-SWITCHED-END|# Current/)
  assert.match(frame.content[0].text, /SYNTHETIC-BACKGROUND-END/)
  const current = surface.findLast(m => m.source?.kind === 'paoe-turn')
  assert.equal(current.content[0].text.includes('SYNTHETIC-SHARED-END'), step === 1)
  assert.match(current.content[0].text, /后续工作以本段为准/)
  assert.match(current.content[0].text, step === 1 ? /TASK-ORIGINAL-END/ : /TASK-SWITCHED-END/)
  assert.match(current.content[0].text, /\[本人 ENTRY\].*\/ENTRY\.md/)
  assert.match(current.content[0].text, /\[项目 INDEX\].*\/INDEX\.md/)
  assert.match(current.content[0].text, /paos library search/)
  if (step > 1) assert.match(current.content[0].text, /Check the changed action/)
  assert.doesNotMatch(current.content[0].text, /SYNTHETIC-BACKGROUND-END/)
  const guidance = surface.filter(m => m.source?.kind === 'paoe-guidance')
  assert.equal(guidance.length, step === 1 ? 0 : 1)
  if (step > 1) {
    assert.match(guidance[0].content[0].text, /FILING-SOURCE-END/)
    assert.doesNotMatch(guidance[0].content[0].text, /OMIT-FROM-TURN/)
  }
  const request = sdk.markAgentLoopRequest(Object.freeze({ sessionId: agent.session.id, messages: Object.freeze([...surface]), signal,
    provider: 'fixture', model: 'fixture' }))
  const result = hooks.get('llm/stream')(request, async function* () { yield 'verified-without-provider' })
  assert.deepEqual(await Array.fromAsync(result), ['verified-without-provider'])
}

const end = { type: 'turn/end', data: { turn: 1, reason: { kind: 'completed' } } }
await hooks.get('session/event')(agent.session, end)
const last = await presence()
assert.equal(last.state, 'sleeping')
assert.equal(last.generation, 1)
