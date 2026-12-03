# DSH 中的 PAOE 工位

此插件在选定 DSH 原会话的业务请求中带入工位和任务原文。它调用该安装的 `paos context read`、`context stop` 和 Contact 读面。登记之外的会话沿用 DSH 自身行为。适配的宿主接口版本为 0.2.2-rc.2。

## 安装与选定会话

先在自己的 DSH 原会话运行 `paos --json wake status <项目号> <员工号>`。核对 `configured` 为 true、`runtime` 为 `dsh`，并将 `native_session_id` 与宿主显示的当前会话 ID 核对。二者一致后，将该 ID 用作下方 `sessions` 的键。

安装负责人从选定的安装描述读取 `source_root`，在其中运行 `python -X utf8 -B scripts/paos.py --installation-file <安装描述> --json context read <员工号> --reason resume`。查看 `task_id`、`documents` 中的工位与原件路径，以及 `missing`。空 `task_id` 表示本次读取没有选定任务。若该 Core 的帮助中没有 `context`，先由安装负责人配好含此命令的正式版本或限定试用入口，再启用插件。

由本机安装负责人从 DSH 插件管理器选择本目录安装 Host bundle。配置项 `paoe-session-context` 随包登记，空配置不选择任何会话。给该项提供安装描述及本次启用的工位，填写实际值。

```yaml
installation: <本机已登记的 installation.json 绝对路径>
sessions:
  <原 DSH Session ID>:
    project: '<Project ID>'
    home: '<员工号>'
```

Windows 默认从 PATH 调用 `python`，也可在同一配置中填写 `python` 的绝对路径。已有专用房角色的工位需要 `catUrl`，试用用指定的隔离 CAT。会话选择以本机 Contact 为准，两个 ID 必须对应。插件从当前 DSH 安装或实际启动入口解析 AgentLoop，再加载该循环使用的同一份消息 SDK。

## 运行与检查

Web 会话使用自己已加载预设中的原生压缩服务。无预设的 headless 会话使用宿主提供的服务。首次业务输入会核对该服务；若选定预设缺少它，工位事件会记录 `compaction_unavailable` 和预设名。

已核对本人 Contact 的会话结束时，会把其在线 CAT 席位标为离线。容量不足、必读原件缺失和 STOP 都会收口在线状态。业务接续只在原任务仍可执行且宿主允许时发生。

首次业务请求缺少可见工位上下文时，通过 `--stable` 读取项目背景、规范、Pinned 和必要原始输入。自动或手动压缩真正替换历史后，下一业务步骤识别原生压缩检查点并恢复一次。普通步骤和重复压缩通知复用已有背景。

正常回合与 TODO 更新通过共用 `paos context read <工位> --reason turn` 读取 Current、该 Task、适用的 CAT 角色，以及 System 的 CLI 速查和库组织小节。两份指南保留原文件路径。本地 Mail、CAT 消息和阶段材料沿当前责任的来源按需打开。DSH 比较实际历史中最近的当前事实和指南，仅加入变化或缺失的内容。

当前任务以 `turn` 回执和同一请求的当前事实为准。既有会话若仍含早期恢复帧，该帧作为历史保留。当轮提示明确最新 Current、Task 和角色的优先级，事件中的 Task 对应实际送入的当前事实。

任务需要特定方法时，把 Markdown 原件的绝对路径，或 `workflow:Guides/<文件>.md` 写进 Current 的 `Context refs` 或该 Task 的 `Source refs`。System Guide 与已登记 Workflow 库都可按原件读取。路径后可加 `#标题` 只取指定小节。也可以用 `--source` 在当次读取明确选取。选读同一文件的另一节时，当前请求沿用已经存在且未变的其他章节。

每个正常 AgentLoop 请求在 `llm/stream` 对照实际消息和输入来源。缺失必读原件会报告路径，仍可在本机补读。容量依据宿主当前窗口和当前请求的计量，未知窗口记为未知。
容量拒绝后的恢复和正常停轮经 `paos context current-task` 读取 TODO 当前任务 ID，普通模型步骤不因此重读整包。

历史挤占窗口时，原请求先退出；回到空闲状态后用宿主的正式压缩入口，核对同一 Task 后至多接续一次。选定原件本身过大时交给负责人调整范围。Human 中断或工位 STOP 取消待执行的自动接续。普通停止按同一原生回合至多纠偏一次。

本机证据在 `Data/runtime/dsh-context/<员工号>/events.jsonl`，只记录工位、回合、检查位置、原件版本和计量。实际业务消费仍以原会话回复、工位处理记录和成果为准。移除本会话的配置即可撤回试用，经 DSH 正常重载后回读生效状态。
