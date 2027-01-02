---
schema: paos-workflow/v1
id: guide-paos-interface-reference
title: PAOS 接口参考：本地工位、项目登记与方法库
description: Agent 无 Core HTTP 运行的本地入口；内容维护走原文件，不另建项目概览。
tags: paos, interface, reference, cli
status: active
version: 32
---

# PAOS 接口参考

<!-- paoe:human-intro:start -->
> [!info] 给使用者
> 这里是命令和字段的参考手册。已经知道要做什么、需要确认准确参数时，再查对应条目。
>
> **从这里开始：** 按下面的适用范围和步骤使用；需要执行时让 Agent 从“操作与参考”继续。
<!-- paoe:human-intro:end -->

<!-- paoe:agent-reference -->
## 操作与参考
<!-- paoe:reading-header:end -->

本页对应 Portable 的文件直连 CLI。安装位置由 `--installation-file` 或
`PAOS_INSTALLATION_FILE` 决定；参数以同版 `--help` 为准。无需启动旧 Core。

## CLI 参数、返回与错误协议

命令以当前安装 `--help`、实际 schema 与实现为准；本页提供语义和可执行入口，不自行发明新的字段合同。`--installation-file` 明确选择安装，读操作不表示业务操作成功；失败时保留 error_code/原始错误和原命令，避免按旧说明重试写入。

## Home 读面

`paos --json task activity` 一次读各席最近输入。加 `--project 3002` 只查该项目。`activity: null` 表示未提供，`at: null` 表示未见有效记录，`error` 标明读取异常。时间用 UTC。只有本人在本轮通过 `task new`、`task update --focus` 或具名 `task log <工号> <任务号> --next` 明确写回，且任务仍是当前未办结项，才显示任务号和标题。其他输入显示「本轮未关联」。按需查询，不改变在线状态或收件状态。

`paos --json task activity --summary --project 3002` 只列工位、最近输入时间 `last_input_at`、确认的任务号 `confirmed_task`、最后上报的会话状态 `state`。去掉项目参数可查全员。状态从原账本只读一次，当前绑定无匹配记录时为 `unknown`。无可信输入来源时附 `input_status: unavailable`，不能据此认定空闲。收到输入只证明宿主接纳了一条消息，无法凭此识别发言人。OpenCode 和 DSH 扩展还会核对最近模型请求的消息号。新输入尚在排队时，旧回合写回的任务不会挂给新输入。

`task resume <本人Sxxx> [TaskID]` 从当前或指定任务读回目标、原话、共用稿和近期经过；`task new <本人Sxxx> --title ... --next ... [--quote ...] [--note <共用Markdown>] [--present <作品>]` 新开一项并分配短任务号 T1、T2。单人在本人 TODO 的该任务正文记录；多人共用一份 Markdown 稿时用 `--note`，不维护独立副本。
`task log <本人Sxxx> [TaskID] --body ... [--quote ...] [--via ...] [--next ...] [--mail <原消息ID>]` 写入原话、处理、下一步或来稿；`--mail` 读取原信，成功写入任务/共用稿后自动收起原信，无需先认领。普通消息可直接 `paos agent send`，不要求先建任务号。明确的阶段交付 `stage deliver`、整项验收 `task accept`、真实入职与团队流程继续用原命令。

`orient <project> <本人Sxxx>` 仍返回身份、入口、当前任务与待处理输入的完整摘要。加 `--read` 直接读取当前Project AGENTS、可选Home AGENTS、INDEX、ENTRY、TODO原文与来源，不处理消息或修改状态。
`attention show <project> <本人Sxxx>` 读 Home 的 Current、Tasks 和 Notice；
Rooter 使用 `attention rooter-show`。`inbox` 给待处理优先的 Mail 短表，
`paos --json task digest --since 2h --project 3002` 只读变动工位的当前摘要、带时间的任务记录、明确共享的临时交付和其他原件的位置。用 `--after-seq 120` 替代时间窗可按序号继续。工位只读已登记的 TODO，摘要省去引用清单，共用稿只列位置。按标题时间筛选，不能还原被覆写的原文。默认上限 12000 字符，`truncated` 为真时缩短范围或调大 `--max-chars`。

临时协助没有任务号时，把以下三行内容写在本人 TODO 的 `# Pinned`。用实际时间、简短处理结果、原件位置和唯一块号替换示例。时间精确到秒，带时区。标题固定为“临时协助”，处理和链接写在同一行，与块号之间空一行。

```md
### 2027-01-01T09:00:00+08:00 · 临时协助
已交演示稿 [演示](Works/demo.html)

^visible-demo
```

`blocks` 中这条记录的 `kind` 为 `assistance`，`task` 为 `null`。`current` 仍是本人的当前主线。摘要只展示这条记录，不打开链接。带有隐藏注释的记录不展示。要保留为个人备注，省略共享块号。

`paos --json content changes --after 120` 按序号升序，默认每页 50 条。`has_more` 为真时用 `next_after` 作为下一页的 `--after`。读取不推进消费游标。

`paos --json mail list 1001 S001 --pending --limit 5` 只列待办。可选 `--state all|pending|handled`。默认列全部，未配对来信仍在 all 中。总数和待办数按完整邮箱统计，`count` 是本次返回数。读信不等于办结。

