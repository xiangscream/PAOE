# 入职与唤醒器

## 入职

第一次接手时，从自己项目里的 `Workstations/工号/ENTRY.md` 开始。按当前分工读 `INDEX.md` 和 `TEAM.md`，在 `TODO.md` 更新下一步。已有任务按原号接续。要收发消息，直接在 **PAOE 主体** 设置选择「发消息」。

## 配置与启动

先有工位，再绑定你实际打开的会话。进入 Obsidian 的「设置 → PAOE 主体」，在使用的客户端旁点「接入说明」，准备好接收入口后选「绑定或唤醒」。选择本人，展开「登记新的会话地址」。保留既有账号、模型和停止设置。

| 客户端 | 接入前准备 | 在哪里确认 |
| --- | --- | --- |
| Codex | 在原 Desktop 会话准备接收器，保留该会话的 ID | 原会话用 `paos orient 项目号 工号 --resume` 接回，所需原生 Hook 由桌面端确认 |
| OpenCode | 已启动的 OpenCode 服务地址、凭据文件位置和原会话 ID | 查看服务中的原会话，工作目录和身份沿原登记 |
| DeepSeek Harness | 在所用客户端启用随包接收扩展，选本机生成的 `receiver.json` | 原会话打开后选「查看状态」，再用实际来信核对 |
| Antigravity | 使用已经存在的 App 会话 ID | 确认对应接收器已启用，提醒会投到该会话 |

提醒按实际需要接入。普通消息可以直接送到工位，取消「同时提醒」可静默留信。只想叫醒同事看已有原件，用「只提醒这个工位」并附上原件位置。

## 代码

各端接入用的程序随主体安装。Windows 下可从 PAOE 主体设置复制本机命令路径，下例用默认位置。旧工位已有的联系脚本随原工位保留。[旧版脚本的命令说明](https://github.com/xiangscream/PAOE/blob/system-v0.3.49/Project-Template/Workstations/_workstation/notices/README.md)供迁移时对照。

```powershell
$paos = "$HOME\.paos\bin\paos.cmd"
& $paos wake status 1001 S002        # 看地址、原会话和停止设置
& $paos task resume S002             # 接回自己当前的工作
```

## 使用与验收

### 发件人只发一封验收信

让发送人把识别词或一条真实的校对要求写在正文。发件后保留消息号，等原会话回话。已有合适的来信直接用它。

### 收件人在原会话实读并回告

先读原件，需回信就先沿原信回复，再把有效信息写进自己的任务。发件人以实际收到的答复为准。

```powershell
$project = '1001'
$me = 'S002'
$mid = '<收到的原消息号>'
& $paos mail read $project $me $mid
& $paos mail reply $project $me $mid --message-id "reply-$mid" --body '收到改短标题的要求，接着改第一段。'
& $paos task log $me ONBOARD --mail $mid --body '从原会话读到要求并已回告。'   # 原话接回任务后收起临时信
```

旧工位需要对照历史收件状态时，使用 `attention read` 与 `attention source-status`。原流程中明确需要认领的验收信仍可在回复前运行 `paos mail claim $project $me $mid --task ONBOARD`。已接手的工位无需重复试投。
