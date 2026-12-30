# PAOE 体系

<!-- paoe:human-intro:start -->
> System 管运行环境，Libraries 管方法；项目库保存业务，个人经历库保存跨项目经历和团队背景。
<!-- paoe:human-intro:end -->

<!-- paoe:agent-reference -->
## 操作与参考

## 库的边界

| 库 | 保存什么 |
| --- | --- |
| **System** | 硬基座、Rooter 工位、CAT、通用运行规则 SSOT、项目库母版及系统入口。 |
| **Libraries** | 可复用的任务 Workflow、专业 Skill、Tool。 |
| **独立项目库** | 各项目的最新业务口径、材料、成果及项目成员工位。 |
| **个人经历库** | 每日经历、主题、带日期的项目摘要、机器责任与 TEAM 快照；沿已有 Syncthing 内容目录共享。 |

项目文件放在各自的目录。可以直接用 Windows 桌面版，也可以在 Obsidian 打开这些目录。两种入口共用项目原件。需要新建或接入项目时，由用户选择目录。

```mermaid
flowchart LR
  S[System：环境、规则与母版] --> P[独立项目库：业务与成员工位]
  L[Libraries：方法与工具] --> P
  P -->|有来源的经历与进展摘要| E[个人经历与团队快照]
  E <-->|Syncthing| E2[另一台电脑的同一内容库]
  R[System 内的 Rooter] -->|维护运行环境| P
```

## System 里实际有什么

先从[安装说明](UPGRADE.md)使用独立桌面。普通项目、EXM 与 Libraries 文件夹可用 Obsidian 阅读或编辑 Markdown 原件。想了解运行过程，从[学习路线](Learning/ROADMAP.md)追一条命令。建项目时查[项目模板](Project-Template/README.md)。

| 目录 | 内容 |
| --- | --- |
| `app/`、`plugins/` | 独立桌面的主体和可选组件。运行数据、项目登记与会话地址留在工作区及本机 Data。 |
| `rooter/` | README 是公共入口；ENTRY、TODO、Mail、Notice、Contact 与 Records 属于每机实例。 |
| `Guide/` | 按需专题操作说明；公共运行正文唯一编辑母本是 `Project-Template/AGENTS.md`。 |
| `Project-Template/` | 新项目库母版；实际项目在各自目录登记。 |
| `CAT/` | 聊天室入口；服务与房间按本机实际配置。 |
| `Learning/` | 学习路线与个人笔记。 |

从 [HOME](HOME.md) 进入各页。历史备份留在库外。

## 一份事实放在哪里

| 内容 | 维护原件 |
| --- | --- |
| 项目与成员的位置 | Core 的 Project Registry；[项目与 Agent](PROJECTS.md)由登记与 TEAM 聚合生成。 |
| 成员职责与专长 | 对应项目 TEAM；工位 ENTRY 直链本人条目。 |
| Harness 与唤醒配置 | 项目成员 Harness 读对应项目 TEAM；Rooter 自身 Harness 读本人 ENTRY；绑定与 STOP 读 Contact；聚合页只提供入口，不探测在线。 |
| 项目共识、重要文档和成果 | 对应项目的 INDEX 与业务正文。 |
| 本人目标、下一步和任务状态 | 本人工位的 TODO 记下一步，共用意图稿记录原话、处理与成果变化。 |
| 通用运行行为 | 项目生效 `AGENTS.md`（派生自 [母本](Project-Template/AGENTS.md)）；专题在 [Guide](Guide/README.md)。 |
| 任务方法与专业操作 | [Libraries 原件](RESOURCES.md)。 |
| 安装位置与原生连接 | Installation / Contact；准确入口见[维护](MAINTENANCE.md)。 |
| 输入与处理事实 | 原信进入收件工位。会影响后续工作的内容接回任务和原稿。 |

页面引用原件，事实变化时改对应原件。普通正文、说明和个人笔记可以直接编辑，机器配置与 TODO 按现有合同维护。

## 本机定位

System 是当前安装的公共系统目录。准确代码、数据、Rooter 与 Libraries 位置读本机安装描述及 `install show`；项目位置读本机 Registry 与[项目聚合页](PROJECTS.md)，不从发布包继承另一台电脑的路径或成员。

旧安装、交换资料和回退目录由本机维护者记录在 Rooter 的维护记录中，不作为公共发布的固定目录。

本机通用运行原件使用 Project-Template/AGENTS 公共区；生效项目 AGENTS 保留派生公共区和人工项目约定。Guide 是专项操作说明，专业方法使用登记的独立 Libraries。
