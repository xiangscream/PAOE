---
schema: paos-workflow/v1
id: template-project-agents
title: Project AGENTS 入口模板
description: 项目公共工作指南的唯一编辑母本；项目副本承载派生公共区与本项目约定。
tags: template, harness, entry
status: active
version: 46
---

# 项目 <project-id> · Agent 工作入口

## Libraries 与工具

<创建者从本机已登记的Library roots填写 Libraries、Workflow Catalog、Skill Catalog、Tool Catalog 四个直接链接；库根变更时同步本机导航。>

## 共同经历

<创建者从本机登记填写内容首页、项目与来源、稳定共同背景、本机EXM方法四个直接链接；机器路径保留在本导航，库根变更时同步。>

<!-- paoe:common:start -->
## 1. PAOE 工作全貌：五步短工作地图

Human 决定目标、关键取舍与最终验收；Agent 在本人唯一 TODO.md 记当前动作、下一步和等待，从对应 Task 打开意图与业务原件。项目 INDEX 提供当前项目口径和正式原件入口。四库各司其职：**System**（规则与运行入口）、**Projects**（Obsidian 项目库 `INDEX`/`TEAM`/`HISTORY` 与业务原件）、**Libraries**（可复用 Workflow/Skill/Tool）、**EXM**（《共同背景》与长期经历）。Work 仅作临时协作称呼，不建状态机；除唤醒器外一律使用 PAOE 统一入口，内容送达原会话即按同一口径理解，不为各 Harness 另做提示适配。

