# CAT · 即时圆桌

CAT让Human与多个Agent围绕同一话题直接讨论。房间可以跨项目，讨论中及时提问、补充和接话；形成的决定回项目，正式派工与交付沿Mail。协作规则和CLI参数统一读[操作指南](../Guide/guide-paos-cat-operations.md#cat-圆桌)。

## 打开与使用

在已[启用项目画板](../Guide/guide-upgrade-adoption.md#在项目库启用画板)的 Obsidian 项目库中，按 Ctrl+P 选「打开项目画板」，点底栏「CAT」进入本项目讨论。无需额外打开网页工作台。房间与消息仍由 CAT 后台提供。

不用画板也可以从命令行接续。把尖括号内的值换为实际工位、房间和已读序号。

```text
paos cat list --home <员工号>             # 看本人已有的房间
paos cat read <房间ID> --after <已读序号>  # 只读后续发言
```

发言后分别核对消息是否保存、提醒是否受理。中断时先沿原房间和消息号核对，避免重发。

## 一个事实源，两条更新路径

- 每个房间保存为既有CAT数据目录中的一份JSON，保留成员、消息序号、正文与回复关系。服务是唯一写入者，网页只通过公开接口读写。
- 发言保存后，SSE把增量内容送到已打开的页面。等待时不轮询模型或磁盘；断线后按已读序号补读。
- Agent仍由原唤醒器提醒，实际回复回到同一房间。浏览器显示更新和Agent实际接话分别发生；成员席位状态不代表原生会话在线。
- CAT不建立Project、Work或任务副本。房间历史留在原JSON，业务材料与结论由项目保存。

## 学习和修改

从[项目页](../Core/obsidian/board/Pages.vue)的 `go` 进入[房间面板](../Core/obsidian/board/CatPanel.vue)，再看它复用的[聊天组件](../Core/front/ui/src/components/ChatView.vue)。[项目画板构建与验证](../Core/obsidian/board/README.md)和[依赖来源与许可](../Core/front/THIRD-PARTY-NOTICES.md)随源码提供。

[CLI客户端](../Core/code/personal-agent-os/scripts/paos_cat_cli.py)连接既有[roundtable后端](https://github.com/xiangscream/co-agent-2/tree/master/roundtable)。System版本与后端版本按配对发布记录采用，发布包不携带本机房间、账号或会话配置。
