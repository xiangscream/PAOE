import assert from 'node:assert/strict';
import Module, { createRequire } from 'node:module';
import path from 'node:path';
import { fileURLToPath } from 'node:url';

const here = path.dirname(fileURLToPath(import.meta.url));
const pluginPath = path.resolve(here, '../obsidian/paoe-mint/main.js');
const notices = [];

class FakeElement {
  constructor(tag) {
    this.tag = tag;
    this.children = [];
    this.style = {};
    this.handlers = {};
    this.text = '';
    this.disabled = false;
  }
  setText(value) { this.text = String(value); return this; }
  empty() { this.children = []; this.text = ''; return this; }
  createDiv(cls) { const element = new FakeElement('div'); element.cls = cls; this.children.push(element); return element; }
  createEl(tag, options = {}) {
    const element = new FakeElement(tag);
    if (options.text !== undefined) element.text = String(options.text);
    if (options.cls) element.cls = options.cls;
    this.children.push(element);
    return element;
  }
  addEventListener(name, fn) { (this.handlers[name] ||= []).push(fn); }
}

class Plugin {
  constructor(app) { this.app = app; this.commands = []; this.registered = []; }
  addCommand(command) { this.commands.push(command); return command; }
  registerEvent(ref) { this.registered.push(ref); return ref; }
}
class Notice { constructor(message, timeout) { notices.push({ message: String(message), timeout }); } }
class Modal {
  constructor(app) { this.app = app; this.titleEl = new FakeElement('h2'); this.contentEl = new FakeElement('div'); this.opened = false; }
  open() { this.opened = true; this.onOpen(); }
  close() { if (!this.opened) return; this.opened = false; this.onClose(); }
  onOpen() {}
  onClose() {}
}
class Setting {
  constructor(container) { this.container = container; }
  setName(name) { this.name = name; return this; }
  addText(callback) {
    callback({
      inputEl: { type: 'text' },
      setPlaceholder() { return this; },
      setValue(value) { this.value = value; return this; },
      onChange(fn) { this.onChange = fn; return this; },
    });
    return this;
  }
  addDropdown(callback) {
    callback({
      options: {},
      selectEl: { replaceChildren() {} },
      addOptions(options) { this.options = { ...options }; return this; },
      setValue(value) { this.value = value; return this; },
      onChange(fn) { this.onChange = fn; return this; },
    });
    return this;
  }
}

const fakeObsidian = { Plugin, Notice, Modal, Setting };
const originalLoad = Module._load;
Module._load = function (request, parent, isMain) {
  if (request === 'obsidian') return fakeObsidian;
  return originalLoad.apply(this, arguments);
};
const require = createRequire(import.meta.url);
const MintPlugin = require(pluginPath);
Module._load = originalLoad;

const commands = new Map();
const workspace = {
  listeners: new Map(),
  accept: null,
  on(name, fn) { this.listeners.set(name, fn); return { name }; },
  trigger(name, arg) { if (name === 'paoe:request') this.accept = arg; },
};
const plugin = new MintPlugin({ workspace });
plugin.onload();
assert.equal(workspace.listeners.has('paoe:core'), true);
assert.equal(typeof workspace.accept, 'function');
for (const command of plugin.commands) commands.set(command.id, command);
assert.deepEqual([...commands.keys()], ['show-effective-reminders', 'schedule-review']);

const manageCalls = [];
const serviceCalls = [];
const cliCalls = [];
let cliImpl = async () => ({ ok: true });
const api = {
  vault: '/vault', plugins: '/vault/.obsidian/plugins', dir: '/plugins/main', python: '/python',
  installation: '/installation.json', source: '/source', data: '/data', catUrl: null,
  cli: async args => { cliCalls.push([...args]); return cliImpl([...args]); },
  service: async (key, action) => { serviceCalls.push([key, action]); return { running: false }; },
  manage(owner, options) { manageCalls.push({ owner, options }); },
};
workspace.accept(api);
workspace.accept(api);
assert.equal(manageCalls.length, 1);
assert.equal(manageCalls[0].owner, plugin);
assert.deepEqual(manageCalls[0].options, {
  key: 'mint', title: 'PAOE Mint · 提醒', description: '按原 TODO 检查点定时回看，并查看工位有效提醒。',
});
workspace.accept(null);
const noticesBefore = notices.length;
await commands.get('show-effective-reminders').callback();
assert.match(notices[noticesBefore].message, /未连接 PAOE 主体/);
assert.equal(cliCalls.length, 0);
assert.equal([...plugin.modals].length, 0);
workspace.accept(api);
assert.equal(manageCalls.length, 1);