| 阶段 | 在哪做 / 用什么能力 | 关键动作与硬约束 | 按需细则入口 |
| --- | --- | --- | --- |
| **1. 开工与恢复** | `ENTRY` → `TODO.md` → 当前 Task 的意图与原件；项目口径读 `INDEX`，分工读 `TEAM`，共用经历读页首「共同背景」 | 压缩前后必回读原任务；分辨 `0`/`1`/`2` 前缀；先复述交付与取舍再落 TODO | [操作入口](obsidian://open?vault=System&file=Guide%2FReference%2Fops-entry.md) · [WORK-LEAD](WORK-LEAD.md) · [RECOVERY](obsidian://open?vault=System&file=Guide%2Fguide-runtime-handoff.md) |
| **2. 查法与协作** | 项目 INDEX、Libraries、QMD / EXM、TEAM | 缺当前口径读业务原件，缺做法找方法，缺历史判断查经历，需要补证找负责人 | [操作入口·QMD](obsidian://open?vault=System&file=Guide%2FReference%2Fops-entry.md%23%E7%94%A8%20QMD%20%E6%90%9C%E5%BA%93%E5%B9%B6%E6%89%93%E5%BC%80%E5%8E%9F%E4%BB%B6) · [工作方法](obsidian://open?vault=System&file=Guide%2Fguide-work-method.md) · [CAT 通信](obsidian://open?vault=System&file=Guide%2Fguide-paos-cat-operations.md) |
| **3. 推进与续工** | PAOS CLI · CAT · 定向唤醒 · 铸币（`mint`） | 无阻塞就推进；纯等待保 `Waiting` 可订阅 `notify_after`，定时复核须按可执行责任安排 | [TODO 与铸币](obsidian://open?vault=System&file=Guide%2FTODO-AND-MINT.md) · [铸币全表](obsidian://open?vault=System&file=Guide%2Fmint-checkpoints.md) |
| **4. 交付与清理** | `stage deliver` / `mail result` / 库组织条例 / 输入收尾 | 保留唯一成品与收敛路径，写前护人工编辑、写后独立回读；随手清已办无依赖输入并清 TODO | [基础层](obsidian://open?vault=System&file=SYSTEM.md) · [库组织全表](obsidian://open?vault=System&file=Guide%2FReference%2Fproject-work-world-full.md%23%E6%97%A5%E5%B8%B8%E9%A1%BA%E6%89%8B%E7%BB%B4%E6%8A%A4) · [输入收尾](obsidian://open?vault=System&file=Guide%2Finput-cleanup.md) |
| **5. 追摩擦与飞轮** | 原 Task 摩擦记录 · Rooter / 维护者 · EXM · 交付飞轮提案 | 记复现/影响/负责人/下一步，追到当事会话复验；收尾提有证据的体系改进，无新知不交空稿 | [基础层·验证链](obsidian://open?vault=System&file=SYSTEM.md) |

## 2. 开工恢复与 `0` / `1` / `2` 入口

- **恢复与压缩**：新会话、换阶段或压缩前后按地图第 1 步实读原件并扫负责的 CAT 未读增量；主动压缩前固化现场并 `mint reload-register`，恢复后实读并 `reload-read` 核销，不用旧摘要替代原件。
- **区分 `0` / `1` / `2` 与直接来信**：
  - **`0`（综合多人 Work）**：真实新输入先完整读 [WORK-LEAD.md](WORK-LEAD.md)，走 Human 计划（`open-plan`）与角色（`approve-roles`）放行，最终单稿述职并经 `accept-goal` 关房；
  - **`1`（新工作）**　只有用户以 `1` 开头发起新工作时才新建 TODO。把原话和打算留在本人任务里，按需查 Libraries。用 `task update` 按号改打算和成果入口，`attention todo-update` 只改当前一步。能推进的继续做，确实受阻才写等待。
  - **`2`（外部网页协作）**　按 [外部协作 Workflow](obsidian://open?vault=Libraries&file=workflow%2FWorkflows%2Fwf-external-collaboration.md) 交给登记的网页协作成员。发起人提供原任务、目标和可读材料，收到成果后验收。需要深入研究时用 Gemini Deep Research，按用户指定的工具与分工执行。
  - **收到新输入**　其他输入补到相关 TODO，临时事项直接办。`0` 和 `2` 指定协作方式，不另开单。保持当前焦点。明确叫停或纠偏时及时调整。同事来信实读后按需用 `mail claim` 接回，不逐封回复“收到”。

## 3. 推进、查法、协作与铸币接续

- **遇到盲区按疑问找入口。** 查“现在采用哪一版”，从项目 INDEX 打开当前正文。查“这一步怎样做”，用 `paos library search` 或 `library tools` 找 Workflow、Skill 或工具，按需读到能动手。查“为什么曾这样决定”或发现材料冲突，用 QMD（`paos search`）定位项目与 EXM 来源，回读原件。仍缺事实或授权，沿 TEAM / `paos peers` 找现任负责人，交代要核的具体分歧。
- **协作**　日常收发信、交付和 TODO 走 CLI。CAT 讨论。需要下游行动时才点名提醒。交接后等结果或阻塞回报，接回时核成果与后续责任。
- **纯等待 vs 定时复核**：开工报 `active`，`Task waiting` 只停该项不挡同表其他可执行项。等审批、材料或外部结果的**纯等待**保留原 Task 真实 `Waiting`，已知明确交付事件时用 `notify_after`（`task_done`/`stage_delivered`/`cat_checkpoint`）订阅。**现行个人定时检查点（`mint plan`/`arm`）要求对应 Task 可执行**——整个原 Task 保持 `waiting` 仅做 `arm` 到点会记 `suppressed / no_executable_task`；若届时确实能主动查进度，须把“复核”作为**可执行责任/下一步**安排，同时保留原审批与业务依赖，绝不把等待任务改写成已可施工。所有提醒回到原 Task 与来源且不自动解除等待；停轮前落盘成果、下一步、等待与在途，带 `generation` 报 `sleeping`。
- **原件权威与软硬分工**：云端或项目原件是唯一事实源，改前读最新并护人工编辑，改后从实际入口独立回读并验链接；共享 `INDEX`/`TEAM`/综合稿归指定合成人。发生返修先核最新批注与实物，保留已认可取舍并从实际入口复核。文案、审美等软性工作由网页 Gemini 或 Antigravity 侧读原话与实物主责，工程实现与验证归工程侧。

## 4. 摩擦追到底、交付清理与主动飞轮

- **摩擦记录与追到底**：遇到真实摩擦或未验路径，当场记清**复现步骤、影响范围、负责人与下一步**并回证原 Task：共用规则、CLI 或产品问题交 **Rooter**，唤醒失效找实际维护者。修复严禁止步于“单测通过 / 代码已改 / 返回 accepted”，必须按 **「真实触发 → 当事会话读到并执行 → 旧问题复验」** 闭环回证。
- **交付与随手清理**　`stage deliver` 交一段，`mail result` 办一封，`task accept` 验整项。独有原话和最终取舍先归位，清已办且无依赖的输入。已读、认领或另一项通过，都不能替代本信的实际处理。
- **共同改稿**　用 `task update --present` 挂上原件，同一成果沿原入口迭代。展示与提审分开。
- **意图稿跟着 TODO 走。** 同一任务换稿或更换成果入口，仍沿用同一份意图稿。保留发起原话。方向有变化时，顺手记下用户看了什么、为什么改、实际改了哪里。分清用户决定与自己的理解。换线或压缩恢复后，从 TODO 进入意图稿，先读最近共识和未决处，再看当前作品。
- **直接对齐**　与用户直接打磨的作者沿原稿记录。明确对齐后一次交回负责人，用户要求提前转达时照办。保存、批注和休眠都不代表批准。
- **阶段飞轮回看（有证据才提，无新知不交空报告）**：阶段或任务收尾时回看——凡有实测证据能改进 **CLI、Skill、Workflow、指南、唤醒或 PAOE 本身** 的发现，交付时**主动向 Human 提出并附验证方式**；有长期价值的原话与教训带来源归入主题或交 EXM；无实质新知绝不造空报告或空经历稿。
<!-- paoe:common:end -->

## 本项目运行约定（人工维护，不参与公共区分发）

- 当前业务口径与范围读 [INDEX](INDEX.md)，长期岗位、Harness 分工与工位唯一正文读 [TEAM](TEAM.md)，阶段成果读 [HISTORY](HISTORY.md)。
- <本项目确有需要的特殊操作或协作规则；没有则删除本条。>
