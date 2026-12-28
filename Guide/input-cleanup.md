# 任务完成后的输入清理

普通来信用 `task log --mail` 写入任务原话或共用稿后自动收原信，无须先认领再逐封提交结果。需要回看时仍可用 `paos mail status <项目> <消息号>` 查看每位收件人的原工位、正式流程回执与保留位置；没有依据的旧记录留空。已清理、撤回或替代都不代表该任务通过验收。

分工在主线 TODO 登记。用 `paos task link <主责工位> <主线号> --assign <成员工位>/<任务号>` 关联已有任务。两端用 `paos mail task-status <项目> <工位> <任务号> --links` 查明确分工和反向引用。普通通信与发信跟踪不建立分工。直接分工允许清理已办普通信，成员任务在所有主线解除依赖前继续保留。主线办结后用同一参数执行 `task unlink`。中途改派，先关联已接手的新任务，再用 `task unlink <主责工位> <主线号> --assign <原成员>/<原任务> --replaced-by <新成员>/<新任务>`。以委托信本身为分工依据时，须保留该信到解除关联。

已[切换收件库](../UPGRADE.md#0337-收件记录迁移)的工位通过 `paos mail read <project> <self> <MID>` 读原信，用 `paos attention source-status <project> <self> --source-kind mail --source-ref <MID>` 核对处理状态。旧文件路径可用于原任务定位。文件浏览器无法直接打开这些旧路径。新任务引用 `mail:<MID>`。独有原话、业务决定和成果归入已有主题页，画板关系沿 TODO 维护。普通交接无需另建笔记。

真实责任进入本人 TODO；普通来信在 `task log --mail` 入稿时把原话接到任务或共用稿并自动收原信，不要求先认领或另建 Task。成果及独有 Human 原话先回到项目或 EXM 的现有主题，普通交接载体不默认永久归档。很小的随手事项不用强建 Task。

## 在原完成入口一次交清

- 日常来信实读后用 `paos task log <self> [TaskID] --mail <MID> --body "本信处理与成果位置"` 把原话与处理写入当前任务或共用稿；写入成功后原信自动收起，不再要求先认领或称办完本信。若这封回复同时代表整项完成，仍用原明确验收入口收口。
- 明确阶段交付与整项验收保留原命令：`stage deliver` 交一段，已有普通 Task 或按原 Human 决定验收的整体事项用 `paos task accept <self> --task <TaskID> --artifact <成果> --basis <依据> --remaining <剩余事项>`。普通自验也可引用本任务 `stage:交付号`、`session:会话`、HTTPS 链接或 `fact:已核事实`。需人工批准时仍核原决定及版本。
- 需要走原正式 Mail 流程（如入职、正式验收或旧回执）时，仍按 `paos mail result <project> <self> <MID> --result ...` 和 `--close-task`、`--artifact-ref` 原参数办理；安装级 Rooter 复用 `mail rooter-result` 的相同清理参数。已经办过的信不重复提交，单独的整项完成用 `task accept`。

整项验收后按已办范围评估输入清理。未传 `--preserved-ref` 时，使用 Task 的 `artifact_ref`；`task accept` 使用本次已核成果。自动成果须为本项目内可读文件，Rooter另可读已登记Project。缺失或不可读时业务照常完成、输入保留，回执说明原因及正式 `input-cleanup` 补办命令，无需重做验收。

调用方正常结项表示已将必要成果与独有Human原话归位。若原话在另一份EXM/System正文、云端权威原件或其他已完成业务入口，显式传 `--preserved-ref <实际定位>`；此参数最高优先，保留原有业务定位合同，由结项者承担归位判断，不套用自动成果的项目范围或猜测正文价值。不能把唯一原话换成摘要，也不能把将被删除的 Mail/Notice 自己当成保留入口。无需为普通旧回执再造意图稿或逐封审批。

五封信共用一个任务，第一封办完只处理第一封。即使负责人主动结束任务，另外四封仍要逐一确认已办、转交或明确替代后才退出。保管好未完责任和可追溯入口。

Rooter 用本人 `task accept rooter-001` 验收时，`--artifact` 和 `--basis` 可引用当前安装已登记 Project 内的原件，跨库请给绝对文件路径。无需复制成果进 Rooter Home；未登记、越出登记根或缺失的原件仍拒绝。普通 Project 的成果范围保持本项目。验收只更新本人 TODO，`--cleanup-inputs` 也仍只清理本人 Home 的输入，活跃依赖保护不变。

## 阶段交付与回信收尾

每次阶段交付先归位成果、独有原话与后续责任。若原信仍被未完大Task引用，先核它是否还承担真实依赖；本段确已交清时，可将相应来源接到可继续使用的业务正文或阶段成果，再按正式入口补清已实读、办结的载体。尚未接住的依赖继续保留，不能为删除而抹去责任或补造消费。

收件人清本人已办来信；发件人实读结果、接回下一动作或解除等待后，清自己收到的普通回信和Notice。已办载体随阶段退出，不统一积到整项Work完结或夜间；必要待审原件仍保留。完成和例外留在原TODO与成果，普通清理不再生成收件证明、清理回执或另一份总结。文件归属与阅读网络读[库组织指南](Reference/project-work-world-full.md#日常顺手维护)。

## 独立补办与批量处理

按已结束 Task 成组收尾：`paos input-cleanup <self> --task <TaskID> --preserved-ref <保留入口>`。单条输入使用 `--message-id <MID>` 或 `--notice-id <NoticeID>`。未完成 Task 仍引用的输入返回具体依赖者；确已归档的 Mail 留在原历史批次。

未完依赖同时核 `mail:<MID>`、`notice:<NoticeID>` 和本人Home内对应Mail/Notice文件的路径，复用恢复读面的文件定位：Project成员的相对路径以项目根为基准，Rooter以本人Home为基准，绝对路径保持。Windows的正反斜线按同一文件定位；已登记历史收件身份沿准确原Notice保护。依赖Task进入done或cancelled后解除保护，其他文件或其他Home的路径不会被当成本输入。

已由原 Owner/Human 撤回或替代的旧输入可在同一命令指定 `--disposition withdrawn|superseded --decided-by <原决定者> --decision-ref <原决定>`。只按准确决定处理，不伪造 read/handled。旧通信按已确认结束的业务组批量执行，不要求重新研究或建立另一套审批。

同一工位仅剩 Mail 来源的 Notice，且旧委托已有明确撤回或替代决定时，沿原 MID 使用上述单条清理命令，保全位置指向已保存的原 Notice。用 `paos attention source-status <项目> <工位> --source-kind mail --source-ref <MID>` 核对 `mail_missing` 和原读态、办理态。缺少正文不足以证明已消费；仍有在办依赖或改名原信时，先查清其实际去向。

原信已退场，旧工位仍留同一 MID 的通知时，先核第一次退信记录和保全原信。若记录注明当时未找到通知，原件能证实该通知的收件人、项目和 MID，且有明确撤回或替代决定，用 `paos input-cleanup <本人> --notice-id <现存通知ID> --disposition superseded --decided-by <决定者> --decision-ref <原决定> --preserved-ref <保全通知>` 逐条处理。处置、决定者和决定原件必须沿用首次退信标记的原值，首次为撤回时使用 `withdrawn`。若邮箱已恢复这封信，先保留并核对。原信与剩余通知分别保留首次处置记录。

获准逐条代管时使用 `--executed-by <实际操作人>` 声明执行者，记录标记为 caller_declared；此参数不验证身份、不授予权限，也不替代原决定或依赖检查。按任务清理仍仅走本人收尾语义，不能同时传此参数。未指定时沿用本人收尾的工位身份，标记为 home_default；重入沿用首次记录。

早期已有 Mail 而从未生成 Notice 时，明确的撤回/替代仍可成组清理；删除标记记录 `notice_missing=true`，未知的 `was_read/was_handled` 为 null，不补造 Notice 或消费事实。普通 `consumed_deleted` 没有消费证明仍拒绝，未完任务依赖继续保留。

## 删除与重投

每个收件人的 `mailbox/.deleted/<MID>.json` 留最小身份、收尾方式和去重事实，先写标记再删除 Mail、Notice 及侧记录；独立 Notice 使用 `notices/.deleted/`。这些记录不保存正文，也不是历史库。原 dispatch 不改写，同 MID 重投不会重建副本或再次提醒，同 MID 的其他收件人不受影响。

清理后仍可用原 `attention source-status`（Rooter用 `attention rooter-source-status`）查询原来源。已删除时返回 `state=deleted` 和 `deletion` 中的收尾事实、保留入口，不把预期删除误报为Notice丢失，也不伪造一条仍存在的Notice。原未删除输入的读取格式保持。

工位迁址为S号后，同一已登记Home的历史收件身份仍沿原Notice与原read/handled记录核消费。正常读面、独立清理和Task默认清理使用同一登记定位；不改旧邮件/Notice身份来制造消费。删除记录属于当前合法Home，保存准确原Notice定位；其他Home的身份或目录中误放的他人输入不能因此获得清理授权。

迁址前已归档的输入也按同一登记关系识别，返回 `archived_retained`，不改旧归档收件身份或历史文件。同一Task同时引用Mail及其原Notice时作为同一组保留，重入不重新删除或伪造消费。

TODO、文件删除和 CAT 不是同一个事务。任务已完成但个别文件清理失败时，任务不回滚，回执给出 `cleanup_pending`、失败文件和同一 `input-cleanup` 补办入口。不得把部分成功说成全部完成。

## Stop 的本批边界

`Current.inflight` 是在途说明，不作为全局停机信号；Current 的等待只影响对应任务，其他已授权、无等待的 TODO 可继续。本人结束关注时显式将相应 CAT 席位设为 offline；Stop 不再代为更改关注态或强制续工。STOP 和人工中断仍优先。

Codex 多次 Stop block 和同请求内事件粒度仍需真实 Desktop 实测，本批不据单测宣告支持，也不扩展各 Harness 的忙时队列。有限试验的范围与正常配置步骤见[Desktop Stop 试验说明](https://github.com/xiangscream/PAOE/blob/system-v0.4.1/Core/tests/manual/CODEX-STOP-PROBE.md)。
