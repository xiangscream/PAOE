# 安装、配置与升级

第一次在一台电脑使用 PAOE，先判断它是否已经装好。已有安装直接从本机 CLI 进入。准备新机器或替换已有版本时，再进入下面对应的一节。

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

标准 Windows 安装在 PowerShell 运行以下两条命令。第一条给出本机实际的源码、数据、方法库和 Rooter 工位位置，第二条检查安装是否可读。

```powershell
& "$env:USERPROFILE\.paos\bin\paos.cmd" install show
& "$env:USERPROFILE\.paos\bin\paos.cmd" health
```

文中的 `paos` 表示这台机器已部署的命令入口。已有员工用本人 ENTRY、AGENTS 和 TODO 恢复工作。临时协作者从名册找接收者，按获准的项目范围留信。需要长期负责项目时，由 Coordinator 和 Rooter 办理入职。

[项目与同事](PROJECTS.md) · [外部协作](Guide/ops-entry.md#外部-agent-临时协作) · [项目与工位入职](Project-Template/README.md#新项目和工位的创建)

## 新机器安装

从 [System 发布页](https://github.com/xiangscream/PAOE/releases)取得固定版本的 ZIP、`.zip.sha256` 和 `FILES.json`。按同版清单核对后解压。准备好现有 Workflow 和 Skill 库的绝对路径，在 Windows 的 System 根目录使用 Python 3.10 或以上版本运行。

```text
python Core/portable.py plan
python Core/portable.py init --workflow-root <Workflow库绝对路径> --skill-root <Skill库绝对路径>
python Core/portable.py doctor
python -X utf8 -B Core/code/personal-agent-os/scripts/paos.py --installation-file Core/config/local/installation.json health
```

这一步建立本机配置和空安装数据。已有 Rooter 工位可通过 `--rooter-home` 指定实际绝对路径。新项目、员工及其原生会话按入职流程分别登记。外置数据根由维护者事先定位，`doctor` 检查当前 checkout 的配置。已有安装用它自己的安装描述核对。

## 已有机器升级

1. 从 `install show` 记录本机正在用的安装描述和库位置。保存本机改动、人工批注与在途任务。保全项目登记、工位、TODO、通信、会话、绑定、STOP、凭据和 Obsidian 配置。
2. 将指定 tag 的包单独展开并校验。离线交付可按同一 tag 从 Git Bundle 取得。读 `VERSION` 和 `SOURCE.lock.json` 确认 System 版本和 Core 来源。
3. 用新 CLI 显式读取原安装描述，核对登记的项目、工位与 TODO。若新版改变数据格式，先用该版迁移说明检查原数据并保存恢复位置。
4. 按 `paos install configure --help` 切换代码定位。沿用本机的数据根、Rooter 工位和库登记。若新 checkout 自带配置，配置中的库路径仍指向原独立 Libraries。桌面入口、CLI 与 Contact 应使用同一安装描述。
5. 按正式模板的差异合并公共运行规则，保留项目约定、工位正文及 Human 的编辑。重新生成本机项目名册。公共区的具体命令见[公共规则分发](Guide/guide-upgrade-adoption.md#公共区统一分发system-agents)。
6. 从原会话接一项真实工作，确认能读原任务、联系所需同事并把成果交回。需要回退时，先保全切换后新增的输入，再恢复原代码与定位。

## 版本和资料从哪里来

| 内容 | 来源和维护方式 |
| --- | --- |
| System | [公共源码](https://github.com/xiangscream/PAOE)和[固定发布版本](https://github.com/xiangscream/PAOE/releases)。开发通过分支和 PR 合入，安装使用指定 tag。 |
| Libraries | [独立方法库](https://github.com/xiangscream/PAOE-Libraries)。采用已发布的工作流与技能，按该库说明登记本机位置、更新目录。 |
| 项目和经历 | 项目业务由各项目维护。两机按约定范围同步经历正文和团队资料，协作方式见[跨机指南](Guide/guide-cross-machine-experience.md)。 |
| 本机运行数据 | 安装描述指定本机数据根。工位联系配置、账号、会话、凭据与本机历史在各机分别维护。 |

发布者从指定 Git 版本构建包，`VERSION` 标识 System 版本，`SOURCE.lock.json` 固定 Core 源提交和树。发布工具从完整 System Git 树取文件，同一 tag 可复现同一 ZIP。

```text
python release.py build --ref <固定tag> --output <输出目录>
python release.py verify <发布ZIP>
```

运行中的安装、连接、备份和故障恢复可直接查[本机维护](MAINTENANCE.md)和[Rooter 安装维护](Guide/guide-rooter-installation.md)。
