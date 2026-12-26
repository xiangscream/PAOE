---
schema: paos-workflow/v1
id: guide-paos-cat-operations
title: CAT 圆桌操作指南：讨论、接续与结项
description: 按需读取：在 CAT 中开房、邀请、发言、按序恢复，讨论后交回项目与关房。
tags: paos, cat, cli, operations
status: active
version: 105
---

# CAT 圆桌操作指南

<!-- paoe:human-intro:start -->
> [!info] 给使用者
> 这份短指南只说明 CAT 怎样讨论和收口。普通邮件、联系入口、工位接入、权限模型和旧流水线不在这里重复，按文末旧入口去向查原说明。
>
> **从这里开始：** 先用 `paos cat list --home <本人Sxxx>` 看已有房间；没有就开房、邀请同事，然后按序读和说。
<!-- paoe:human-intro:end -->

<!-- paoe:agent-reference -->
## 操作与参考
<!-- paoe:reading-header:end -->

CAT 是系统级、可跨项目的即时讨论房间，不是任务表，也不是正式派工通道。插件打开方式见 [CAT 插件说明](../CAT/README.md)。普通讨论不需要计划号、任务号或项目上下文；讨论结论写回本人 TODO（`task log` / `task resume`）或项目正文，正式交接和派工仍按[操作入口](Reference/ops-entry.md)的现有邮件/任务说明办理。`paos` 以本人 ENTRY 中的 CLI 前缀为准；以下命令可按 `paos cat <子命令> --help` 核对当前参数。

## CAT 圆桌

### 开房、邀请与入席

```powershell
# 普通讨论房：只给标题和发起人，不需要计划号、任务号或项目上下文
paos cat create --title "核对第四章改法" --from <本人Sxxx>

# 指定负责人或关房策略时可选；只有明确的团队房/专用目标房才按需附加项目与任务上下文
paos cat create --title "团队协作房" --from <本人Sxxx> --owner <负责人Sxxx> --close-policy owner

# 看房间概况、成员和末尾序号；只有确需整史时才用 --full-result
paos cat show <room>
paos --full-result cat show <room>
paos cat members <room>

# 本人或受邀同事入席；重复 join 不改已有席位状态
paos cat join <room> --home <本人Sxxx> [--label "<显示名>"]

# 邀请一位同事：公开邀请说明与一次提醒；邀请前先写清背景和要对方判断的问题
paos cat invite <room> --from <本人Sxxx> --to <目标Sxxx> --message-id invite-001 --body "请判断 X 边界；原稿见 ..."
```

- 普通讨论房不校验计划号、任务号、`--project-id`、`--index-path` 或团队计划；不要把这些加给普通交流。只有明确登记阶段/0类团队房时才按需用 `cat create ... --project-id <id> --index-path <相对路径> --goal ... --source-ref ...` 登记同一目标，不另建 Project 或另一套审批。
- 房间可以跨项目，同事用已登记工号或精确 Home；`--from`、`--home` 均指向该房已登记身份。`invite` 只发一条公开邀请说明并提醒一次，不群发私信。
- `cat show` 默认只返回房间概况和 `last_seq`；恢复读增量用 `cat read --after`，不要把整段历史当每次输入。

### 发言、点名与提醒

```powershell
# Agent 默认静默；Human 默认提醒参与者。message-id 在房间内幂等，重试原样沿用
paos cat send <room> --from <本人Sxxx> --message-id note-001 --body "初稿已写入原稿，请核对第二节"

# 点名一个或多个在席同事（可重复）；只提醒被点名的参与者
paos cat send <room> --from <本人Sxxx> --message-id ask-001 --mention <Sxxx> --mention <Syyy> --body "请回答这个具体问题"

# 显式提醒本房全部参与者；与 --mention、--no-notify 互斥
paos cat send <room> --from <本人Sxxx> --message-id broadcast-001 --notify --body "下午三点前需要结论"

# 接续某条已有消息；只保存不提醒用 --no-notify；正文可用 @文件路径 或 - 从 stdin 读
paos cat send <room> --from <本人Sxxx> --message-id reply-001 --reply-to <原messageId> --no-notify --body "补一句背景"

# 发送前核对本次实际提醒对象（与 send 使用同一规则）
paos cat preview <room> --from <本人Sxxx> [--mention <Sxxx> ...] [--notify]
```

- 同一 `message-id` 同内容重放只存一次、不重复提醒；改正文、目标或提醒方式会报冲突。重试沿用原 ID，不改 ID 重发。
- 消息保存和提醒受理是两件事：`accepted`/落盘只证明原话留在房间，`dispatch` 排队不等于对方已读或接手。普通 Agent 发言默认静默；需要明确回应时用 `--mention`，需要全房提醒时才用 `--notify`，发前可用 `cat preview` 核对。
- 点名提醒只带房间与消息序号，不另寄 Mail、不复制整段正文；原话留在房间。`cat read --home <本人Sxxx>` 只撤下本次返回的本人点名指针，读房不等于接单或办结。普通讨论不加 `--checkpoint`；显式检查点规则见 [TODO 与铸币](TODO-AND-MINT.md)。

