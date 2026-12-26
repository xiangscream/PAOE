# 入职与唤醒器

## 入职

完成 TODO 的 `ONBOARD`：

1. **了解体系**：读 [AGENTS](../../../AGENTS.md) 和 [ENTRY](../ENTRY.md)。System 管运行，Libraries 管方法，项目库管业务。
2. **继承业务**：沿 [INDEX](../../../INDEX.md) 读原件与交接，确认目标、现状、未完事项；下一步写本人 TODO。
3. **更新成员信息**：补 [TEAM](../../../TEAM.md) 本人职责、专长和工位入口；职责变化与 Coordinator 对齐。
4. **按需接通宿主提醒**：空库启用 PAOE 主体（含唤醒）后，按本人实际使用的 Harness 接入；Mint、CAT、System 画板、Dot 桥按需启用，不要求预设账号、全部启用或私有服务。下方各 Harness 节保留为接入与旧工位兼容手册；未接入不影响 `task new/log/resume` 与普通消息直发。真实入职与验收仍按[使用与验收](#使用与验收)完成，但不要求强制认领。

本页现在是 System/Project-Template 的共享入职与宿主接入手册；新工位只生成 ENTRY、TODO、mailbox 与共享收件选择，不复制本页到工位，也不逐席生成 `contact.py`、`CONTACT.md`、`STATUS.md`、`notices/README.md` 或四端脚本。旧工位已有这些文件暂时沿用。

## 代码

| 文件 | 用途 |
| --- | --- |
| [antigravity.py](antigravity.py) | 共享 Antigravity 接入脚本：支持 `--installation-file`、`--home`、`--session-id` |
| [wake_entry.py](wake_entry.py) | 共享入口定位与身份校验；仅安装内共享路径可用 `--home` 指定已登记工位 |
| [codex.py](codex.py) | 旧工位本地入口沿用；新工位用 PAOE 主体或 `paos wake` 系列 |
| [opencode.py](opencode.py) | 旧工位本地入口沿用；新工位用 PAOE 主体或 `paos wake` 系列 |
| [dsh.py](dsh.py) | 旧工位本地入口沿用；新工位用 PAOE 主体或 `paos wake` 系列 |

新工位由 PAOE 主体 GUI 登记工位、配置各端接入，并通过 `wake status`、`wake trigger` 或发消息直接处理，无需用户手写 JSON。需要外部授权收发时，从已安装主体运行共享 Contact 入口：

```powershell
python Core/code/paoe/scripts/paos_contact_entry.py --installation-file '<安装描述绝对路径>' --home '<本人S号>' status|prepare|send|notify ...
```

## 配置与启动

新工位不在本人工位生成 `notices/` 目录或私有脚本，不需要逐席配置私有 JSON。先按本页第 1 节使用 PAOE 主体接入实际宿主；旧工位已有的本地 `notices/*.py` 保留，继续按本节旧命令使用。共享 Antigravity 入口从安装 System/主体根执行；`--installation-file` 取 ENTRY 的安装描述，`--home` 填已登记的本人 S 号。

以下 Codex / OpenCode / DSH 的本地 `notices/*.py` 与私有 JSON 步骤仅适用于旧工位已有本地脚本；新工位不要照抄，直接使用 PAOE 主体 GUI / `paos wake` 系列（`wake bind`、`wake status`、`wake trigger`）或共享 Antigravity 入口。

### Codex

```text
python notices/codex.py bind --session-id <本人真实ThreadID>
python notices/codex.py prepare
python notices/codex.py status
```

已登记 Codex 接收器的本人从原 Desktop 用 `paos orient <project> <本人Sxxx> --resume` 复工，入口同时准备接收器。宿主可用时，SessionStart 和 UserPromptSubmit 也调用准备逻辑。新建或修改的 Hook 在官方入口审阅，实际执行看接收器日志。 [Hooks](https://learn.chatgpt.com/docs/hooks#review-and-trust-hooks)

### OpenCode / OpenCode2

OpenCode2 的私有目标配置 JSON 填：

```json
{"base_url":"http://127.0.0.1:实际服务端口","api_version":2,"auth_file":"本机授权文件绝对路径"}
```

```text
python notices/opencode.py bind --session-id <本人真实SessionID> --driver-config <本机私有配置JSON>
python notices/opencode.py status
```

`auth_file` 指向现有服务授权文件；沿用本机已登记的服务与模型。旧版 OpenCode 使用对应驱动配置，不套用 `api_version: 2`。

### DSH

DSH 的固定 Session 使用正常接口返回的完整 ID（形如 `session-<uuid>`），不要剥前缀或用裸 UUID 猜补。Session 的 cwd 可以是 Human 的实际工作区，不必等于项目根；Project 工作材料按 ENTRY 定位，不强迫搬工作区。当前 0.1 DSH 插件（`paos-core.mjs`）在模型执行前要求 Contact 已登记可验证的 `stop_file` 定位。正常安装入口首次绑定时自动登记 `<data_root>/runtime/dsh-context/<本人Sxxx>/STOP`；重新绑定沿用本人原有 DSH STOP，即使原生 Session 改变也不丢暂停设置。这里只登记定位，不创建 `STOP` 文件。

将接收器发现文件的绝对路径保存为本机私有配置 JSON，不复制 secret。`stop_file` 可省略；只有需要指定其他暂停位置时，才显式填写该绝对路径。**不要预先创建 `STOP` 文件**，文件存在即表示暂停注入。

```json
{
  "receiver_file": "<本机DSH_HOME>/wake-receiver/receiver.json",
  "mode": "queue"
}
```

从本人工位目录按原本人会话与现有模型执行绑定与只读回读（保留原账号、模型与已有绑定，普通安装或补齐只改本人登记，不重置其他员工）：

```text
python notices/dsh.py bind --session-id <本人DSH_SESSION_ID> --driver-config <本机私有配置JSON>
python notices/dsh.py status
```

回读确认 `stop_file` 为非空绝对路径；正常入职时 `stop_present=false`，既有暂停标记则原样保留。接收器由 DSH 的 `wake-receiver` 插件提供，只监听 `127.0.0.1`。`status` 读取绑定和接收器发现文件的 PID/heartbeat 事实，不连接入口；`prepared=true` 只表示记录、secret 存在、PID 未被确认死亡且 heartbeat 新鲜，heartbeat 缺失/不可解析/过期均为未准备，且不等于在线。记录可用时不再显示未注册 `reason` 或重新 bind 的 `next_action`，只有真正异常才给修复提示。需要在线健康时用 DSH 侧 `dsh_wake.py status`。接收器不创建 Session、不取消回合；PAOE STOP 只阻止后续注入，不能声称已停止运行中的回合。

### Antigravity App

本流程已在 Windows 上的 Antigravity App 2.33.0（Sidecar 唤醒）与 2.34.0（工作区 Hook 接入）实测。System 0.2.29 起支持该驱动。从本人 [ENTRY](../ENTRY.md) 取 PAOE 命令前缀。用 `paos wake bind --help` 核对 `antigravity`，用 `paos install show` 核对该安装的 `source_root`。下文的 `antigravity_sidecar.py` 位于此 Source 的 `scripts/wakeup_native/`。

#### 确认本人 App 会话

在以后用于收信的原 App 会话里读本人 ENTRY 和 TODO，记下项目 ID、员工号和 App 会话完整 ID。界面未显示 ID 时，见 [按本人回告查会话 ID](#按本人回告查会话-id)。`agy` CLI 用自己的会话 ID 续接。用 `paos wake status <项目ID> <本人S号>` 核对现有绑定与 STOP 路径，沿用已有 STOP。

#### 启用本人的 Sidecar 并绑定工位

由有权配置本机的本人在 Windows App 原会话确认会话 ID。先核对当前工位、STOP 和历史绑定。保持 App 开启，从安装 System/主体根执行共享入口；旧工位已有本地 `notices/antigravity.py` 时也可沿原路径执行。安装描述取自 ENTRY。

```powershell
python Project-Template/Workstations/_workstation/notices/antigravity.py --installation-file '<安装描述绝对路径>' --home '<本人S号>' --session-id '<本人 App 会话 UUID>'
```

脚本创建本人独立项目、空权限表和 Sidecar 配置，启用后等待宿主登记，核对唯一目标和回环监听，再通过正式绑定入口登记并回读当前绑定。若 15 秒内没有登记，先核宿主日志和配置。遇到旧会话、已停用、STOP 或登记冲突，交维护人确认。验收时只发一封新信。

回读 `runtime=antigravity`、`native_session_id` 和 STOP，再按本页 [使用与验收](#使用与验收) 核对同一封验收信，核对原 App 会话实读回告。复工时回到同一个 App 会话。App 重新加载时端口可以变化，Contact 继续读取固定路径下的登记。登记缺失或拒连时查本人 Sidecar 的启用状态和 `sidecar_data/<ID>/logs/`。提醒已受理但没有回告时，沿原信和 `sidecar_data/<ID>/events/` 核对。

#### 原会话开工与续工

从 Antigravity App 的项目选择器进入真实项目目录，回到已登记的原会话。开工与恢复时按本工位 ENTRY 执行 `paos orient <项目ID> <本人S号> --read`，再沿 TODO 阅读当前任务和原件。需要精简的当轮上下文时，用 `paos context read <本人Home ID> --reason turn`。

提醒继续走上文已登记的 Sidecar 和原 Contact。停轮前按 [TODO 与铸币](obsidian://open?vault=System&file=Guide%2FTODO-AND-MINT.md) 记录下一步并报告休眠，驻留程序按 TODO 负责续工。若旧安装朝本包内已退役的工作区钩子文件发出调用，由安装负责人沿原配置备份移除对应 PAOE 条目。

#### 后台提醒后的收信与公开回复习惯

Antigravity App 的后台唤醒消息以系统提醒进入会话，Human 在聊天界面里不易直接看到原信内容。收到后台提醒后，应先实读工位原信（`paos mail read` 或读取对应 CAT 消息），再在原聊天公开回复中让 Human 一眼看懂协作脉络：

- **短消息直接带原话，长信留核心原话与原件入口**：短消息在公开回复中直接显示发件人、主题和来信原话；长信保留核心请求原话与可点击的原件路径，不省略来信只报结果，同时隐去 token、凭据等敏感字段；
- **结尾标明协作双方**：在回复末尾写清协作双方与原信/房间标识，方便追溯；
- **三段状态分开判断**：原生提醒受理、本人实际读信与发件方收到回告三者各自独立核对，不把 Sidecar 受理当作已读，也不把本端公开回复当作对方已收到交接。

#### 按本人回告查会话 ID

在 PowerShell 生成唯一标记。此方法已在 Windows Antigravity App 2.33.0 的本机索引上验证。

```powershell
$wakeMarker = 'PAOE-WAKE-READY-' + [guid]::NewGuid().ToString('N')
$wakeMarker
```

请本人已有的 App 会话回显该标记。答完后在同一 PowerShell 查 ID。查询只读本机索引，只输出唯一命中的 ID。

```powershell
@'
import sqlite3
import sys
from pathlib import Path

index = Path.home() / ".gemini/antigravity/conversation_summaries.db"
if not index.is_file():
    raise SystemExit("未找到本机 App 索引，请从 App 会话入口或由 Rooter 核对。")
with sqlite3.connect(index.as_uri() + "?mode=ro", uri=True) as db:
    matches = db.execute(
        "SELECT DISTINCT conversation_id FROM conversations_fts "
        "WHERE instr(coalesce(agent_body,''),?) > 0",
        (sys.argv[1],),
    ).fetchall()
if len(matches) != 1:
    raise SystemExit("标记未唯一命中，请确认本人 App 会话已完整回告。")
print(matches[0][0])
'@ | python -X utf8 -B - $wakeMarker
```

新版索引不可读时，从 App 会话入口或请 Rooter 根据本人回告核 ID。

## 使用与验收

单次原生提醒：新工位由 PAOE 主体或 `paos wake trigger <project> <agent> --prompt "读取本人TODO并继续"` 触发；旧工位沿用本地 `python notices/codex.py wake --prompt "读取本人TODO并继续"`（OpenCode 换成 `opencode.py`，DSH 换成 `dsh.py`）。这条命令只提醒，不保存 Mail；正式交接仍用 ENTRY 中的 `paos agent send`，已接入提醒时再按需加 `--remind`。普通消息无需任务号或先认领。

各 Harness 均先核对原会话、STOP 与接收状态。Codex 核进程和应用连接，OpenCode 核服务及目标目录，DSH 核心跳，Antigravity 核独占目标及回环监听。未接入宿主提醒不影响 `task new/log/resume` 和普通消息直发。

### 发件人只发一封验收信

标记只放在正文。若已有符合要求的验收信，沿原消息号继续，跳过发信步骤。发件人保留消息号和原生请求号，不把标记另发给收件人。仅在已接入对应宿主提醒时为本次试投加 `--remind`。

```powershell
$readMarker = 'PAOE-READ-' + [guid]::NewGuid().ToString('N')
$testMid = 'wake-onboard-' + [guid]::NewGuid().ToString('N')
paos agent send '<发信方项目ID>' --to '<接收人S号>' --sender-kind agent --sender-id '<发信人S号>' --subject '入职验收试投' --body "请在原会话实读，回告标记 $readMarker 和原会话 ID。" --message-id $testMid
```

### 收件人在原会话实读并回告

跨项目时用收件方的项目号。把尖括号内的值替换为实际值。用 `paos inbox` 找到原号，再用 `paos mail read` 实读正文；需要把原话留入任务或共用稿时，用 `task log --mail` 入稿并收原信，不要求先认领或把信挂到固定入职任务。验收以实际回告内容为准，不以认领或 `read_at` 代替。

```powershell
$project = '<收件方项目ID>'
$me = '<本人S号>'
$mid = '<原消息ID>'
paos inbox $project $me
paos mail read $project $me $mid
# 可选：需要将原话留入本人当前任务时，写入成功后原信自动收起
paos task log $me --mail $mid --body '已实读，回告见原会话'
paos mail reply $project $me $mid --message-id "reply-$mid" --body '验收标记 <正文标记>，原会话 <会话ID>'
```

发件人用发信项目号查 `paos mail status <发信方项目ID> <原消息ID>`，再打开回信核对标记和会话 ID。登记已读、原生受理均不能单独证明本人实际处理。双方核对通过并完成真实入职项后，收件人按原号办结验收信；没有匹配的回告就保留待验。

需要沿用原正式入职流程时，仍可按原顺序执行 `paos attention read $project $me <notice_id>`、`paos attention source-status $project $me --source-kind mail --source-ref $mid`、`paos mail claim $project $me $mid --task ONBOARD`、`paos mail reply $project $me $mid ...`；这些是保留的原专项流程，不是普通消息或日常任务的前置，也不要求日常入稿使用 `claim_task_ref`。

保留原 Session、模型和 STOP。状态未知或提醒结果不明时查原信，不自动重发。`notice-*.md` 是消息记录；本页和脚本不算待处理 Notice。
