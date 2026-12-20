# 从一封校对意见读懂 PAOE

**先看收件人办完一封信时，哪项工作仍然留在 TODO。** 这能同时解释任务、提醒和项目画板为何各自有不同的记录。

这是源码导读。操作时查[通信指南](../../../Guide/guide-paos-cat-operations.md)，日常协作原则从[公共入口](../../../Guide/AGENTS.md)进入。下文文件名相对 [scripts](scripts/)。

## 先跑一笔真实的 CLI 调用

在仓库根目录运行。测试会临时创建项目、两个工位和一封信，结束后删除临时目录。无需安装 PAOE，也不会给真人发消息。

```powershell
python -B -X utf8 -m unittest discover -s Core/tests -p test_mail_claim.py -v
```

打开[两项实验](../../tests/test_mail_claim.py)。`setUp` 写临时登记，`_cli` 启动 `paos.py`，把 `--installation-file` 指向这份登记。在现有任务的实验里，收件人已经负责改稿。测试通过下面这两条命令把一封校对意见接进原任务，再交回这次校对结果。

```text
mail claim 1001 S032 claim-source-001 --task T-EXIST
mail result 1001 S032 claim-source-001 --result "step done"
```

办完这封信后，原任务仍可接收别的意见。若本次也要结束任务，在首次提交结果时明确写 `--close-task`。已有正式成果和依据时用 `task accept` 单独验收。每封信由收件人分别办理。安装级收件人用 `paos mail read rooter rooter-001 <消息号>` 读取同一收件库。

阶段交付由 `paos_stage._apply` 把阶段号、意图和成果链接到任务，阶段结果沿原交付号回读。主成果由整项验收指定。改派时先用 `task link --assign` 关联已接手的新任务，再用 `task unlink <本人> <主任务> --assign <原工位/原任务> --replaced-by <新工位/新任务>` 解除本线旧分工。

普通计划编辑从 `paos_todo.update_task` 进入，按任务号核对待改字段。可恢复的唤醒以原输入、绑定及投递回执为准。查看 `paos_wake_delivery.deliver` 了解拒绝、延期与已受理的分支。

对照同文件的第二项实验。在第一项实验的 `mail status` 回执里，`handoff.task_id` 就是发件人看到的接手任务号。再比较两次交付后各自的状态。

| 收件时 | 办信后 | 读哪处证据 |
| --- | --- | --- |
| 指向一个已有任务 | 这封信已办，改稿还在进行。写着“还有其他事”的等待说明原样保留 | `notice.state = handled`，`task_state = doing` |
| 认领时新建任务，交结果时指定 `--close-task` | 本人明确结束这一项，Current 等待由本人另行维护 | `task_state = done`，再看 TODO 的 `Current` |

**动手改一次。** 在第二项测试副本里去掉 `--close-task`。预测这封信的处理状态和关联任务状态，再看 [_record_result](scripts/paos_mail_claim.py) 的分支。

## 认领这封信时，代码依次回答哪些问题

1. **用户传了哪些参数。** [paos_cli_parser.py](scripts/paos_cli_parser.py) 的 `_add_mail` 声明命令。沿 [paos.py](scripts/paos.py) 的 `main → execute → execute_mail` 到业务入口。想加参数先看前者，想改变何时算接手继续往下读。
2. **信该交给谁。** [paos_attention_home.py](scripts/paos_attention_home.py) 按登记定位工位。[paos_mail_lookup.py](scripts/paos_mail_lookup.py) 把项目原信、旧文件名和通知编号关联起来。Rooter 从安装描述进入独立工位。仅定位原件不会代收件人确认已读。
3. **这次是否多出一项责任。** [paos_mail_claim.py](scripts/paos_mail_claim.py) 的 `_claim_input` 先排除已办或改挂的信。`_ensure_task` 优先用指定任务，否则沿原信查找，找不到才新建。先把来源写入 TODO，再记已读和认领。已认领的同号重试沿用原任务。
4. **手写原话会不会被改掉。** [paos_todo.py](scripts/paos_todo.py) 的 `_patch_tasks` 用稳定任务号匹配，只修改受管字段。未动的任务与第一个受管字段前的手写段落保留。局部编辑期间文件变了，`write_todo` 让调用方重新读取。
5. **为什么补第二封信时不必再提示开工。** [paos_guidance.py](scripts/paos_guidance.py) 的 `start_guidance` 按工位和任务登记开工提示。认领回执返给本人，普通认领不打扰发件人。

