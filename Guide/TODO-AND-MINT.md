# TODO 与铸币

各小节的 `paoe-ssot` 内容可作为明确指定的指南引用。命令与默认回执以[操作入口](Reference/ops-entry.md)及[铸币详表](mint-checkpoints.md)为准。

## 一、PAOE 硬提醒机制总则（非 Harness 私有适配）

```paoe-ssot
PAOE 通过两条自有通道送达节点硬提醒：同步动作走 PAOS CLI 真正责任转折回执（首次 mail claim 或正式 todo-write 首次切入办理附开工 guidance_hint，同一 Task 只提示一次；stage deliver 附阶段 guidance_hint；新办结由 mail result、task accept 或正式 todo-write 附 closeout_hints；普通 Doing/Next action 更新保持安静），异步事件走内容观察器托管的铸币程序经既有 Contact 唤醒器单次投递。除唤醒器外不针对任何 Harness 单独适配，内容送达即视为等价。
普通个人定时检查点（`mint plan`/`arm`）均要求对应 Task 可执行：若整个原 Task 保持 `waiting` 仅做 `arm`，到点会记 `suppressed / no_executable_task`。纯等待（等审批、材料或外部结果）须保留 `Waiting`，有明确交付事件时用 `notify_after` 订阅；到点确实能主动查进度时，把“复核”作为可执行责任/下一步安排，同时保留原审批与业务依赖，不把等待任务改写成已可施工。
TODO Checkpoints 与 Notify after 可选附带 guide_ref（单个受信任 Markdown 小节引用）与 note（一句业务动作说明），且两者与原事件身份严格隔离：计算 mint_runs 事件键与变化签名时必须剥离 guide_ref/note，保证旧已投递事件账本连续、改文案不触发重复投递。单条异步唤醒总长控在 1,500 UTF-8 字节内，优先保留原因、任务、下一步与来源，余下预算填入 guide_ref 的 paoe-ssot 切片；缺节或超长时自动降级为可追读引用并在回执标明。
```

## 交给对方已有的任务

发件人的 `--task` 只跟踪自己的任务。正文写清接收工位和任务号。以下示例中，A001 从 T1 发信，A002 实读原文后自行决定接到 T2。命令分别由对应工位执行。

```powershell
paos agent send 3002 --sender-kind agent --sender-id A001 --task T1 --to A002 --message-id proof-ch4 --subject "核对第四章" --body "请接 A002/T2，核对第四章轻量版。"
paos mail read 3002 A002 proof-ch4
paos mail claim 3002 A002 proof-ch4 --task T2
```

普通 Mail 先入箱。加 `--remind` 时，若绑定的原会话已报活跃，提醒回执为 `deferred`。原会话报告休眠后，观察器按原号核对绑定和未读状态。已读、已认领或已处理就不再提醒。定时检查和交付通知在已知活跃时保留原节点。没有可靠休眠信号时，下次开工沿原号读信。明确约定休眠才入箱的资料仍只认约定回合。

## 从任务找到成果

人把目标、原话和改动写在任务标题下，放在首个结构字段之前。普通段落、加粗、链接和双链列表都可写。形如 `  - **Plan:**` 的首个字段起是工具维护区，直到下一个任务头。保留字段名、缩进与复选框任务头格式。工具按工位和任务号维护关系。原有 TODO 不用重抄。下面以 A001 校稿（T1）、合稿（T3），A002 配图（T2）为例。

```powershell
# 稿件有固定入口。下一轮仍在这里改，交一张校对截图不会替换它
paos task update A001 T1 --plan "核对引文，改回原稿" --present "Works/讲稿.md"
# 切回可做的校稿。旧等待归属不清时先明确所等的那项
paos task update A001 T1 --focus
# A002 已接手配图 T2。分工关联校稿，等待只放在合稿 T3 上
paos task link A001 T1 --assign A002/T2
paos task link A001 T3 --wait-for A002/T2 --condition "插图已核对，可以合稿"
# 从项目首页读成员各自的责任和依赖。项目号和工位号换成本机登记值
paos --json task lines 3002
```

成果入口可用本库相对路径或 HTTPS 地址。阶段材料归本次交付。没有指定入口就从项目主题页找原稿。只有明确提出的审阅才需要处理，打开页面、改标题或换视图都不代表通过。一次只对所指版本和范围应用决定，其他部分按原条件继续。

来信有用的内容接进任务，已有结论回到原件。信件无剩余依赖就清理。接手人从项目 INDEX 的「当前主线」进入负责人任务，沿分工找到参与人。两项工作共用同一份核对时，各自验收、各自解除关系，最后一项结束才退掉共用任务。

## 日常工作节点

### 开工对齐

