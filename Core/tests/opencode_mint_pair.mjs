// Registered test Home + real Core CLI, no server, native model or account.
import assert from 'node:assert/strict'
import { appendFile, readFile } from 'node:fs/promises'
import { join } from 'node:path'
import plugin from '../code/paoe/adapters/opencode/index.mjs'

const [installation, python, draft, data] = process.argv.slice(2)
const hooks = new Map()
const dispose = await plugin.setup({
  options: {installation, python, sessions: {ses_fixture: {home:'S010',project:'3002'}}},
  event: {async *subscribe() {}},
  storage: {get:async () => null},
  session: {hook:async (name,fn) => {hooks.set(name,fn);return {dispose() {}}}},
})
async function enter(id) {
  const messages = [{id, role:'user'}], system = []
  await hooks.get('context')({sessionID:'ses_fixture',messages,system})
  return system.map(p=>p.text).join('\n')
}
try {
  const first = await enter('original')
  assert.match(first,/OC-DRAFT-FIRST/)
  await appendFile(draft,'\n## 2026-05-03T12:05:00 · ZRX 原话 · S011\n\n> OC-DRAFT-SECOND\n\n^second\n')
  assert.doesNotMatch(await enter('original'),/OC-DRAFT-SECOND|Mint 共用/)
  const next = await enter('another')
  assert.match(next,/OC-DRAFT-SECOND/)
  assert.doesNotMatch(next,/OC-DRAFT-FIRST/)
  assert.match(await enter('quiet'),/共用稿无新增/)
  const events=await readFile(join(data,'runtime/opencode-context/S010/events.jsonl'),'utf8')
  assert.doesNotMatch(events,/OC-DRAFT-/)
} finally {
  dispose()
}
