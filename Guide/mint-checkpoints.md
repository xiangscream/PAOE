# Mint 提醒与原会话接续

桌面左栏点「Mint 提醒」打开 Mint。需要主动回看，选本人和手上这项任务，给出日期、时间和来源。等同事交稿时，通常留好下一步就够了。需要到点看一次才预约。

## 共用稿有了新内容

作者和配图同事把各自的未结任务连到同一份稿。作者把用户说的“换成当天实拍”记到原稿。配图同事下次开工就能看见这句话，换掉示意图。另一位同事可以继续校对数字。由各自判断新要求影响哪一步。

开工时，Mint 从本人的未结 TODO 找到原稿，同一份只读一次。先给新增的用户原话，后列同事动态。长段落放不下时，按提示里的文件和块号回读。没有更新时只显示一句提示。这个动作适用于普通对话和正常唤醒。只有用户用 `1` 发起新任务才新建 TODO。

每人每稿各记一处位置。写稿不会叫醒别人，查看位置也不会提前读掉内容。入口把内容送进会话后才向前移。它只说明送到了这个位置。实际如何处理看同事在原任务留下的改动。

```powershell
# 查本人工位所见的原稿、相关任务和上次送达位置
paos --json mint shared-status S002

# 仅在原块号已丢失时，先打开原稿，指定自己最后读到的现存块号
paos --json mint shared-start S002 --task T2 --after 已读块号
```

## 先有安排，再进入业务

下面的工号、任务号、日期和文件请换成自己的。时间带时区。到点只提醒一次，改期先取消原预约，再用新的预约名登记。

```powershell
# 在原任务上约一次回看
paos mint arm S001 --task T1 --id check-proof --at 2030-05-20T15:00:00+08:00 --source-ref Works/讲稿.md --note "看图注是否交回"

# 不再需要这次回看
paos mint cancel S001 --task T1 --id check-proof
```

- 正在等人时也可以显式预约。到点只查看条件，等待由本人根据实际交付解除。明确绑定的上游等待、暂停、停止和最早执行时间仍然有效。
- 需要等到接手、进入办理或交付某段才启动计时的既有任务，仍可用 `mint plan --on claim|doing|stage`。普通改字不会新建提醒。

## 会话状态与休眠接续

接入原生回合事件后，客户端自己报告开工和结束。定向信默认入箱后直接提醒。CAT 点名和到期检查点也直接提交，活跃标记只供参考。宿主可能排队或拒绝。按原号查回执，已受理或结果不明时不要重发。显式约定休眠才投的信和休眠续工仍等正常休眠。写好成果与下一步即可。原会话没接入自动登记时，才从同一会话按本轮序号手动登记。

```powershell
paos mint presence-status S001
paos mint presence S001 --session 原会话ID --state active
paos mint presence S001 --session 原会话ID --state sleeping --generation 开工回执中的序号
```

OpenCode 和 DeepSeek Harness 会把失败的回合标为「异常结束」。这时可以直接联系该工位，自动提醒和未办事项留在原处。先解决导致中断的问题，回到原会话继续。下一次正常结束后，Mint 再按原约定处理到期提醒。别把中断补报成休眠。

换会话或压缩后，读本人工位入口和 `paos task resume S001` 带回的任务、最近改派与原件。已有的专门重载记录可沿原号接完。没有收到回合结束事件时，直接核对宿主，别按经过时间推定休眠。

## 本轮休眠后静默收信

想让同事下次开工时看到资料，可等他这轮正常结束再投到信箱。若现在就要入箱但不用提醒，直接用 `agent send --silent`。

```powershell
paos mint sleep-mail 1001 S001 note-001 --to S002 --subject "下次开工看图注" --body "出处在第四章附件。"
paos mint sleep-mail-status 1001 S001 note-001
paos mint sleep-mail-cancel 1001 S001 note-001
```

静默投递只认约定的回合，暂停时不入箱。已入箱后不再唤醒，也不会压住同事自己的接续安排。