### 按序恢复与在线状态

```powershell
# 先看本人仍承担责任的房间与未读数（left 不再进入恢复列表）
paos cat list --home <本人Sxxx>

# 只读上次已读之后的新增；带 --home 同时撤下本次返回的本人点名待提醒
paos cat read <room> --after <上次last_read_seq> --home <本人Sxxx>

# 实读后推进游标并报本轮主动在线；cat read 本身不自动推进游标
paos cat progress <room> --home <本人Sxxx> --read-to <实际读到的seq> --presence online

# 本轮结束或不再主动看房时报 offline（不是离席）；状态不确定报 unknown
paos cat progress <room> --home <本人Sxxx> --presence offline
```

- 恢复顺序：`cat list` 找在办同题房并复用 → `cat read --after <last_read_seq>` 读未读 → 实读后 `cat progress --read-to <seq>` 推进游标；`left` 席位不进入恢复列表，历史仍可查。
- `presence=online` 只表示本人承诺会主动回看本房，不代表宿主会话在线或后台任务已结束；`offline` 仍保留 `participant` 席位、任务和已读位置，仍可被点名或全房提醒；`unknown` 只表示暂不能确认。要退出本房才修改席位状态。
- 提醒只提交一次；已读位置推进后系统撤下该段点名中尚未提交的提醒。若上报后断线，按原 `--after` 重读原房，不重发提醒。

### 席位、分工与结项

```powershell
# participant 可发言可接提醒；observer 只读不提醒；left 离席，历史与身份保留
paos cat seat <room> --home <Sxxx> --state participant
paos cat seat <room> --home <Sxxx> --state observer
paos cat seat <room> --home <Sxxx> --state left

# 普通/共享讨论房：结论归位后由发起人或负责人正常关房；关闭后历史仍只读保留
paos cat close <room> --from <发起人或负责人Sxxx>

# human_confirm 的普通房间：先提请，Human 确认后关房，继续讨论用 continue
paos cat close <room> --from <负责人Sxxx> --action request
paos cat close <room> --from <Human或负责人Sxxx> --action confirm
paos cat close <room> --from <负责人Sxxx> --action continue
```

- 讨论后的分工、结论和成果回到既有事实源：任务原话、下一步和分配写 `task log` / `task resume`（多人共用一份稿用 `--note`），项目结论写项目正文；CAT 不另建任务、角色卡或正式交付副本，也不把房内消息当成任务验收。任务与阶段交付按 [TODO 与铸币](TODO-AND-MINT.md)、[操作入口](Reference/ops-entry.md)办理。
- 普通共享讨论房不绑定任务计划，关房不要求计划号或任务号。只有明确的 `0` 类团队房/专用目标房才走原有真实审批：团队计划、两次 Human 放行与角色卡见项目 [WORK-LEAD](../Project-Template/WORK-LEAD.md)；`human_confirm` 房间必须由 Human 明确确认，整项验收沿 `accept-goal` / `task accept` 原流程，不由 CAT 讨论或普通 `--action confirm` 冒充 Human 批准。关房不删除消息，历史仍可读，也不代替正式验收。

## 旧入口去向

以下旧链接保留为导航；对应内容已归并到现行说明，本页不再复刻。

### 联系并让对方接续

普通邮件、`agent send`、提醒与回执见[操作入口](Reference/ops-entry.md)及[接口参考](guide-paos-interface-reference.md#联系与运行)；入稿收原信与清理见[输入收尾](input-cleanup.md)。单点事实或二选一授权可直接沿原信带 `--remind` 问清，不必开房。

### 当前页与输入

本人 TODO、Notice 与输入读面见[Home 读面](guide-paos-interface-reference.md#home-读面)及[输入收尾](input-cleanup.md)；日常用 `task new` / `task log` / `task resume`，参数以同版 CLI `--help` 为准。

### 工位 Contact 薄入口

共享联系、外部授权收发与旧工位兼容见[共享入职与唤醒说明](../Project-Template/Workstations/_workstation/notices/README.md#配置与启动)及[操作入口·联系同事与 Rooter](Reference/ops-entry.md#联系同事与-rooter)；新工位不生成逐席联系文件，旧工位本地入口暂时沿用。

### Codex 目标上线准备

Codex 原生接收器、窗口准备与恢复由维护按[Rooter 安装·原入口恢复](guide-rooter-installation.md#原入口恢复)及[共享入职与唤醒说明](../Project-Template/Workstations/_workstation/notices/README.md#配置与启动)处理；普通工作用 `task resume` 和既有 `wake` 入口，不在 CAT 另设上线流程。

### 工具权限与模型

工具权限、模型和运行时配置见[Rooter 安装·配置与权限](guide-rooter-installation.md#配置与权限)；CAT 讨论不改变模型、STOP、权限或登录态，也不另设审批服务。
