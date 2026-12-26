# PAOE CAT · 独立圆桌插件

本插件随 PAOE 0.4.0 发行，在 Obsidian 中独立提供 CAT 圆桌入口，不依赖 System 画板。

## 来源与署名

`roundtable/` 通过 `git archive` 从作者 `xiangscream` 的现役 CAT 源仓提交 `d3a65b8` 提取，只包含公开的 `roundtable/` 源码与 README，不包含本机数据、缓存或旧运行目录。原 README 原样保留在 `roundtable/README.md`。原仓未改动。

## 本插件的变更

- 新增 `manifest.json`、`main.js`、`runtime.txt`、`service.py` 与本说明。
- `roundtable/identity.py` 与 `roundtable/reminders.py` 仅补充 Windows 的 `CREATE_NO_WINDOW` 子进程标志，避免无控制台的插件服务调用 CLI 时弹出控制台；其余 `roundtable/` 源码保持来源提交原样。
- `service.py` 复用 `roundtable` 的 `build_service` 与 `build_server`，数据保存在全局 data 根的 `runtime/cat/roundtable/`，默认监听 `http://127.0.0.1:8870`，提醒调用所选 CLI `installation.parent/bin/paos.cmd`。
- `main.js` 提供房间列表、查看原房、读取历史、入席与发言入口；所有 CAT 调用都走主体的 `api.cli`，不自行启停服务、不轮询、不重试。发言默认 `--no-notify`，只有用户勾选提醒或填写指定成员时才发提醒。
- 主体通过 `paoe:core` 提供 `api` 后调用一次 `api.manage` 注册服务与启停入口；无主体或服务未启动时显示明确提示。卸载时清理本插件界面。

## 使用

启用 PAOE 主体与本插件后，从命令面板执行“打开 PAOE CAT”或点击左侧图标。窗口打开时若 CAT 服务未运行，先由主体服务状态入口启动 CAT，再点击刷新；历史房间与已关闭房间保持可读。
