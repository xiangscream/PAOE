# 从一封校对意见读懂 PAOE

**先看收件人办完一封信时，哪项工作仍然留在 TODO。** 这能同时解释任务、提醒和项目画板为何各自有不同的记录。

这是源码导读。操作时查[通信指南](../../../Guide/guide-paos-cat-operations.md)，日常协作原则从[公共入口](../../../Guide/AGENTS.md)进入。下文文件名相对 [scripts](scripts/)。

## 从桌面窗口找到同一套代码

Windows 双击入口把控制权交给[启动器](../../desktop/paoe_launcher.py)。首次打开时，[本机服务](scripts/paos_desktop_server.py) 向系统申请本机端口。第二次打开沿 Windows 事件通知原进程。端口记录只用于诊断，不保存登录票。

独立窗口从[浏览器适配器](../../runtime/system-board/host/standalone.js)发请求并调工作进程，沿 [reader.py](../../runtime/system-board/reader.py) 读取登记和任务。想弄清一处批注落在哪儿，先找这个入口发送的操作名，再追到原来的收件代码。

## Antigravity 如何确认最近输入

[原生 Hook](scripts/paos_native_presence_hook.py) 保留原会话状态和共用稿入口。可选的[首次响应确认](scripts/paos_antigravity_activity.py)在同一工位锁内保存一个游标，复用 [work_input](scripts/paos_activity.py) 记账。[元数据读取](scripts/paos_antigravity_steps.py)只查绑定会话末尾 32 步，立即关闭只读连接。完整输入、回复和原始会话号不进游标或活动文件。

先看[自动重试与反例](../../tests/test_antigravity_activity.py)。重复调用前事件保留原候选，迟到的调用后事件能越过后续工具步骤核对首响。另一条用户输入已出现时放弃关联。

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

对照同文件的第二项实验。在第一项实验的 `mail status` 回执里，`handoff.task_id` 就是发件人看到的接手任务号。再比较两次交付后各自的状态。

| 收件时 | 办信后 | 读哪处证据 |
| --- | --- | --- |
| 指向一个已有任务 | 这封信已办，改稿还在进行。写着“还有其他事”的等待说明原样保留 | `notice.state = handled`，`task_state = doing` |
| 认领时新建任务，交结果时指定 `--close-task` | 本人明确结束这一项，Current 等待由本人另行维护 | `task_state = done`，再看 TODO 的 `Current` |

**动手改一次。** 在第二项测试副本里去掉 `--close-task`。预测这封信的处理状态和关联任务状态，再看 [_record_result](scripts/paos_mail_claim.py) 的分支。

## 沿一次操作读代码

先看谁改了什么，再看中断后从哪继续。每次只跟一行。

| 操作 | 调用顺序 | 核对结果 |
| --- | --- | --- |
| 改一句计划 | [change_link](scripts/paos_task_links.py) → [update_task → _patch_tasks → _write_locked](scripts/paos_todo.py) | 第一次读记住要改的字段，拿到写入权再读一遍。人改了 B 的标题，修改 A 时保留 B。若 A 的计划被改成第三个值，返回现值和拟改值。外部编辑器在最后读取与文件替换之间写入仍可能被覆盖。 |
| 交一章 | [execute_phase](scripts/paos_phase_cli.py) → [deliver → _apply](scripts/paos_stage.py) → [write_todo](scripts/paos_todo.py) | 章节成果按交付号登记。任务保留整稿入口、长期计划和展示地址，另一章的后台导出仍在。 |
| 办一封信 | [execute_mail](scripts/paos.py) → [result_mail → _record_result](scripts/paos_mail_claim.py) → [cleanup_task](scripts/paos_input_cleanup.py) | 默认只记本信处理结果。任务仍在进行时返回 `task_unfinished`，跳过整项清理。明确结项时也只评估点名的信。 |
| 验收整项 | [accept_task → finish_current](scripts/paos_team_plan_cli.py) → [cleanup_completed_task](scripts/paos_input_cleanup.py) | 若房间已验收而 TODO 写入失败，回读后用同一参数接续。输入清理受阻只补清理。 |
| 中途改派 | [change_link](scripts/paos_task_links.py) | 先用 `task link --assign` 关联已接手的新任务，再用 `task unlink <本人> <主任务> --assign <原工位/原任务> --replaced-by <新工位/新任务>`。第二步失败，两条关系都在，先核对再解除旧关系。 |

### 交到一半，怎么知道要补哪一步