## 办完之后，原件去哪了

先看 `_record_result` 如何保留已有任务的进度，再看 `_cleanup_mail_result`。明确结束任务后，仍要由 [paos_input_cleanup.py](scripts/paos_input_cleanup.py) 判断原话、成果和依赖是否有去向。`cleanup.complete` 单独说明清理结果。碰到成果无法回读时，先补入口，避免重复交付。

- **普通已办输入**在满足清理条件后退出，收件方保留删除记录。另见[任务办结测试](../../tests/test_default_completion_cleanup.py)，其中 `test_rooter_followup_uses_one_task_and_replay_preserves_owner_edits` 展示后来一封意见为何不能覆盖先前交付。
- **确需回看的历史**走 [paos_input_history.py](scripts/paos_input_history.py)。已读和已办都成立才可归档。`attention history-read` 能按原号回查。再次投递同一原号时已有归档的收件人返回 `archived`，不重建信件或通知。
- **收件存储**由 [paos_inbox.py](scripts/paos_inbox.py) 按工位决定。旧工位可以保留文件，启用外置收件库的工位使用库外 SQLite。`address` 在收件路径上定位 `mailbox` 或 `notices`，再读该工位的 `.paos-inbox.json`。路径仍可作为逻辑地址。发件端信封保留为文件，原信与通知分步提交，中途退出要按原号查缺。迁移和回退查 [paos_inbox_migrate.py](scripts/paos_inbox_migrate.py)，回退要带回切换后新到的信和已读变化。

读[归档测试](../../tests/test_history_archive.py)时留意两种失败。最后一份目标在移动前冲突，第一封仍留原处。移动已经开始才出错，则要根据报错核对已转移和剩余文件。只做第一种检查无法证明整批操作随时能回滚。

## 什么时候应该叫醒同事

[paos_attention_service.py](scripts/paos_attention_service.py) 保存信和通知。需要提醒时，[paos_wake_delivery.py](scripts/paos_wake_delivery.py) 用原请求号和目标会话提交。[runtime_injection.py](scripts/runtime_injection.py) 保留宿主诊断，[paos_wake_receipt.py](scripts/paos_wake_receipt.py) 只解释这次结果。发送方能知道宿主是否受理，接手情况另查认领记录。

| 看到什么 | 意味着什么 | 接着读 |
| --- | --- | --- |
| 普通邮件首次提醒，已绑定会话报 `active`，没有指定模型 | 原信已存，提醒先记 `deferred`，待休眠时复核。此时尚未向客户端发送 | `deliver` 和 `deferred_mail` |
| 本轮已登记 `active` | Mint 暂缓该工位普通到点提醒，尚未占用这个检查点 | [paos_mint.py](scripts/paos_mint.py) 中的 `active_homes` |
| 宿主明确报忙 | 已经尝试，保留原次拒绝记录。不会因换个检查号就再发一遍 | `reserve` 和 [忙碌测试](../../tests/test_mint.py) |
| 提交后失去响应 | 注入层 `delivery_uncertain` 记入投递记录时为 `uncertain`，`accepted` 是未知值，不能当作明确拒绝再发 | `failure_receipt` 和[投递测试](../../tests/test_wake_delivery.py) |

[paos_presence.py](scripts/paos_presence.py) 记录绑定会话的自报、最早复核时间和重读登记。`ContentWatcher.step` 把文件变化交给 `MintRunner.changed`。普通编辑更新对应工位，目录订阅变化、事件溢出或重连才需要重扫。业务检查点、云桥重试各按自己的条件决定下一步。

## 画板究竟读到了什么

