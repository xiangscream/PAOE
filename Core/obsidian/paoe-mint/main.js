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

function viewTasks(view) {
  const tasks = view && view.todo && Array.isArray(view.todo.tasks) ? view.todo.tasks
    : view && view.read_model && Array.isArray(view.read_model.tasks) ? view.read_model.tasks : [];
  return Array.isArray(tasks) ? tasks : [];
}

function taskOptionLabel(task) {
  const parts = [`${task.id} · ${task.title || '未命名任务'}`];
  const state = TASK_STATE_LABELS[task.state] || task.state;
  if (state) parts.push(`[${state}]`);
  if (task.waiting) parts.push(`等待：${task.waiting}`);
  return parts.join(' · ');
}

function taskChoices(view) {
  const tasks = viewTasks(view).filter(task => task && task.id
    && task.state !== 'done' && task.state !== 'cancelled');
  const options = {};
  for (const task of tasks) options[String(task.id)] = taskOptionLabel(task);
  const refs = [
    ...(view?.todo?.current?.context_refs || []),
    ...(view?.read_model?.current?.context_refs || []),
  ];
  const focusRef = refs.find(ref => typeof ref === 'string' && ref.startsWith('task:'));
  const focusId = focusRef ? focusRef.slice(5) : '';
  const keys = Object.keys(options);
  return {
    options: keys.length ? options : { '': '该工位暂无在办任务' },
    selected: focusId && options[focusId] ? focusId : (keys[0] || ''),
  };
}

function formatPaused(value) {
  if (value === undefined || value === null) return '未知（现有只读查询未暴露暂停标记）';
  if (typeof value === 'object') {
    const on = value.paused ?? value.enabled ?? value.active;
    const state = on === false ? '无' : '是';
    return value.reason ? `${state} · ${value.reason}` : state;
  }
  if (typeof value === 'string') return value.trim() || '是';
  return value ? '是' : '无';
}

function firstDefined(...values) {
  return values.find(value => value !== undefined);
}

function firstArray(...values) {
  return values.find(value => Array.isArray(value));
}

function formatRelation(ref) {
  if (ref.startsWith('assign:')) return `分工 ${ref.slice(7)}`;
  if (ref.startsWith('wait-for:')) {
    const body = ref.slice(9);
    const space = body.indexOf(' ');
    if (space < 0) return `等待 ${body}`;
    const target = body.slice(0, space);
    try {
      const info = JSON.parse(body.slice(space + 1));
      return info && info.condition ? `等待 ${target}（${info.condition}）` : `等待 ${target}`;
    } catch (_) {
      return `等待 ${target}`;
    }
  }
  return ref;
}

function runtimeReportLines(runtime) {
  const status = runtime && runtime.status ? runtime.status : {};
  const presenceResult = runtime && runtime.presence ? runtime.presence : {};
  const contact = status.data && status.data.contact ? status.data.contact : {};
  const presenceData = presenceResult.data || {};
  const presence = contact.session_presence || presenceData.presence || null;
  const lines = [];
  if (presence) {
    const state = presence.state || 'unknown';
    const label = PRESENCE_LABELS[state] || state;
    const generation = presence.generation !== undefined ? ` · 第 ${presence.generation} 回合` : '';
    lines.push(`真实回合：${label}（${state}）${generation}`);
  } else if (presenceResult.error) {
    lines.push(`真实回合：读取失败（${presenceResult.error}）`);
  } else {
    lines.push('真实回合：未报告');
  }
  if (presenceData.node) {
    const node = presenceData.node;
    lines.push(`休眠接续节点：任务 ${node.task_id || '?'}${node.generation !== undefined ? ` · 第 ${node.generation} 回合` : ''}`);
  }
  if (presenceData.attempt) {
    const attempt = presenceData.attempt;
    lines.push(`上次自动尝试：${attempt.status || '?'}${attempt.request_id ? ` · 请求 ${attempt.request_id}` : ''}`);
  }
  if (status.error) {
    lines.push(`工位状态：读取失败（${status.error}）`);
  } else if (status.skipped) {
    lines.push('工位状态：未查询');
  } else {
    const stopPresent = contact.stop_present;
    lines.push(`暂停（STOP）：${typeof stopPresent === 'boolean' ? (stopPresent ? '存在' : '无') : '未提供'}`);
    lines.push(`自动提醒暂停：${formatPaused(firstDefined(contact.mint_paused, contact.mintPaused,
      status.data?.mint_paused, presenceData.mint_paused, presenceData.paused))}`);
    const deliveries = Array.isArray(contact.recent_deliveries) ? contact.recent_deliveries : null;
    if (deliveries) {
      const deferred = deliveries.filter(row => row && row.state === 'deferred');
      if (!deferred.length) lines.push('忙时暂缓：无');
      for (const row of deferred) {
        lines.push(`忙时暂缓：${row.reminder_key || '?'}（${row.reason || 'deferred'}）${row.request_id ? ` · 请求 ${row.request_id}` : ''}`);
      }
    } else {
      lines.push('忙时暂缓：未提供');
    }
  }
  const sleepMail = firstArray(contact.sleep_mail_pending, contact.sleep_mail,
    status.data?.sleep_mail_pending, status.data?.sleep_mail,
    presenceData.sleep_mail_pending, presenceData.sleep_mail);
  if (sleepMail) {
    if (!sleepMail.length) lines.push('静默待收：无');
    for (const row of sleepMail) {
      if (!row) continue;
      const id = row.message_id || row.mid || '?';
      const target = row.recipient || row.home || '?';
      lines.push(`静默待收：${id} · ${row.sender || '?'} → ${target}（${row.state || 'waiting'}${row.generation !== undefined ? ` · 第 ${row.generation} 回合` : ''}）`);
    }
  } else {
    lines.push('静默待收：未知（现有只读查询未暴露待收列表，需新增 CLI 查询）');
  }
  return lines;
}

