const { Plugin, PluginSettingTab, Setting, Notice } = require('obsidian')
const path = require('node:path')
const { spawn } = require('node:child_process')

// Transport secrets only travel over stdin to the local credential store.
function config(api, action, values = {}) {
  return new Promise((resolve, reject) => {
    const script = path.join(api.plugins, 'paoe-dot', 'configure.py')
    const proc = spawn(api.python, ['-B', '-X', 'utf8', script, action], {
      windowsHide: true,
      env: { ...process.env, PAOS_INSTALLATION_FILE: api.installation },
    })
    let output = '',
      problem = ''
    proc.stdout.setEncoding('utf8').on('data', (x) => {
      output += x
    })
    proc.stderr.setEncoding('utf8').on('data', (x) => {
      problem += x
    })
    proc.on('error', reject)
    proc.stdin.on('error', reject)
    proc.stdin.end(JSON.stringify(values))
    proc.on('close', (code) => {
      if (code) return reject(Error(problem.trim().split('\n').at(-1) || 'Dot 桥未就绪'))
      try {
        resolve(JSON.parse(output))
      } catch (e) {
        reject(e)
      }
    })
  })
}

class BridgeSettings extends PluginSettingTab {
  constructor(owner) {
    super(owner.app, owner)
    this.owner = owner
  }
  display() {
    this.render().catch((e) => new Notice(e.message))
  }
  async render() {
    const el = this.containerEl,
      api = this.owner.api
    el.empty()
    if (!api) return el.createEl('p', { text: '请先在这个库启用并接入 PAOE 主体。' })
    const saved = await config(api, 'profile')
    el.createEl('p', {
      text: '通过同一工位收发。凭据保存在当前 Windows 账户。已连接时留空沿用原凭据。',
    })
    const data = { site_url: saved.site_url, staff: saved.staff }
    for (const [key, title, hint] of [
      ['staff', '云端对应的本地工号', '已登记的工号'],
      ['site_url', '私有桥站点', 'https://…'],
      ['relay', '桥接密钥', ''],
      ['access', '站点访问密钥', '仅限需要的站点'],
    ]) {
      new Setting(el).setName(title).addText((t) => {
        if (key === 'relay' || key === 'access') t.inputEl.type = 'password'
        t.setValue(data[key] || '')
          .setPlaceholder(hint)
          .onChange((v) => (data[key] = v))
      })
    }
    new Setting(el)
      .setName('启用双向通信')
      .setDesc('接收沿用站点的现有订阅和收信间隔，本机有新消息直接发。')
      .addButton((b) =>
        b
          .setButtonText('保存并连接')
          .setCta()
          .onClick(async () => {
            b.setDisabled(true)
            try {
              await config(api, 'save', data)
              await api.service('dot', 'stop')
              await api.service('dot', 'start')
              new Notice('本机 Dot 桥已启动。实际接手以对方回复为准。')
              this.display()
            } catch (e) {
              new Notice(e.message)
            } finally {
              b.setDisabled(false)
            }
          }),
      )
    if (saved.configured)
      new Setting(el)
        .setName('查看站点连接')
        .addButton((b) => b.setButtonText('检查').onClick(() => this.owner.check()))
  }
}

module.exports = class DotBridge extends Plugin {
  onload() {
    this.api = null
    this.addSettingTab(new BridgeSettings(this))
    this.addCommand({ id: 'check', name: '检查云桥站点', callback: () => this.check() })
    const accept = (api) => {
      if (this.api === api) return
      this.api = api
      if (!api) return
      config(api, 'profile')
        .then((info) => {
          if (this.api === api)
            api.manage(this, {
              key: 'dot',
              title: 'Dot 桥',
              autoStart: info.configured,
              description: '本地与云端工位之间的双向通信',
            })
        })
        .catch((e) => new Notice(e.message))
    }
    this.registerEvent(this.app.workspace.on('paoe:core', accept))
    this.app.workspace.trigger('paoe:request', accept)
  }
  async check() {
    if (!this.api) return new Notice('请先启用 PAOE 主体。')
    try {
      const r = await config(this.api, 'check')
      new Notice(
        '站点可达' + (r.subscription === false ? '，尚未订阅' : r.subscription ? '，已订阅' : ''),
      )
    } catch (e) {
      new Notice(e.message)
    }
  }
  onunload() {
    this.api = null
  }
}
