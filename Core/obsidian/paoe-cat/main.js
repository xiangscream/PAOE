'use strict';

const { Plugin, ItemView, Notice } = require('obsidian');

const VIEW_TYPE = 'paoe-cat-view';
const TITLE = 'PAOE CAT 圆桌';
const NO_CORE = '未检测到 PAOE 主体插件。请先安装并启用同版 PAOE 主体插件。';
const NO_SERVICE = 'CAT 服务未启动。请在 PAOE 主体插件的服务状态中启动 CAT，再点击刷新。';

function messageOf(error) {
  if (error && typeof error.message === 'string' && error.message) return error.message;
  return String(error || '未知错误');
}

function friendlyError(error) {
  const text = messageOf(error);
  if (/ECONNREFUSED|connection refused|fetch failed|Failed to fetch|无法连接|10061/i.test(text)) {
    return `${text}（CAT 服务可能未启动，请确认后刷新）`;
  }
  return text;
}

function roomStatus(status) {
  if (status === 'open') return '开放';
  if (status === 'closed') return '已关闭';
  return String(status || '');
}

function memberState(state) {
  if (state === 'participant') return '参与';
  if (state === 'observer') return '旁听';
  if (state === 'left') return '离席';
  return String(state || '');
}

function messageId() {
  return `obsidian-${Date.now().toString(36)}-${Math.random().toString(36).slice(2, 10)}`;
}

function listOf(value) {
  return Array.isArray(value) ? value : [];
}

class CatView extends ItemView {
  constructor(leaf, plugin) {
    super(leaf);
    this.plugin = plugin;
    plugin.views.add(this);
    this._open = false;
    this._epoch = 0;
    this._api = null;
    this._catUrl = null;
    this.selected = null;
    this.rooms = [];
    this.summary = null;
    this.messages = [];
    this.members = [];
    this.error = '';
    this.flash = '';
    this.busy = false;
    this.loadingRooms = false;
    this.loadingRoom = false;
    this.draft = {
      sender: 'human',
      body: '',
      mentions: '',
      notify: false,
    };
  }

  getViewType() {
    return VIEW_TYPE;
  }

  getDisplayText() {
    return TITLE;
  }

  getIcon() {
    return 'messages-square';
  }

  async onOpen() {
    this._open = true;
    this._api = this.plugin.api;
    this._catUrl = this._api && this._api.catUrl ? this._api.catUrl : null;
    this.render();
    if (this._api && this._catUrl) await this.refreshRooms();
  }

  async onClose() {
    this._open = false;
    this._epoch += 1;
    this.busy = false;
    this.plugin.views.delete(this);
    this.contentEl.empty();
  }

  dispose() {
    this._open = false;
    this._epoch += 1;
    this.busy = false;
    this.plugin.views.delete(this);
    this.contentEl.empty();
  }

  onCore(api) {
    if (!this._open) return;
    const catUrl = api && api.catUrl ? api.catUrl : null;
    if (api === this._api && catUrl === this._catUrl) return;
    this._api = api;
    this._catUrl = catUrl;
    this._epoch += 1;
    this.busy = false;
    this.loadingRooms = false;
    this.loadingRoom = false;
    this.error = '';
    this.flash = '';
    this.render();
    if (api && catUrl) this.refreshRooms();
  }

  active(epoch) {
    return this._open && epoch === this._epoch;
  }

