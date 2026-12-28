# 本机维护

<!-- paoe:human-intro:start -->
> 需要查安装、排查打不开的入口或安排备份时，从这里定位。具体运行恢复由 Rooter 处理。
<!-- paoe:human-intro:end -->

<!-- paoe:agent-reference -->
## 操作与参考

## 当前安装

| 内容 | 准确入口 |
| --- | --- |
| PAOE 主体与可选组件 | Windows 桌面左栏打开「工作区设置」，在「插件管理」查看组件。Obsidian 用「设置 → 第三方插件」。 |
| 程序源码 | 对照同版源代码包中的 `BUILD.json` 和 `Core/`。 |
| 安装登记 | 用户目录下的 `.paos/installation.json`。自定位置读 `PAOS_INSTALLATION_FILE`。 |
| 方法库登记 | 安装描述中的 `library_roots_config` |
| 安装数据与 Registry | 安装描述中的 `data_root` |
| 维护者工位 | [Rooter 公共入口](rooter/README.md)；实际 ENTRY/TODO 位于登记的 `rooter_home` |
| 维护成果与历史记录 | `rooter_home/Records/` |

在 PowerShell 查看实际位置和运行结果。下例使用默认安装。

```powershell
$paos = "$HOME\.paos\bin\paos.cmd"
& $paos install show    # 当前程序与数据目录
& $paos install detect  # 登记项目、工位和客户端
& $paos health          # 检查本机资料和运行入口
```

## 评估本机变更库占用

```powershell
# 只估算可释放的旧稿空间。此命令不会修改数据库
& $paos data prune-versions --keep-stages --dry-run
```

普通保存留下的旧正文和已交付的版本用途不同。先看估算结果和保留范围。需要清理时由维护人按实际授权处理，保留仍在使用的正文、交付记录和阅读位置。

## 遇到问题找谁

| 现象 | 处理入口 |
| --- | --- |
| 项目目标、业务口径或分工不清楚 | 对应项目 INDEX 与 Coordinator，见[项目与 Agent](PROJECTS.md)。 |
| 文件或目录打不开 | 保留原路径和错误，先核磁盘、实际文件与登记，再交对应负责人处理。 |
| Agent 没有响应，安装或原生连接异常 | [Rooter 入口](rooter/README.md)及[运行维护规则](Guide/guide-rooter-installation.md)。 |
| 需要唤醒某位 Agent | [项目与同事 · 通用唤醒入口](PROJECTS.md#外部唤醒)。 |

Home 保存工作，Harness 执行模型，Contact 连接已绑定会话。配置存在、提醒受理、本人实读和任务完成分别核实；自动恢复须由本机实际验收。

项目名册由各项目的 TEAM 和本机登记汇总。查看全体成员可用 System 画板的「成员」。维护者需要重建 `PROJECTS.md` 时，从 System 库运行以下命令。个人的名册只保存在本机。

```powershell
$core = '.obsidian/plugins/paoe-core'
& "$core/python/python.exe" -B -X utf8 "$core/Core/code/paoe/scripts/paos_team_overview.py" --installation-file "$HOME/.paos/installation.json" --output PROJECTS.md --write
```

## 备份与记录

把当前安装位置、命令入口、插件、设置和用到的本机接收器配置放到库外备份。工作资料分开保留，包含项目、方法、经历、最新工位和库外收件。还原软件时沿用最新工作。详见[原机升级和回退](UPGRADE.md#已有机器升级)。

## 可选界面与学习

[第一次使用](UPGRADE.md#新机器安装) · [CAT 原讨论](CAT/README.md) · [术语表](Learning/GLOSSARY.md) · [学习路线](Learning/ROADMAP.md)
