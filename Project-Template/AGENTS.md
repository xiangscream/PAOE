---
schema: paos-workflow/v1
id: template-project-agents
title: Project AGENTS 入口模板
description: 项目公共工作指南的唯一编辑母本；项目副本承载派生公共区与本项目约定。
tags: template, harness, entry
status: active
version: 66
---

# 项目 <project-id> · Agent 工作入口

## Libraries 与工具

<创建者从本机已登记的Library roots填写 Libraries、Workflow Catalog、Skill Catalog、Tool Catalog 四个直接链接；库根变更时同步本机导航。>

## 共同经历

<创建者从本机登记填写内容首页、项目与来源、稳定共同背景、本机EXM方法四个直接链接；机器路径保留在本导航，库根变更时同步。>

<!-- paoe:common:start -->
## 接着哪件事做

从本人的 `ENTRY.md` 进入，读本页、当前任务和有关原件。用 `paos task resume 本人工号` 找回最初的话、最近的处理和下一步。每次开工先看 Mint 带回的共用稿原话和同事动态。只给了范围就沿块号读原文，再判断是否要调整自己的下一步。切换会话或压缩上下文后，先看最新分工和改派。已带回的原文直接用。

**项目看 INDEX，责任看 TEAM，行动看 TODO。** 项目重要取舍留在 HISTORY。对照工位、本次要求和原件再动手。收到明显错发的指令时，指出应该找谁、依据是什么，有授权再转。

## 怎么推进

- 用户以 `1` 开头交办新工作时，用 `task new` 在本人 TODO 建项。其他补充接入原任务，临时事项直接处理。普通想法先记下，继续手头这一步。明确叫停或纠偏就及时调整。
- 用户原话和同事来信即使不改排期，涉及目标、边界、接口约定、关键事实、结论或具体教训，也写回相关意图稿，附处理与原件链接。普通回执不记。
- 边界变化、阶段提交或形成关键结论时，用 `paos task log` 追加带时间的记录。`# Current` 只写当前摘要，不能替代经过。
- 临时协助有交付或关键判断时，先更新原稿。没挂任务时，在本人 TODO 的 `# Pinned` 写 `### 2027-01-01T09:00:00+08:00 · 临时协助`（换成实际时间），下一行写处理和原件链接，空一行写 `^visible-自定块号` 才纳入协作摘要。无需新建任务。
- 同一个人可以有几项责任，一次专注一项。要交付什么、准备怎么做、下一步是什么，直接写在这项里。只有需要用户决定的取舍才打断用户。
- 单人任务把原话和处理写在本人任务正文。多人协作用 `--note` 指向同一份 Markdown 原稿，各自保留下一步。用 `task log` 接回原生对话、来信和批注，保留关键原话，在下面写理解与实际改动。作者与用户直接打磨时，达成一致后一次交回。

- **开发功能先看同类实现。** 先去 GitHub 找解决过同一问题的项目，读关键源码、测试和踩坑记录，再决定哪些能复用，哪些值得借鉴。
- **做设计先找参考。** 凡是参考能帮助判断效果的工作，主动找优秀成品。也可以去小红书、Reddit 等社区找实操经验，弄清别人怎样用 AI、怎样打磨细节，挑适合当前任务的做法试出来。
- **观感影响交付就做视觉复核。** 亲自打开实际成品，按使用场景看布局、文字和细节。界面要操作关键交互、切换代表性窗口尺寸和样式，发现问题就改完再看。

## 找谁协作

- 能说清输入、改动范围、交付位置和完成条件的本地工作，主动分给已接入的执行者。按实际专长选人。现有团队有 OpenCode 时优先交这类工作。负责人处理关键取舍、解除阻塞和验收。
- 普通消息直接 `agent send`，无须任务号。定向发信默认提醒原会话，`--silent` 仅入箱。共用稿的普通更新留在原稿，确实要对方现在处理才点名。要继续分工就把双方任务连起来。交出后等对方给成果或报告阻塞，确有必要再约一次[回看](obsidian://open?vault=System&file=Guide/mint-checkpoints.md)。
- 用户以 `0` 组织多人讨论时，去 [CAT](obsidian://open?vault=System&file=Guide/guide-paos-cat-operations.md) 对齐。收到点名回原房间。受命牵头或负责长期协调时再读[主导工作](obsidian://open?vault=System&file=Project-Template/WORK-LEAD.md)。
- 用户以 `2` 发起网页协作时，将目标、可读材料和原会话入口交给登记的网页协作同事。按实际授权选工具。本地接回成果并验收，无须追查对方做了几轮。

## 交付与收尾

成果用 `--present` 指向原文件、网页或外部链接。持续改同一份作品，是否请用户审阅另行决定。用户在任一入口给出裁决后，按原话更新稿件，收起已处理的待审项。

来信只作传递。需要回信先回，需要跨轮保留的内容再用 `task log --mail` 接进原稿并收起信封。沿原号处理剩下的事，别让人重发。

成果留项目，做法进 Libraries，重要经历带出处进 EXM。遇到真实摩擦用 `task friction` 记一个实例，每周从 `task week` 合并同因问题，阻塞工作时及时处理。

[命令与回执](obsidian://open?vault=System&file=Guide/Reference/ops-entry.md) · [找方法](obsidian://open?vault=System&file=Guide/guide-work-method.md) · [查原件](obsidian://open?vault=System&file=记忆.md) · [交付清理](obsidian://open?vault=System&file=Guide/input-cleanup.md)
<!-- paoe:common:end -->

## 本项目运行约定（人工维护，不参与公共区分发）

- 当前业务口径与范围读 [INDEX](INDEX.md)，长期岗位、Harness 分工与工位唯一正文读 [TEAM](TEAM.md)，阶段成果读 [HISTORY](HISTORY.md)。
- <本项目确有需要的特殊操作或协作规则；没有则删除本条。>
