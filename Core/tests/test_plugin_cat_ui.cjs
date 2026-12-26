'use strict';

const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');

const ROOT = path.resolve(__dirname, '..', '..');
const MAIN = path.join(ROOT, 'Core', 'obsidian', 'paoe-cat', 'main.js');
const notices = [];

class FakeElement {
  constructor(tag, doc) {
    this.tagName = String(tag).toLowerCase();
    this.ownerDocument = doc || null;
    this.children = [];
    this.parentElement = null;
    this.listeners = new Map();
    this.style = {};
    this.textContent = '';
    this.value = '';
    this.checked = false;
    this.disabled = false;
    this.type = '';
    this.placeholder = '';
    this.attrs = {};
  }

  createEl(tag, options = {}) {
    const child = new FakeElement(tag, this.ownerDocument);
    if (options.text !== undefined) child.textContent = String(options.text);
    if (options.type !== undefined) {
      child.type = String(options.type);
      child.attrs.type = child.type;
    }
    if (options.value !== undefined) child.value = String(options.value);
    if (options.placeholder !== undefined) child.placeholder = String(options.placeholder);
    if (options.attr) {
      for (const [key, value] of Object.entries(options.attr)) {
        child.attrs[key] = String(value);
        if (key === 'type') child.type = String(value);
      }
    }
    child.parentElement = this;
    this.children.push(child);
    return child;
  }

  createDiv(options = {}) {
    return this.createEl('div', options);
  }

  empty() {
    for (const child of this.children) child.parentElement = null;
    this.children = [];
    this.textContent = '';
  }

  addEventListener(type, listener) {
    if (!this.listeners.has(type)) this.listeners.set(type, []);
    this.listeners.get(type).push(listener);
  }

  setAttribute(name, value) {
    this.attrs[name] = String(value);
    if (name === 'type') this.type = String(value);
  }

  remove() {
    if (!this.parentElement) return;
    this.parentElement.children = this.parentElement.children.filter(item => item !== this);
    this.parentElement = null;
  }
}

function descendants(root) {
  const result = [];
  const walk = node => {
    for (const child of node.children || []) {
      result.push(child);
      walk(child);
    }
  };
  walk(root);
  return result;
}

function allText(root) {
  return descendants(root).map(node => node.textContent || '').join('\n');
}

function findButton(root, label) {
  return descendants(root).find(node => node.tagName === 'button' && node.textContent.includes(label));
}

function findInput(root, predicate) {
  return descendants(root).find(node => node.tagName === 'input' && predicate(node));
}

function fire(element, type) {
  assert.ok(element, `missing element for ${type}`);
  for (const listener of element.listeners.get(type) || []) listener({ target: element });
}

function click(element) {
  fire(element, 'click');
}

function setValue(element, value) {
  element.value = value;
  fire(element, 'input');
}

async function settle(view, predicate = () => true) {
  for (let index = 0; index < 80; index += 1) {
    await new Promise(resolve => setImmediate(resolve));
    if (!view.busy && predicate()) return;
  }
  assert.fail(`view did not settle; busy=${view.busy} selected=${view.selected} text=${allText(view.contentEl)}`);
}

class FakeWorkspace {
  constructor(app) {
    this.app = app;
    this.listeners = new Map();
    this.leaves = [];
    this.views = new Map();
    this.corePresent = true;
    this.coreApi = null;
    this.requests = 0;
    this.activeLeaf = null;
  }

  on(event, listener) {
    if (!this.listeners.has(event)) this.listeners.set(event, []);
    this.listeners.get(event).push(listener);
    return { event, listener };
  }

  trigger(event, ...args) {
    if (event === 'paoe:request') {
      this.requests += 1;
      const accept = args[0];
      if (this.corePresent) accept(this.coreApi);
      return;
    }
    for (const listener of [...(this.listeners.get(event) || [])]) listener(...args);
  }

