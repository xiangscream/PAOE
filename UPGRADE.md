# PAOE · 从 Obsidian 接回工作

**Windows 64 位桌面版。** [下载 PAOE](https://github.com/xiangscream/PAOE/releases/latest) 时选文件名含 `Obsidian` 和 `windows-x64` 的压缩包。它自带运行程序。日常使用只需 [Obsidian 桌面版](https://obsidian.md/download) 和你打算接入的客户端。源码包标有 `System`，给开发、查阅源码和复现实验用。

已有 PAOE 先读[原机升级](#已有机器升级)。有在办任务时继续使用原工位和原会话。

## 新机器安装

1. 在 Obsidian 打开用作工作入口的本地库。名称自定。将压缩包里的五个文件夹一起解压到该库的 `.obsidian/plugins/` 下。如果改过配置目录，用实际的配置目录。检查第一层能看到 `paoe-core/main.js`。
2. 重新加载这个库，在[第三方插件设置](https://help.obsidian.md/community-plugins)中启用 **PAOE 主体**。点开它的设置，选择「接入这个库」。第一次可选一个空的库外目录存放个人资料。默认位置是用户目录里的 `.paos/Workspace`。
3. 在设置里点「登记工位」。填项目号、项目文件夹的完整路径和工号。举例说，选已有的校稿文件夹，填 `1001` 与 `S001`。这位同事负责项目协调。再次填同一项目号就能加第二位同事。已有手写首页和项目约定继续使用。
4. 打开这位同事正在使用的原生会话。在主体设置里选对应客户端，按「接入说明」准备接收器，再用「绑定或唤醒」登记原会话。选「只提醒这个工位」，让同事读项目首页并用原会话回答手头的任务。对方能答出原件里的内容，才说明这条路真的通了。

**先用手头的一份稿。** 在工位的 `ENTRY.md` 找本机命令入口，按[第一次交接](https://github.com/xiangscream/PAOE/blob/system-v0.4.0/README.md#quick-start)添加任务。原话和处理可以直接留在任务里。多人合作时，共同稿只保存一份，每位作者各留自己的下一步。

| 打算做什么 | 在同一库启用 | 怎么看结果 |
| --- | --- | --- |
| 找人、留信、唤醒、接回经历 | PAOE 主体 | 设置里看工位与客户端，命令面板可直接发消息 |
| 等交付或到点继续 | Mint | 命令面板选「查看工位有效提醒」 |
| 几位同事一起讨论 | CAT | 打开原房间，沿最后一句继续，关画板仍能用 |
| 看每条线、对照作品、批注意见 | System 画板 | 从 `--present` 打开作品，勾选想告诉的同事 |
| 让云端和本机互相留信 | Dot 桥 | 有自己的桥站点再配置，凭据保存在本机 Windows 账户 |

按需开启后四项。Mint、CAT、Dot 桥可以各自启停。在主体的「后台服务」中选择关闭 Obsidian 后是否保留。关闭画板不影响工位命令或消息。云端站点只提供拉取时，Dot 桥每 15 秒取一次来信，本机有新信就发送。

## 已安装机器上的首次使用

项目负责人先把工位入口给本人。下例是默认安装的命令位置，定制安装可在主体设置复制。先看本机实际接了哪些项目和客户端。

```powershell
$paos = "$HOME\.paos\bin\paos.cmd"
& $paos install show         # 程序、数据、方法库在哪里
& $paos install detect       # 工位、客户端和已有接收地址
& $paos task resume S001     # 换成自己的工号，从正在做的事接续
```

新机器可以依次在 Obsidian 中打开工作目录的 `EXM` 与 `Libraries` 文件夹作为已有库。前者的「总览」按主题、日期和出处导航，后者安放工作流与技能。既有项目保持独立，只需在 System 开画板。

## 已有机器升级

1. **留回程。** 运行 `paos install show`。保留当前的安装登记、同目录下的 `bin`、原插件及开关、客户端入口和个人指南。先保护在途工作、未发草稿、数据目录与原工位。旧版用哪个命令启动服务也一起记下。
2. **先确认能接手。** 在副本核对任务、收件、会话地址和停止标记。首次由旧程序改用插件时，在交接窗口先停原来的同名服务，再让对应插件接手。CAT 沿用 `Data/runtime/cat/roundtable`。Dot 沿用原队列、原账号和订阅，等在途发件结束再交接。
3. **在原库替换程序。** 关闭相关插件，换入发布包中的五个目录，保留个人配置、旧画板布局和草稿。重新加载，先启用主体并选择「接回原库」。已有安装只更新程序位置和命令入口。若宿主仍指向旧目录，按该客户端接入说明更新地址，保留原会话、账号和 STOP。
4. **用真实工作验收。** 从原工位接续一项在办任务。关掉画板完成一次交接，再开画板看作品、作者与新意见。确认旧讨论和提醒能接回，按[公共规则分发](Guide/guide-upgrade-adoption.md#公共区统一分发system-agents)合并通知，保留手写约定。最后将旧程序收进库外备份。

### 回退

先暂停本轮服务，另存升级以来的工作与来信。用旧版读取最新工位副本。对只认识旧任务行的版本，将新增的 `## T1` 与下一行 `- [/] 任务名` 合成 `- [/] **T1** · 任务名`，保留下方的原话、正文和链接，再检查一次。还原原程序、插件与启用设置，配对恢复安装登记、命令入口和宿主地址，沿原数据目录重启。保留最新工作，勿用升级前的 TODO 覆盖后来进展。

## 0.3.37 收件记录迁移

安装新版不会自动搬动旧信。安装维护人逐工位切换，先在副本演练。从 0.3.40 起，登记后用 `workstation init` 创建的新工位已启用库外收件。已有 TODO 的工位沿用原收件方式。迁移期间，暂停所涉工位的发件、回件、观察器及其他写入，核对没有在途操作，备份工位及安装 Data。所有写入方须使用支持新格式的版本。

在解包后的 System 根目录运行。下例中的工位号和安装文件换成本机已登记的值。

```powershell
$tool = 'Core/code/paoe/scripts/paos_inbox_migrate.py'
$install = "$HOME/.paos/installation.json"
python $tool --installation-file $install --home S001 check
python $tool --installation-file $install --home S001 apply
```

`check` 只盘点。核对数量与归属后才运行 `apply`。每个工位使用安装 Data 下的一份收件库。工位里的 `.paos-inbox.json` 指向该库，迁机或备份请同时保留两者。在原地址迁移中断时保持停写，排除冲突后重复同一命令。不得删掉选择文件来恢复收件。

核对原信、未读、认领、已办和退场状态，再恢复写入。需要回退时先停写，保持新版可用，运行 `python $tool --installation-file $install --home S001 rollback`。它会还原切换以来的新信和最新读态。确认原入口可读后再换回旧版。跨机变更目录前也先回退，在新机按实际登记重新切换。历史归档及原发件记录沿原位置保留。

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
