'use strict';

const { Plugin, Notice, Modal, Setting } = require('obsidian');

const KEY = 'mint';
const TITLE = 'PAOE Mint · 提醒';
const DESCRIPTION = '按原 TODO 检查点定时回看，并查看工位有效提醒。';

function reminderReport(result, project, home) {
  const tasks = result && result.todo && Array.isArray(result.todo.tasks)
    ? result.todo.tasks : [];
  const lines = [];
  for (const task of tasks) {
    if (!task || task.state === 'done' || task.state === 'cancelled') continue;
    const label = [task.id, task.title].filter(Boolean).join(' · ') || '未命名任务';
    for (const point of Array.isArray(task.checkpoints) ? task.checkpoints : []) {
      if (!point || point.cancelled) continue;
      const state = point.armed ? '已激活' : '待触发';
      lines.push(`检查点 ${label} → ${point.id || '?'}（${point.on || 'manual'} · ${state}） ${point.at || ''} · ${point.source_ref || ''}`);
    }
    for (const item of Array.isArray(task.notify_after) ? task.notify_after : []) {
      if (!item) continue;
      lines.push(`交付后提醒 ${label} → ${item.to || '?'}（${item.when || '?'}）${item.source_ref ? ' · ' + item.source_ref : ''}`);
    }
  }
  const title = `工位 ${home} 的有效提醒`;
  const text = lines.length
    ? `项目 ${project}\n\n${lines.map((line, index) => `${index + 1}. ${line}`).join('\n')}`
    : `项目 ${project}\n\n当前没有有效的定时或交付提醒。`;
  return { title, text, lines };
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
    for (const field of this.config.fields) {
      const control = { value: field.value || '' };
      new Setting(this.contentEl)
        .setName(field.label)
        .addText(text => {
          text.setPlaceholder(field.placeholder || '').setValue(control.value);
          text.onChange(value => { control.value = value; });
        });
      this.controls.push({ field, control });
    }
    const buttons = this.contentEl.createDiv('paoe-mint-buttons');
    const cancel = buttons.createEl('button', { text: '取消' });
    cancel.addEventListener('click', () => this.close());
    this.submit = buttons.createEl('button', { text: this.config.submitLabel, cls: 'mod-cta' });
    this.submit.addEventListener('click', () => this.submitForm());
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
  constructor(app, title, text) {
    super(app);
    this.reportTitle = title;
    this.reportText = text;
  }

  onOpen() {
    this.titleEl.setText(this.reportTitle);
    this.contentEl.empty();
    const body = this.contentEl.createEl('pre', { text: this.reportText });
    body.style.whiteSpace = 'pre-wrap';
    body.style.userSelect = 'text';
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

  openReport(title, text) {
    this.openModal(new MintReportModal(this.app, title, text));
  }

  async queryReminders(project, home) {
    const api = this.requireApi();
    if (!api) return null;
    const p = String(project || '').trim();
    const h = String(home || '').trim();
    if (!p || !h) throw new Error('请填写项目号和工位号');
    const result = await api.cli(['attention', 'show', p, h]);
    if (result && result.ok === false) throw new Error(result.error || '查询失败');
    return reminderReport(result, p, h);
  }

  async scheduleReview(values) {
    const api = this.requireApi();
    if (!api) return null;
    const source = values || {};
    const home = String(source.home || '').trim();
    const task = String(source.task || '').trim();
    const id = String(source.id || '').trim();
    const at = String(source.at || '').trim();
    const sourceRef = String(source.sourceRef || '').trim();
    const note = String(source.note || '').trim();
    for (const [value, label] of [[home, '工位号'], [task, '任务号'], [id, '检查点 ID'],
      [at, '回看时间（带时区 ISO 时间）'], [sourceRef, '来源引用']]) {
      if (!value) throw new Error(`请填写${label}`);
    }
    const args = ['mint', 'arm', home, '--task', task, '--id', id, '--at', at,
      '--source-ref', sourceRef];
    if (note) args.push('--note', note);
    const result = await api.cli(args);
    if (result && result.ok === false) throw new Error(result.error || '预约失败');
    new Notice(`已预约回看：${home}/${task} · ${id}`, 5000);
    return result;
  }

  openReminderQuery() {
    if (!this.requireApi()) return;
    this.openModal(new MintFormModal(this.app, this, {
      title: '查看工位有效提醒',
      fields: [
        { key: 'project', label: '项目号', placeholder: '例如 3002' },
        { key: 'home', label: '工位号', placeholder: '例如 S032' },
      ],
      submitLabel: '查看',
      onSubmit: async values => {
        const report = await this.queryReminders(values.project, values.home);
        this.openReport(report.title, report.text);
      },
    }));
  }

  openReviewForm() {
    if (!this.requireApi()) return;
    this.openModal(new MintFormModal(this.app, this, {
      title: '给已有任务预约一次回看',
      fields: [
        { key: 'home', label: '工位号', placeholder: '例如 S032' },
        { key: 'task', label: '已有任务号', placeholder: '例如 T1' },
        { key: 'id', label: '检查点 ID', placeholder: '例如 review-1' },
        { key: 'at', label: '回看时间', placeholder: '2030-01-01T09:00:00+08:00' },
        { key: 'sourceRef', label: '来源引用', placeholder: 'Works/原稿.md 或 mail:消息号' },
        { key: 'note', label: '提醒说明（可选）', placeholder: '一句话说明回看时要做什么' },
      ],
      submitLabel: '预约',
      onSubmit: async values => { await this.scheduleReview(values); },
    }));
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