从[画板读取程序](../../obsidian/board/read.py)的 `snapshot` 进入。`TEAM` 提供角色，[project_lines](scripts/paos_task_links.py) 从 `INDEX` 的主线定位到工位和任务号，再依任务里的指针取分工。`Present` 是持续更新的展示入口，`Artifact` 是某次交付。关闭画板后，仍然可以沿原文件和 CLI 继续。

查看一次真正的协作操作，从 [action.py](../../obsidian/board/action.py) 追到命令回执。讨论入口在 [Pages.vue](../../obsidian/board/Pages.vue) 和 [CatPanel.vue](../../obsidian/board/CatPanel.vue)。[旧工作台](../../front/)和早期双插件的调用路径只供维护对应版本时查阅。

## 先读一个小功能，再读写入路径

一个问题就能读完一条命令路径。比如 `team` 列出项目全员，`peers` 为什么少了一个人？从 [`_add_roster`](scripts/paos_cli_parser.py) 看参数，再找 [`execute_roster`](scripts/paos_roster_cli.py) 怎样排除查询者。暂停承担工作的成员仍可出现在名册中，不能靠一个工位是否登记来判断本轮会话是否活跃。

再换两个问题。想知道为什么已读的信仍排在第一屏，读 [`_mail_item_pending`](scripts/paos_inbox_cli.py)。想知道什么时候会写方法库，读 [`_catalog`](scripts/paos_library_cli.py) 里 `initialize` 分支。这些入口可以独立打开，不用先读完整个命令行程序。

## 第一个写入实验

在仓库根目录运行。它只操作临时工位。

```powershell
python -B -X utf8 -m unittest discover -s Core/tests -p test_todo.py -k handwritten -v
```

先猜结果。你打开两扇窗口。第一扇准备写入「先校对标题」，第二扇先保存「只改标题，不动正文」。两次保存完全错开，是否还会丢字？看[实验](../../tests/test_todo.py)中的 `test_handwritten_instruction_survives_an_edit_from_an_old_copy`，再对照 [paos_todo.py](scripts/paos_todo.py)。

| 想避免的具体问题 | 当前做法 | 这一步单独做不到什么 |
| --- | --- | --- |
| 两个程序同时写同一个工位 | `todo_lock` 让遵守约定的写入者排队 | 让手动编辑器也排队 |
| 先后保存时，后写的人还拿着旧稿 | `write_todo` 核对读取时留的指纹 | 自动决定两处修改如何合并 |
| 正在写一半就中断 | `_write_locked` 先写暂存文件，再替换目标 | 判断新内容是否来自旧稿 |

这次实验只验证第二行。它没有证明每次更新都需要比较整份文件，也没有证明每一层保护都该保留。下一步可以在副本里只改同事负责范围以外的一段，观察能否保留两处修改，同时避免不必要的重读。

## 按职责查源码

### 定位与推进