[两个中断实验](../../tests/test_phase_stage.py)分别在写 TODO 前和写后打断程序。同一笔交付用原号、原参数恢复。

- **已保存请求，TODO 还没有阶段标记。** 原件快照已经写入变更库。再执行时先核对版本，原件已变就停下核对，同号不能改成另一份请求。
- **TODO 已有阶段标记，变更记录还未完成。** 保留现有 TODO，只补登记。若后来编辑了原件，同时记下后续变化。已完成的交付再次执行会返回 `replayed`。

### 同样的操作，实际读写多少次

以下为同一批临时工位从 `paos.main` 进入的实测。前版为 `05412e5`，后版为 `98b93b5` 同行为的阅读修订。只统计以只读方式打开目标 TODO 的次数和原子替换次数。模块数按调用期间实际执行过的 scripts 文件去重，含参数解析和登记查询。数字不包含邮件库的读写次数，也不能换算成耗时。

| 单次操作 | 旧版读 / 换 | 修订版读 / 换 | 调用涉及的模块数 |
| --- | --- | --- | --- |
| 改非焦点任务的计划 | 3 / 1 | 2 / 1 | 20 → 19 |
| 一项五信，办第一封 | 31 / 1 | 3 / 0 | 30 → 27 |
| 全新工位首次交一章 | 8 / 1 | 8 / 1 | 24 → 24 |
| 原号重读已完成的交付 | 3 / 0 | 3 / 0 | 24 → 24 |

四行都只需一条命令。五信差异来自取消了隐含的整项办结。旧版把五封都清走，修订版保留未办的四封。阶段交付的变化体现在保留主成果和在途操作。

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

### 预约成功，为什么到点没有提醒

**开工时接回共用意图稿**　写稿时不发信、不唤醒。开工时，[Mint 读稿](scripts/paos_mint_shared.py)只沿本人未结 TODO 正文中的意图稿链接读原件。同一份稿显示一次，列出各个任务号。首次接回从稿中已有的同事段落开始。没有关联稿或没有新增时，只显示一句。工具步骤和本人写稿都不推进位置。

[段落读取](scripts/paos_shared_note.py)先放最新的用户原话，再放能装下的短句和一行同事动态。开工上下文上限 3000 字节，超出时给原稿和块号，普通唤醒的 1500 字节上限不变。两种提醒各自独立。

用 `paos mint shared-status S010` 查本人上次带回的位置。只有宿主输出已刷新或实际请求核对通过，才记本次带到的最后一个块号。改句子保留块号即可。旧块号丢失或重复时先核原稿，无法修复时可用 `paos mint shared-start S010 --task T1 --after agreed-point` 选定起点。有效位置不被重置。见[四种入口的隔离测试](../../tests/test_mint_shared.py)。

OpenCode 和 DSH 通过[同一个桥](adapters/dsh/paos-core.mjs)把新回合交给 Mint。OpenCode 只把增量放进当前请求，复用旧上下文也能读到新段。DSH 在回合第一步取稿，核对实际模型请求和容量后才确认位置。两个入口只传任务号和首尾位置。其间又有人追加时，下一回合仍能看到后写的段落。

[安全复现实验](../../tests/test_mint.py)用临时工位和模拟接收器。它先把预约挂在仍等下游交付的主任务上，再把可独立做的复核分出来。按这三步追踪。

1. [arrange 与 MintRunner.candidates](scripts/paos_mint.py) 把检查点记入任务，到点后选出候选。看到 `armed` 只能确认预约。
2. [executable_tasks](scripts/paos_phase_stop.py) 只返回能继续推进的任务。等待中的工作会停在原处。若你明确预约了单次回看，[Mint](scripts/paos_mint.py) 在约定时间核对等待条件，不会直接解除等待。等同事交付的任务沿原依赖接续。到期时如果会话仍在工作，先保留预约，等正常休眠。
3. [MintRunner.step](scripts/paos_mint.py) 发现原会话自报活跃时推迟普通预约。本人报休眠后重新核对，同轮定时与休眠可以共用一次[原生投递](scripts/paos_wake_delivery.py)。`mint pause` 让自动提醒暂停，恢复后先查原回执。原生 STOP 在调用宿主前拦截发送。休眠不能解除暂停、STOP 或业务等待。

在仓库根目录运行两个隔离用例。第一项检查两个来源共用一次请求，第二项确认有 STOP 时宿主调用为零。

```powershell
python -B -X utf8 -m unittest discover -s Core/tests -p test_mint.py -k waiting_review
python -B -X utf8 -m unittest discover -s Core/tests -p test_mint.py -k contact_stop
```