const taskView = {
  ok: true, home: 'S032', focus: 'T1',
  bound: true, stopped: false, mint_paused: '测试暂停',
  presence: { home: 'S032', generation: 7, state: 'ended_error' },
  deferred: [{ reminder_key: 'mail:deferred-1', request_id: 'req-later' }],
  sleep_mail_pending: [{ mid: 'sleep-1', sender: 'S033', generation: 7 }],
  tasks: [
    {
      id: 'RUN', title: '已有任务', state: 'doing',
      checkpoints: [
        { id: 'DUE', on: 'manual', armed: true, cancelled: false, at: '2030-01-01T09:00:00+08:00', source_ref: 'Works/a.md' },
        { id: 'OLD', on: 'manual', armed: false, cancelled: true, at: '2030-01-01T09:00:00+08:00', source_ref: 'Works/old.md' },
      ],
      notify_after: [{ to: 'S033', when: 'task_done', source_ref: 'Works/out.md' }],
      source_refs: ['wait-for:S033/T2 {"condition":"插图核对"}'],
    },
    { id: 'T1', title: '短号等待任务', state: 'waiting', waiting: '等审批', checkpoints: [], notify_after: [], source_refs: [] },
  ],
};
let cancelCalls = [];
cliImpl = async args => {
  if (args[0] === 'install' && args[1] === 'detect') {
    return { ok: true, projects: { 3002: { homes: ['S032', 'S033'] }, 1001: { homes: ['S010'] } } };
  }
  if (args.join(' ') === 'mint presence-status S032 --reminders') return taskView;
  if (args[0] === 'mint' && args[1] === 'cancel') {
    cancelCalls.push([...args]);
    return { ok: true, home: 'S032', task_id: args[args.indexOf('--task') + 1], checkpoint_id: args[args.indexOf('--id') + 1] };
  }
  throw new Error('unexpected CLI call: ' + args.join(' '));
};

await commands.get('show-effective-reminders').callback();
assert.deepEqual(cliCalls.at(-1), ['install', 'detect']);
let form = [...plugin.modals][0];
assert.ok(form);
assert.deepEqual(form.controls.map(item => item.field.key), ['home']);
assert.equal(form.controls[0].field.options.S032, 'S032 · 3002');
form.controls[0].control.value = 'S032';
await form.submitForm();
assert.deepEqual(cliCalls.slice(-2), [['install', 'detect'], ['mint', 'presence-status', 'S032', '--reminders']]);
let report = [...plugin.modals].find(modal => modal.reportTitle);
assert.ok(report);
assert.match(report.reportTitle, /S032/);
assert.match(report.reportText, /异常结束/);
assert.match(report.reportText, /自动提醒已暂停 · 测试暂停/);
assert.match(report.reportText, /忙时暂缓 · mail:deferred-1/);
assert.match(report.reportText, /静默待收 · S033 · sleep-1/);
assert.match(report.reportText, /RUN · 已有任务 · 已预约/);
assert.match(report.reportText, /RUN · 已有任务 · 交付后提醒 S033/);
assert.match(report.reportText, /T1 · 短号等待任务 · 等审批/);
assert.match(report.reportText, /RUN · 已有任务 · 等 S033\/T2（插图核对）/);
assert.doesNotMatch(report.reportText, /OLD/);
assert.doesNotMatch(report.reportText, /已结束/);
assert.equal(report.actions.length, 1);
assert.match(report.actions[0].label, /取消预约 DUE（RUN）/);
await report.runAction(0);
assert.deepEqual(cancelCalls.at(-1), ['mint', 'cancel', 'S032', '--task', 'RUN', '--id', 'DUE']);
assert.ok(notices.some(item => /已取消预约：S032\/RUN · DUE/.test(item.message)));
const refreshed = [...plugin.modals].find(modal => modal.reportTitle);
assert.ok(refreshed && refreshed !== report);
refreshed.close();

const queryImpl = cliImpl;
// A local task can have reminders even before the first session is bound.
cliImpl = async args => {
  assert.equal(args[0], 'mint');
  assert.equal(args[3], '--reminders');
  return { ...taskView, home: args[2], bound: false, presence: null, mint_paused: null,
    deferred: [], sleep_mail_pending: [], tasks: [] };
};
const direct = await plugin.queryReminders('3002', 'S032');
assert.match(direct.text, /未绑定会话/);
assert.match(direct.text, /当前没有预约/);
const rooter = await plugin.queryReminders('rooter-001', { projects: {}, rooter: 'rooter-001' });
assert.match(rooter.text, /未绑定会话/);
cliImpl = queryImpl;
await assert.rejects(() => plugin.queryReminders('S999'), /已登记工位中没有 S999/);

