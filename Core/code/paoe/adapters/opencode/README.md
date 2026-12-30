# 在 OpenCode 接收工位提醒

## 第一次连接已有会话

1. 先在本机启动 OpenCode V2。若使用命令行，可执行 `opencode service start`，用 `opencode service status` 查看是否已启动。已有服务沿用原地址。
2. 在项目目录执行 `opencode session list --format json`，找到自己已在使用的那一条 `ses_…` 编号。
3. 在桌面「工作区设置」选工位和 OpenCode，展开「更多操作」。服务信息优先沿用已登记的配置。普通环境可从 OpenCode 本机状态目录的 `opencode/service.json` 取得服务地址，并以该文件作为凭据文件。若个人配置单列凭据，选择包含服务密码的实际文件。这里填的是文件路径，密码留在原处。
4. 点「登记原会话」和「验证连通」。需要交接时，在「更多操作」中填写原件位置并点「发送提醒」。回到原会话看是否真的接到。下文的上下文扩展用于每轮读原件，独立于本次提醒。

## 可选的上下文扩展

扩展在选定会话收到 V2 的 `session.inbox.enqueued` 后，按用户消息的入队号记一次最近输入。跳过本插件的自动续工、执行重试和压缩。扩展和 Core 须配套。只登记唤醒地址时仍能收提醒，不能据此判定此席已提供输入时间。原会话内的任务命令用 `OPENCODE_SESSION_ID` 定位会话。只有最近输入已进入模型请求，才把本次写回的焦点关联给它。

The server plugin loads the current PAOE originals for each configured OpenCode session. It verifies the session against PAOE Contact. The plugin reuses the same original text while the phase inputs stay current and reads them again when a source changes or after native compaction. The OpenCode request keeps its native user input.

## Install for a selected session

Use the OpenCode server configuration for the selected Windows process. Add an entry to the existing `plugins` array. Set `package` to this directory in the paired Core. Enter the existing registered session ID, project and Home. Set `catUrl` to the paired CAT endpoint if the selected trial uses CAT.

```jsonc
{
  "plugins": [
    {
      "package": "<PAOE_CORE_DIR>/Core/code/paoe/adapters/opencode",
      "options": {
        "installation": "<PAOE_INSTALLATION>",
        "catUrl": "http://127.0.0.1:18871",
        "sessions": {
          "ses_REPLACE_WITH_EXISTING_ID": {
            "project": "3004",
            "home": "S042",
            "recoverCapacity": true
          }
        }
      }
    }
  ]
}
```

- `installation` identifies the selected Core and the original PAOE Data. `python` is optional and defaults to `python`.
- Set `requiredSources` on a selected session when the trial explicitly requires additional originals. Values use the same locators as `paos context read --source`. The common command determines required and optional sources.
- Set `recoverCapacity` to true only for a trial that approves one PAOE-managed native compaction after a provider refusal. The default leaves that retry decision with the owner. If OpenCode has already started compaction for that input, its native recovery owns the attempt.
- The retained `context stop` call returns stop without automatic continuation or CAT changes. The plugin pairs session.execution.started with succeeded, failed or interrupted for each selected session. Mint records active at start. Only success grants sleeping. Failure and interruption report ended_error and do not release queued reminders. Model steps and compaction events do not start another pair. CAT membership stays independent.

Start the designated process using its OpenCode configuration. The package imports the shared Core client from the adjacent `dsh` adapter directory. Check the exact Contact before the trial and verify the first `request_checked` entry in `<data_root>/runtime/opencode-context/<Home>/events.jsonl` after sending an approved input to the selected session. Entries record the session, input, hook name and original versions. When retiring the trial, remove the plugin entry from the designated process configuration and reopen that process.

## Scope of the check

The OpenCode `context` hook validates the visible request at its own position. The isolated provider verifies which bytes reached the model request. A later hook can change the request.

When a required original is missing, the plugin rejects the business request before transport. The public hooks in 2.0.32 and 2.3.2 expose the current request draft and estimated output budget. They lack an exact input token count for that draft after the plugin applies the originals. Capacity recovery therefore starts from an explicit supported provider refusal after native execution ends. The separate compaction request carries native history. The adapter looks up the actual completed compaction in the native session before re-reading originals and queuing a fresh continuation. A failed compaction, a changed task, STOP, or a previously attempted task leaves follow-up to the owner. The once-per-task recovery receipt lives in OpenCode plugin storage.

Run the regression with either exact Windows executable from the repository root.

```powershell
python -X utf8 -B Core/tests/opencode_context_native.py <path-to-opencode.exe> 2.0.32
python -X utf8 -B Core/tests/opencode_context_native.py <path-to-opencode-cli.exe> 2.3.2
```

The regression uses two disposable sessions, an isolated PAOE installation and a loopback model. It tests the request as received by that model, a later modifying hook, missing originals, native compaction, the once-per-task limit across host restarts, STOP during compaction and a single Stop correction. Pass the paired Core source directory as a third argument to verify the CAT seat after failure, STOP, or a turn without a Current Task. The failure probe keeps the real native failure event and exposes a history snapshot ending at the matching user record. The CAT test also holds the old turn's room lookup open while the next native turn reaches the model.
