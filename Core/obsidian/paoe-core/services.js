const path = require('node:path')
const fs = require('node:fs')

// The optional plugins are the owners of their workers. Only an explicit
// enable/start creates one. A status read has no side effects on other workers.
module.exports = ({ Notice }) =>
  class Background {
    constructor(owner) {
      this.owner = owner
      this.items = new Map()
      this.pending = new Map()
    }
    get preferences() {
      return path.join(this.owner.api.data, 'runtime', 'plugins', 'preferences.json')
    }
    settings() {
      if (!fs.existsSync(this.preferences)) return {}
      return JSON.parse(fs.readFileSync(this.preferences, 'utf8'))
    }
    configure(key, value) {
      const prefs = this.settings()
      const file = this.preferences
      prefs[key] = { ...prefs[key], ...value }
      fs.mkdirSync(path.dirname(file), { recursive: true })
      fs.writeFileSync(file, JSON.stringify(prefs, null, 2) + '\n')
    }
    manage(plugin, spec) {
      const { key, title } = spec
      if (this.items.get(key)?.plugin === plugin) return
      this.items.set(key, { ...spec, plugin })
      const action = (mode) =>
        this.run(key, mode).then(
          (r) => {
            new Notice(title + ' · ' + this.description(r))
          },
          (error) => new Notice(title + ' · ' + error.message),
        )
      for (const [mode, label] of [
        ['start', '启动'],
        ['stop', '停止'],
        ['status', '查看状态'],
      ]) {
        plugin.addCommand({
          id: 'paoe-worker-' + mode,
          name: label + ' ' + title,
          callback: () => action(mode),
        })
      }
      plugin.register(() => {
        if (this.items.get(key)?.plugin !== plugin) return
        this.items.delete(key)
        if (!this.owner.closing) this.stopOwned(key)
      })
      const start = this.settings()[key]?.start ?? spec.autoStart !== false
      this.run(key, start ? 'start' : 'status').catch(
        (error) => new Notice(title + ' · ' + error.message),
      )
    }
    description(row) {
      if (row.detail) return row.detail
      if (!row.running) return '已停止'
      return '正在运行 · ' + (row.endpoint || 'PID ' + row.pid)
    }
    run(key, action) {
      // An enable immediately followed by a disable must finish stopped.
      const execute = async () => {
        const row = await this.owner.client.worker(key, action)
        if (key === 'cat' && this.owner.api) {
          this.owner.app.workspace.trigger('paoe:cat', row.running ? row.endpoint : null)
        }
        return row
      }
      const prior = this.pending.get(key)
      const next = prior ? prior.then(execute, execute) : execute()
      this.pending.set(key, next)
      const done = () => {
        if (this.pending.get(key) === next) this.pending.delete(key)
      }
      next.then(done, done)
      return next
    }
    stopOwned(key) {
      return this.run(key, 'stop').catch((error) => new Notice(key + ' · ' + error.message))
    }
    quit() {
      if (!this.owner.api) return Promise.resolve()
      const prefs = this.settings()
      const keys = [...this.items.keys()].filter((key) => prefs[key]?.background === false)
      return Promise.all(keys.map((key) => this.stopOwned(key)))
    }
    disable() {
      for (const [key, spec] of this.items) {
        for (const mode of ['start', 'stop', 'status'])
          spec.plugin.removeCommand('paoe-worker-' + mode)
        this.stopOwned(key)
      }
      this.items.clear()
    }
  }
