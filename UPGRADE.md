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