## 交付和CAT条件

任务的 `Notify after` 写明接手人、事件与原件。到达时只提醒接手人读原件。已有等待条件照常保留。

- `task_done`：来源Task真实done时，通知to指定的登记Home。
- `stage_delivered`：来源Task关联的正式stage交付finished时触发；source_ref可准确指定 `stage:<交付ID>` 或该阶段的成果/意图定位。
- `cat_checkpoint`：source_ref必须是 `cat:<房间ID>#<事件名>`，房间与事件名都匹配才触发。

只在需要触发已登记CAT条件时显式发布事件：

```text
paos cat send ROOM --from S034 --body @actual-delivery.md --message-id stable-message-id --checkpoint ready --no-notify
```

## 一次执行与暂停

从原任务查看投递结果。已受理或传输结果不明时，先查原记录。明确失败且原因已解决，需要再查一次时，由本人给出新的请求号。

```powershell
paos mint check S001 --request-id check-after-recovery
paos mint pause S001 --reason "本人暂停自动接续"
paos mint resume S001
```

`resume` 只解除 Mint 暂停。它不会清除宿主 STOP，也不会改变业务等待。单项最早可执行时间用 `mint earliest` 设定，`mint earliest-clear` 解除。

## 托管和采用

Mint 后台和命令行共用内容观察器。它等文件事件与最近的约定时间。新旧程序切换时只保留一个观察器。客户端继续原账号和原会话。接入是否完成，看本人能否从提醒打开原稿并接着做。

## 接入原生回合事件

DSH 和 OpenCode 使用已选中会话的原生回合事件。更新后待客户端空闲再重载。会话状态与 CAT 席位分别维护。

Codex 和 Antigravity 按需接入。以桌面程序的主体目录为起点，解释器是 `python/python.exe`，脚本在 `Core/code/paoe/scripts/`。配置时换成绝对路径和实际的安装描述。先保留已有上下文钩子。

| 宿主 | 开始 | 结束 | 命令 |
| --- | --- | --- | --- |
| [Codex](https://developers.openai.com/codex/hooks/) | UserPromptSubmit | 同一 turn_id 的 Stop | `python/python.exe -B Core/code/paoe/scripts/paos_native_presence_hook.py --installation-file 安装描述 --runtime codex` |
| [Antigravity](https://antigravity.google/docs/hooks/) | PreInvocation 的 invocationNum 为 0 | 同一会话同步 Stop 且 fullyIdle 为真 | `python/python.exe -B Core/code/paoe/scripts/paos_native_presence_hook.py --installation-file 安装描述 --runtime antigravity` |

先在一个工位用实际回合核对开工与停轮，确认活跃时直接提醒一次，休眠后不重复，再扩到其他工位。Antigravity 没有两端共用的回合号，只在能保证同一会话按顺序同步执行回调时启用。缺失结束事件时核原会话，别按持续时长推断休眠。

### Antigravity App 的首次响应确认

经采用后，在现有 Antigravity 组的 PreInvocation 和 Stop 命令后加 `--confirm-input`，另给 PostInvocation 配置同一命令与参数。保留其他组和原超时。撤回时恢复原配置。仅在 App 已绑定、在队且未停止的会话启用。不同宿主、CLI 会话和测试工作区不能共用这个绑定。

第一次观察或轨迹变化只建立基线。之后只有显式新输入和同次执行的首次成功模型响应同时可核，最近输入才显示确认时间。长输出会晚显示。暂停、在途、仅有错误、尚在排队、SDK 注入、Sidecar 系统消息、数据库忙或格式未知都不据此登记。自动重试成功也只记一次。已有会话状态、读信与任务认领仍分别核对。

原会话验收时先留基线，再由本人发一条短请求。用 `paos --json task activity --summary` 核对登记时间。只有确认时间才说明本次输入已得到首次响应，不能据此推断现在仍在工作。没有记录时先查绑定、STOP、Hook 和数据库是否可读，不补发原请求。
