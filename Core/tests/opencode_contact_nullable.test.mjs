import test from 'node:test'
import assert from 'node:assert/strict'
import { validateContact } from '../code/paoe/adapters/opencode/index.mjs'

const target = { project: '3004', home: 'S042' }
const base = { configured: true, runtime: 'opencode', native_session_id: 'ses_ok' }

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
    assert.deepEqual(calls[i + 1], [target, 'ses_ok', i === 0 ? 'sleeping' : 'ended_error', calls[i][3], 'opencode'])
  }
})
