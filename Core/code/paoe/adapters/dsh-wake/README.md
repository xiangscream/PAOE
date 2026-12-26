# PAOE DSH Wake Receiver (`dsh-wake-receiver/v1`)

可随 PAOE 正式发行包分发的 DeepSeek Harness（DSH）本地唤醒接收端插件。来源为本机 PAOE 自研 `dsh-wake-receiver/v1`，已剥离全部私人路径、账号、密钥与本地实验外挂，仅依赖 Node.js 标准库（零第三方依赖）。

## 协议与安全边界

| 路由 | 作用 |
| --- | --- |
| `GET /health` | 返回 `{ ok, schema, pid, startedAt, heartbeatAt, service }` |
| `POST /wake` | `{ sessionId, text, mode?, requestId? }` → 投递至已有 DSH Session |

- **仅绑定回环地址**：严格限制 `host = 127.0.0.1`，拒绝非回环配置。
- **鉴权与防浏览器跨站**：全部路由必须携带 `Authorization: Bearer <secret>`（常量时间比对），且拒绝任何带 `Origin` 头的请求（返回 `403`）。
- **发现文件（空闲零写入）**：激活时一次性写入 `<DSH_HOME>/wake-receiver/receiver.json`（默认 `<USER_HOME>/.dsh/wake-receiver/receiver.json`，支持含中文与空格的 `DSH_HOME` 路径）与仅属主可读的 `secret` 文件，**不再定时每 15 秒重复写盘**；保留初始 `heartbeatAt` 字段兼容旧读口，并写明 `liveness: "pid-and-health"`，由调用侧按本机 PID 存活或按需 `GET /health` 判活。正常卸载时立即释放空闲连接与监听端口，并清理本 PID 写入的 `receiver.json`。
- **同号幂等（有界缓存）**：同一 `(sessionId, requestId)` 受理成功后再次投递直接返回幂等回执，不重复向 `sessionController` 提交第二条用户消息；缓存按 `maxIdempotencyEntries`（默认 `512`）FIFO 淘汰，长跑无界增长为零；失败（如 `404 session/not-found`、`409 session/agent-busy`）不缓存，允许后续按需重试。
- **语义与 `STOP`**：HTTP `200 accepted` 仅表示进入 Session 收件箱，不代表模型已消费或任务已完成；`STOP` 文件闸门由 PAOE 调用侧（`_dsh`）在发起 HTTP 请求前先检查并阻断。

## 在 DSH 中接入（新机与旧机迁移）

1. 在 DSH 的 profile 配置（如 `~/.dsh/profiles/web/package.json`）的 `dependencies` 中添加本地链接，并在 `dsh.profile.bundles` 列出 `@local/dsh-wake-receiver`：
   ```json
   {
     "dependencies": {
       "@local/dsh-wake-receiver": "link:<PAOE_CORE_DIR>/Core/code/paoe/adapters/dsh-wake",
       "dsh-paoe-context": "link:<PAOE_CORE_DIR>/Core/code/paoe/adapters/dsh"
     }
   }
   ```
   > 提示：若 `<PAOE_CORE_DIR>` 所在 Vault 路径包含空格或中文，建议通过无空格目录联结或遵循 `pnpm` 路径转义规则后再重联；在 DSH 空闲时重载插件，不改变已有 Session ID。
2. 在 PAOE 工位唤醒配置中，将 `receiver_file` 指向 `<DSH_HOME>/wake-receiver/receiver.json`、填好已有 `session_id` 与 `mode`（`queue` 或 `steer`，默认 `queue`）。
3. 首次启用后，请由目标 DSH 真实会话亲读并回复一条一次性验证消息，切勿把驱动返回 `accepted: true` 当作真实收到。

## 验证边界说明

- 本仓库 `Core/tests/test_dsh_wake_receiver.py` 使用**真实的 `adapters/dsh-wake/index.js`（运行在独立 Node.js 进程）+ 真实的 PAOE `runtime_injection.inject()`（`_dsh` 驱动）+ 模拟的 DSH `sessionController`（宿主模拟）**，覆盖中文空格路径、授权与 `STOP`、两次同号提醒幂等、未绑定会话 `404/binding_lost` 及卸载后端口回收。
- **实机验证**（与真实 DSH 桌面/Web 进程及真实模型会话联动）需在目标机空闲窗口单独执行并由真实会话回执确认。
