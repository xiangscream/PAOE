---
schema: paos-workflow/v1
id: ops-entry
title: 操作入口：按目的找命令
description: 定位本人工作、已登记资源、同事与安装级 Rooter；使用现有文件和联系入口。
tags: ops, operations, entry
status: active
version: 49
---

# 操作入口

<!-- paoe:human-intro:start -->
> [!info] 给使用者
> 已经知道要做什么、只想找到操作入口时，查这张导航。具体命令和步骤会链接到对应说明。
>
> **从这里开始：** 按下面的适用范围和步骤使用；需要执行时让 Agent 从“操作与参考”继续。
<!-- paoe:human-intro:end -->

<!-- paoe:agent-reference -->
## 操作与参考
<!-- paoe:reading-header:end -->

`paos`代表当前安装入口：已有Home读本人ENTRY，尚无Home读[已安装机器首次使用](../../UPGRADE.md#已安装机器上的首次使用)。先按目的选入口，只读必要章节；不从命令名称猜协议或手工拼消息文件。

## 常用 CLI 速查

以下速查沿当前System的正式联络与检查点入口。先从本人 ENTRY 确认项目号、员工号与 CLI 前缀。将下列变量换成本次实际值，各小节按需使用。

~~~powershell
$paos = Join-Path $env:USERPROFILE '.paos/bin/paos.cmd'
$project = '3004'    # 发起方所在项目
$me = 'S042'         # 本人员工号
$peer = 'S043'       # 本次接手人
$targetProject = '3004'  # 接手人所在项目，查对方唤醒状态时用
~~~

### 恢复、收件与记录

接手正式工作时用 `task resume` 接回当前任务，写清交付和下一步；新开一项用 `task new` 分配短任务号。简单小事直接办；需要现成方法时先看 Libraries 的标题与用途，匹配再读必要小节。普通消息直接 `agent send`，无需任务号或先认领。

| 要做的事 | PowerShell 命令 | 读回或下一步 |
| --- | --- | --- |
| 接续当前任务 | `& $paos task resume $me` | 读回本人当前任务、原话/共用稿与下一步；没有当前任务时明确指定任务号。需要完整 AGENTS/INDEX/ENTRY 时再按 Harness 用 `orient ... --read`（Codex 原 Desktop 用 `--resume`）。 |
| 新开一项 | `& $paos task new $me --title '核对讲稿' --next '读开头三段' [--note 'Works/草稿.md'] [--present 'Works/讲稿.md']` | 自动分配短号 T1、T2。单人在 TODO 内记录；多人共用一份 Markdown 原稿才带 `--note`，不另维护副本。 |
| 记原话、处理和下一步 | `& $paos task log $me $taskId --via '用户原话' --quote '原话' --body '已核对的改动' --next '下一步'` | 写入任务正文或同一份共用稿；省略任务号和 `--next` 时沿用当前任务并保留已有下一步。 |
| 来信入稿并收原信 | `& $paos inbox $project $me`，`& $paos mail read $project $me $mailId`，再执行 `& $paos task log $me $taskId --mail $mailId --body '处理'` | 普通消息可直接读后办理；要接入任务原话时用 `--mail`，写入成功后原信自动收起，不需要先 claim，也不要求任务号才能收普通消息。 |
| 普通消息直发 | `& $paos agent send $project --to $peer --subject '核对原稿' --body '...'` | 无需先建任务号；需要下游行动时按送达规则提醒。 |
| 找协作者 | `& $paos peers $project $me --summary` | 按员工号和职责选择接手人。 |
| 明确阶段交付 | `& $paos stage deliver $me --task $taskId --id $deliveryId --artifact $artifact --result '本段结果' --next '下一步'` | 保留原阶段交付流程与回执；整项验收用 `task accept`。 |
| 处理普通通知 | `& $paos attention handle $project $me $noticeId --resolution '已处理' --action-ref $artifact` | 用于不需入稿自动收信的普通通知收口；`$artifact` 填实际成果或记录路径。 |

日常直接用 `task new/log/resume` 和普通消息；`mail claim/result`、`attention todo-update/todo-write` 等保留给明确的原专项流程或直接维护，不作为普通交流的前置。

### 铸币检查点接续

开工接回共用稿由 Mint 自动处理。诊断时用 `& $paos --json mint shared-status $me` 查看上次送到本端的原稿位置。查看不会推进读点。需要找回遗失块号时看[原稿定位](../mint-checkpoints.md#共用稿有了新内容)。

从[Mint 提醒与原会话接续](../mint-checkpoints.md)查看已有预约与上游通知。已接入自动登记的工位无需手报。只想稍后查看一次，用 `mint arm` 即可。

| 要做的事 | 命令 | 使用时机 |
| --- | --- | --- |
| 无自动登记时报告开工 | `paos mint presence <本人Sxxx> --session <原会话ID> --state active` | 保存回执中的 `generation`。 |
| 无自动登记时报告休眠 | `paos mint presence <本人Sxxx> --session <同一原会话ID> --state sleeping --generation <本轮序号>` | 先写好成果、下一步和等待，再使用本轮开工回执的序号。 |
| 回读本人会话状态 | `paos mint presence-status <本人Sxxx>` | 核对原会话状态和回合序号。若本轮已选续工项，回读任务和原请求号。Rooter 使用本人登记 Home。 |
| 原有条件触发安排 | `paos mint plan <本人Sxxx> --task <TaskID> --id <检查点ID> --on claim\|doing\|stage --at <带时区时间> --source-ref <原件>` | 在该次接手、进入doing或阶段交付前登记；`--on`只选一个值。 |
| 直接预约到时回看 | `paos mint arm <本人Sxxx> --task <TaskID> --id <检查点ID> --at <带时区时间> --source-ref <原件>` | 等待中的任务只提醒核对交付。 |
| 取消一个预约 | `paos mint cancel <本人Sxxx> --task <TaskID> --id <检查点ID>` | 改期先取消原点，再用新ID预约。 |
| 暂停／恢复本人铸币接续 | `paos mint pause <本人Sxxx> --reason "暂停原因"`；`paos mint resume <本人Sxxx>` | 保留其他联系能力；resume不移除原STOP。 |

### 阶段来源、增量与主题关系

`stage deliver` 沿原 Task 交成果与意图；来源可位于本人项目或本机已登记的其他 Project。跨项目使用准确原件路径，未登记目录不自动纳入。

| 要做的事 | 命令 | 结果 |
| --- | --- | --- |
| 看本人消费位置与积压 | `paos content status <本人Sxxx>` | 返回已消费序号、成果入口及待处理数；只读。 |
| 接着读尚未消费的变化 | `paos content changes --home <本人Sxxx> --limit 20` | 从已提交游标继续；显式 `--after N` 可回看。 |
| 查变化与交付原文 | `paos content show <seq>` | 普通保存记路径和版本。显式交付和已有快照可回读原文。没留正文时显示 `not_captured`，不以当前文本冒充过去。 |
| 正文写回后提交进度 | `paos content consume <本人Sxxx> --through <seq> --result-ref <成果>` | 只有成果实际存在才提交；读取或整理失败时不推进。 |
| 沿主题找有依据的联系 | `paos context related <本人Sxxx> --project 3005 --source Topics/产品与Agent协作.md --depth 1 --limit 8` | 从原页派生直接关系和反向关系，保留理由、来源及原作者表述；不另建图数据库。 |

主题正文的“相关经历”或“相关主题”节用命名 Markdown 链接开头的列表项，链接后写关系含义、理由、来源和归属。工具原样返回说明，不替作者推断因果；反向关系由读取时派生。节点预算只控制展开，命中后仍须回读当前原件。心得沿同一内容观察与检索入口，不新建索引服务。

### 用 QMD 搜库并打开原件

| 要找什么 | 命令 |
| --- | --- |
| System 指南 | `paos search "铸币 检查点"` |
| 当前或已知项目 | `paos search "CAT 任务房" --home <本人Sxxx>` 或 `paos search "创作方向" --project 3006` |
| Libraries 的方法与工具 | `paos search "文档 编辑" --scope methods` |
| EXM 经历 | `paos search "共同经历" --scope experience --experience-view topics` |

默认搜关键词。有 `--home` 或 `--project` 时默认查该项目。显式重复 `--scope` 可合并几个范围。想不起原词时可在有向量覆盖的范围选 `--mode semantic`，兼顾两种匹配选 `--mode hybrid`。查 EXM 原话用 `originals`，按日期用 `daily`。用 `--json` 读取结果与各范围覆盖。打开命中原件的对应行，再沿正文链接继续读。索引仅留副本时，沿库入口找到现行原件。

维护者用 `paos context collections <本人Sxxx>` 核对集合，安装级工位可额外指定 `--project`。公共 System 集合与项目、Libraries、EXM 复用已登记的 QMD。按日常维护合批处理索引刷新和已获准的向量更新。

### 保存已选会话原话

用 `paos context originals --format <格式> --session <原生会话ID> --project <来源项目> --exm-project <经历库项目> --input <已选原件> --page <经历库内来源页>` 接入已授权导出或已保存的 API 页。四种格式为 `codex-rollout`、`opencode-v2`、`dsh-export`、`antigravity-transcript`；DSH 支持正常导出的 ZIP 或 JSONL。

Codex、OpenCode 和 Antigravity 需 `--origins <JSON>` 按原生消息 ID 给出已核的 `kind`、`evidence_ref`，不以 user 外观认定本人发言；DSH 沿原生 source.kind。来源不明或正文被裁剪时返回具体缺口，不写正文或推进游标。只读选定范围，不扫描全账号；Codex/Antigravity 可用 `--start-line`、`--end-line`，OpenCode 可用 `--select-message`。

Codex JSONL 选择 `event_msg/item_completed` 中的 `UserMessage` 行与原生消息 ID；同文字的相邻 `response_item` 行不作为本入口的原话记录。`saved=0` 本身不表示已经收录；目标来源页中已有这份原话及对应修订，才记为幂等复读。

来源页追加完整文字、修订和附件定位，游标留 Data。用同一会话、项目、工作归组和页续读；`saved=0` 不改页面。正常中断后复跑会识别已落盘的修订，先保存原话再提交位置。保护已有人工文字，并保留来源页的修订标记以便恢复。没有新材料不造新稿，主题归类仍由 EXM 整理者判断。

### 派工与唤醒

新交付一次完成存信和提醒。准备好 UTF-8 原文，将文件路径赋给 `$bodyFile`。本次消息 ID 在重查同一交付时沿用。

~~~powershell
$mailId = 'handoff-' + [guid]::NewGuid().ToString('N')
& $paos --json agent send $project --to $peer --sender-kind agent --sender-id $me --subject '请接续本轮任务' --body ('@' + $bodyFile) --message-id $mailId --remind
# 挂入发件人已有 Task，并从原信收件回执查看接手、结果与等待解除（不改本人 Current）
& $paos mail track $project $me $mailId --task $taskId
& $paos mail task-status $project $me $taskId
& $paos mail status $project $mailId
~~~

回执中 `native_accepted` 表示原生端受理。被唤醒者读原文后及时回发起人。已有原信，且需在明确失败修复后补一次提醒时，用下列命令；结果不明时先看原交付状态。

~~~powershell
& $paos --json status $project $me --message-id $mailId
& $paos --json wake status $targetProject $peer
& $paos wake trigger $targetProject $peer --source-id $mailId --prompt "请读取原邮箱中的 $mailId，接续原任务并回告。"
~~~

### 开 CAT 房间并组织讨论

先查本人相关房间与未读增量，有同题房就复用；新议题需要多方对焦或开放共写时再创建。CAT 是系统级房间，入席与点名使用员工号。完整细则与任务房参数见 [CAT 圆桌](../guide-paos-cat-operations.md#cat-圆桌)。

~~~powershell
# 恢复时先扫本人负责的房间与未读位置，实读后推进游标
& $paos cat list --home $me
$room = '<列表中本次要接续的实际房间 ID>'
$lastReadSeq = [int] '<列表返回的 last_read_seq>'
& $paos cat read $room --after $lastReadSeq
$lastSeq = [int] '<本次实际读到的末条 seq，无新增则沿用 last_read_seq>'
& $paos cat progress $room --home $me --presence online --read-to $lastSeq
# 新建房间（Human 任务房用 --close-policy human_confirm --owner <负责人> --project-id <id> --index-path <相对路径>）
& $paos --json cat create --title '本轮协作议题'
$room = '<上一步返回的实际房间 ID>'
& $paos cat join $room --home $me
# 邀请一位新同事入席并提醒一次
$inviteMsg = 'invite-' + [guid]::NewGuid().ToString('N')
& $paos cat invite $room --from $me --to $peer --body '请加入本房，针对 X 边界给实操判断。' --message-id $inviteMsg
# Agent 普通发言默认静默；点名一位或多位在席同事用 --mention（可重复，离线目标也可唤醒）
$noteMsg = 'note-' + [guid]::NewGuid().ToString('N')
& $paos cat send $room --from $me --body '初稿已落盘，欢迎随时看。' --message-id $noteMsg
$askMsg = 'ask-' + [guid]::NewGuid().ToString('N')
& $paos cat send $room --from $me --mention $peer --reply-to $inviteMsg --body '这里二选一你更倾向哪边？' --message-id $askMsg
~~~

- **停止主动看房记离线（非离席）**：`& $paos cat progress $room --home $me --presence offline`（保留席位与已读位置，区别于 `seat --state left`）。
- **预览收件人 / 关房**：`& $paos cat preview $room --from $me --mention $peer`；任务房负责人提请关闭用 `& $paos cat close $room --from $me --action request`（须 Human `--action confirm` 才关），小房可自行关。
- **看成员 / 转旁听**：`& $paos cat members $room`；`& $paos cat seat $room --home $me --state observer`。显式群提醒 `--notify` 与 `--mention`、`--no-notify` 互斥，由 Human 主动选择。

### 从 Libraries 找方法，从 EXM 找经历

~~~powershell
& $paos --json library search '录音' --kind workflow --limit 3
& $paos --json library search 'feishu-cli' --kind skill --limit 3
$tools = & $paos --json library tools | ConvertFrom-Json
$tools.raw_markdown -split '\r?\n' | Select-String -SimpleMatch 'lark-cli'
~~~

读命中项的 `source_path`，用原件里的步骤。工具目录支持整页读取，可在输出中筛选工具名。要找本项目已确认的 Tips，用 `& $paos project experience $project`。

从项目 AGENTS 的「共同经历」进入本机 EXM 方法，取得检索脚本路径。从本机 PAOE 根目录查已登记的 EXM 脚本。

~~~powershell
$exm = '<从本机 EXM 方法取得的完整脚本路径>'
& $exm search '充电站' -c exm -n 5 --format json                 # 名称或术语已知
& $exm query '少量抽样导致遗漏长录音中的产品讨论' -c exm --no-rerank -n 8 --format json
& $exm get 'qmd://exm/Daily/2026-10-19.md' --full-path  # 换成所选结果的 file
~~~

先读事件原文和后续纠偏，再决定其适用范围。例中，10 月 19 日的记录解释了为什么要覆盖完整时段再判断是否有业务讨论。

## 其他操作与专项说明

| 目的 | 入口 |
| --- | --- |
| 命令环境：PowerShell中文输出 | [UTF-8文本环境](../guide-tool-pitfalls.md#powershell-utf-8)，与CLI放在同一段调用 |
| Codex 本人复工 | 从原 Desktop 运行 `orient <project> <本人Sxxx> --resume`，同时恢复本人接收器和读取 AGENTS、INDEX、ENTRY、TODO。Rooter 用 `attention rooter-show --resume`。见[上线准备](../guide-paos-cat-operations.md#codex-目标上线准备) |
| 读取恢复原文 | `orient <project> <本人Sxxx> --read` 读取现行 AGENTS、INDEX、ENTRY、TODO，再读本轮原输入。仅查摘要时省略 `--read` |
| 找 Workflow、Skill、Tool 或项目经验 | [工作入口·按需寻找资源](../guide-work-method.md#按需寻找资源) |
| 找同事、咨询或交付 | [联系同事与 Rooter](#联系同事与-rooter) |
| 读待处理输入 | `inbox <project> <本人Sxxx>` / `mail list/read` |
| 记录本人已读 | 实读后用 `attention read <project> <本人Sxxx> <notice>`；Rooter 用 `attention rooter-read <notice>`。标读不代替处理输入或完成任务 |
| 接手与更新 | `attention takeover` / `todo-update` / `todo-write` / `handle`；[当前页与输入](../guide-paos-cat-operations.md#当前页与输入) |
| 共享联系/外部授权收发 | [工位Contact薄入口](../guide-paos-cat-operations.md#工位-contact-薄入口)：主体 `paos_contact_entry.py --installation-file <路径> --home <Sxxx> status/prepare/send/notify`；新工位不生成逐席联系文件，旧工位本地入口沿用 |
| 查联系或原消息结果 | `status <project> <本人Sxxx>` / `wake status <project> <本人Sxxx>`；已发信使用 `status ... --message-id <原ID>` |
| 加入已有项目、创建新工位 | [项目和工位创建](../../Project-Template/README.md#新项目和工位的创建) |
| 配置本人唤醒器 | 按实际宿主使用 PAOE 主体 GUI 或 `paos wake` 系列；说明书见 [共享入职与唤醒说明](../../Project-Template/Workstations/_workstation/notices/README.md#配置与启动)；旧工位本地 notices 脚本沿用 |
| 项目定位 / 首次登记 | `project show` / `project register --root --coordinator`；不创建项目管理状态 |
| 安装定位或库路径异常 | `install show` / `library roots show` / `health`；[Rooter 安装](../guide-rooter-installation.md) |
| 对话、日会、Tips 归位 | 日常输入整理（`<workflow_root>/Workflows/wf-meeting-audio-package.md`） |

## 联系同事与 Rooter

项目成员先用 `paos peers <本人项目ID> <本人Sxxx>` 找已登记同事；职责/专长来自项目 `TEAM.md` 的现行成员小节，CLI 未识别时直接打开其 `team_source.path`。返回值的 `installation_support` 单独列出安装级 Rooter（如已登记）；Rooter 不属于 Project 成员，也不需要创建 rooter 项目。普通任务和消息不依赖 Rooter；仅安装、唤醒或运行异常时按需联系。联系人读面不探测在线状态，无法证明对方已接手。

项目 Agent 向已登记 Rooter 提交一个需要接续的新请求，使用已有高层入口：

```sh
paos agent send <本人项目ID> --to <Rooter Sxxx> --sender-kind agent --sender-id <本人Sxxx> --subject "安装协助" --body @<UTF-8短请求文件> --message-id <本次唯一ASCII标识> --remind
```

这里第一个位置参数是本次发送的项目上下文，不是 Rooter 的项目 ID。目标由安装登记解析；不要改成 `mail send rooter`，也不要直接往猜测的 Rooter mailbox 写文件。普通项目 Agent 联系其他已登记同事（包括跨项目）仍用 `agent send <本人项目ID> --to <目标Sxxx>`，不把目标项目 ID 填在第一个位置；发现目标不在当前 TEAM 时，通过已知项目或 Coordinator 取得准确员工号，不遍历其他项目库。完整参数使用同版 `agent send --help`。

只检查 Rooter 的联系配置可用 `paos wake status rooter <Rooter Sxxx>`：此处 `rooter` 是现有 wake 命令的位置参数，目标实际沿安装级 Home 解析，不表示要登记一个 rooter 项目。`attention rooter-show` 等命令是 Rooter 当前页读写入口，不是向它发送任务的替代命令。

需要接续的新交付带 `--remind`。已有 Mail 只补提醒时不重发信件；沿 [操作指南](../guide-paos-cat-operations.md#联系并让对方接续)核原 message_id 与本次提醒结果。Mail 落盘、提醒受理、实际接手和工作完成分别成立。未登记、STOP、明确失败和结果未知按回执处理，不通过换通道或循环重试掩盖问题。

对方职责不清时找 Coordinator；安装或原生接收问题找 Rooter；具体专业问题可以直接咨询相应同事。请求写清问题、必要原件和期望结果，工作行为与回到主线的规则见 当前项目 `AGENTS.md` 的公共运行区。

命令用途与已退出入口见 [接口参考](../guide-paos-interface-reference.md)。详细投递和提醒语义仍由 [操作指南](../guide-paos-cat-operations.md)维护；不要在工位另抄一套。

## 外部 Agent 临时协作

已获本机操作授权的临时协作者，从 [外部 Agent 指南](#外部-agent-临时协作) 查 QMD、留信、单次唤醒和 CAT 操作。