```paoe-ssot
先读原输入，确认交付与接手人。Mail 首次认领或 1 类首次落责时更新本人 TODO，Human 直派先反馈理解。简单事直接办。做法不清，先查 Libraries 标题与用途，再读匹配小节。多阶段任务按「写 TODO 时选节点」只挂下一步要读的原件。0 类按 WORK-LEAD 走计划与分工。
```

### 休眠接续

[开工自报、停轮休眠与状态读回命令](Reference/ops-entry.md#铸币检查点接续)

```paoe-ssot
先用 mint presence 登记本轮 active，实读本人最新 TODO 与该项原件。无阻塞可执行项直接推进 Next action；若属按可执行责任预约的到期复核，实读待核来源确认条件真已满足才解除对应原等待，未满足则保留原审批/业务依赖并更新下次复核安排，不借到点跳过审批或把等待任务写成已可施工。停轮前落盘成果、下一步、等待与在途（未知外部写入先核现场不盲重发），再带 generation 报 sleeping。
```

### 上游交付

```paoe-ssot
打开上游交付原件与制品，实读核验是否满足本人 Waiting 的具体条件（提醒到达不自动解除等待）。条件齐备即清空 Waiting、写明新 Next action 并继续；若仅收到部分素材或有偏差，在原 Task 写清缺口并反馈负责人，同时先推进无依赖部分。实读接续后顺手清理已办无依赖通知。
```

### 阶段交付与输入收尾

```paoe-ssot
用 stage deliver 提交本段成果、意图与下一步或等待（中间阶段不提前标 done、不关专用 CAT）。写后独立回读，确保从业务主题页一步打开成品；独有 Human 原话完整归位（外部权威传 --preserved-ref，不用摘要替原话）。核实已实读办结无依赖的普通 Mail、Notice 与临时件后沿正式入口清理，顺手做飞轮回看。
```

### 整项完结与经历回流

```paoe-ssot
独立或 Mail 任务走 mail result / task accept 收口（0 类 Work 须负责人单稿述职并经 Human accept-goal 通过后才结项关房）。接好后继依赖与查询入口后移出工作 TODO 已办项。阶段收尾做飞轮回看：有实测证据可改 CLI/Skill/Workflow/指南/唤醒或 PAOE 本身的，交付时主动提给 Human 并附验证方式；长期原话与教训带来源交 EXM，无新知不交空报告。主动压缩先固化并 mint reload-register，恢复实读核销。
```

### 写 TODO 时选节点（两工位试用）

```paoe-ssot
写 TODO 时先核原输入、要交的成果和已有方法。只给容易错过的转折留节点，写明何时触发、读哪一节、接着做什么。任务来源放下一步实际要读的原件。旧表、备份和参考全集在成果页留恢复链接，需要其中哪项再展开哪项。
```

首次认领、阶段交付和办结已有默认提示。上游交付用 Notify after，主动回看用可执行任务上的定时检查点。guide_ref 从 System/Guide 内定位，例如 `TODO-AND-MINT.md#查看本段收尾`。阶段交付的 intent 填能打开的原意图文件路径。小项结束先清已办输入，仍在同一工作中就保留共用上下文。

### 查看本段收尾

```paoe-ssot
从业务入口打开成果，核独有原话和下一位所需来源。交付人清已读已办且无依赖的来信、Notice 和临时件；委托人接回后清自己的回信和 Notice。无依赖的已办 TODO 当段退表。共用材料留到接班明确，普通回执沿已有成果定位清理。飞轮、EXM 与重载按需办理。
```

[输入收尾](input-cleanup.md#阶段交付与回信收尾) · [库组织](Reference/project-work-world-full.md#日常顺手维护)

用 `paos mint closeout-status <本人工位>` 查询完成事件和投递结果。直接编辑的新办结由观察器登记，忙时留待本人恢复。已登记的收尾提示在办结项移出 TODO 后仍可接回。同步回执和后台提醒共用完成事件。

### 核对整项是否完成

```paoe-ssot
本人同组事项已收。先看共享成果、其他责任人和真实验收。按本段需要收尾，整体明确办结后再集中归位和回顾。
```

[库组织与归位](Reference/project-work-world-full.md#日常顺手维护) · [多人工作验收](../Project-Template/WORK-LEAD.md)

### 已有整项验收时收尾

```paoe-ssot
从项目入口回读成果、独有原话和接班依据。收发双方各清本人已消费且无依赖的交接、临时件与已办 TODO。下游还在使用的材料留到交接明确。确有新经验再回流；需要重载时先保存现场，恢复后重读。
```

[输入清理](input-cleanup.md) · [会话恢复](mint-checkpoints.md#会话状态与休眠接续)

### 明确返修时回到原要求

```paoe-ssot
先停下导致返工的做法，打开 Human 原话、原批注与当时实物，直说听错了哪一步动作、找回并保留哪些已认可取舍（局部修订基于现稿，不擅自推倒重来）。在原授权内先修好最能说明问题的一处，从实际入口亲自查看后再交回；范围扩大先对齐差异。
```
