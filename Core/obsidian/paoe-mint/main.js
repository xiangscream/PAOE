'use strict';

const { Plugin, Notice, Modal, Setting } = require('obsidian');

const KEY = 'mint';
const TITLE = 'PAOE Mint · 提醒';
const DESCRIPTION = '按原 TODO 检查点定时回看，并查看工位有效提醒。';

const TASK_STATE_LABELS = { todo: '待办', doing: '办理中', waiting: '等待', done: '已结束', cancelled: '已取消' };
const PRESENCE_LABELS = { active: '活跃', sleeping: '休眠', ended_error: '异常结束' };

function pad(value) {
  return String(value).padStart(2, '0');
}

function localDateTimeToIso(value) {
  const text = String(value || '').trim();
  const match = /^(\d{4})-(\d{2})-(\d{2})T(\d{2}):(\d{2})(?::(\d{2}))?$/.exec(text);
  if (!match) throw new Error('请选择当地日期和时间');
  const [year, month, day, hour, minute] = match.slice(1, 6).map(Number);
  const second = Number(match[6] || 0);
  const date = new Date(year, month - 1, day, hour, minute, second, 0);
  if (Number.isNaN(date.getTime()) || date.getFullYear() !== year || date.getMonth() !== month - 1
      || date.getDate() !== day || date.getHours() !== hour || date.getMinutes() !== minute
      || date.getSeconds() !== second) {
    throw new Error('请填写有效的当地日期和时间');
  }
  const offset = -date.getTimezoneOffset();
  const sign = offset >= 0 ? '+' : '-';
  const absolute = Math.abs(offset);
  const zone = `${sign}${pad(Math.floor(absolute / 60))}:${pad(absolute % 60)}`;
  return `${year}-${pad(month)}-${pad(day)}T${pad(hour)}:${pad(minute)}:${pad(second)}${zone}`;
}

function newReviewId(date = new Date()) {
  const stamp = `${date.getFullYear()}${pad(date.getMonth() + 1)}${pad(date.getDate())}-`
    + `${pad(date.getHours())}${pad(date.getMinutes())}${pad(date.getSeconds())}`;
  const suffix = Math.random().toString(36).slice(2, 6).padEnd(4, '0');
  return `review-${stamp}-${suffix}`;
}

function projectHomes(detected) {
  const homes = {};
  const projects = detected && detected.projects && typeof detected.projects === 'object'
    ? detected.projects : {};
  for (const [project, item] of Object.entries(projects)) {
    for (const home of Array.isArray(item && item.homes) ? item.homes : []) {
      const value = String(home || '').trim();
      if (value && !homes[value]) homes[value] = String(project);
    }
  }
  if (detected?.rooter) homes[detected.rooter] = 'rooter';
  return homes;
}

function homeOptions(homes) {
  return Object.fromEntries(Object.entries(homes).map(([home, project]) => [home, `${home} · ${project}`]));
}

function taskChoices({ tasks, focus }) {
  const options = {};
  for (const task of tasks) {
    const state = TASK_STATE_LABELS[task.state];
    const hint = task.waiting ? '等待：' + task.waiting : state;
    options[task.id] = [task.id, task.title, hint].filter(Boolean).join(' · ');
  }
  const first = Object.keys(options)[0];
  if (!first) return { options: { '': '该工位暂无在办任务' }, selected: '' };
  return { options, selected: options[focus] ? focus : first };
}

// This view never opens an inbox. All the relevant facts come from a
// single read for the selected home, including those with no bound session.
function runtimeLines(view) {
  const state = view.presence?.state;
  const session = view.bound ? PRESENCE_LABELS[state] || '暂无回合记录' : '未绑定会话';
  const lines = ['会话 · ' + session];
  if (view.stopped) lines.push('已停用唤醒');
  if (view.mint_paused !== null) lines.push(['自动提醒已暂停', view.mint_paused].filter(Boolean).join(' · '));
  if (view.deferred.length) lines.push('忙时暂缓 · ' + view.deferred.map(item => item.reminder_key).join('、'));
  for (const item of view.sleep_mail_pending) {
    lines.push('静默待收 · ' + item.sender + ' · ' + item.mid);
  }
  return lines;
}