  offer(api) {
    this.coreApi = api;
    for (const listener of [...(this.listeners.get('paoe:core') || [])]) listener(api);
  }

  registerView(type, factory) {
    this.views.set(type, factory);
  }

  getLeavesOfType(type) {
    return this.leaves.filter(leaf => leaf.state && leaf.state.type === type);
  }

  getLeaf(kind) {
    assert.equal(kind, 'tab');
    return new FakeLeaf(this, this.app);
  }

  async revealLeaf(leaf) {
    this.revealed = leaf;
  }

  setActiveLeaf(leaf) {
    this.activeLeaf = leaf;
  }
}

class FakeLeaf {
  constructor(workspace, app) {
    this.workspace = workspace;
    this.app = app;
    this.state = {};
    this.view = null;
    this.detached = false;
  }

  async setViewState(state) {
    this.state = { ...state };
    const factory = this.workspace.views.get(state.type);
    assert.ok(factory, `no registered view for ${state.type}`);
    this.view = factory(this);
    this.workspace.leaves.push(this);
    await this.view.onOpen();
  }

  detach() {
    if (this.detached) return;
    this.detached = true;
    this.workspace.leaves = this.workspace.leaves.filter(item => item !== this);
    if (this.view && typeof this.view.onClose === 'function') this.view.onClose();
  }
}

function loadPluginModule() {
  const code = fs.readFileSync(MAIN, 'utf8');
  const module = { exports: {} };
  const obsidian = {
    Plugin: class Plugin {
      constructor(app, manifest) {
        this.app = app;
        this.manifest = manifest;
        this.registeredViews = new Map();
        this.commands = [];
        this.ribbons = [];
        this.events = [];
        this.unloaded = false;
        const workspace = (app && app.workspace) || new FakeWorkspace(app);
        if (!app) app = { workspace };
        if (!app.workspace) app.workspace = workspace;
        this.app = app;
        this._workspace = workspace;
      }

      registerView(type, factory) {
        this.registeredViews.set(type, factory);
        this._workspace.registerView(type, factory);
      }

      addCommand(command) {
        this.commands.push(command);
        return command;
      }

      addRibbonIcon(icon, title, callback) {
        const item = { icon, title, callback };
        this.ribbons.push(item);
        return item;
      }

      registerEvent(ref) {
        this.events.push(ref);
        return ref;
      }

      onunload() {
        this.unloaded = true;
      }
    },
    ItemView: class ItemView {
      constructor(leaf) {
        this.leaf = leaf;
        this.app = leaf.app;
        this.contentEl = new FakeElement('div');
      }
    },
    Notice: class Notice {
      constructor(message) {
        notices.push(String(message));
      }
    },
  };
  const context = {
    module,
    exports: module.exports,
    require(name) {
      if (name === 'obsidian') return obsidian;
      throw new Error(`unexpected require: ${name}`);
    },
    console,
    setImmediate,
    clearImmediate,
  };
  vm.runInNewContext(code, context, { filename: MAIN });
  return module.exports;
}

