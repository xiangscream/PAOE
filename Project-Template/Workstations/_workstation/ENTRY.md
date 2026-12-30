---
schema: paos-workflow/v1
id: template-workstation-entry
title: Workstation ENTRY 母本
description: 本人运行定位与业务入口；规则引用项目公共正文，机器配置引用本机登记。
tags: template, workstation, entry
status: active
version: 28
---

# {{staff_number}} · 个人工位入口

## 1. 流程约束与复工

共同运行规则见 [项目 AGENTS](../../AGENTS.md)。
- **日常接手与续工**：用本工位 CLI 前缀执行 `task resume {{staff_number}}` 接回当前任务；新开一项用 `task new`，记原话或用 `task log --mail` 入稿收原信，普通消息直接 `agent send`。
- **Codex Desktop 完整恢复**：需要读取整套入口与准备接收器时，执行下方 CLI 前缀加 `orient {{project_id}} {{staff_number}} --resume`。
- **其他 Harness 完整恢复**（Antigravity / OpenCode / DSH 等）：执行 `orient {{project_id}} {{staff_number}} --read`。

完整阅读返回内容后，按 [本人 TODO](TODO.md) 的当前任务与下一步接续。恢复失败时保留原始报错并沿现有维护入口排查，不影响先处理可独立完成的工作。

| 目标内容 | 快捷入口 |
| --- | --- |
| 当前目标、下一步与成果记录 | [本人 TODO](TODO.md) |
| 项目当前业务口径与同事分工 | [INDEX](../../INDEX.md) · [TEAM 本人条目](../../TEAM.md#{{staff_anchor}}) · {{project_history_link}} |
| 来信原文与通知处理状态 | `mailbox/` · `paos inbox` / `mail read` |
| 唤醒、CAT 开房、Libraries 与 EXM 命令速查 | {{guide_index_link}} · {{ops_link}} |
| 查相似经历与旧决定 | [共同背景与 EXM 检索入口](../../AGENTS.md#共同经历) |
| 查找方法与工具能力 | 从[项目 AGENTS 的 Libraries 入口](../../AGENTS.md#libraries-与工具)找方法和本机工具 |

首次入职按 {{onboarding_link}} 完成真实入职与验收；日常任务与普通消息可直接使用，不等待私有联系文件或 Rooter 代办。

---

## 2. 本机运行入口

- **Harness**：待本人填写实际运行宿主（如 Antigravity App / Codex Desktop / OpenCode / DSH）。
- **命令环境**：待本人填写实际 Shell 环境（PowerShell / WSL）；PowerShell 请保持 UTF-8 编码。
- **PAOE 桌面版**：Windows 独立桌面是发行主线（Obsidian 仅作普通笔记，旧插件版已收起）；PAOE 主体（含唤醒）、Mint、CAT、System 画板、Dot 桥随桌面使用，CLI 与原画板共用，不要求预设账号、全部启用或私有服务。
- **提醒接入（按需）**：按本人实际宿主沿 {{onboarding_link}} 接入；新工位不生成逐席私有脚本或联系副本，未接入不影响 CLI 任务和普通消息。模型与 STOP 沿已有配置。
- **安装描述**：{{installation_file}}
- **方法库配置**：{{library_roots_config}}
- **CLI 完整调用前缀**：

{{cli_block}}

---

## 3. 业务基础信息

- **员工号**：`{{home_id}}`；**Project**：{{project_id}}
- **Project 根**：{{project_root}}
- **本人工位**：{{home_path}}

岗位职责由 TEAM 维护，业务口径由 INDEX 定位，行动状态由本人 TODO 维护；产出成果写回项目原件。
