---
schema: paos-workflow/v1
id: guide-upgrade-adoption
title: 发布采用与回退
description: 按需读取：发布范围、实际运行采用、成员例外及数据回退。
tags: upgrade, adoption, recovery
status: active
version: 22
absorbed_tips: [{"tip_id":"tip-s010-d217-scoped-validation-adoption-20261020","source_sha256":"74681c883f88d96b2668f3fdac3a7dfc51b5276c6e936e2080c5fdc35db3fad9","evidence_ref":"https://github.com/xiangscream/paoe/blob/0bd6f915a25723bc5123ed7d0518f9074b1118b6/docs/handoff/v15-d1-20261016/D217-FINAL-RETURN-S010-20261020.md"}]
---

# 发布采用与回退

<!-- paoe:human-intro:start -->
> [!info] 给使用者
> 新版本通过测试后，还要决定本机怎样采用、出了问题怎样回退。这份指南把发布和本机更新的步骤分开讲清楚。
>
> **从这里开始：** 按下面的适用范围和步骤使用；需要执行时让 Agent 从“操作与参考”继续。
<!-- paoe:human-intro:end -->

<!-- paoe:agent-reference -->
## 操作与参考
<!-- paoe:reading-header:end -->

受影响范围由本次授权和真实读写合同确定。记录 Source、Library、配置与运行版本，读 `health` 和 `install show` 核实际安装。文档小修直接修改、同步引用/Catalog并正常提交；不要给无关服务制造重启。

## 候选与正式入口

新增或修改CLI/API前，先用 `paos install show` 确认正在使用的 `source_root`。候选代码在独立工作树开发、审阅和修订；正式 Source 保持已采用版本，正常发布后由安装人更新。代码和配套指南一起交付。正式 Library 保留与实际安装能力相符的正文，接受后与代码一起采用。

System 公共版本通过 GitHub 主仓库与固定 tag 同步；Libraries 使用独立仓库，项目库按各自安排维护。先保存本机改动并比较版本，不以远端文件覆盖人工原件；机器配置、凭据与 Runtime 绑定保留本机。发布不等于目标机器已采用。

已有能力的普通软流程修订继续按原权限直接维护发布。指南引用正文只维护一处，当前入口在采用时更新，旧原件留历史。

验证目录由各执行方分别持有，是否保留或清理依据既有阶段结果。保留别人仍在使用的目录，由原持有人在交接完成后归位或清理。

## 启用总画板

新版本的发行是一套 Obsidian 桌面插件：PAOE 主体（含唤醒）、Mint、CAT、System 画板与 Dot 桥。空库启用 PAOE 主体后，按主人实际使用的宿主接入；其他组件按需启用，CLI 与原画板共用同一安装。不要求预设账号、全部启用或私有服务。新工位初始化只生成 `ENTRY.md`、`TODO.md`、`mailbox/` 与共享收件选择，不再逐席生成联系文件、本地 `notices/README.md` 或四端脚本；旧工位已有这些文件暂时沿用。

工位保留自己的 TODO，项目保留 INDEX、TEAM 和作品。在 System 库启用[PAOE 主体与画板插件](../Core/obsidian/system-board/README.md)。不用画板也可以在原会话办信、交稿和继续工作；日常用 `task new/log/resume`，普通消息可直接发。

1. **先试一笔交接。** 关闭画板，用 `paos --json task lines <项目号>` 从项目主线找到经手人。沿原工位办信、交一段成果。确认另一项工作仍能继续。新项目尚无主线时可以为空。
2. **保留旧现场。** 迁移前保存原插件、配置和窗口里的布局、未发草稿、旧回执与待审入口。先停用旧窗口，保留恢复副本。不要把草稿当成已发消息。
3. **启用同版程序。** 按插件说明把正式包的插件放入 System 库的 `.obsidian/plugins/`。从命令面板打开总画板，展开刚才的工位，核对打算、分工、阶段成果和原件。再找一项跨库协作，确认能打开作者实际采用的版本。作品从 TODO 的 `--present` 直接显示，提审另行决定。
4. **验证后再撤旧。** 核对旧意见、待审与草稿可接回，试一次定向留言。关板后从原工位读到同一条意见，重开后不重复投递。逐库确认后只撤旧项目插件与旧入口，保留业务文件和其他插件。

**回退。** 如有串库、漏件或误投，先停止新入口写入。保存这段时间产生的意见、在途回执和草稿，恢复原插件和布局，沿原件继续。回退共用命令前先在副本上确认旧版能读懂新记录。不要还原旧 TODO 覆盖后来完成的工作。

## 按变更范围复用验证

比较已接受版本与待发布版本的实现、依赖、运行入口和环境，确定本次影响范围。未变范围沿用原版本的已接受验证，本次补齐受影响检查；回报列出证据版本、覆盖范围和实际执行项。逐项核 Source、Core、CLI、页面和 Library 的实际采用，按受影响组件安排重载。

CLI/API 检查先走用户使用的公开入口，在隔离目录复用安装中的 Project/Rooter 布局并读回对应结果。正常路径通过后，再补本次改动涉及的边界。

- 从准确 Git 提交的差异确定发布文件集合，包含隐藏目录和派生索引。冻结目录用于保存原件，不能代替完整变更集合。
- 更新现存 UTF-8 生成管理文件时，用已接受的 before/after 生成器按通用换行文本合同比较。匹配 before 才更新，原字节先备份；已是 after 的复用，手改与暂停例外保留。内容未变的文件不重写。