function reminderReport(view, project, home) {
  const appointments = [], links = [], actions = [];
  for (const task of view.tasks) {
    const label = [task.id, task.title].filter(Boolean).join(' · ');
    if (task.waiting) links.push(label + ' · ' + task.waiting);
    for (const point of task.checkpoints) {
      if (point.cancelled) continue;
      const state = point.armed ? '已预约' : '待触发';
      appointments.push([label, state, point.id, point.at, point.note || point.source_ref].filter(Boolean).join(' · '));
      actions.push({ label: '取消预约 ' + point.id + '（' + task.id + '）', home, task: task.id, id: point.id });
    }
    for (const item of task.notify_after) {
      links.push(label + ' · 交付后提醒 ' + item.to + (item.source_ref ? ' · ' + item.source_ref : ''));
    }
    for (const ref of task.source_refs) {
      if (ref.startsWith('assign:')) links.push(label + ' · 交给 ' + ref.slice(7));
      if (ref.startsWith('wait-for:')) {
        const [who, details] = ref.slice(9).split(/ (.*)/s);
        const reason = details && JSON.parse(details).condition;
        links.push(label + ' · 等 ' + who + (reason ? '（' + reason + '）' : ''));
      }
    }
  }
  const lines = runtimeLines(view);
  lines.push('', '预约', ...(appointments.length ? appointments : ['当前没有预约。']));
  if (links.length) lines.push('', '正在等的事', ...links);
  return { title: home + ' · ' + project, text: lines.join('\n'), actions };
}

class MintFormModal extends Modal {
  constructor(app, plugin, config) {
    super(app);
    this.plugin = plugin;
    this.config = config;
    this.controls = [];
    this.busy = false;
  }

  onOpen() {
    this.titleEl.setText(this.config.title);
    this.contentEl.empty();
    this.controls = [];
    for (const field of this.config.fields) {
      const control = { value: field.value || '', component: null };
      const setting = new Setting(this.contentEl).setName(field.label);
      if (field.options) {
        const keys = Object.keys(field.options);
        if (!control.value) control.value = keys[0] || '';
        setting.addDropdown(dropdown => {
          control.component = dropdown;
          dropdown.addOptions(field.options).setValue(control.value);
          dropdown.onChange(value => { this.choose(field.key, value); });
        });
      } else {
        setting.addText(text => {
          if (field.inputType && text.inputEl) text.inputEl.type = field.inputType;
          text.setPlaceholder(field.placeholder || '').setValue(control.value);
          text.onChange(value => { control.value = value; });
        });
      }
      this.controls.push({ field, control });
    }
    const buttons = this.contentEl.createDiv('paoe-mint-buttons');
    const cancel = buttons.createEl('button', { text: '取消' });
    cancel.addEventListener('click', () => this.close());
    this.submit = buttons.createEl('button', { text: this.config.submitLabel, cls: 'mod-cta' });
    this.submit.addEventListener('click', () => this.submitForm());
  }

  control(key) {
    const item = this.controls.find(entry => entry.field.key === key);
    return item ? item.control : null;
  }

  setOptions(key, options, value) {
    const item = this.controls.find(entry => entry.field.key === key);
    if (!item) return;
    item.field.options = options;
    const keys = Object.keys(options);
    item.control.value = value && Object.prototype.hasOwnProperty.call(options, value) ? value : (keys[0] || '');
    const dropdown = item.control.component;
    if (dropdown) {
      if (dropdown.selectEl && typeof dropdown.selectEl.replaceChildren === 'function') {
        dropdown.selectEl.replaceChildren();
      }
      dropdown.addOptions(options);
      dropdown.setValue(item.control.value);
    }
  }

  async choose(key, value) {
    const item = this.controls.find(entry => entry.field.key === key);
    if (!item) return;
    item.control.value = value;
    if (typeof item.field.onChange === 'function') {
      try {
        await item.field.onChange(value, this);
      } catch (error) {
        new Notice(`操作未完成：${(error && error.message) || error}`, 7000);
      }
    }
  }

  async submitForm() {
    if (this.busy) return;
    this.busy = true;
    if (this.submit) this.submit.disabled = true;
    try {
      const values = {};
      for (const { field, control } of this.controls) {
        values[field.key] = String(control.value || '').trim();
      }
      await this.config.onSubmit(values);
      this.close();
    } catch (error) {
      new Notice(`操作未完成：${(error && error.message) || error}`, 7000);
    } finally {
      this.busy = false;
      if (this.submit) this.submit.disabled = false;
    }
  }