function makeApi(workspace, options = {}) {
  const api = {
    vault: '/fixture/vault',
    plugins: '/fixture/vault/.obsidian/plugins',
    dir: '/fixture/vault/.obsidian/plugins/paoe-core',
    python: '/fixture/python.exe',
    installation: '/fixture/.paos/installation.json',
    source: '/fixture/.paos',
    data: '/fixture/.paos/data',
    catUrl: options.catUrl === undefined ? 'http://127.0.0.1:19999' : options.catUrl,
    calls: [],
    manageCalls: [],
    serviceCalls: [],
    failure: options.failure || null,
    rooms: options.rooms || [
      { id: 'room-old', title: '旧房间', status: 'closed', member_count: 2, message_count: 1, created_at: '2026-01-01T00:00:00Z', created_by: 'human' },
      { id: 'room-open', title: '新房间', status: 'open', member_count: 1, message_count: 2, created_at: '2026-01-02T00:00:00Z', created_by: 'human' },
    ],
    messages: options.messages || {
      'room-old': [
        { id: 'm-old', seq: 1, sender_id: 'S040', body: '历史原文', created_at: '2026-01-01T00:01:00Z' },
      ],
      'room-open': [
        { id: 'm-open', seq: 1, sender_id: 'human', body: '原房里的公开消息', created_at: '2026-01-02T00:01:00Z' },
      ],
    },
    manage(plugin, info) {
      api.manageCalls.push({ plugin, info });
    },
    service(key, action) {
      api.serviceCalls.push({ key, action });
      return Promise.resolve({ running: false });
    },
    async cli(args, stdin) {
      const call = { args: [...args], stdin };
      api.calls.push(call);
      if (api.failure) throw new Error(api.failure);
      assert.equal(args[0], 'cat');
      assert.equal(args[1], '--url');
      assert.equal(args[2], api.catUrl);
      const command = args[3];
      if (command === 'list') return { ok: true, rooms: api.rooms };
      if (command === 'show') {
        const room = api.rooms.find(item => item.id === args[4]);
        assert.ok(room, `unknown room ${args[4]}`);
        return { ok: true, room_id: room.id, summary: room };
      }
      if (command === 'read') {
        assert.equal(args[5], '--after');
        assert.equal(args[6], '0');
        return { ok: true, messages: api.messages[args[4]] || [] };
      }
      if (command === 'members') {
        return {
          ok: true,
          members: [
            { home_id: 'S040', label: '合成成员', state: 'participant' },
            { home_id: 'human', label: 'human', state: 'participant' },
          ],
        };
      }
      if (command === 'join') return { ok: true, member: { home_id: args[6] } };
      if (command === 'send') {
        const room = args[4];
        const sender = args[args.indexOf('--from') + 1];
        const list = api.messages[room] || (api.messages[room] = []);
        list.push({
          id: args[args.indexOf('--message-id') + 1],
          seq: list.length + 1,
          sender_id: sender,
          body: stdin,
          created_at: '2026-01-03T00:00:00Z',
        });
        api.rooms = api.rooms.map(item => item.id === room
          ? { ...item, message_count: list.length }
          : item);
        return { ok: true, accepted: true, message: list[list.length - 1] };
      }
      throw new Error(`unexpected command ${command}`);
    },
  };
  return api;
}

function createHarness(options = {}) {
  const PluginClass = loadPluginModule();
  const workspace = new FakeWorkspace(null);
  const app = {
    workspace,
    vault: {},
  };
  workspace.app = app;
  const plugin = new PluginClass(app, { id: 'paoe-cat', name: 'PAOE CAT' });
  return { PluginClass, plugin, workspace, app };
}

async function testNoCoreMessageAndCleanup() {
  const { plugin, workspace } = createHarness();
  workspace.corePresent = true;
  workspace.coreApi = null;
  notices.length = 0;
  plugin.onload();
  assert.equal(workspace.requests, 1);
  assert.equal(plugin.managed, false);
  await plugin.openView();
  const view = workspace.leaves[0].view;
  assert.match(allText(view.contentEl), /未检测到 PAOE 主体插件/);
  click(findButton(view.contentEl, '重新检测主体'));
  assert.equal(workspace.requests, 2);
  assert.equal(plugin.managed, false);
  assert.equal(notices.length, 0);
  plugin.onunload();
  assert.equal(workspace.leaves.length, 0);
  assert.equal(view.contentEl.children.length, 0);
}