## 统一采用的完成标准

1. 已批准改动进入正式版本，受影响的服务、命令或配置实际采用该行为。
2. Windows/WSL入口与安装描述一致；旧路径退出当前使用，原会话、模型和历史证据保留。
3. 成员从固定入口继续真实责任；暂停、人工或离线成员保留明确例外，不制造签收任务。
4. 需要接续的实际工作已被下游读取并开始处理。没有新业务样本时，运行效果记待观察，不派测试标记。
5. 旧文件实际归档，当前引用和 Catalog更新。未解决例外留负责人、范围及解除条件。

## 数据转换与回退

改数据或替换写入者前，保存可恢复原件，核源集合与活跃进程。在同一发布记录固定切换范围；已核互不兼容的组件共同切换，不另造临时兼容层。

失败时暂停受影响的新写入，保存新增业务后恢复对应数据、代码和入口。已经发生的业务证据不改写。升级、回退和结果沿同一记录，不新增审批账本。

## 公告与接续

大版本安装后，先从实际入口完成一笔跨工位交接。确认原会话可继续、指南可读、回退可用，再按在岗名册去重，一人一次说明改了什么、如何继续和去哪查。安装级与云端成员也要有可读入口。活跃时先入箱，休眠后沿原绑定分批提醒。读完继续原任务，不要求全员回信或新建确认任务。仅报影响工作的缺口。

记录实际入箱、提醒、实读与未接通的范围，用下一笔正常业务核对新做法。普通修补只通知受影响的成员。

实际接续按 当前项目 `AGENTS.md` 的公共运行区。旧发布快照在 Archive（`<workflow_root>/Archive/README.md`）。

规则或母版发布前，沿 [母版说明·修改后检查](../Project-Template/README.md#修改后检查)核对原件、派生区和实际使用方。母版说明提供通用调用例，Rooter ENTRY 保留本工位直接检查命令；检查器参数变化时，两处命令一并更新。出现过期时分别沿本节分发或 PROJECTS 已有生成入口更新，再回读实际工位。

## 公共区统一分发（System AGENTS）

在 System 的 `Project-Template/AGENTS.md` 或 `WORK-LEAD.md` 中编辑公共标记区并保存。Windows 现有 `PAOE-Content-Watch` 在保存和启动时将公共区下发到登记项目和 Rooter。新项目登记后一起纳入。项目人工约定留在标记之外。生效文件同步后，Agent 在现有恢复或阶段入口读取最新规则。

用以下命令只读检查当前文件，输出按项目、文档和路径列出状态与原因。

```powershell
paos --json content watch --rules-status
```

后台逐目标结果见安装 Data 下 `runtime/content-watch/process.json` 的 `stderr` 日志。查找 `rules_sync` 行。健康目标继续同步。遇到母本错误、公共区冲突或目标写入失败，按报告中的路径修复，原后台会重新检查。临时暂停可在任务计划程序结束现有 `PAOE-Content-Watch`，按 `process.json` 核对实际监听进程已退出。前台运行用 Ctrl+C。恢复运行原任务会补齐停机期间的变化。

### 手动诊断

`Core/code/paoe/scripts/paos_agents_common.py` 使用同版安装描述和明确的母本路径：

```sh
python paos_agents_common.py --installation-file /path/to/installation.json --template /path/to/Project-Template/AGENTS.md --check
python paos_agents_common.py --installation-file /path/to/installation.json --template /path/to/Project-Template/AGENTS.md --project 3002 --diff
python paos_agents_common.py --installation-file /path/to/installation.json --template /path/to/Project-Template/AGENTS.md --project 3002 --apply
```

`in-sync` 为正文一致；`stale` 为签名正确的旧派生区或与母本逐字一致的新复制未签名区，可显式更新；`conflict` 为公共区人工改动、标记/签名异常或未纳管的旧 AGENTS，必须人工合并；`unavailable` 为登记根或文件不可读。首次纳管人工保留旧项目约定，在原 AGENTS 内植入完整公共区及指纹，不允许工具静默覆盖整页。脚本按原文件换行与权限写回，仅替换已受管理的公共区；更新时检查中途修改。

负责人指南复用同一分发入口；仅 `WORK-LEAD.md` 缺失时可按母本创建，已存在的公共区仍保留本地补充。新建项目带入这份母本。Rooter 使用显式 `--rooter` 纳入登记工位，只有此项而无 `--all/--project` 时仅处理 Rooter：

```sh
python paos_agents_common.py --installation-file /path/to/installation.json --template /path/to/Project-Template/WORK-LEAD.md --document WORK-LEAD.md --all --rooter --apply
```

规划负责 Task 的 `team-plan:` 关联会让 `context read` 返回项目 `WORK-LEAD.md` 全文；其他临时负责人在对应 Task 的 `source_refs` 挂载 `WORK-LEAD.md`，或用 `paos context read <本人Sxxx> --source WORK-LEAD.md` 补读。普通成员不默认载入。分发工位公共 AGENTS 时，将该项目链接展开到登记项目根；Rooter 链到其本人工位的同名指南，避免相对链接落到错误目录。

使用 `--check` 和 `--diff` 检查单个目标，`--apply` 留给明确指定范围的维护。同步范围以登记项目和 Rooter 为准。公共原件始终来自 System 母本。
