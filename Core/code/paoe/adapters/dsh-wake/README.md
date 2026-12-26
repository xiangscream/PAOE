# 在 DeepSeek Harness 接收工位提醒

1. 在正在用的 DSH 配置中安装本地插件 `@local/dsh-wake-receiver`。上方按钮可复制目录。在支持本地插件的 DSH 插件管理界面选择这个目录，确认 DSH 显示的包名。用原有配置文件管理插件时，沿下方的路径接入。
2. 重载所用 DSH 配置，等原会话恢复。接收器就绪时会在本机的 `wake-receiver/receiver.json` 留下地址。
3. 在「PAOE 主体 → DeepSeek Harness → 绑定或唤醒」选工位，展开「登记新的会话地址」。填已有会话的 ID 和接收器文件位置。默认在用户目录的 `.dsh` 下。改过 `DSH_HOME` 时沿用实际目录。
4. 点「只提醒这个工位」。请对方沿原会话读一条实际的信，回告正文中的要点。

## 用现有配置文件管理插件

如果所用配置是 `~/.dsh/profiles/web/package.json`，在已有的 `dependencies` 增加下列条目，在 `dsh.profile.bundles` 的原列表加入 `@local/dsh-wake-receiver`。保留其他项。示例路径按主体实际位置填写。

```json
"@local/dsh-wake-receiver": "link:<PAOE_CORE_DIR>/Core/code/paoe/adapters/dsh-wake"
```

用该配置原来的依赖管理工具连接目录，在 DSH 空闲时重载。另一个目录 `adapters/dsh` 中是可选的上下文扩展，能在指定会话恢复时读回工位原件。

## 接收器如何工作

接收器用 Node.js 标准库，监听本机回环地址。启动时写一次发现文件和本地访问凭据。空闲时不重复写心跳。客户端通过本机健康检查判断是否还在监听。收到请求后，默认排队投给已经存在的会话。手动暂停、未绑定或目标不可用时会报告原因。

`GET /health` 返回接收器状态，`POST /wake` 接受 `sessionId`、`text` 和可选的 `mode`、`requestId`。接收器只接受经过本机认证的请求，拒绝携带浏览器 Origin 的调用。