async function testManageOnceAndNoServiceBeforeReady() {
  const { plugin, workspace } = createHarness();
  workspace.corePresent = true;
  workspace.coreApi = null;
  plugin.onload();
  await plugin.openView();
  const view = workspace.leaves[0].view;
  const api = makeApi(workspace, { catUrl: null });
  workspace.offer(api);
  assert.equal(api.manageCalls.length, 1);
  assert.equal(api.manageCalls[0].plugin, plugin);
  assert.equal(api.manageCalls[0].info.key, 'cat');
  assert.match(api.manageCalls[0].info.title, /CAT/);
  assert.match(api.manageCalls[0].info.description, /圆桌|房间|发言/);
  assert.match(allText(view.contentEl), /CAT 服务未启动/);
  assert.equal(api.calls.length, 0);
  assert.equal(api.serviceCalls.length, 0);
  workspace.offer(api);
  assert.equal(api.manageCalls.length, 1);
  assert.equal(api.calls.length, 0);
  api.catUrl = 'http://127.0.0.1:19999';
  workspace.offer(api);
  await settle(view, () => api.calls.length >= 1);
  assert.equal(api.manageCalls.length, 1);
  assert.deepEqual(api.calls[0].args, ['cat', '--url', 'http://127.0.0.1:19999', 'list']);
  assert.equal(api.serviceCalls.length, 0);
  workspace.offer(null);
  assert.match(allText(view.contentEl), /未检测到 PAOE 主体插件/);
  plugin.onunload();
  assert.equal(workspace.leaves.length, 0);
}

