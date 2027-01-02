# Gemini Desktop 定向提醒 · 隔离候选

已打开的 Gemini Windows 任务可以接收 PAOE 的定向信。原信指定材料和可写的作品。交稿时，Gemini 把结果或作品位置写进本人 TODO。现有 Mint 观察器通知原发件人读取该处。

仅限一个独占的短委托任务窗，保持展开、未最小化且有可见区域。短委托使用独立窗口，交接时不要同时输入。对稿中的长线会话保留给本人。桌面端的开始事件也会出现在程序送信时，不能据此填写本人的开工时间。

### 怎样交给 Gemini

用独立短委托窗处理一次校稿、核对或判断。长线写作由本人沿原对话继续，留在托管名单外。发件人写清要解决的问题、获准读取的原件、能修改的范围和交回位置。只给已绑定且获准看这些材料的同事发信。

一个短委托窗可以轮流处理多条已登记的任务网址。保持窗口展开，至少露出一成，不要同时操作输入框。目标不在侧栏、当前对话不在托管名单、有未发草稿或已停用时，先处理原因。只有回执明确未提交且原信仍待处理时才考虑按原号补提醒。结果不明时先按原请求号查，不能重发。

收到带回交要求的原信后，先读输入，能接手再按信中给出的编号单独保存接单段。完成后保留接单段，在同一份 TODO 加上回交段和成果位置。Mint 核对原信与双方会话后提醒原发件人。发件人打开成果验收。看到气泡只说明消息出现，写回交段也不能代替发件人验收。

## 试装与绑定

主包不编译或携带 Gemini 原生程序。构建机用 MSVC x64 和 Windows SDK 执行 `python release.py build-gemini --ref COMMIT --output OUT`。核对独立 ZIP 校验值后，将包解到本安装的 `Data/plugins/`。只从 `gemini-desktop/paoe-gemini.exe` 启动。文件缺失或同目录存在 `DISABLED` 时报告 `unavailable`。更新时先停用，等当前请求结束，再更换插件并移除停用标记。下一次调用加载新版本。安装和更新不会创建绑定。

以下命令使用测试安装的 `paos`。将大写占位符替换为已登记的项目、工位及经过本人确认的任务地址。每个工位独占一条 Gemini 任务。

```text
paos wake bind PROJECT HOME --driver gemini-desktop --native-session-id "https://gemini.google.com/app/TASK_ID"
paos --json wake status PROJECT HOME
paos --json agent send PROJECT --to HOME --sender-kind agent --sender-id SENDER --message-id UNIQUE_ID --subject "测试" --body "读取已授权的测试原件，交回其中的校验码。" --remind
paos --json wake status PROJECT HOME --request-id REQUEST_ID
```

