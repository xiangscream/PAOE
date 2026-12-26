// Native Obsidian controls keep keyboard navigation, theme and font choices.
const path = require('node:path')
const fs = require('node:fs/promises')

module.exports = function settings(
  { PluginSettingTab, Setting, Modal, Notice, Component, MarkdownRenderer },
  shell,
) {
  const labels = {
    codex: 'Codex',
    antigravity: 'Antigravity',
    opencode: 'OpenCode',
    dsh: 'DeepSeek Harness',
  }

  // Never keep the submit button disabled after a CLI failure. Leave text in
  // the dialog unless the user closes it or an actual operation has succeeded.
  function action(row, label, call, primary = false) {
    return row.addButton((b) => {
      b.setButtonText(label)
      if (primary) b.setCta()
      b.onClick(async () => {
        b.setDisabled(true)
        try {
          await call()
        } catch (e) {
          new Notice(e.message, 10000)
        } finally {
          b.setDisabled(false)
        }
      })
    })
  }
  function line(el, label, example = '', initial = '') {
    let value = initial
    new Setting(el).setName(label).addText((t) =>
      t
        .setPlaceholder(example)
        .setValue(initial)
        .onChange((s) => (value = s)),
    )
    return () => value.trim()
  }
  function choice(el, label, items, changed) {
    let value = Object.keys(items)[0] || ''
    new Setting(el).setName(label).addDropdown((d) =>
      d
        .addOptions(items)
        .setValue(value)
        .onChange((k) => {
          value = k
          changed?.(value)
        }),
    )
    return () => value
  }
  function dialog(owner, title) {
    const view = new Modal(owner.app)
    view.setTitle(title)
    view.open()
    return view
  }
  const launcher = (client) => path.join(path.dirname(client.installation), 'bin', 'paos.cmd')
  const prepareCommand = (client) =>
    "& '" + launcher(client).replaceAll("'", "''") + "' wake prepare-current"

  // Render the shipped manual inside Obsidian. A new PC may not have a default
  // Windows application for Markdown. Only the selected client's guide is read.
  async function manual(owner, key, file) {
    const client = owner.client
    const markdown = (await fs.readFile(file, 'utf8'))
      .replaceAll('<PAOE_CORE_DIR>', client.dir.replaceAll('\\', '/'))
      .replaceAll('<PAOE_INSTALLATION>', client.installation.replaceAll('\\', '/'))
    const view = dialog(owner, labels[key] + ' · 接入说明')
    const pane = view.contentEl
    const component = owner.addChild(new Component())
    view.onClose = () => owner.removeChild(component)
    if (key === 'codex') {
      pane.createEl('p', { text: '绑定工位后，在对应的 Codex Desktop 会话里运行。' })
      pane.createEl('pre').createEl('code', { text: prepareCommand(client) })
    }
    if (key === 'dsh' || key === 'opencode') {
      const folder = path.join(client.source, 'adapters', key === 'dsh' ? 'dsh-wake' : key)
      action(new Setting(pane).setName('随包接入目录').setDesc(folder), '复制目录', async () => {
        await navigator.clipboard.writeText(folder)
        new Notice('已复制本机接入目录')
      })
    }
    pane.addClass('markdown-rendered')
    await MarkdownRenderer.render(owner.app, markdown, pane, '', component)
  }
  async function openFile(file) {
    const problem = await shell.openPath(file)
    if (problem) throw Error(problem)
  }
  const explain = (e) => new Notice(e.message, 10000)
  const setup = (owner) => {
    const view = dialog(owner, 'PAOE · 本机与工位')
    display(owner, view.contentEl).catch(explain)
  }

  async function display(owner, el) {
    el.empty()
    const api = owner.api,
      client = owner.client
    const inventory = await client.cli(['install', 'detect'])
    if (!api) {
      el.createEl('p', {
        text: '把当前库作为 System。已有笔记保持原样，程序随插件安装，项目和运行记录放在库外。',
      })
      el.createEl('p', { text: client.vault, cls: 'setting-item-description' })
      const root = inventory.configured
        ? () => null
        : line(el, '其他库和运行资料的位置', '可选，选择空目录')
      action(
        new Setting(el)
          .setName(inventory.configured ? '已有本机登记' : '首次使用')
          .setDesc(
            inventory.configured
              ? '只接回原工作库。切换到别的库查看不会改变原会话。'
              : '可先使用主插件，稍后再启用画板或其他服务。',
          ),
        inventory.configured ? '接回原库' : '接入这个库',
        async () => {
          await owner.connect(root())
          await display(owner, el)
        },
        true,
      )
      return
    }
    el.createEl('h3', { text: '在这个库工作' })
    const people = Object.values(inventory.projects).reduce((n, p) => n + p.homes.length, 0)
    const home = new Setting(el)
      .setName(Object.keys(inventory.projects).length + ' 个项目 · ' + people + ' 个项目工位')
      .setDesc(client.vault)
    action(home, '登记工位', () => newHome(owner, () => display(owner, el)))
    action(home, '发消息', () => write(owner))
    // The terminal works from the same registration when this vault is closed.
    const cli = launcher(client)
    action(new Setting(el).setName('给本地 Agent 的命令入口').setDesc(cli), '复制路径', async () => {
      await navigator.clipboard.writeText(cli)
      new Notice('已复制本机命令入口')
    })
    action(
      new Setting(el).setName('共同经历').setDesc('先看主题，或按记得的一句话找出处。'),
      '找原件',
      () => memory(owner),
    )
    el.createEl('h3', { text: '接入正在使用的客户端' })
    el.createEl('p', {
      cls: 'setting-item-description',
      text: '选用的客户端可以只接一个。已登记只表示有地址。请用下面的唤醒让原会话亲自回复。',
    })
    for (const [key, item] of Object.entries(inventory.hosts)) {
      const text = item.contacts.map((c) => c.home + (c.stopped ? '（已停）' : '')).join('、')
      const row = new Setting(el)
        .setName(labels[key])
        .setDesc(
          [item.command ? '找到本机入口' : '未找到命令行入口', text || '尚未登记工位'].join(' · '),
        )
      action(row, '接入说明', () => manual(owner, key, item.guide))
      action(row, '绑定或唤醒', () => bind(owner, key))
    }
    el.createEl('h3', { text: '后台服务' })
    if (!owner.background.items.size)
      el.createEl('p', {
        cls: 'setting-item-description',
        text: '在第三方插件里按需启用 Mint、CAT 或 Dot 桥。',
      })
    for (const [key, item] of owner.background.items) {
      const host = owner.background
      const status = new Setting(el).setName(item.title).setDesc(item.description || '')
      const describe = (state) => status.setDesc(host.description(state))
      const change = async (mode) => {
        const result = await host.run(key, mode)
        describe(result)
        if (mode !== 'status') host.configure(key, { start: result.running })
      }
      action(status, '启动', () => change('start'))
      action(status, '停止', () => change('stop'))
      action(status, '查看状态', () => change('status'))
      const setting = host.settings()[key]
      new Setting(el)
        .setName('退出 Obsidian 后保留 ' + item.title)
        .addToggle((t) =>
          t
            .setValue(setting?.background !== false)
            .onChange((v) => host.configure(key, { background: v })),
        )
      change('status').catch((e) => status.setDesc(e.message))
    }
    el.createEl('h3', { text: '本机位置' })
    new Setting(el).setName('安装登记').setDesc(client.installation)
    action(new Setting(el).setName('库外运行目录').setDesc(api.data), '打开', () =>
      openFile(api.data),
    )
  }

  class Settings extends PluginSettingTab {
    constructor(owner) {
      super(owner.app, owner)
      this.owner = owner
    }
    display() {
      display(this.owner, this.containerEl).catch(explain)
    }
  }

  async function form(owner, title, render) {
    if (!owner.api) return setup(owner)
    const api = owner.api
    const data = await api.cli(['install', 'detect'])
    const view = dialog(owner, title)
    render(view, view.contentEl, api, data)
  }

  function newHome(owner, refresh) {
    return form(owner, '登记项目与工位', (view, el, api, data) => {
      const project = line(el, '项目号', '例如 1001')
      const root = line(el, '项目文件夹', '填已有文件夹的完整路径。已登记可留空')
      const who = line(el, '工号', '例如 S001')
      const role = line(el, '职责', '选填，例如校稿')
      el.createEl('p', {
        cls: 'setting-item-description',
        text: '新项目的第一位同事负责协调。已有项目沿用原分工。只登记工位，不创建客户端会话。',
      })
      action(
        new Setting(el),
        '登记并准备工位',
        async () => {
          const id = project(),
            staff = who().toUpperCase()
          if (!id || !staff) throw Error('请填写项目号和工号')
          // If writing the notes fails, retry from the existing registration.
          const known = data.projects[id]
          if (!known) {
            if (!path.isAbsolute(root())) throw Error('首次登记请填写本机项目目录的完整路径。')
            await api.cli(['project', 'register', id, '--root', root(), '--coordinator', staff])
            data.projects[id] = { homes: [staff] }
          } else if (!known.homes.includes(staff)) {
            await api.cli(['project', 'home-add', id, staff])
            known.homes.push(staff)
          }
          await api.cli([
            'workstation',
            'init',
            id,
            staff,
            '--prepare-project',
            ...(role() ? ['--role', role()] : []),
          ])
          view.close()
          new Notice(staff + ' 工位已准备好。现在可以绑定原会话。')
          if (refresh) await refresh()
        },
        true,
      )
    }).catch(explain)
  }

  function contacts(data) {
    const options = {}
    for (const [id, p] of Object.entries(data.projects))
      for (const home of p.homes) options[home] = home + ' · ' + id
    if (data.rooter) options[data.rooter] = data.rooter + ' · 安装维护'
    return options
  }
  function projectOf(data, who) {
    if (who === data.rooter) return 'rooter'
    for (const [id, project] of Object.entries(data.projects))
      if (project.homes.includes(who)) return id
    throw Error('这个工位没有对应的项目。')
  }

  function bind(owner, runtime) {
    return form(owner, '原会话与唤醒', (view, el, api, data) => {
      const options = contacts(data)
      if (!Object.keys(options).length)
        return action(new Setting(el).setName('还没有工位'), '登记工位', () => {
          view.close()
          return newHome(owner)
        })
      const known = data.hosts[runtime]?.contacts.map((c) => c.home) || []
      const choices = Object.fromEntries(
        [...known, ...Object.keys(options)].filter((k) => options[k]).map((k) => [k, options[k]]),
      )
      const who = choice(el, '工位', choices)
      const status = new Setting(el).setName('原会话')
      const inspect = async () => {
        const item = await api.cli(['wake', 'status', projectOf(data, who()), who()])
        const message = [
          labels[item.runtime] || item.runtime || '尚未绑定',
          item.stop_present ? '已停止' : item.configured ? '已登记' : '',
          item.receiver?.state === 'prepared' ? '接收器已启动' : '',
          item.session_presence?.state === 'active' ? '本轮工作中' : '',
          item.session_presence?.state === 'sleeping' ? '已休眠' : '',
          item.session_presence?.state === 'ended_error' ? '异常结束' : '',
        ]
        status.setDesc(who() + ' · ' + message.filter(Boolean).join(' · '))
      }
      action(status, '查看状态', inspect)
      const prompt = line(
        el,
        '提醒内容',
        '可直接给出原件位置',
        '请在你的原会话回复这条接入提醒，说明当前工位。',
      )
      action(
        new Setting(el),
        '只提醒这个工位',
        async () => {
          const row = await api.cli(
            ['wake', 'trigger', projectOf(data, who()), who(), '--prompt', '-'],
            prompt(),
          )
          new Notice(
            who() + ' · ' + (row.state || row.reason || '请求已提交') + '。请看原会话的回复。',
          )
        },
        true,
      )
      const extra = el.createEl('details')
      extra.createEl('summary', { text: '登记新的会话地址' })
      let host = runtime || 'codex'
      const hostRow = new Setting(extra).setName('客户端')
      const session = line(extra, '原会话 ID', '沿用已经打开的会话')
      const fields = extra.createDiv()
      let config = () => ({})
      const draw = () => {
        fields.empty()
        action(new Setting(fields), '接入说明', () => manual(owner, host, data.hosts[host].guide))
        if (host === 'dsh') {
          const receiver = line(fields, '接收器位置', 'receiver.json', data.dsh_receiver)
          config = () => ({ receiver_file: receiver(), mode: 'queue' })
        } else if (host === 'opencode') {
          if (data.opencode_server?.problem)
            fields.createEl('p', { text: data.opencode_server.problem })
          const address = line(
            fields,
            '本机服务地址',
            'http://127.0.0.1:端口',
            data.opencode_server?.url || '',
          )
          const auth = line(
            fields,
            '服务的凭据文件',
            '只填路径，不在这里填密码',
            data.opencode_server?.auth_file || '',
          )
          config = () => ({ api_version: 2, base_url: address(), auth_file: auth() })
        } else {
          fields.createEl('p', {
            cls: 'setting-item-description',
            text:
              host === 'codex'
                ? '绑定后在对应的 Codex 原会话准备接收器。只有会话本人能完成这一步。'
                : '沿用现有的 Antigravity 会话，登记与它配对的接收器。',
          })
          if (host === 'codex') fields.createEl('pre').createEl('code', { text: prepareCommand(api) })
          config = () => ({})
        }
      }
      hostRow.addDropdown((d) =>
        d
          .addOptions(labels)
          .setValue(host)
          .onChange((value) => {
            host = value
            draw()
          }),
      )
      draw()
      action(new Setting(extra), '登记原会话', async () => {
        if (!session()) throw Error('请填写原会话的 ID')
        if (host === 'antigravity') {
          await api.prepareAgy(who(), session())
        } else {
          const detail = config()
          if (host === 'opencode' && (!detail.base_url || !detail.auth_file))
            throw Error('请填本机服务地址和凭据文件路径')
          const args = [
            'wake',
            'bind',
            projectOf(data, who()),
            who(),
            '--driver',
            host,
            '--native-session-id',
            session(),
            '--driver-config',
            '-',
          ]
          await api.cli(args, JSON.stringify(detail))
        }
        extra.open = false
        await inspect()
      })
    }).catch(explain)
  }

  function write(owner) {
    return form(owner, '给工位发消息', (view, el, api, data) => {
      const options = contacts(data)
      if (!Object.keys(options).length)
        return action(new Setting(el).setName('还没有工位'), '登记工位', () => {
          view.close()
          return newHome(owner)
        })
      const who = choice(el, '收件人', options, (id) => {
        originBox.hidden = id !== data.rooter
      })
      const originBox = el.createDiv()
      originBox.hidden = who() !== data.rooter
      const origins = Object.keys(data.projects)
      const origin =
        data.rooter && origins.length > 1
          ? choice(originBox, '关联项目', Object.fromEntries(origins.map((id) => [id, id])))
          : () => origins[0]
      const body = el.createEl('textarea', { placeholder: '直接写下想说的话。' })
      body.rows = 6
      body.style.width = '100%'
      let remind = true
      new Setting(el)
        .setName('同时提醒')
        .addToggle((t) => t.setValue(true).onChange((v) => (remind = v)))
      action(
        new Setting(el),
        '发送',
        async () => {
          const project = projectOf(data, who()) === 'rooter' ? origin() : projectOf(data, who())
          if (!project) throw Error('请先登记发送消息的项目。')
          const result = await api.cli(
            [
              'agent',
              'send',
              project,
              '--to',
              who(),
              '--sender-kind',
              'human',
              '--sender-id',
              'human',
              '--subject',
              '来自 Obsidian 的消息',
              '--body',
              '-',
              remind ? '--remind' : '--silent',
            ],
            body.value,
          )
          const receipt = result.reminders?.[0]?.state
          new Notice(
            who() +
              ' · ' +
              (result.home_deliveries.includes(who()) ? '已入箱' : '请查收件记录') +
              (receipt ? ' · 提醒 ' + receipt : ''),
          )
          view.close()
        },
        true,
      )
    }).catch(explain)
  }

  function memory(owner) {
    if (!owner.api) return setup(owner)
    const view = dialog(owner, '找回一次经历'),
      el = view.contentEl
    const query = line(el, '内容', '关键词或一句原话')
    const result = el.createDiv()
    const run = async (literal) => {
      const args = ['context', 'memory']
      if (literal !== null && query()) args.push(...(literal ? ['--exact', query()] : [query()]))
      const data = await owner.api.cli(args)
      result.empty()
      for (const hit of data.results || []) {
        const row = result.createDiv()
        row.createEl('a', { text: hit.heading || path.basename(hit.file), href: hit.open })
        row.createEl('p', { text: hit.excerpt })
      }
      for (const item of data.topics || []) {
        result.createEl('p').createEl('a', {
          text: item.headings[0] || path.basename(item.file),
          href:
            'obsidian://open?path=' +
            encodeURIComponent(path.join(path.dirname(data.home), item.file)),
        })
      }
      if (!result.childNodes.length)
        result.createEl('p', { text: '没找到相符的段落。可以换个说法，或查看当天原件。' })
    }
    const controls = new Setting(el)
    action(controls, '看主题', () => run(null))
    action(controls, '逐字找', () => run(true))
    action(controls, '找相关段落', () => run(false), true)
    el.append(result)
  }

  return { Settings, setup, write, bind, newHome, memory }
}
