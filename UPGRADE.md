# PAOE 安装、初始化与升级

本文以 **System 0.3.31** 为操作基准，命令使用 Windows PowerShell。按你的起点选一条路。

| 你的起点 | 从哪里开始 |
| --- | --- |
| 想先试试 Agent 能不能从文件接班 | [纯文件起步](#纯文件起步) |
| 第一次安装 CLI 和运行底座 | [下载并核对发行包](#下载并核对发行包) → [新装与初始化](#新装与初始化) |
| 机器已装好，想开始接手工作 | [已安装机器上的首次使用](#已安装机器上的首次使用) |
| 已有项目、工位或运行配置 | [已有安装的升级与回退](#已有安装的升级与回退) |
| 想先看懂各部分怎样配合 | [架构与流程导览](#架构与流程导览) |

## 纯文件起步

把[公共运行指南](Guide/README.md)和[项目母版](Project-Template/README.md)交给能读写本地文件的 Agent。在单独的项目目录维护 `INDEX.md`（项目现状与成果）、`TEAM.md`（分工）和工位的 `ENTRY.md`、`TODO.md`（接手入口与当前责任）。让一位 Agent 接一个真实小任务，把成果写回项目，再从另一会话沿工位入口接读。Obsidian 可直接打开项目目录，方便浏览和手工修改。

这条路径验证文件、规则和接班方式。需要 CLI 收件、自动检查点、向原会话唤醒或本地检索时，再安装和配置对应组件。

## 下载并核对发行包

从 [System 0.3.31 发行页](https://github.com/xiangscream/PAOE/releases/tag/system-v0.3.31) 取同一版本的 `PAOE-System-0.3.31.zip`、`PAOE-System-0.3.31.zip.sha256` 和 `FILES.json`，放在同一个目录。安装 CLI 需要 Python 3.10 或以上，核心使用标准库。

在下载目录运行以下命令。校验不通过时应重新下载同版文件。

```powershell
$downloadDir = (Get-Location).Path
$zip = Get-Item -LiteralPath '.\PAOE-System-0.3.31.zip'
$expected = ((Get-Content -LiteralPath "$($zip.FullName).sha256" -Raw).Trim() -split '\s+')[0]
if ((Get-FileHash -LiteralPath $zip.FullName -Algorithm SHA256).Hash -ine $expected) {
    throw 'ZIP 的 SHA-256 与发行校验文件不符'
}
$package = Join-Path $downloadDir 'PAOE-System-0.3.31'
if (Test-Path -LiteralPath $package) { throw '请在没有同名目录的位置解压' }
Expand-Archive -LiteralPath $zip.FullName -DestinationPath $downloadDir
Set-Location -LiteralPath $package
if ((Get-FileHash -LiteralPath '.\FILES.json').Hash -ne
    (Get-FileHash -LiteralPath (Join-Path $downloadDir 'FILES.json')).Hash) {
    throw '包内文件清单与同版发行清单不符'
}
Get-Content -LiteralPath '.\VERSION'
```

版本应显示 `0.3.31`。`BUILD.json` 与 `SOURCE.lock.json` 记录该包的 System 和 Core 来源。需要逐文件校验时，从同一 tag 的源码目录执行 `python release.py verify <ZIP文件>`。

## 新装与初始化

### 1. 准备方法库，初始化本机配置

在解压后的 **System 根目录**运行。如果已有独立的 Workflow 和 Skill 库，跳过两条 `library init`，把 `$workflow` 和 `$skill` 指向各自的实际目录。首次使用可用包内 CLI 初始化两座本地空库，从自己的方法开始积累。

```powershell
$system = (Get-Location).Path
$workspace = Split-Path -Parent $system
$cli = Join-Path $system 'Core\code\personal-agent-os\scripts\paos.py'
$install = Join-Path $system 'Core\config\local\installation.json'
$workflow = Join-Path $workspace 'Libraries\workflow'
$skill = Join-Path $workspace 'Libraries\skill'

python -X utf8 -B $cli --installation-file $install library init workflow --root $workflow
python -X utf8 -B $cli --installation-file $install library init skill --root $skill
python -X utf8 -B .\Core\portable.py plan
python -X utf8 -B .\Core\portable.py init --workflow-root $workflow --skill-root $skill
python -X utf8 -B .\Core\portable.py doctor
python -X utf8 -B $cli --installation-file $install health
```

`plan` 预览默认位置。`init` 写入 `Core/config/local/` 下的安装描述和方法库登记，默认将运行数据放到 `Core/data/`。`doctor` 核路径和配置，`health` 核 CLI 能读到该安装。此时可以没有项目、员工号登记、Rooter 工位或会话绑定。上面的 Python 调用可直接用，便携初始化本身不会在系统 PATH 安装 `paos` 启动器。

### 2. 登记第一个项目和工位

下面是一个全新安装的示例，`1999` 和 `S001` 是示例项目和员工号。实际工作按本机名册分配号码。已经有名册的安装沿用它，只登记新增成员。以下命令在上一步的同一 PowerShell 窗口运行。

```powershell
$project = Join-Path $workspace 'Projects\Demo'
if (Test-Path -LiteralPath $project) { throw '请选择新的示例项目目录' }
New-Item -ItemType Directory -Path $project | Out-Null
$projectPages = @('AGENTS.md', 'WORK-LEAD.md', 'INDEX.md', 'TEAM.md', 'HISTORY.md')
foreach ($page in $projectPages) {
    Copy-Item -LiteralPath (Join-Path $system "Project-Template\$page") -Destination $project
}

$numbers = Join-Path (Split-Path -Parent $install) 'AGENT-NUMBERS.json'
if (-not (Test-Path -LiteralPath $numbers)) {
    '{"S001":"S001"}' | Set-Content -LiteralPath $numbers -Encoding ascii
}
python -X utf8 -B $cli --installation-file $install project register 1999 --root $project --coordinator S001
python -X utf8 -B $cli --installation-file $install workstation init 1999 S001 --root $project --objective '完成一个示例任务'
python -X utf8 -B $cli --installation-file $install orient 1999 S001
```

从项目根的 `INDEX.md` 和 `TEAM.md` 补齐实际业务和分工。打开 `Workstations/S001/ENTRY.md` 与 `TODO.md`，核对能读到原目标与下一步。首次纳入公共规则管理时，按[公共区分发](Guide/guide-upgrade-adoption.md#公共区统一分发system-agents)登记当前母本。保留项目自己的约定。

### 3. 按需开通运行能力

下文的 `paos` 指已配置的本机入口。直接使用便携包时，可把它替换成 `python -X utf8 -B $cli --installation-file $install`。

- **原会话唤醒**。从实际工位的 `ENTRY.md` 恢复，按[入职与唤醒说明](Project-Template/Workstations/_workstation/notices/README.md)准备相应宿主接收端并绑定原会话。用 `paos wake status <项目号> <员工号>` 核连接，再用一次真实交接验证原会话实读和接手。
- **铸币（Mint）和 CAT**。CLI 在正式节点返回相应指南。需要休眠自动续工或到点复核时，维护者另行运行内容观察器并检查原会话能接收。需要实时多人对齐时，再配置 [CAT](CAT/README.md)。
- **Obsidian 和检索**。Obsidian 可直接打开项目目录。跨库搜索另行配置 QMD 及所需索引，用 [`paos search`](Guide/Reference/ops-entry.md#用-qmd-搜库并打开原件)定位并打开原件。

## 本次升级 · 从工位接续，在 System 看协作

先升级共用程序和指南，再用一次真实交接确认原工位、提醒、任务和交付仍能独立工作。按[画板迁移步骤](Guide/guide-upgrade-adoption.md#启用总画板)接回各库原件，验证后撤旧。下面各版本的部署说明只用于核对当时的安装。

- 办完一封信，`mail result` 只记这封信的结果。连同任务一起结束时才加 `--close-task`。其余来信分别处理。
- 交一章用 `stage deliver`，保留整套稿件和其他在途工作。只改某项的打算，用 `task update` 指定工位、任务和 `--plan`。
- 在原 TODO 更新 `--present`，不用额外发布。需要批准时才另行提审。原来逐库发布的作品和未决意见先接回再退出。

## 0.3.46 交接与代码导读

从[一封校对意见](Core/code/personal-agent-os/CODE-TOUR.md)读懂认领、进度、提醒和交付。本版拆开命令声明、工位定位、查信和归档，统一办信与宿主回执的解释。CLI 用法与数据格式沿用上一版。

按整包更新共用程序，保留原安装描述、收件存储和工位原件。更新前让内容观察器正常排空，更新后沿原入口启动。逐项目运行 `paos --json task lines <项目号>`，再沿一封已有交接核对发件人看到的任务号。项目画板仍为 0.5.0，无需重新分发同版插件。

## 0.3.45 在 WSL 中读取已登记项目

项目主线、交接跟踪和延后入箱沿用原有路径转换。使用同一份安装登记，在 Windows 和 WSL 分别运行 `paos --json task lines <项目号>`，核对项目号、主线和成员。无需更改登记、复制项目或替换 0.5.0 画板。回退到 0.3.44 后，Windows 入口仍可用，WSL 会再次遇到旧的项目根定位问题。

## 0.3.44 按任务接续与项目画板

先更新读取端，再写新字段。保留现用版本、项目登记、各库的插件设置和布局。用新版 CLI 在副本中读旧 TODO、来信和等待。重载观察器和仍驻留旧读者的入口，核对真实运行版本。确认参与同一份 TODO 的读者都识别正文、Plan 和 Present 后，再按[逐项更新](Guide/TODO-AND-MINT.md#从任务找到成果)试写一项。无需批量重写工作表。

同一发行包提供通用项目画板。当时按项目库分别启用。一次只复制程序，保留该库原有配置。没有主线时允许空表。若提示找不到“当前主线”，请核对 INDEX 的二级标题。停用插件后用原工位 CLI 接续。

**回退**　发现串库、漏投或丢字就暂停该批。画板单独退回原程序和该库设置。共用程序回退前，先让上一版在副本读取最新工作表。0.3.43 无法解析新增字段和正文。此时保留可读的新入口，暂停新增写入，逐项核对原文与依赖后再恢复旧格式。不要用旧表覆盖新工作，也不要清空交付或提醒回执。

## 0.3.43 云桥回件提醒

云桥先把 S033 的定向回件存到原工位。对同一封回件，只有原绑定明确返回忙或离线、确认未提交时，云桥才能再次提醒。已受理、结果不明、换绑、STOP、已认领或已处理时均不再提交。旧铸币记录占用同一来源时保留原请求号和回执。普通邮件和 CAT 仍按原规则去重。

先升级 System，再由云桥维护人接入 `wake trigger` 的 `--retry-unsubmitted`。本版只认 `--source-kind system` 和 `mail:dot-re-…` 来源，原信必须是项目 `3002` 的 `S033` 发给该工位的定向回件。这两个值是[当前实现](Core/code/personal-agent-os/scripts/paos.py)中 `_verify_wake_source` 的固定限制。命令里的项目号则取收件人的登记项目，唤醒 Rooter 用 `rooter rooter-001`。不得另传 `--root` 或 `--model`。

回退前停用云桥的新调用，保留收件库、绑定和提醒记录，避免重投。

## 0.3.42 主线与交接

项目 INDEX.md 在 `## 当前主线` 下每行列一项，例如 `- **A001/T1** · 核对交付`。用 `paos --json task lines 3002` 读取本项目主导任务、直接分工和等待。这里及下文的工位、任务、项目和消息号均为示例。以登记工位为准。历史裁决按原主线号写在 HISTORY.md。链接检查同时识别原文标题和网页标题锚点。

1. 承接者实读后用 `paos mail claim 3002 A002 note-01 --task T2` 接入现有任务。负责人用 `paos task link A001 T1 --assign A002/T2` 登记直接分工。单独等待用 `--wait-for` 和 `--condition`，不会增加分工。
2. 先保全原话、批注和独有证据。承接者确认要点后执行 `paos input-cleanup A002 --message-id note-01 --disposition transferred --preserved-ref task:T2 --takeaway "复核第二版的两处改动"`。要点写回本人任务，原号仍可查。后续按任务交付与验收。其他收件人仍可接手。旧委托只有原信可证明分工、另有任务使用原件或写回失败时，先保留原信。
3. 纯提醒经本人登记实读且确认无需行动，可用 `paos input-cleanup A002 --message-id info-01 --disposition read_only`。收信人只处理自己这一份。已接手的委托不能按纯提醒清理。
4. 发件人用 `paos task compact A001 T1 --mail 3002:note-01` 预览，再加 `--apply` 收起已完成交接。去掉 `--mail` 时核对整项。多人委托保留未接方所需的跟踪。不要把 transferred 或 read_only 当作业务办结。可用 `paos mail status 3002 note-01` 复查，不必再发一次。

只换 System 不会重写历史 TODO，也不安装画板。切换前保留原程序与本机数据。回退 0.3.41 时停用新命令，恢复旧程序并保留新旧回执和直接分工。旧版不识别新的交接分类，不会还原已清正文。按原任务和已保全原件继续，勿重投。

## 0.3.40 发布和采用

合并独审通过的代码后，在 main 上手动运行 System baseline checks，输入 VERSION 中的正式版本号。普通推送和 PR 只验证。Windows 作业从提交构建一次，在解包目录核对观察器、自动选项、新工位首次收件、新装和升级。必测项缺失、跳过或失败时停止。全部通过后，发布作业核对三个文件与测试时的摘要、主线提交和标签，再上传同一份 ZIP、FILES.json 和校验文件。发布中断时先查标签和资产，保留已存在的版本。

安装后确认观察器已从新代码启动。单文件被占用时，核对同批其他文件和到期提醒，再释放文件并查补记。自动恢复跳过完成和取消项，仍可按任务号查历史。

新工位按[创建步骤](Project-Template/README.md#新项目和工位的创建)登记并初始化，成功后再投第一封信。若在发布工位前中断，修正错误后沿原工位重试。已有收件数据发生冲突时，先查原件和归属。回退到 0.3.39 时保留收件库与选择文件，恢复原代码和观察器。更早版本按下节办理。

## 0.3.37 收件记录迁移

安装新版不会自动搬动旧信。安装维护人逐工位切换，先在副本演练。从 0.3.40 起，登记后用 `workstation init` 创建的新工位已启用库外收件。已有 TODO 的工位沿用原收件方式。迁移期间，暂停所涉工位的发件、回件、观察器及其他写入，核对没有在途操作，备份工位及安装 Data。所有写入方须使用支持新格式的版本。

在解包后的 System 根目录运行。下例中的工位号和安装文件换成本机已登记的值。

```powershell
$tool = 'Core/code/personal-agent-os/scripts/paos_inbox_migrate.py'
$install = "$HOME/.paos/installation.json"
python $tool --installation-file $install --home S001 check
python $tool --installation-file $install --home S001 apply
```

`check` 只盘点。核对数量与归属后才运行 `apply`。每个工位使用安装 Data 下的一份收件库。工位里的 `.paos-inbox.json` 指向该库，迁机或备份请同时保留两者。在原地址迁移中断时保持停写，排除冲突后重复同一命令。不得删掉选择文件来恢复收件。

核对原信、未读、认领、已办和退场状态，再恢复写入。需要回退时先停写，保持新版可用，运行 `python $tool --installation-file $install --home S001 rollback`。它会还原切换以来的新信和最新读态。确认原入口可读后再换回旧版。跨机变更目录前也先回退，在新机按实际登记重新切换。历史归档及原发件记录沿原位置保留。

## 已安装机器上的首次使用

机器已经配置好时，从现有命令入口运行 `paos install show` 和 `paos health`。Windows 上若未把标准启动器加入 PATH，可用 `& (Join-Path $env:USERPROFILE '.paos\bin\paos.cmd') install show`，再从同一入口运行 `health`。确认实际安装位置和健康状态，再读项目 `INDEX.md`、`TEAM.md`，沿本人 `ENTRY.md` 打开当前 `TODO.md`。如果只使用便携包，直接用该安装的 Python CLI 和既有安装描述运行同两条子命令。需要升版时再按下一节操作。

## 已有安装的升级与回退

1. **先记录当前安装并做备份。** 用当前入口执行 `paos --json install show` 和 `paos health`，记录实际的 `path`、`source_root`、`data_root`、库登记和 Rooter 工位。保存原配置、登记与运行数据、项目和工位文件、未提交编辑，以及实际使用的启动器和接收配置。若发行版另有迁移要求，按其说明备份和迁移。
2. **并列解压同版校验过的新包。** 进入新版 System 根目录，在原安装描述上只读预检。原安装已有的工作与状态继续由原配置定位。正式切换前，先暂停会被替换的后台写入进程。
3. **切换代码定位。** 用新版 CLI 写回原安装描述并保留数据和库位置。把日常启动器和后台服务指向新版脚本与同一份安装描述，沿原入口恢复受影响的服务。已有工位、员工号及会话沿原登记继续使用。

```powershell
$newCli = (Resolve-Path -LiteralPath '.\Core\code\personal-agent-os\scripts\paos.py').Path
$newSource = (Resolve-Path -LiteralPath '.\Core\code\personal-agent-os').Path
$install = (Resolve-Path -LiteralPath (Read-Host '当前 install show 给出的 path')).Path

$before = python -X utf8 -B $newCli --installation-file $install --json install show | ConvertFrom-Json
if ($LASTEXITCODE -ne 0 -or -not $before.configured) { throw '无法读取原安装' }
python -X utf8 -B $newCli --installation-file $install health
if ($LASTEXITCODE -ne 0) { throw '预检未通过' }

$backup = "$install.before-0.3.31-$(Get-Date -Format yyyyMMdd-HHmmss)"
Copy-Item -LiteralPath $install -Destination $backup
python -X utf8 -B $newCli --installation-file $install install configure `
    --source-root $newSource `
    --data-root $before.data_root `
    --library-roots-config $before.library_roots_config
if ($LASTEXITCODE -ne 0) { throw '安装定位未切换' }
python -X utf8 -B $newCli --installation-file $install install show
python -X utf8 -B $newCli --installation-file $install health
```

**采用验收。** 用 `content watch --rules-status` 检查公共区，按[分发说明](Guide/guide-upgrade-adoption.md#公共区统一分发system-agents)处理过期或冲突并保留人工约定。核对新版代码定位、原数据和方法库位置、项目和工位。自动运行的安装再核观察器状态，并从原会话接一笔真实工作，读到原 TODO，实际处理后回查成果。旧目录可能仍承载原配置或数据，继续按 `install show` 核对。

**需要回退时。** 暂停受影响的写入，保全切换后新增的输入与改动，再按本机备份恢复原安装描述、代码入口和后台启动配置。仅切换代码定位且数据格式兼容时，可以用刚才保存的 `$backup` 恢复安装描述。公共区合并或数据迁移的变更按原备份分别处理。恢复后用原 CLI 核健康、原项目与工位，并从原会话回读。[发布采用与回退](Guide/guide-upgrade-adoption.md#数据转换与回退)

## 架构与流程导览

### 1. 三层骨架

![PAOE 三层骨架。文件与 CLI 是底座，流程文档说明怎么工作，Mint、Wake 和 CAT 在需要时接续。](Guide/images/install/01-three-layers.png)

先把业务写进人和 Agent 都能打开的文件，再按需配置 CLI 与自动接续。图中的客户端是可使用的工作界面，唤醒是否可用取决于该原会话的绑定与接收端。

### 2. 四类文档库

![四类文档库与底座。Projects 存业务，System 存规则，Libraries 存方法，EXM 存可追溯的经历。](Guide/images/install/02-four-vaults.png)

项目里从 `INDEX` 找结论、从 `TEAM` 找同事、从工位 `TODO` 找当前动作。Libraries 和 EXM 分别回答“怎么做”和“以前为什么这样决定”。本机运行数据按安装描述保存。

### 3. 流程文档怎么读

![从 AGENTS 的短导航按需要分流到运行指南、工作流、技能与工具。](Guide/images/install/03-workflow-docs.png)

从[公共 AGENTS](Project-Template/AGENTS.md)与工位入口定位当前责任。多人统筹时读 [WORK-LEAD](Project-Template/WORK-LEAD.md)，需要方法时读 Libraries 的相应 Workflow 或 Skill，需要了解运行节点时读 [TODO 与铸币](Guide/TODO-AND-MINT.md)。

### 4. Mint 怎样提醒接续

![Mint 核对 TODO 的可执行责任。Wake 将提醒送回已绑定会话，正式办结时提示阅读对应收尾指南。](Guide/images/install/04-mint-wake.png)

0.3.31 中，首次认领 Mail 或首次开始一项 1 类直派会提示开工，普通进度更新保持安静。观察器为可接续的休眠会话安排提醒，按条件等待的事项留在原任务。办结提示送出后，由 Agent 按实际情况归位成果、清理已办输入，并保留后续依赖。[实际节点与指南](Guide/TODO-AND-MINT.md#日常工作节点)

### 5. 统筹者和执行工位怎样接力

![Human 定方向，Coordinator 组织多人工作，执行 Agent 在固定工位接手并回交原件。](Guide/images/install/05-coordinator-agent.png)

`0` 类为需要多方配合的工作，按计划和分工组织。明确的 `1` 类直派先对齐、落本人 TODO。需要网页侧研究与方案时，可按 `2` 类约定使用外部工具并回交来源。外部工具需要各自的账户和授权。成果与继续工作的入口最终回到项目。
