# Codex：原生事件接共用动作

`scripts/paos_codex_hook.py` 按原生事件的 session_id 找本人 Contact。未登记会话不参加 PAOE。若工具环境的 CODEX_THREAD_ID 指向另一会话，停止自动操作，不带入其他工位原文。

| 宿主事件 | 共用动作与返回 |
|---|---|
| SessionStart startup/resume | 本人接收准备 + `context read HOME --reason startup/resume`；完整原文进 additionalContext |
| SessionStart compact | 同一原会话准备 + `context read HOME --reason compact`，供压缩后的下一轮读取 |
| UserPromptSubmit | 本人准备 + `context read HOME --reason request`，不记录或转发 prompt |

正式配置不再注册 PAOE 的 Stop 自动续工。Agent 按软流程保存成果和 TODO、显式将 CAT 设为 offline，再登记 sleeping；铸币程序沿原通道判断是否接续。原 STOP 暂停与接收准备不变。

已信任的真实读取事件提供本人 session_id，同次 Hook 继承当前 Desktop 连接。Hook 缺 CODEX_THREAD_ID 时，以该事件身份进行本次准备，并只向接收器子进程传递该身份；不修改全局环境。非空 CODEX_THREAD_ID 与事件不符时直接停止。缺 Desktop 连接时继续返回原文及本人正常复工指令。只有原生事件实际进入、输出实际进入模型及原信实际处理，才能分别确认对应结果。

## 配置与采用

限定原会话的渐进采用用[只追加的会话选择配置](CODEX-SELECTED-HOOK.md)：保留旧准备定义及位置。已获信任的选中入口对 startup、resume、compact 与提交事件执行本人准备和上下文读取。此模式避免新增定义审阅前中断其他会话；以下整体替换方式仅用于整体切换，不用于限定试用。

Rooter 通过受支持宿主入口，把下面同一命令配置到 SessionStart（matcher `^(startup|resume|compact)$`）和 UserPromptSubmit：

```text
<Python> -X utf8 -B <已安装scripts>/paos_codex_hook.py --installation-file <安装描述> --cat-url <本机CAT地址>
```

command handler 使用同步模式，timeout 30 秒。读原文的两个事件设置 `additionalContextLimit: 0` 才能要求宿主把全部原文直接传入模型；启用前检查共用读取返回的正文范围及长度。默认限制会截取或落盘，不能将其说成已完整装载。事件定义与命令变化要由原生 `/hooks` 或相应支持入口审阅；不要直接写 trusted_hash。

采用后替换原有指向 codex_receiver_session_start.py 的两个配置，避免同事件重复准备/注入；原脚本继续保留显式准备和旧调用接口。测试环境必须给独立安装描述及隔离 CAT，不能借生产 Home 测 Stop。

工位和事件对应时，启动、恢复与提交输入都会尽量带回可读原文。团队资料缺失时标出待补读的部分，读取超时就说明本次没读到，可继续在原会话里纠偏。未读到的分工不能当作已批准。已转存的来信沿原位置接续，曾经读过不代表已办结。

存在 STOP 时不准备接收器、不读任务、不续工。本人仍可在原会话说话。读取入口只记是否到达接收器，不改 Mint 的活跃或休眠。命令未启动或被宿主中止时，需在实际宿主里查看结果。

## 证据边界

[官方 Hooks](https://learn.chatgpt.com/docs/hooks)区分本地与云编排。真实原会话采用与自然输入、压缩证据由 Rooter 安排，隔离 subprocess 结果不是自然 Hook 或模型消费证据。

复验：`python -m unittest discover -s ../../tests -p test_codex_context_hook.py -v`；与共用 CLI 的真实隔离读写配对，覆盖完整原文、缺项、STOP、错会话、重入、事件去重、本人 CAT 离线和错误回执。其后运行 `python scripts/verify.py`。