| 从哪里读 | 负责什么 | 改动时注意 |
| --- | --- | --- |
| [`paos_cli_parser.py`](scripts/paos_cli_parser.py), [`paos.py`](scripts/paos.py), [`paos_orient.py`](scripts/paos_orient.py) | 定义参数、选择入口、显示当前工作 | 命令行只调用登记和业务模块 |
| [`paos_installation.py`](scripts/paos_installation.py), [`paos_registry.py`](scripts/paos_registry.py), [`paos_agent_numbers.py`](scripts/paos_agent_numbers.py) | 查安装位置、项目与成员 | 查询不能顺手创建目录 |
| [`paos_home.py`](scripts/paos_home.py), [`paos_workstation.py`](scripts/paos_workstation.py) | 定位工位、初始化 ENTRY 和 TODO | 保留已有手写内容 |
| [`paos_todo.py`](scripts/paos_todo.py), [`paos_write_owner.py`](scripts/paos_write_owner.py) | 读写本人待办，保护人工编辑 | 以工位任务原件为准 |
| [`paos_todo_groups.py`](scripts/paos_todo_groups.py) | 按标签或 CAT 讨论归组浏览任务 | 只读，分组不复制任务 |
| [`paos_task_links.py`](scripts/paos_task_links.py) | 从 INDEX、任务号和引用解析分工、依赖与反向关系 | 只读投影与写入关系分开 |
| [`paos_context.py`](scripts/paos_context.py), [`paos_team.py`](scripts/paos_team.py), [`paos_human_action.py`](scripts/paos_human_action.py) | 按角色读取原件、记录人的决定 | 认准被审阅的那一份，普通成员无需加载主导指南 |
| [`paos_content.py`](scripts/paos_content.py), [`paos_content_watch.py`](scripts/paos_content_watch.py), [`paos_stage.py`](scripts/paos_stage.py) | 记录原件变化、保留内容、推进阶段游标 | 缺失的旧文字不能补猜，跨项目引用不转移任务 |
| [`paos_rules_sync.py`](scripts/paos_rules_sync.py), [`paos_agents_common.py`](scripts/paos_agents_common.py) | 在观察器中同步公共规则区 | 保留每个工位自己的说明 |
| [`paos_agents_common.py`](scripts/paos_agents_common.py) | 显式分发标记过的公共区 | 只改指定工位，保留标记外正文 |
| [`paos_relations.py`](scripts/paos_relations.py) | 从 Markdown 读取相邻主题与反向引用 | 关系说明由原作者维护 |
| [`paos_exm_originals.py`](scripts/paos_exm_originals.py), [`paos_exm_publish.py`](scripts/paos_exm_publish.py) | 导入选定的原话，发布后推进游标 | 注明原话缺口，保留人工修订 |
| [`paos_library.py`](scripts/paos_library.py), [`paos_guide.py`](scripts/paos_guide.py) | 找方法、对照指南差异 | 方法正文由对应库维护 |
| [`paos_team_overview.py`](scripts/paos_team_overview.py) | 汇总项目与团队 | 来自登记和原文件，修改回到来源 |
| [`paos_roster_cli.py`](scripts/paos_roster_cli.py) team/peers `--summary` | 只查同事和分工摘要 | 完整历史从原件读 |

### 通信与接续

| 从哪里读 | 负责什么 | 改动时注意 |
| --- | --- | --- |
| [`paos_mail.py`](scripts/paos_mail.py), [`paos_notice.py`](scripts/paos_notice.py) | 发出原信、记录收件动作 | 已读、已办和任务完成分别判断 |
| [`paos_inbox.py`](scripts/paos_inbox.py), [`paos_inbox_migrate.py`](scripts/paos_inbox_migrate.py) | 解析收件存储位置、显式迁移与回退 | 已切换的工位只读选定的收件库 |
| [`paos_mail_lookup.py`](scripts/paos_mail_lookup.py), [`paos_mail_claim.py`](scripts/paos_mail_claim.py) | 找到原信、关联责任、记录结果 | 查信不标已读，已有任务不随信办结 |
| [`paos_attention_home.py`](scripts/paos_attention_home.py), [`paos_attention_service.py`](scripts/paos_attention_service.py), [`paos_agent_activation.py`](scripts/paos_agent_activation.py) | 定位工位，合并待办与输入，按需登记提醒 | 查询、处置和唤醒分开 |
| [`paos_input_history.py`](scripts/paos_input_history.py) | 按批次归档和回读历史 | 先核整批目标，移动中断时检查实际去向 |
| [`paos_input_cleanup.py`](scripts/paos_input_cleanup.py) | 清理收件人的临时输入 | 先保留独有信息，仍有依赖的原件要留下 |
| [`paos_guidance.py`](scripts/paos_guidance.py), [`paos_mint.py`](scripts/paos_mint.py), [`paos_presence.py`](scripts/paos_presence.py) | 开工提示、业务检查点与本人会话登记 | 登记在线不能证明读信或完成工作 |
| [`paos_wake_receipt.py`](scripts/paos_wake_receipt.py) | 按原生宿主证据解释一次提交 | 这里不发请求，也不决定能否重试 |
| [`paos_cat_cli.py`](scripts/paos_cat_cli.py), [`paos_cat_activation.py`](scripts/paos_cat_activation.py), [`paos_external_contact.py`](scripts/paos_external_contact.py) | 命令行接入 CAT 和跨工位讨论 | 调用已有后台 |
| [`paos_contact.py`](scripts/paos_contact.py), [`paos_contact_package.py`](scripts/paos_contact_package.py), [`paos_wakeup.py`](scripts/paos_wakeup.py) | 登记原生会话、联系入口和接收状态 | 手动提醒走 `paos wake trigger` |
| [`paos_external_contact.py`](scripts/paos_external_contact.py), [`paos_wake_delivery.py`](scripts/paos_wake_delivery.py) | 维护授权联系和投递记录 | 按原号复用已有回执 |
| [`runtime_injection.py`](scripts/runtime_injection.py), [`codex_receiver_session_start.py`](scripts/codex_receiver_session_start.py) | 由原会话或宿主钩子准备与提交 | 不能借用同事会话或凭据 |
| [`wakeup_native/codex_transport.py`](scripts/wakeup_native/codex_transport.py) | 使用本安装的 Windows 应用连接 | 提交前核对原接收端，提交后不盲重发 |
| [`paos_cat_relay_windows.py`](scripts/paos_cat_relay_windows.py), [`paos_cat_relay_wsl_client.py`](scripts/paos_cat_relay_wsl_client.py) | 需要跨环境时显式转发 CAT | 日常 Windows 运行无需启动 WSL |
| `wakeup_native/*.py`, `workbuddy_extension/*.cjs` | 封装原生传输 | 只在授权环境中使用 |