## 不开画板，怎样从一条分工定位到另一库的作品

以下是隔离用例。旧版解析器不认识跨库 Present，等读写两端升级后再把新地址写进在用 TODO。

```text
paos task update 3002-s001 X --present "project:3003/Works/cut%20one.html?mode=show#scene-2"
paos --json task lines 2001 --cross-project
```

2001 的 INDEX 已列出主线 `2001-s009/W`。负责人在 W 上明确关联 `3002-s001/X`。查询沿这条关系读到成员任务，返回三个不同位置。

| 字段 | 本例值 | 用处 |
| --- | --- | --- |
| `lines[0].project` | `2001` | 主线来自哪个 INDEX |
| `lines[0].links[0].project` | `3002` | 成员的任务在哪个库 |
| `links[0].member.present_target` | `state=local`，`project=3003`，`path=Works/cut one.html`，`query=mode=show`，`fragment=scene-2` | 从登记库根打开原件。路径已解码，查询和锚点单独保留 |

[project_lines](scripts/paos_task_links.py) 只读一份 INDEX 和直接引用的任务，不查邮件。省略 `--cross-project` 保持单库范围。加此选项时，主任务与成员都返回实际所属库，填写 Present 后才有 `present_target`。单个成员读不到时关系保留为 `unverified`。安装级 Rooter 的任务项目号为空。

单项刷新可调用同模块的 `present_target(installation, project, locator)`。相对路径沿任务所属库，显式 `project:项目号/路径` 沿目标登记库。HTTPS 返回 `external` 和原 URL。文件不可定位返回 `unavailable`。查摘要不读媒体或导航文档，也不会选择第一个链接。见[三库用例](../../tests/test_task_links.py)。

**意见与提醒分开。** 只留批注时跳过通信。要送信时调用 `attention send`，指定业务项目、原消息号和完整收件名单，省略 `--activate`。用 `mail status` 核对。缺件按原号、原正文和原名单补齐。无人需要提醒时跳过整个 `attention notify`，省略 `--agent` 会选择原名单全员。有人需要提醒才逐个指定已送达的 `--agent`。登记提醒、原生受理和业务接手分开查。[跨库定向用例](../../tests/test_mail_installation_scope.py) · [部分送达用例](../../tests/test_history_archive.py)

## 画板究竟读到了什么

从 [Reader.snapshot](../../runtime/system-board/reader.py) 读起。首次打开时，它按登记找到工位，从 TEAM 读角色，从各人 TODO 读未完成任务、分工与等待。单个工位变更时只重读对应 TODO。命令行的 [project_lines](scripts/paos_task_links.py) 则从一份 INDEX 的当前主线出发，两者读同一份任务。

点开作品时才读原件。看 [Feedback.handle](../../runtime/system-board/feedback.py) 如何先保留意见，再向选定的人投递。只留注不发信，补提醒不重写邮件。作品入口取 Present，任务主成果取 Artifact，阶段材料沿交付号核对。

