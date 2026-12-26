const obsidian = require('obsidian')
const { Plugin, Notice } = obsidian
const path = require('node:path')
const os = require('node:os')
const { createRequire } = require('node:module')

// The host and all optional views receive one scoped installation. No plugin
// discovers credentials, projects, or other vaults by walking the filesystem.
module.exports = class PaOE extends Plugin {
  async onload() {
    const { vault, workspace } = this.app
    const home = vault.adapter.getBasePath()
    const dir = path.join(home, this.manifest.dir)
    // Obsidian supplies its API only to the entry script. Hand it to the local
    // modules, which are loaded by Node relative to this particular vault.
    const fromPlugin = createRequire(path.join(dir, 'main.js'))
    const local = (name) => {
      const file = fromPlugin.resolve('./' + name + '.js')
      delete fromPlugin.cache[file]
      return fromPlugin(file)
    }
    this.view = local('settings')(obsidian, require('electron').shell)
    this.client = local('client')(
      home,
      dir,
      process.env.PAOS_INSTALLATION_FILE || path.join(os.homedir(), '.paos', 'installation.json'),
    )
    const Background = local('services')(obsidian)
    this.background = new Background(this)
    this.api = null
    this.closing = false
    this.registerEvent(
      workspace.on('quit', (tasks) => {
        this.closing = true
        tasks.addPromise(this.background.quit())
      }),
    )
    this.registerEvent(
      workspace.on('paoe:request', (callback) => {
        if (this.api) callback(this.api)
      }),
    )
    this.registerEvent(
      workspace.on('paoe:cat', (endpoint) => {
        if (this.api && this.api.catUrl !== endpoint) {
          this.api.catUrl = endpoint
          workspace.trigger('paoe:core', this.api)
        }
      }),
    )
    this.addSettingTab(new this.view.Settings(this))
    this.addCommand({
      id: 'connect',
      name: '接入此库或查看本机工位',
      callback: () => this.view.setup(this),
    })
    this.addCommand({ id: 'receive', name: '给工位发消息', callback: () => this.view.write(this) })
    this.addCommand({
      id: 'new-home',
      name: '登记项目与工位',
      callback: () => this.view.newHome(this),
    })
    this.addCommand({ id: 'wake', name: '绑定或唤醒原会话', callback: () => this.view.bind(this) })
    this.addCommand({ id: 'remember', name: '查共同经历', callback: () => this.view.memory(this) })
    const installed = this.client.current()
    if (installed) this.activate(installed)
    else new Notice('PAOE · 打开设置中的 PAOE 主体，接入这个库。')
  }

  // Activation is explicit for a new or moved installation. Merely opening
  // another vault with a copy of this plugin must not redirect working Agents.
  async connect(folder) {
    const args = ['install', 'connect', this.client.vault]
    if (folder) args.push('--workspace', folder)
    await this.client.cli(args)
    const cfg = this.client.current()
    if (!cfg) throw Error('当前库没有接到该安装，请查看登记位置')
    this.activate(cfg)
  }

  activate(cfg) {
    this.api = {
      ...this.client,
      data: cfg.data_root,
      catUrl: null,
      manage: (plugin, details) => this.background.manage(plugin, details),
      service: (key, action) => this.background.run(key, action),
    }
    this.app.workspace.trigger('paoe:core', this.api)
  }

  onunload() {
    this.app.workspace.trigger('paoe:core', null)
    if (!this.closing) this.background?.disable()
    this.api = null
  }
}