function reminderReport(view, project, home, runtime = null) {
  const tasks = viewTasks(view);
  const reminderLines = [];
  const dependencyLines = [];
  const actions = [];
  for (const task of tasks) {
    if (!task || task.state === 'done' || task.state === 'cancelled') continue;
    const label = [task.id, task.title].filter(Boolean).join(' · ') || '未命名任务';
    if (task.waiting) dependencyLines.push(`任务等待 ${label}：${task.waiting}`);
    for (const point of Array.isArray(task.checkpoints) ? task.checkpoints : []) {
      if (!point || point.cancelled) continue;
      const state = point.armed ? '已激活' : '待触发';
      reminderLines.push(`检查点 ${label} → ${point.id || '?'}（${point.on || 'manual'} · ${state}） ${point.at || ''} · ${point.source_ref || ''}`);
      if (point.id) actions.push({
        label: `取消预约 ${point.id}（${task.id}）`, home, task: task.id, id: point.id,
      });
    }
    for (const item of Array.isArray(task.notify_after) ? task.notify_after : []) {
      if (!item) continue;
      dependencyLines.push(`交付后提醒 ${label} → ${item.to || '?'}（${item.when || '?'}）${item.source_ref ? ' · ' + item.source_ref : ''}`);
    }
    for (const ref of Array.isArray(task.source_refs) ? task.source_refs : []) {
      if (typeof ref === 'string' && (ref.startsWith('wait-for:') || ref.startsWith('assign:'))) {
        dependencyLines.push(`任务依赖 ${label}：${formatRelation(ref)}`);
      }
    }
  }
  const runtimeLines = runtime ? runtimeReportLines(runtime) : [];
  const lines = [...runtimeLines, ...reminderLines, ...dependencyLines];
  const sections = [];
  if (runtimeLines.length) sections.push(`【运行事实】\n${runtimeLines.join('\n')}`);
  sections.push(`【预约】\n${reminderLines.length ? reminderLines.map((line, index) => `${index + 1}. ${line}`).join('\n') : '当前没有有效预约。'}`);
  sections.push(`【交付依赖】\n${dependencyLines.length ? dependencyLines.map((line, index) => `${index + 1}. ${line}`).join('\n') : '当前没有交付依赖。'}`);
  const title = `工位 ${home} 的有效提醒`;
  const text = `项目 ${project}\n\n${sections.join('\n\n')}`;
  return { title, text, lines, actions };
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

  async fetchHomeView(api, project, home) {
    const result = await api.cli(project === 'rooter'
      ? ['attention', 'rooter-show']
      : ['attention', 'show', project, home]);
    if (result && result.ok === false) throw new Error(result.error || '查询失败');
    return result || {};
  }

  async loadRuntimeFacts(api, project, home) {
    const statusRequest = project === 'rooter'
      ? Promise.resolve({ skipped: true })
      : api.cli(['status', project, home]).then(data => ({ data }),
        error => ({ error: (error && error.message) || String(error) }));
    const presenceRequest = api.cli(['mint', 'presence-status', home]).then(data => ({ data }),
      error => ({ error: (error && error.message) || String(error) }));
    const [status, presence] = await Promise.all([statusRequest, presenceRequest]);
    return { status, presence };
  }

  async queryReminders(home, detected) {
    const api = this.requireApi();
    if (!api) return null;
    let h = String(home || '').trim();
    let inventory = detected;
    let project = '';
    // Keep the previous explicit project+home call usable, while the UI derives
    // the project from install detect for the normal one-home path.
    if (typeof detected === 'string' && /^\d+$/.test(h) && detected.trim()) {
      project = h;
      h = detected.trim();
      inventory = null;
    }
    if (!h) throw new Error('请选择工位');
    if (!project) {
      const detected = inventory && typeof inventory === 'object'
        ? inventory : await api.cli(['install', 'detect']);
      project = projectHomes(detected)[h];
      if (!project) throw new Error(`已登记工位中没有 ${h}`);
    }
    const [view, runtime] = await Promise.all([
      this.fetchHomeView(api, project, h),
      this.loadRuntimeFacts(api, project, h),
    ]);
    return reminderReport(view, project, h, runtime);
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
      const loadChoices = async home => {
        const view = await this.fetchHomeView(api, homes[home], home);
        return taskChoices(view);
      };
      const initialHome = keys[0];
      const initial = await loadChoices(initialHome);
      this.openModal(new MintFormModal(this.app, this, {
        title: '给已有任务预约一次回看',
        fields: [
          {
            key: 'home', label: '工位', options: homeOptions(homes), value: initialHome,
            onChange: async (home, modal) => {
              const version = ++loadVersion;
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
      try { modal.close(); } catch (_) { /* UI already closed */ }
    }
    this.modals.clear();
    this.api = null;
  }
}

module.exports = MintPlugin;
