# PAOE · 个人 Agent 协作环境

上周定好的标题，今天换一个 AI 会话，还能接着改吗？

在 PAOE 里，项目首页写当前结论，负责人的待办保留你的原话、打算和下一步。校对的人接下意见、改完交回，你在画板上点开同一份稿件就能继续讨论。换到另一家客户端时，接手者还可以从这些文件恢复工作。

[快速开始](#quick-start) · [术语表](Learning/GLOSSARY.md) · [安装与升级](UPGRADE.md) · [从一封校对意见读源码](Core/code/paoe/CODE-TOUR.md)

## Quick Start

[下载 0.5.1](https://github.com/xiangscream/PAOE/releases/tag/system-v0.5.1) · Windows 初次使用选 Desktop。已有 System 库的 Obsidian 用户选 Obsidian，浏览器摘录另选 Clipper。System 压缩包供阅读源码和复现构建。

### Windows 独立版 · 第一次打开

1. 将 `PAOE-Desktop-<版本>-windows-x64.zip` **全部解压**到自己可写的文件夹。双击 `PAOE-Desktop/PAOE.vbs`。系统限制脚本时，双击同目录的 `PAOE.cmd`。压缩包已带运行环境，无需安装 Obsidian、Python、Node 或 Git。
2. 在向导里选一个空目录存放工作区，再选自己的项目文件夹。第一次可以只加一个，稍后再添加其他项目。
3. 选「稍后接入」进入画板。第一次没有任务时，可以照[独立版说明](Core/desktop/README.md)建一条自己的任务。

**接入一次。** 在向导或工作区设置中选择客户端，把初始化指令交给对应 Agent 的原会话。接入后沿用现有工位，遇到异常时按自检结果就地修复或重新绑定。验证时让 Agent 说出刚收到的内容。

**同一份稿。** PAOE 可以单独运行。用 Obsidian 打开同一个项目文件夹，也能直接读写 Markdown 原稿。外部有修改时，预览会提示更新并保留草稿。

再次双击会回到同一份工作区。[退出、备份与排障](UPGRADE.md#独立版)

**已有 PAOE 工作区？** 双击 `PAOE-Live.vbs` 使用本机的项目和收藏，所有编辑会直接写到原件。只读浏览用 `PAOE-Preview-Live-ReadOnly.cmd`。

**想从网页接回工作？** 在独立版设置中按需启用「收藏与路由」「方法与演进」和「瓜皮信息角」。[装好浏览器扩展](Core/desktop/README.md#从浏览器摘录)后可以把一段原话或视频位置存进本机，选一个项目，或者留给瓜皮判断下一步。

### 已经在用 Obsidian

用同版的 `PAOE-Obsidian-<版本>-windows-x64.zip`。将其中五个目录解压到一个 Obsidian 库的 `.obsidian/plugins/`，重载后在第三方插件中启用 **PAOE 主体**。打开设置，接入这个库并登记工位。Mint、CAT、画板和 Dot 桥可按需启用。[第一次安装和旧版升级](UPGRADE.md)

先用一份你手里的稿子。下面假定工位是 `S001`，项目里有 `Works/初稿.md`，命令入口取默认安装位置。

```powershell
$paos = "$HOME\.paos\bin\paos.cmd"
& $paos task new S001 --title '校稿' --quote '开头直接讲结果' --next '改第一段' --present 'Works/初稿.md'
& $paos task log S001 --body '第一段写结果，原因保留在第二段。' --next '请同事校对'
& $paos task resume S001    # 看原话、最近一次修改、下一步与作品
```

打开「System 画板」，点作品上的「对照」。左边读稿，右边看原话和处理。向同事批注时，直接勾选收件人。关闭画板后，工位仍能从原任务继续。

## 想先读代码

可以在临时目录跑一次双人校稿。Windows 上准备 Python 3.10 或更高版本和 Git，打开 PowerShell。演练只用 Python 标准库，无需配置模型、Obsidian 或已有个人资料。

```powershell
git clone https://github.com/xiangscream/PAOE.git
cd PAOE
python -B -X utf8 Learning/first_handoff.py
```

已有这份源码时，在含有 `Learning/first_handoff.py` 的仓库根目录运行最后一行即可。也可以[下载主分支源码](https://github.com/xiangscream/PAOE/archive/refs/heads/main.zip)，解压后再运行。早于此示例的发行包不含这个文件。

脚本在临时目录登记两个工位，分别运行命令行程序。它扮演发件和校对双方，模拟人做出的修改。任务、信件和回执都会实际写入，退出时临时目录自动清理。你会看到以下几个变化。

| 观察点 | 回显 | 说明 |
| --- | --- | --- |
| 发件人提出校对要求 | `awaiting_claim` | 意见已送到，还没人接手 |
| 校对人认领 | `claimed` 和任务号 | 打印的 `[/]` 来自校对人 TODO 的原文，表示正在做 |
| 校对人交稿 | `resolved done` | 这封意见已办，专为它新建的任务也完成了 |

**如果校对意见属于一个已经存在的改稿任务呢？** 办完一封信，整份稿子仍可能在改。运行下面这组[对照实验](Core/tests/test_mail_claim.py)，看两种情况如何分别验证。末尾应显示两项测试通过和 `OK`。

```powershell
python -B -X utf8 -m unittest discover -s Core/tests -p test_mail_claim.py -v
```

## 把工作留在自己的项目里

第一次正式使用，从[新机器安装](UPGRADE.md#新机器安装)开始，按[项目与工位模板](Project-Template/README.md)登记项目。常驻运行还需要配置本机数据目录和相应的宿主接收器。如需并排看多人的进度，只在 [System 库启用总画板](Guide/guide-upgrade-adoption.md#启用总画板)。在任务里给出作品入口，就能在画板上打开同一份稿件。

- 在 `INDEX.md` 看这个项目现在要做什么。`TEAM.md` 说明谁能做，`HISTORY.md` 记录重要取舍。
- 从本人工位的 `ENTRY.md` 进来，沿 `TODO.md` 找原话、任务号和成果。要另一人接手才发信。发件人按原号看回执。
- 不知道怎么做，查已有方法。忘了为什么这样定，回读经历和原件。还需要你决定时，负责人把具体问题和作品放在一起。

### 哪些东西需要一起带走

| 位置 | 保存什么 | 换机器时留意 |
| --- | --- | --- |
| System | 公共规则、模板、命令和接入程序 | 从版本对应的发行包安装 |
| Projects | 每个项目的正文、项目首页、团队与工位 | 连同引用的外置素材保留 |
| Libraries | 复用的方法和工具说明 | 库独立保存，在本机登记实际位置 |
| EXM | 有价值的原话、经历和判断依据 | 保留原始出处及引用关系 |
| Data 与库外历史 | 登记、收件库、提醒记录与旧稿 | 仅复制 Markdown 会漏掉运行记录。先读[收件记录迁移](UPGRADE.md#0337-收件记录迁移) |

完整的个人环境需要自己的项目、方法库和会话绑定。这里公开的是协作程序、模板与示例。想了解工作约定可读[公共指南](Guide/AGENTS.md)，想接着开发可读[工程原则](Core/code/paoe/docs/DEVELOPMENT-PRINCIPLES.md)。

## 许可

PAOE 自有代码和文档采用 [MIT 许可](LICENSE)。