  onClose() {
    this.contentEl.empty();
  }
}

class MintReportModal extends Modal {
  constructor(app, title, text, actions = []) {
    super(app);
    this.reportTitle = title;
    this.reportText = text;
    this.actions = actions;
    this.busy = false;
    this.actionButtons = [];
  }

  onOpen() {
    this.titleEl.setText(this.reportTitle);
    this.contentEl.empty();
    const body = this.contentEl.createEl('pre', { text: this.reportText });
    body.style.whiteSpace = 'pre-wrap';
    body.style.userSelect = 'text';
    this.actionButtons = [];
    for (let index = 0; index < this.actions.length; index++) {
      const row = this.contentEl.createDiv('paoe-mint-action');
      const button = row.createEl('button', { text: this.actions[index].label, cls: 'mod-warning' });
      button.addEventListener('click', () => this.runAction(index, button));
      this.actionButtons.push(button);
    }
  }

  async runAction(index, button = null) {
    const action = this.actions[index];
    if (!action || this.busy) return;
    this.busy = true;
    if (button) button.disabled = true;
    try {
      await action.run();
      this.close();
      if (typeof action.reload === 'function') await action.reload();
    } catch (error) {
      new Notice(`操作未完成：${(error && error.message) || error}`, 7000);
      if (button) button.disabled = false;
    } finally {
      this.busy = false;
    }
  }

  onClose() {
    this.contentEl.empty();
  }
}

class MintPlugin extends Plugin {
  onload() {
    this.api = null;
    this.managed = false;
    this.modals = new Set();
    this.addCommand({
      id: 'show-effective-reminders',
      name: '查看工位有效提醒',
      callback: () => this.openReminderQuery(),
    });
    this.addCommand({
      id: 'schedule-review',
      name: '给已有任务预约一次回看',
      callback: () => this.openReviewForm(),
    });
    const accept = api => this.acceptCore(api);
    this.registerEvent(this.app.workspace.on('paoe:core', accept));
    this.app.workspace.trigger('paoe:request', accept);
  }

  acceptCore(api) {
    if (!api || typeof api !== 'object') {
      this.api = null;
      return;
    }
    this.api = api;
    if (this.managed === api) return;
    this.managed = api;
    if (typeof api.manage === 'function') {
      api.manage(this, { key: KEY, title: TITLE, description: DESCRIPTION });
    } else {
      new Notice('PAOE 主体缺少服务管理接口。', 6000);
    }
  }

  requireApi() {
    if (!this.api || typeof this.api.cli !== 'function') {
      new Notice('未连接 PAOE 主体。请先启用本库的 PAOE 主体插件。', 6000);
      return null;
    }
    return this.api;
  }

  openModal(modal) {
    const original = modal.onClose.bind(modal);
    modal.onClose = () => {
      this.modals.delete(modal);
      original();
    };
    this.modals.add(modal);
    modal.open();
  }

  openReport(title, text, actions = []) {
    this.openModal(new MintReportModal(this.app, title, text, actions));
  }

  openReminderReport(report, detected) {
    const actions = (report.actions || []).map(item => ({
      label: item.label,
      run: () => this.cancelReminder(item.home, item.task, item.id),
      reload: async () => {
        const fresh = await this.queryReminders(item.home, detected);
        this.openReminderReport(fresh, detected);
      },
    }));
    this.openReport(report.title, report.text, actions);
  }

  async queryReminders(home, detected) {
    const api = this.requireApi();
    if (!api) return null;
    // The original command allowed an explicit project and home.
    let project;
    if (typeof detected === 'string') {
      [project, home] = [home, detected];
    } else {
      project = projectHomes(detected || await api.cli(['install', 'detect']))[home];
    }
    if (!project) throw new Error('已登记工位中没有 ' + home);
    const view = await api.cli(['mint', 'presence-status', home, '--reminders']);
    return reminderReport(view, project, home);
  }

