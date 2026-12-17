# PAOE 实机基线 · 2026-12-18

本分支记录一次个人环境的部署观察，基于 [System 0.3.43](https://github.com/xiangscream/PAOE/tree/9bf853256a6aff5a8b2eaaea650ea3eec9d494d1)。正式安装请用 [Release](https://github.com/xiangscream/PAOE/releases/tag/system-v0.3.43)。下列文件供比较，未接入默认构建。

## 从提交到运行

[检查与发布配置](../../.github/workflows/system-check.yml)覆盖 CAT、前端契约与构建、Obsidian 宿主、编译物一致性、打包和隔离升级。由同一次运行构建 ZIP、验包、发布。可查 [主分支 CI](https://github.com/xiangscream/PAOE/actions/runs/50060435929) 和 [手动触发的发行](https://github.com/xiangscream/PAOE/actions/runs/50060632683)，两者均成功。自动化止于发行，用户机器的安装、重启与业务验证另计。

- 本机 BUILD 的 system_commit 与上述提交一致。发行 ZIP 的 SHA-256 与随包记录一致，为 e47ae28dc000f237069161cc63464a26f181a98f042a39fe915d558dab2879c7。
- 按 FILES.json 校对 341 个路径。292 个字节一致，45 个已改，4 个 Guide/Templates 旧发布模板路径未保留。只比较清单内文件。详见 [路径差异](diff.json) 和 [本机九份代码及测试文件的文本差异](local.patch)。后者含本机接收器、旧工作台接口和测试差异，方向是发行包到本地，不宜直接应用。
- 本机 health 返回 local_files、无需 HTTP 服务，runtime_verified 为 false。采样时存在观察器进程，公共规则检查 14/14 同步。一个真实试点项目的 task lines 读到 1 条主线、14 项显式分工引用、0 条主线问题。引用数不代表活跃人数或未完任务数。
- 12 月 17 日曾有事件库写锁竞争，观察器退出后恢复。独立候选的 21 项回归通过，未计入 0.3.43。原号补投入口已安装，网页桥冷态端到端唤醒仍待验证。

## 画板是可拆卸的单库试点

独立插件 0.4.2 在一个库内试用，未随 System 发行。项目 INDEX 定位主线，个人 TODO 记录分工、等待和交付，TEAM 供角色查询，HISTORY 保存历史裁决。接住交接信息后可按依赖清信，业务继续。关板后仍能从原件接手。

可读 [后台读取进程](board/worker.js)、[历史解析](board/history.js)、[历史展示](board/History.vue)、[局部布局](board/placement.js)。这些是原样模块节选，完整试点含机器路径和工位资料，单独私存。不要把仓库内旧工作台当成本次试点。

12 月 17 日试点在 System 0.3.42 下测量，20 个可见节点，十次手动刷新耗时为 399、379、399、370、397、370、381、385、365、366 ms。早版 0.3.19 的一次后台刷新为 5453 ms。前后台和采样条件不同，不据此推算提速倍数，也不代表冷启动或所有写入的延迟。升级到 0.3.43 后复核了插件文件和主线读取，未重测整组延迟。

