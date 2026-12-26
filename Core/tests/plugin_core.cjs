// Only Obsidian's plugin entry receives the host API. Its local CommonJS
// modules load through Node, where require('obsidian') is unavailable.
const assert = require('node:assert/strict')
const { EventEmitter } = require('node:events')
const fs = require('node:fs')
const path = require('node:path')
const { createRequire } = require('node:module')

async function testEntry(plugins) {
  const vault = path.dirname(path.dirname(plugins))
  const commands = []
  const workspace = new EventEmitter()
  workspace.trigger = workspace.emit
  const host = {
    Plugin: class {
      app = { workspace, vault: { adapter: { getBasePath: () => vault } } }
      manifest = { dir: path.relative(vault, path.join(plugins, 'paoe-core')) }
      registerEvent() {}
      addSettingTab() {}
      addCommand(command) { commands.push(command.id) }
    },
    Notice: class {},
    PluginSettingTab: class {},
  }

  const file = path.join(plugins, 'paoe-core/main.js')
  const local = createRequire(file)
  const imported = name => {
    if (name === 'obsidian') return host
    if (name === 'electron') return { shell: {} }
    return local(name)
  }
  const entry = {}
  new Function('require', 'module', fs.readFileSync(file, 'utf8'))(imported, entry)
  const plugin = new entry.exports()
  await plugin.onload()
  assert.deepEqual(commands, ['connect', 'receive', 'new-home', 'wake', 'remember'])
  assert.equal(plugin.api, null)
  const folder = path.join(path.dirname(vault), '独立工作区')
  await plugin.connect(folder)
  let target
  workspace.trigger('paoe:request', api => { target = api })
  assert.equal(path.resolve(target.data), path.join(folder, 'Data'))
  const info = await target.cli(['install', 'detect'])
  assert.equal(info.configured, true)
  assert.deepEqual(info.projects, {})
  const { readFileSync } = fs
  const memory = readFileSync(path.join(vault, '记忆.md'), 'utf8')
  assert.ok(decodeURIComponent(memory).includes(path.join(folder, 'EXM', '总览.base').replaceAll('\\', '/')))
  assert.ok(!memory.includes('vault=EXM'))
  assert.ok(fs.existsSync(path.join(vault, 'Learning/GLOSSARY.md')))
  workspace.on('paoe:core', api => { target = api })
  plugin.onunload()
  assert.equal(target, null)
}

testEntry(path.resolve(process.argv[2])).catch(error => {
  console.error(error)
  process.exitCode = 1
})