let reviewCalls = [];
cliImpl = async args => {
  if (args[0] === 'install' && args[1] === 'detect') {
    return { ok: true, projects: { 3002: { homes: ['S032', 'S033'] } } };
  }
  if (args.join(' ') === 'mint presence-status S032 --reminders') return taskView;
  if (args.join(' ') === 'mint presence-status S033 --reminders') {
    return { ...taskView, focus: '', tasks: [
      { id: 'T2', title: '别的任务', state: 'waiting', waiting: '等同事' },
    ] };
  }
  if (args[0] === 'mint' && args[1] === 'arm') {
    reviewCalls = [...args];
    return { ok: true, task_id: args[args.indexOf('--task') + 1], checkpoint_id: args[args.indexOf('--id') + 1] };
  }
  throw new Error('unexpected review call: ' + args.join(' '));
};
await commands.get('schedule-review').callback();
form = [...plugin.modals][0];
assert.deepEqual(form.controls.map(item => item.field.key), ['home', 'task', 'localAt', 'note']);
assert.deepEqual(cliCalls.at(-1), ['install', 'detect']);
await form.choose('home', 'S032');
const taskControl = form.controls.find(item => item.field.key === 'task').control;
assert.ok(taskControl.component.options.T1.includes('等待：等审批'));
assert.ok(taskControl.component.options.RUN.includes('办理中'));
assert.ok(!('DONE' in taskControl.component.options));
assert.equal(form.control('task').value, 'T1');
await form.choose('home', 'S033');
assert.deepEqual(Object.keys(form.control('task').component.options), ['T2']);
assert.equal(form.control('task').value, 'T2');
await form.choose('home', 'S032');
assert.equal(form.control('task').value, 'T1');
form.control('task').value = 'RUN';
form.control('localAt').value = '2030-01-01T09:30';
form.control('note').value = '确认进度';
await form.submitForm();
assert.ok(reviewCalls.length);
assert.deepEqual(reviewCalls.slice(0, 5), ['mint', 'arm', 'S032', '--task', 'RUN']);
const id = reviewCalls[reviewCalls.indexOf('--id') + 1];
assert.match(id, /^review-\d{8}-\d{6}-[a-z0-9]{4}$/);
const at = reviewCalls[reviewCalls.indexOf('--at') + 1];
assert.match(at, /^2030-01-01T09:30:00[+-]\d{2}:\d{2}$/);
assert.equal(new Date(at).getTime(), new Date(2030, 0, 1, 9, 30, 0, 0).getTime());
assert.equal(reviewCalls[reviewCalls.indexOf('--source-ref') + 1], 'task:RUN');
assert.equal(reviewCalls[reviewCalls.indexOf('--note') + 1], '确认进度');
assert.ok(notices.some(item => /已预约回看：S032\/RUN/.test(item.message)));
assert.equal([...plugin.modals].length, 0);

// Existing callers with explicit CLI parameters keep the exact CLI contract.
cliImpl = async args => {
  assert.deepEqual(args, ['mint', 'arm', 'S032', '--task', 'RUN', '--id', 'custom-id',
    '--at', '2030-01-01T09:00:00+08:00', '--source-ref', 'Works/a.md', '--note', '自定义']);
  return { ok: true, task_id: 'RUN', checkpoint_id: 'custom-id' };
};
await plugin.scheduleReview({
  home: 'S032', task: 'RUN', id: 'custom-id', at: '2030-01-01T09:00:00+08:00',
  sourceRef: 'Works/a.md', note: '自定义',
});
await assert.rejects(() => plugin.scheduleReview({ home: 'S032', task: 'RUN', localAt: '2030-02-30T10:00' }),
  /有效的当地日期和时间/);
await assert.rejects(() => plugin.scheduleReview({ home: 'S032', task: 'RUN' }),
  /请选择当地日期和时间/);
assert.equal(serviceCalls.length, 0);

let calls = 0;
cliImpl = async () => { calls += 1; throw new Error('主体调用失败'); };
await commands.get('show-effective-reminders').callback();
assert.equal(calls, 1);
assert.match(notices.at(-1).message, /操作未完成：主体调用失败/);
assert.equal([...plugin.modals].length, 0);
plugin.onunload();
assert.equal([...plugin.modals].length, 0);
assert.equal(plugin.api, null);
assert.equal(serviceCalls.length, 0);

console.log('mint plugin JS contract: PASS');