  render() {
    if (!this._open) return;
    const root = this.contentEl;
    root.empty();
    root.createEl('h2', { text: TITLE });
    root.createEl('p', { text: '独立圆桌，不依赖画板。' });

    if (!this._api) {
      const box = root.createDiv();
      box.createEl('p', { text: NO_CORE });
      const retry = box.createEl('button', { text: '重新检测主体', attr: { type: 'button' } });
      retry.addEventListener('click', () => this.plugin.requestCore());
      return;
    }

    if (this.plugin.manageError) {
      root.createEl('p', { text: `服务注册失败：${this.plugin.manageError}` });
    }

    if (!this._catUrl) {
      const box = root.createDiv();
      box.createEl('p', { text: NO_SERVICE });
      const retry = box.createEl('button', { text: '刷新主体状态', attr: { type: 'button' } });
      retry.addEventListener('click', () => this.plugin.requestCore());
      return;
    }

    const toolbar = root.createDiv();
    const refresh = toolbar.createEl('button', {
      text: this.loadingRooms ? '刷新中…' : '刷新房间',
      attr: { type: 'button' },
    });
    refresh.disabled = this.busy;
    refresh.addEventListener('click', () => this.refreshRooms());
    toolbar.createEl('span', { text: `  ${this._catUrl}` });

    if (this.error) root.createEl('p', { text: `出错：${this.error}` });
    if (this.flash) root.createEl('p', { text: this.flash });

    root.createEl('h3', { text: '房间' });
    if (this.loadingRooms) {
      root.createEl('p', { text: '正在读取房间…' });
    } else if (!this.rooms.length) {
      root.createEl('p', { text: '暂无房间。' });
    } else {
      const roomList = root.createDiv();
      for (const room of this.rooms) {
        const id = String(room.id || '');
        const row = roomList.createDiv();
        const button = row.createEl('button', {
          text: `${room.title || id || '（无标题）'} · ${roomStatus(room.status)}`,
          attr: { type: 'button' },
        });
        button.disabled = this.busy;
        if (id === this.selected) button.style.fontWeight = 'bold';
        button.addEventListener('click', () => this.openRoom(id));
        row.createEl('span', {
          text: `  房间 ${id} · 成员 ${room.member_count ?? 0} · 消息 ${room.message_count ?? 0}`,
        });
      }
    }

    if (this.selected) this.renderRoom(root);
  }

  renderRoom(root) {
    const title = this.summary && this.summary.title ? this.summary.title : this.selected;
    root.createEl('h3', { text: `房间：${title}` });

    if (this.loadingRoom && !this.summary) {
      root.createEl('p', { text: '正在读取原房…' });
      return;
    }

    if (this.summary) {
      const details = [`状态：${roomStatus(this.summary.status)}`, `ID：${this.selected}`];
      if (this.summary.created_by) details.push(`创建者：${this.summary.created_by}`);
      if (this.summary.created_at) details.push(`创建时间：${this.summary.created_at}`);
      root.createEl('p', { text: details.join(' · ') });
    }

    root.createEl('h4', { text: `消息（${this.messages.length}）` });
    if (this.loadingRoom) {
      root.createEl('p', { text: '正在读取消息…' });
    } else if (!this.messages.length) {
      root.createEl('p', { text: '还没有消息。' });
    } else {
      const history = root.createDiv();
      for (const message of this.messages) {
        const item = history.createDiv();
        item.createEl('div', {
          text: `#${message.seq ?? ''} ${message.sender_id || ''} ${message.created_at || ''}`.trim(),
        });
        const body = item.createEl('div', { text: String(message.body ?? '') });
        body.style.whiteSpace = 'pre-wrap';
        if (message.reply_to) {
          item.createEl('div', { text: `回复：${message.reply_to}` });
        }
      }
    }

    root.createEl('h4', { text: '成员' });
    if (this.members.length) {
      for (const member of this.members) {
        const label = member.label ? `${member.label}（${member.home_id}）` : String(member.home_id || '');
        root.createEl('div', { text: `${label} · ${memberState(member.state)}` });
      }
    } else {
      root.createEl('p', { text: '暂无成员。' });
    }

    const closed = Boolean(this.summary && this.summary.status === 'closed');
    if (closed) {
      root.createEl('p', { text: '这个房间已关闭，历史消息仍可查看。' });
    }

    const actions = root.createDiv();
    actions.createEl('h4', { text: '身份与入席' });
    const identityRow = actions.createDiv();
    identityRow.createEl('span', { text: '身份 ' });
    const senderInput = identityRow.createEl('input', {
      type: 'text',
      placeholder: 'human 或员工号/Home ID',
    });
    senderInput.value = this.draft.sender;
    senderInput.disabled = this.busy;
    senderInput.addEventListener('input', () => { this.draft.sender = senderInput.value; });
    const joinButton = identityRow.createEl('button', {
      text: this.busy ? '请稍候…' : '入席',
      attr: { type: 'button' },
    });
    joinButton.disabled = this.busy || closed;
    joinButton.addEventListener('click', () => this.joinRoom());

    if (closed) return;

    actions.createEl('h4', { text: '发言' });
    const bodyInput = actions.createEl('textarea', {
      placeholder: '写一条公开消息',
    });
    bodyInput.value = this.draft.body;
    bodyInput.rows = 4;
    bodyInput.disabled = this.busy;
    bodyInput.addEventListener('input', () => { this.draft.body = bodyInput.value; });

    const mentionInput = actions.createEl('input', {
      type: 'text',
      placeholder: '指定提醒成员（可选，逗号分隔；填写后仅提醒这些成员）',
    });
    mentionInput.value = this.draft.mentions;
    mentionInput.disabled = this.busy;
    mentionInput.addEventListener('input', () => { this.draft.mentions = mentionInput.value; });

    const notifyRow = actions.createDiv();
    const notifyBox = notifyRow.createEl('input', { type: 'checkbox' });
    notifyBox.checked = Boolean(this.draft.notify);
    notifyBox.disabled = this.busy;
    notifyBox.addEventListener('change', () => { this.draft.notify = notifyBox.checked; });
    notifyRow.createEl('span', { text: ' 提醒房间其他参与者（默认不提醒）' });

    const sendButton = actions.createEl('button', {
      text: this.busy ? '请稍候…' : '发言',
      attr: { type: 'button' },
    });
    sendButton.disabled = this.busy;
    sendButton.addEventListener('click', () => this.sendMessage());
  }