- 只把可交给该 Gemini 账号的内容写到原信。适配器会把收件人的原信正文交给 Gemini。大文件用已授权原件的定位，整个提示上限 32 KiB。
- Windows 上已登录的 Gemini 应开在绑定任务。任务需已完成上一轮，界面为简体中文，附加一个名为 PAOE 的文件夹，输入框为空。注册时人工核对文件夹的实际路径。界面只能验证显示名称和数量。
- 默认只发给已经打开的地址。共用一扇专窗时，在每席绑定命令加 `--driver-config managed.json`，文件只填 `{"managed_urls":["https://gemini.google.com/app/TASK_A","https://gemini.google.com/app/TASK_B"]}`。每席只绑定自己的目标。移除轮转授权时用只含本席的列表覆盖原列表。
- 发送按窗口串行执行。当前任务须在托管列表内，输入框为空，窗口至少露出一成。程序按侧栏链接的完整网址切换。未开、最小化、多扇托管窗、目标忙碌、草稿或 STOP 都会阻止轮转投递。程序不使用剪贴板、键盘或鼠标，不清除未发草稿。写入后发现现场变化时保留现场，按原号核对。
- 状态查询不切换任务。托管任务显示的 `generating` 和 `idle` 只描述界面上的停止回答与完成控件。窗口遮挡计算参考 [Chromium 的区域差集](https://github.com/chromium/chromium/blob/main/ui/aura/native_window_occlusion_tracker_win.cc)。不能用这些观察推定本人开始工作。
- 任务界面出现含该请求号的用户消息后才登记 `submitted`。超时或控件断开记 `uncertain`。按原号查询只读取该任务里的消息。没有确认时不自动重发。停止提醒只阻止后续发送，不中止运行中的模型。

草稿占用输入框时，来信保留在原工位。等本人处理完草稿并回到原任务，发件人可以用 `paos wake trigger PROJECT HOME --source-kind system --source-id mail:MESSAGE_ID --retry-unsubmitted` 补投同一封未读信。普通重复发信不会再次按下发送。提交结果未知时仅按原请求号查询。

托管地址需与任务页和侧栏链接完全一致。两处均无查询参数时，不要添加 `?pli=1`。程序不会改写已绑定的地址。

## 回程及验收

定向 Agent 信的发件人须有 Codex、OpenCode、Antigravity 或 DSH 的原会话绑定。人工留言、广播、自发信、无绑定发件人及普通定位提醒没有自动回程。首次 Windows 实测覆盖 Codex 接回。其他三种回程需各自实测。

如果投递仍为 `uncertain`，用上面的 `wake status` 带原请求号核对。只有这条查询会向桌面窗口查证原号。确认结果落盘后会通知现有观察器，已交回的原稿无需再保存一次。观察器不等待窗口，不重发原信。

定向委托不要求工位预先有待办。接单和交稿分别使用本人 `TODO.md` 的 `# Pinned` 区。适配器随信提供请求号。保留原件和其他任务，按以下顺序分别保存。

1. 读完指定输入、确认承接后先追加接单段。观察器第一次单独看到该段时，在该笔投递记录中写入 `assignment_ack_at`。按请求号运行 `wake status` 可查。这个时间记录程序观察到回执的时刻，不改真人开工时间、焦点任务、信件已读状态，也不唤醒发件人。

```text
PAOE 已接单
^gd-start-本次32位小写十六进制请求号
```

2. 完成后另起一段交稿，保留接单段。若两段第一次同时出现，直接交稿，保留接单时间未知。旧任务、不同工位和其他请求号不能代替这笔委托。

```text
PAOE 回交 本次结果或项目原件的位置
^gd-本次32位小写十六进制请求号
```

Mint 读到完整标记后，按原信、原号、当前双方的 Contact、原工位位置和暂停状态核对。只向原发件人的原会话提交 `TODO.md#^gd-…`。重复保存与观察器重启复用同一条回程记录。若目标忙、离线或无法确认，查回程记录，不能推定原会话已接手。模型写回不代办 Mail 已读、认领、任务验收。

验收用仅存于授权测试文件中的随机码。分别核对用户消息、文件内容、原发件人会话内实际收到的指针及实读。同一回稿保存两次只允许一笔回程。休眠唤醒还要另核接收前后的真实会话状态。

## 实现与测试

- [Windows 客户端](main.cpp) 使用 UI Automation 的 Value 和 Invoke 模式，订阅结构变化与属性事件。观察用户消息时只核指定对话及原号。
- [入站](../../scripts/runtime_transports/gemini_desktop.py) 和 [回程](../../scripts/paos_gemini_return.py) 复用 Contact、Mail、投递账和 Mint。[隔离测试](../../../../tests/test_gemini_desktop.py) 不访问真实账号或窗口。
- Windows 接口依据见 [AutoSetFocus](https://learn.microsoft.com/en-us/windows/win32/api/uiautomationclient/nf-uiautomationclient-iuiautomation2-put_autosetfocus)、[结构变化事件](https://learn.microsoft.com/en-us/windows/win32/api/uiautomationclient/nf-uiautomationclient-iuiautomation-addstructurechangedeventhandler) 和 [FlaUI 的 ValuePattern](https://github.com/FlaUI/FlaUI/blob/master/src/FlaUI.UIA3/Patterns/ValuePattern.cs)。Google 的 [Windows 版说明](https://support.google.com/gemini/answer/18263854?hl=en) 介绍任务和文件夹。此适配器依赖本地桌面控件，产品更新后需重新验证。
