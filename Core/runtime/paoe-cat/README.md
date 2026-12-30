# 桌面 CAT 服务

`roundtable/` 通过 `git archive` 从作者 `xiangscream` 的现役 CAT 源仓提交 `d3a65b8` 提取，只包含公开的 `roundtable/` 源码与 README，不包含本机数据、缓存或旧运行目录。使用说明见在 `roundtable/README.md`。原仓未改动。

- `roundtable/identity.py` 与 `roundtable/reminders.py` 仅补充 Windows 的 `CREATE_NO_WINDOW` 子进程标志，避免无控制台的圆桌服务调用 CLI 时弹出控制台。
- `service.py` 复用 `roundtable` 的 `build_service` 与 `build_server`，数据保存在全局 data 根的 `runtime/cat/roundtable/`，默认监听 `http://127.0.0.1:8870`，提醒调用所选 CLI `installation.parent/bin/paos.cmd`。

[圆桌用法](../../../CAT/README.md)