「附参考」由桌面的 [paos_desktop_library.py](scripts/paos_desktop_library.py) 读取本机登记目录。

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
| [`paos_todo.py`](scripts/paos_todo.py), [`paos_local_writer.py`](scripts/paos_local_writer.py) | 读写本人待办，保护人工编辑 | 以工位任务原件为准 |
| [`paos_todo_groups.py`](scripts/paos_todo_groups.py) | 按标签或 CAT 讨论归组浏览任务 | 只读，分组不复制任务 |
| [`paos_task_links.py`](scripts/paos_task_links.py) | 从 INDEX、任务号和引用解析分工、依赖与反向关系 | 只读投影与写入关系分开 |
| [`paos_context.py`](scripts/paos_context.py), [`paos_team.py`](scripts/paos_team.py), [`paos_human_action.py`](scripts/paos_human_action.py) | 按角色读取原件、记录人的决定 | 认准被审阅的那一份，普通成员无需加载主导指南 |
| [`ContentWatcher`](scripts/paos_content_watch.py) 与 [`MintRunner`](scripts/paos_mint.py) | 文件登记遇忙时只复核独立的手工预约，恢复后重读交付与 CAT | [占锁用例](../../tests/test_watch_journal.py)检查每次发送前的持久登记，不能因等待就跳过去重 |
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
| [`paos_activity.py`](scripts/paos_activity.py) | 复用 Codex 接收日志、OpenCode 和 DSH 上下文日志。只从符合条件的输入记录读时间，按本人明确写回的焦点核对 TODO | 在 [隔离用例](../../tests/system-board/test_activity.py) 中核对重绑、停用、延迟回写和占锁。宿主接入见 [OpenCode](adapters/opencode/README.md) 和 [DSH](adapters/dsh/README.md) |
| [`paos_guidance.py`](scripts/paos_guidance.py), [`paos_mint.py`](scripts/paos_mint.py), [`paos_presence.py`](scripts/paos_presence.py) | 开工提示、业务检查点与本人会话登记 | 登记在线不能证明读信或完成工作 |
| [`paos_wake_receipt.py`](scripts/paos_wake_receipt.py) | 按原生宿主证据解释一次提交 | 这里不发请求，也不决定能否重试 |
| [`paos_cat_cli.py`](scripts/paos_cat_cli.py), [`paos_cat_activation.py`](scripts/paos_cat_activation.py), [`paos_external_contact.py`](scripts/paos_external_contact.py) | 命令行接入 CAT 和跨工位讨论 | 调用已有后台 |
| [`paos_contact.py`](scripts/paos_contact.py), [`paos_contact_package.py`](scripts/paos_contact_package.py), [`paos_wakeup.py`](scripts/paos_wakeup.py) | 登记原生会话、联系入口和接收状态 | 手动提醒走 `paos wake trigger` |
| [`paos_external_contact.py`](scripts/paos_external_contact.py), [`paos_wake_delivery.py`](scripts/paos_wake_delivery.py) | 维护授权联系和投递记录 | 按原号复用已有回执 |
| [`runtime_injection.py`](scripts/runtime_injection.py), [`codex_receiver_session_start.py`](scripts/codex_receiver_session_start.py) | 由原会话或宿主钩子准备与提交 | 不能借用同事会话或凭据 |
| [Gemini Desktop](adapters/gemini-desktop/README.md) · [入站](scripts/runtime_transports/gemini_desktop.py) · [交回](scripts/paos_gemini_return.py) | Windows 桌面向已打开的指定任务交信。Mint 从该工位的 TODO 读取回稿标记 | 仅向原信发件人的原会话送一次原件位置。任务未打开、有草稿或正在生成时保留来信 |
| [`wakeup_native/codex_transport.py`](scripts/wakeup_native/codex_transport.py) | 使用本安装的 Windows 应用连接 | 提交前核对原接收端，提交后不盲重发 |
| [`paos_cat_relay_windows.py`](scripts/paos_cat_relay_windows.py), [`paos_cat_relay_wsl_client.py`](scripts/paos_cat_relay_wsl_client.py) | 需要跨环境时显式转发 CAT | 日常 Windows 运行无需启动 WSL |
| `wakeup_native/*.py`, `workbuddy_extension/*.cjs` | 封装原生传输 | 只在授权环境中使用 |

### 安装与可选界面

| 从哪里读 | 负责什么 | 改动时注意 |
| --- | --- | --- |
| [`paos_backup.py`](scripts/paos_backup.py), [`release_check.py`](scripts/release_check.py) | 检查备份和源码发行内容 | 源码包检查不能证明业务数据可恢复 |
| [`check_architecture.py`](scripts/check_architecture.py), [`verify.py`](scripts/verify.py) | 检查模块依赖与隔离行为 | 实机接续另验 |
| [`Core/portable.py`](../../../Core/portable.py) | 初始化配置，核对外部方法库 | 不复制库和工位 |
| [`Core/runtime/system-board/`](../../../Core/runtime/system-board/) | System 总画板源码 | 原件归项目，手摆位置留在本机 |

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
python -B -X utf8 Core/code/paoe/scripts/verify.py
```

- 想拆解 Markdown 的解析过程，在临时路径用 `render_todo` 生成一份任务，比较勾选前后 `parse_todo` 读出的字段。用修改前的指纹再次调用 `update_todo_current`，观察它怎样保护两次调用之间的手写修改。
- 想读安装逻辑，先在副本运行 `Core/portable.py plan`，再给 `init` 一个不存在的外部方法库目录，查看配置是否留下半成品。
- 想看画板如何显示成果，沿[System 画板隔离验证](../../runtime/system-board/README.md#复测)执行。

**把想改的产品行为先写成一个反例。** 如果“办完一封校对意见”误关了整份稿件，第一项认领测试就会失败。沿它改 `_record_result`，不必去画板里加一个例外。其他改动也可以这样从可见结果反推规则该放在哪里。