  async refreshRooms() {
    if (!this._open || this.busy || !this._api || !this._catUrl) return;
    const api = this._api;
    const url = this._catUrl;
    const epoch = this._epoch;
    this.busy = true;
    this.loadingRooms = true;
    this.error = '';
    this.flash = '';
    this.render();
    try {
      const result = await api.cli(['cat', '--url', url, 'list']);
      if (!this.active(epoch)) return;
      this.rooms = listOf(result && result.rooms);
      const keep = this.selected && this.rooms.some(room => room.id === this.selected);
      this.busy = false;
      this.loadingRooms = false;
      if (keep) {
        await this.loadRoom(this.selected);
        return;
      }
      this.selected = null;
      this.summary = null;
      this.messages = [];
      this.members = [];
      this.render();
    } catch (error) {
      if (!this.active(epoch)) return;
      this.busy = false;
      this.loadingRooms = false;
      this.error = friendlyError(error);
      this.render();
    }
  }

  openRoom(roomId) {
    if (!roomId || this.busy) return;
    this.draft.body = '';
    this.draft.mentions = '';
    this.draft.notify = false;
    this.loadRoom(roomId);
  }

  async loadRoom(roomId, flash = '') {
    if (!this._open || this.busy || !this._api || !this._catUrl || !roomId) return;
    const api = this._api;
    const url = this._catUrl;
    const epoch = this._epoch;
    this.busy = true;
    this.loadingRoom = true;
    this.error = '';
    this.flash = flash;
    this.selected = roomId;
    this.summary = null;
    this.messages = [];
    this.members = [];
    this.render();
    try {
      const base = ['cat', '--url', url];
      const show = await api.cli([...base, 'show', roomId]);
      if (!this.active(epoch)) return;
      const read = await api.cli([...base, 'read', roomId, '--after', '0']);
      if (!this.active(epoch)) return;
      let memberResult = { members: [] };
      try {
        memberResult = await api.cli([...base, 'members', roomId]);
      } catch (error) {
        if (!this.active(epoch)) return;
        this.error = friendlyError(error);
      }
      if (!this.active(epoch)) return;
      this.summary = show && show.summary ? show.summary : null;
      this.messages = listOf(read && read.messages);
      this.members = listOf(memberResult && memberResult.members);
    } catch (error) {
      if (this.active(epoch)) this.error = friendlyError(error);
    }
    if (this.active(epoch)) {
      this.busy = false;
      this.loadingRoom = false;
      this.render();
    }
  }