  async scheduleReview(values) {
    const api = this.requireApi();
    if (!api) return null;
    const source = values || {};
    const home = String(source.home || '').trim();
    const task = String(source.task || '').trim();
    const localRaw = String(source.localAt || source.when || '').trim();
    const atRaw = String(source.at || '').trim();
    const note = String(source.note || '').trim();
    for (const [value, label] of [[home, '工位'], [task, '已有任务']]) {
      if (!value) throw new Error(`请填写${label}`);
    }
    if (!localRaw && !atRaw) throw new Error('请选择当地日期和时间');
    const at = localRaw ? localDateTimeToIso(localRaw)
      : (/(?:Z|[+-]\d{2}:\d{2})$/.test(atRaw) ? atRaw : localDateTimeToIso(atRaw));
    const id = String(source.id || '').trim() || newReviewId();
    const sourceRef = String(source.sourceRef || '').trim() || `task:${task}`;
    const args = ['mint', 'arm', home, '--task', task, '--id', id, '--at', at,
      '--source-ref', sourceRef];
    if (note) args.push('--note', note);
    const result = await api.cli(args);
    if (result && result.ok === false) throw new Error(result.error || '预约失败');
    new Notice(`已预约回看：${home}/${task} · ${id}`, 5000);
    return result;
  }

  async cancelReminder(home, task, id) {
    const api = this.requireApi();
    if (!api) return null;
    const result = await api.cli(['mint', 'cancel', home, '--task', task, '--id', id]);
    if (result && result.ok === false) throw new Error(result.error || '取消失败');
    new Notice(`已取消预约：${home}/${task} · ${id}`, 5000);
    return result;
  }

  async openReminderQuery() {
    const api = this.requireApi();
    if (!api) return;
    try {
      const detected = await api.cli(['install', 'detect']);
      const homes = projectHomes(detected);
      if (!Object.keys(homes).length) throw new Error('当前安装没有已登记的工位');
      this.openModal(new MintFormModal(this.app, this, {
        title: '查看工位有效提醒',
        fields: [{
          key: 'home', label: '工位', options: homeOptions(homes),
        }],
        submitLabel: '查看',
        onSubmit: async values => {
          const report = await this.queryReminders(values.home, detected);
          this.openReminderReport(report, detected);
        },
      }));
    } catch (error) {
      new Notice(`操作未完成：${(error && error.message) || error}`, 7000);
    }
  }

  async openReviewForm() {
    const api = this.requireApi();
    if (!api) return;
    try {
      const detected = await api.cli(['install', 'detect']);
      const homes = projectHomes(detected);
      const keys = Object.keys(homes);
      if (!keys.length) throw new Error('当前安装没有已登记的工位');
      let loadVersion = 0;
      const loadChoices = async home =>
        taskChoices(await api.cli(['mint', 'presence-status', home, '--reminders']));
      // Never read a colleague's tasks just because their name happens to be first.
      const initialHome = keys.length === 1 ? keys[0] : '';
      const initial = initialHome ? await loadChoices(initialHome)
        : { options: { '': '先选工位' }, selected: '' };
      this.openModal(new MintFormModal(this.app, this, {
        title: '给已有任务预约一次回看',
        fields: [
          {
            key: 'home', label: '工位', options: initialHome ? homeOptions(homes) : { '': '选择工位', ...homeOptions(homes) }, value: initialHome,
            onChange: async (home, modal) => {
              const version = ++loadVersion;
              if (!home) return modal.setOptions('task', { '': '先选工位' }, '');
              modal.setOptions('task', { '': '正在读取任务…' }, '');
              try {
                const loaded = await loadChoices(home);
                if (version !== loadVersion) return;
                modal.setOptions('task', loaded.options, loaded.selected);
              } catch (error) {
                if (version === loadVersion) {
                  modal.setOptions('task', { '': `读取任务失败：${(error && error.message) || error}` }, '');
                }
                throw error;
              }
            },
          },
          { key: 'task', label: '在办任务', options: initial.options, value: initial.selected },
          { key: 'localAt', label: '当地日期和时间', inputType: 'datetime-local' },
          { key: 'note', label: '说明（可选）', placeholder: '一句话说明回看时要做什么' },
        ],
        submitLabel: '预约',
        onSubmit: async values => { await this.scheduleReview(values); },
      }));
    } catch (error) {
      new Notice(`操作未完成：${(error && error.message) || error}`, 7000);
    }
  }

  onunload() {
    for (const modal of [...this.modals]) {
      modal.close();
    }
    this.modals.clear();
    this.api = null;
  }
}

module.exports = MintPlugin;