跨席交接首选 `paos agent send`，第一项是发件项目。`mail send` 仅作底层静默兼容。重试保留原发件项目和消息号，只需补提醒时用 `paos wake trigger`。Windows PowerShell 直接传多行参数用安装目录的 `bin/paos.ps1`。通过 `.cmd` 发多行正文请用 `--body '@正文.md'`（UTF-8）或 `--body -` 从 UTF-8 标准输入读取。

TODO 仍为 `paos-todo/v4`：身份 frontmatter、自由 Markdown 的 Pinned、Current 小字段和 Tasks 勾选列表；日常优先 `task new/log/resume`，直接维护可用 `attention todo-update/todo-write`（Rooter 使用对应 `rooter-*` 命令）。
`Current.doing` 是本人填写的可选当前动作，Markdown 中写作 `Doing`。工位与 Rooter 可用 `--set "doing=正在核对原件"` 更新，或用 `--set "doing="` 清空。成员摘要和详情读取同一原句；旧 TODO 无该字段时返回空字符串。目标、下一步和等待各自保留。
`attention takeover`、`attention handle` 等原入口保留给正式/旧流程或直接通知收口；普通来信入稿用 `task log --mail`，不需要先 takeover 或认领。没有新增原始要求、项目概览或全局待办表。

## 项目与当前口径

`project show <project>` 返回五字段 `paos-project-registry/v1` 原始登记：项目 ID、OB 根、成员工位 ID、现任 Coordinator 工位 ID（项目成员均用 Sxxx）；不返回另一份业务状态摘要。首次登记通过 `project register <project> --root <已存在绝对目录> --coordinator <现任Sxxx>`，额外成员才使用 `--home`。登记不写业务材料，不创建工位，不自动绑 Runtime；已有不同 JSON 不覆盖。
既有项目新增成员使用 `project home-add <project> <Sxxx> --expected-fingerprint <当前登记原始字节SHA-256>`。
它只追加本项目 Home，保留根路径、Coordinator 和已有成员；锁内核指纹、保留原字节备份并原子发布，失配则先回读。
同一成员用当前指纹重复执行不写入。该命令不创建 Home 或 Runtime；随后分别执行 `workstation init` 和准确本机会话的 `wake bind`。
项目最新口径是 Project Vault 中**一篇现有正文**，从 ENTRY/INDEX 或 TODO
的 `context_refs` 找到后直接读写；不强制新文件名，不复制到 Project JSON。

任务要求用 TODO 的当前目标与原输入引用表达；需要持续注意的内容放在
`# Pinned` 自由 Markdown。Tasks 的勾选标记是唯一状态来源，不再另写 `state` 字段。

## Project 经验（只读）

`project experience <project>` 原样读取该项目 `Materials/TIPS.md`。
缺失就返回具体错误，不造空模板。普通项目经验用文件/Git维护，提炼是否进入
方法库由处理 Agent 按实际复用价值判断。

## Library 资源检索

`library search <query> [--kind workflow|skill|all]` 复用本地检索器，读取登记库，
不访问 Core。结果增加 `source_path`（当前执行环境可读）与 `source_locator`（登记库稳定定位），保留原 `relative_path` 与 hash；命中后实读原件。
`library catalog` 重建派生索引，保留原始使用事件；`library skill-use` 记录使用。

## Tool 目录（只读）

`library tools` 读取已登记 Tool Catalog 的完整 Markdown。
工具目录说明用途，不能证明新机器已安装或在线。

## 安装数据根与程序根

`install show/configure` 沿既有安装描述定位 source_root、data_root 与 Libraries。
`health` 检查本机安装定位；`runtime_verified: false` 不会被改成在线声明。
换机重新建立本机 Contact；`wake bind` 必须显式提供本机 native session。

## 联系与运行

`peers/team` 只列 Project Registry 已登记且存在的 S号成员工位，现行职责从 Project `TEAM.md` 按需读取；另在 `installation_support` 列出已登记 Rooter，不伪造项目成员。未识别职责时打开返回的 `team_source`。联系人查询不探测在线，`status` 读取本人工位与 Contact，不另维护进度。

需要结构化找人时，显式使用 `team`/`peers` 的 `--summary`；默认文本与完整 JSON 保持原合同。

```text
paos --json team <project> <本人Sxxx> --summary
paos --json peers <project> <本人Sxxx> --summary
```

摘要保留名册 Identity、员工号、TEAM 职责/来源、Coordinator、可信 Current/任务计数、原件路径、联系事实和读取错误；省略 Pinned、完整 Task 与逐条 Mail/Notice 历史。详细内容仍按原路径读取。不要用 `--summary` 代替完整恢复或完整 JSON。
`agent send --remind` 保留 Mail、Notice，然后显式提醒一次；结果未知不重投。
`wake status/bind/unbind/trigger` 沿既有适配器运行。`cat` 直接访问独立 CAT 服务，
只有这些明确需要外部运行的操作才使用对应传输。

## 已退出的入口

旧 `session`/`coordinator` 生命周期代理、`home`/`ports`/`relations`/`needs-me`、
`workbench`、`tips` HTTP 接口、`project progress-update/outcomes/acceptance-check`、
`install plan/homes/rollback` 和 Core 连接配置不再出现在本片 CLI。
不是空成功，也不保留“兼容命令”。原始历史不因入口退役而删除。

Tips 原件、引用、范例继续保留；其日常整理走
日常输入整理（`<workflow_root>/Workflows/wf-meeting-audio-package.md`），不是重新建立旧 Tips 状态服务。