  async joinRoom() {
    const roomId = this.selected;
    const home = String(this.draft.sender || '').trim();
    if (!roomId || this.busy || !this._api || !this._catUrl) return;
    if (!home) {
      this.error = '请输入要入席的身份（例如 human 或 S040）。';
      this.flash = '';
      this.render();
      return;
    }
    const api = this._api;
    const url = this._catUrl;
    const epoch = this._epoch;
    this.busy = true;
    this.error = '';
    this.flash = '';
    this.render();
    try {
      await api.cli(['cat', '--url', url, 'join', roomId, '--home', home, '--label', home]);
      if (!this.active(epoch)) return;
      this.busy = false;
      await this.loadRoom(roomId, '已入席。');
    } catch (error) {
      if (!this.active(epoch)) return;
      this.busy = false;
      this.error = friendlyError(error);
      this.render();
    }
  }

  async sendMessage() {
    const roomId = this.selected;
    const sender = String(this.draft.sender || '').trim();
    const text = String(this.draft.body || '');
    if (!roomId || this.busy || !this._api || !this._catUrl) return;
    if (!sender) {
      this.error = '请输入发言身份（例如 human 或 S040）。';
      this.flash = '';
      this.render();
      return;
    }
    if (!text.trim()) {
      this.error = '请输入发言内容。';
      this.flash = '';
      this.render();
      return;
    }
    const mentions = [...new Set(
      String(this.draft.mentions || '').split(/[,，\s]+/).map(item => item.trim()).filter(Boolean),
    )];
    const api = this._api;
    const url = this._catUrl;
    const epoch = this._epoch;
    const args = [
      'cat', '--url', url, 'send', roomId,
      '--from', sender,
      '--body', '-',
      '--message-id', messageId(),
    ];
    if (mentions.length) {
      for (const target of mentions) args.push('--mention', target);
    } else if (this.draft.notify) {
      args.push('--notify');
    } else {
      args.push('--no-notify');
    }
    this.busy = true;
    this.error = '';
    this.flash = '';
    this.render();
    try {
      await api.cli(args, text);
      if (!this.active(epoch)) return;
      this.draft.body = '';
      this.draft.mentions = '';
      this.draft.notify = false;
      this.busy = false;
      await this.loadRoom(roomId, '已发言。');
    } catch (error) {
      if (!this.active(epoch)) return;
      this.busy = false;
      this.error = friendlyError(error);
      this.render();
    }
  }
}

module.exports = class PaoeCatPlugin extends Plugin {
  onload() {
    this.api = null;
    this.managed = false;
    this.manageError = '';
    this.views = new Set();
    this.accept = value => {
      const api = value && typeof value === 'object' ? value : null;
      this.api = api;
      if (api && this.managed !== api) {
        this.managed = api;
        this.manageError = null;
        try {
          if (typeof api.manage !== 'function') throw new Error('主体缺少 api.manage');
          api.manage(this, {
            key: 'cat',
            title: TITLE,
            description: '独立圆桌：查看房间、读原房并发言。',
          });
        } catch (error) {
          this.manageError = friendlyError(error);
          new Notice(`PAOE CAT 服务注册失败：${messageOf(error)}`);
        }
      }
      for (const view of [...this.views]) view.onCore(api);
    };

    this.registerView(VIEW_TYPE, leaf => new CatView(leaf, this));
    this.addCommand({
      id: 'open-paoe-cat',
      name: '打开 PAOE CAT 圆桌',
      callback: () => this.openView(),
    });
    this.addRibbonIcon('messages-square', TITLE, () => this.openView());
    this.registerEvent(this.app.workspace.on('paoe:core', this.accept));
    this.app.workspace.trigger('paoe:request', this.accept);
  }

  onunload() {
    for (const leaf of this.app.workspace.getLeavesOfType(VIEW_TYPE)) {
      try {
        leaf.detach();
      } catch (_) {
        // The workspace may already have detached the leaf during shutdown.
      }
    }
    for (const view of [...this.views]) view.dispose();
    this.views.clear();
    this.api = null;
  }

  requestCore() {
    this.app.workspace.trigger('paoe:request', this.accept);
  }

  async openView() {
    const ws = this.app.workspace;
    let leaf = ws.getLeavesOfType(VIEW_TYPE)[0];
    if (!leaf) {
      leaf = ws.getLeaf('tab');
      await leaf.setViewState({ type: VIEW_TYPE, active: true });
    }
    await ws.revealLeaf(leaf);
    if (typeof ws.setActiveLeaf === 'function') ws.setActiveLeaf(leaf, { focus: true });
  }
};