async function testListViewClosedAndOpenRoomActions() {
  const { plugin, workspace } = createHarness();
  const api = makeApi(workspace);
  workspace.corePresent = true;
  workspace.coreApi = api;
  plugin.onload();
  assert.equal(api.manageCalls.length, 1);
  await plugin.openView();
  const view = workspace.leaves[0].view;
  await settle(view, () => api.calls.length >= 1 && allText(view.contentEl).includes('旧房间'));
  const text = allText(view.contentEl);
  assert.match(text, /旧房间 · 已关闭/);
  assert.match(text, /新房间 · 开放/);
  assert.match(text, /房间 room-old · 成员 2 · 消息 1/);
  assert.deepEqual(api.calls[0].args, ['cat', '--url', api.catUrl, 'list']);

  click(findButton(view.contentEl, '旧房间'));
  await settle(view, () => allText(view.contentEl).includes('历史原文'));
  const closedText = allText(view.contentEl);
  assert.match(closedText, /历史原文/);
  assert.match(closedText, /合成成员（S040） · 参与/);
  assert.match(closedText, /这个房间已关闭，历史消息仍可查看。/);
  assert.equal(findButton(view.contentEl, '发言'), undefined);
  const closedCalls = api.calls.slice(-3).map(call => call.args[3]);
  assert.deepEqual(closedCalls, ['show', 'read', 'members']);
  assert.equal(api.calls.find(call => call.args[3] === 'read').args[6], '0');

  click(findButton(view.contentEl, '新房间 · 开放'));
  await settle(view, () => allText(view.contentEl).includes('原房里的公开消息'));
  const textarea = descendants(view.contentEl).find(node => node.tagName === 'textarea');
  assert.ok(textarea);
  setValue(textarea, '@不是文件');
  const send = findButton(view.contentEl, '发言');
  click(send);
  await settle(view, () => api.calls.some(call => call.args[3] === 'send' && call.stdin === '@不是文件'));
  const sendCall = api.calls.find(call => call.args[3] === 'send' && call.stdin === '@不是文件');
  assert.ok(sendCall.args.includes('--no-notify'));
  assert.equal(sendCall.args.includes('--notify'), false);
  assert.equal(sendCall.args.includes('--mention'), false);
  assert.equal(sendCall.args[sendCall.args.indexOf('--body') + 1], '-');
  assert.equal(sendCall.args[sendCall.args.indexOf('--from') + 1], 'human');
  assert.ok(sendCall.args[sendCall.args.indexOf('--message-id') + 1].startsWith('obsidian-'));
  assert.equal(api.serviceCalls.length, 0);

  // Explicit notify is passed only after the user checks the box.
  await settle(view);
  const textarea2 = descendants(view.contentEl).find(node => node.tagName === 'textarea');
  setValue(textarea2, '明确提醒');
  const checkbox = findInput(view.contentEl, node => node.type === 'checkbox');
  checkbox.checked = true;
  fire(checkbox, 'change');
  click(findButton(view.contentEl, '发言'));
  await settle(view, () => api.calls.some(call => call.stdin === '明确提醒'));
  const notifyCall = api.calls.find(call => call.stdin === '明确提醒');
  assert.ok(notifyCall.args.includes('--notify'));
  assert.equal(notifyCall.args.includes('--no-notify'), false);

  // Explicit mentions replace the all-participant notify switch.
  const textarea3 = descendants(view.contentEl).find(node => node.tagName === 'textarea');
  setValue(textarea3, '只提醒指定成员');
  const mention = findInput(view.contentEl, node => node.placeholder.includes('指定提醒成员'));
  setValue(mention, 'S040，S041');
  const checkbox2 = findInput(view.contentEl, node => node.type === 'checkbox');
  checkbox2.checked = false;
  fire(checkbox2, 'change');
  click(findButton(view.contentEl, '发言'));
  await settle(view, () => api.calls.some(call => call.stdin === '只提醒指定成员'));
  const mentionCall = api.calls.find(call => call.stdin === '只提醒指定成员');
  const mentionArgs = mentionCall.args;
  const mentionIndex = mentionArgs.indexOf('--mention');
  assert.ok(mentionIndex > 0);
  assert.deepEqual(mentionArgs.slice(mentionIndex, mentionIndex + 4), ['--mention', 'S040', '--mention', 'S041']);
  assert.equal(mentionArgs.includes('--notify'), false);
  assert.equal(mentionArgs.includes('--no-notify'), false);

  // Explicit join uses the same identity field and the CLI contract.
  const sender = findInput(view.contentEl, node => node.placeholder.includes('human 或员工号'));
  setValue(sender, 'S040');
  click(findButton(view.contentEl, '入席'));
  await settle(view, () => api.calls.some(call => call.args[3] === 'join'));
  const joinCall = api.calls.find(call => call.args[3] === 'join');
  assert.deepEqual(joinCall.args, ['cat', '--url', api.catUrl, 'join', 'room-open', '--home', 'S040', '--label', 'S040']);
  assert.equal(api.serviceCalls.length, 0);

  // A second event with the same object does not duplicate work or management.
  const callCount = api.calls.length;
  workspace.offer(api);
  await settle(view);
  assert.equal(api.calls.length, callCount);
  assert.equal(api.manageCalls.length, 1);
  plugin.onunload();
  assert.equal(workspace.leaves.length, 0);
  assert.equal(view.contentEl.children.length, 0);
}

async function testErrorsStayExplicitWithoutRetry() {
  const { plugin, workspace } = createHarness();
  const api = makeApi(workspace, { failure: 'connection refused' });
  workspace.corePresent = true;
  workspace.coreApi = api;
  plugin.onload();
  await plugin.openView();
  const view = workspace.leaves[0].view;
  await settle(view, () => allText(view.contentEl).includes('出错：'));
  const text = allText(view.contentEl);
  assert.match(text, /connection refused/);
  assert.match(text, /CAT 服务可能未启动/);
  assert.equal(api.calls.length, 1);
  const before = api.calls.length;
  await new Promise(resolve => setImmediate(resolve));
  await new Promise(resolve => setImmediate(resolve));
  assert.equal(api.calls.length, before);
  assert.equal(api.serviceCalls.length, 0);
  plugin.onunload();
}

async function main() {
  await testNoCoreMessageAndCleanup();
  await testManageOnceAndNoServiceBeforeReady();
  await testListViewClosedAndOpenRoomActions();
  await testErrorsStayExplicitWithoutRetry();
  process.stdout.write('plugin_cat_ui: 4 quick tests passed\n');
}

main().catch(error => {
  console.error(error && error.stack ? error.stack : error);
  process.exit(1);
});