### 安装与可选界面

| 从哪里读 | 负责什么 | 改动时注意 |
| --- | --- | --- |
| [`paos_backup.py`](scripts/paos_backup.py), [`release_check.py`](scripts/release_check.py) | 检查备份和源码发行内容 | 源码包检查不能证明业务数据可恢复 |
| [`check_architecture.py`](scripts/check_architecture.py), [`verify.py`](scripts/verify.py) | 检查模块依赖与隔离行为 | 实机接续另验 |
| [`Core/portable.py`](../../../Core/portable.py) | 初始化配置，核对外部方法库 | 不复制库和工位 |
| [`Core/front/`](../../../Core/front/) | 提供可选界面与共享组件 | 关闭界面仍能用 CLI |
| [`Core/front/paos_obsidian_bridge.py`](../../../Core/front/paos_obsidian_bridge.py) | 早期插件的一次 JSON 请求 | 复用原有读写入口，现行画板看下一行 |
| [`Core/obsidian/board/`](../../../Core/obsidian/board/) | 项目画板源码，含本项目 CAT 入口 | 可独立停用，布局不保存业务进度 |

## 继续练习

在仓库根目录运行。测试生成的工位只在临时目录存在。

```powershell
# 看第一封信和补充意见如何共用已有任务，清理失败后如何继续
python -B -X utf8 -m unittest discover -s Core/tests -p test_default_completion_cleanup.py -v

# 看归档前冲突与移动中断分别留下什么
python -B -X utf8 -m unittest discover -s Core/tests -p test_history_archive.py -v

# 看同号重试、回执未知和宿主忙时，模拟接收人实际被调用几次
python -B -X utf8 -m unittest discover -s Core/tests -p test_wake_delivery.py -v

# 一次运行核心、安装和宿主适配测试，并显示各环境跳过项
python -B -X utf8 Core/code/personal-agent-os/scripts/verify.py
```

- 想拆解 Markdown 的解析过程，在临时路径用 `render_todo` 生成一份任务，比较勾选前后 `parse_todo` 读出的字段。用修改前的指纹再次调用 `update_todo_current`，观察它怎样保护两次调用之间的手写修改。
- 想读安装逻辑，先在副本运行 `Core/portable.py plan`，再给 `init` 一个不存在的外部方法库目录，查看配置是否留下半成品。
- 想看画板如何显示成果，沿[画板构建与隔离验证](../../obsidian/board/README.md)执行。旧版 Vue 组件与 CAT 测试见[前端工程](../../front/ui/README.md)。

**把想改的产品行为先写成一个反例。** 如果“办完一封校对意见”误关了整份稿件，第一项认领测试就会失败。沿它改 `_record_result`，不必去画板里加一个例外。其他改动也可以这样从可见结果反推规则该放在哪里。
