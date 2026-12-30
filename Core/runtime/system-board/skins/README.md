# 给 PAOE 画板换一套外观

复制本目录的 `swiss-light` 文件夹，改名，例如 `ink-paper`。在副本里把 `skin.json` 的 `id` 改成同名，`name` 改成用户看到的名称。重开桌面窗口或画板，点左下角的外观菜单选中它。切换时保留视口、手摆位置、当前审阅和草稿。只读试看只在本窗口切换。

## 只换图

替换 `assets/dot-grid.svg` 即可更换纸白画布底纹。保留 `avatars.strategy` 为 `staff-catalog` 并将 `avatars.variants` 留空，八套外观会共用同一套键盘猫。工号 S001 到 S999 在 host/pixels.js 中固定对应不同造型。S035 和 rooter-001 共用一只。画板用 40 × 48 格，成员和聊天分别用 24 和 16 格的头像。

若只给当前皮肤换头像，在 `avatars.variants` 内列出自己的贴图，例如 `["assets/avatar-0.svg", "assets/avatar-1.svg", "assets/avatar-2.svg"]`。有贴图时沿用按工号数字取余的循环规则，不再逐号取图。`avatars.samples` 只供向导示例使用。

也可以在 `skin.json` 改用包内 PNG、WebP、JPEG 或 SVG。用 `assets/<文件名>` 相对路径，文件名只含英文字母、数字、短横和下划线。不要使用网络地址或外部字体。已有图片内容变化后重开窗口查看。

| 位置 | 在哪里改 |
| --- | --- |
| 画布平铺纹理 | `surfaces.canvasPattern` |
| 卡片、侧栏及阅读区底纹 | `surfaces.cardTexture`、`surfaces.panelTexture` |
| 节点边框与状态图标 | `surfaces.nodeBorder`、`surfaces.statusIcon` |
| 工位头像 | `avatars.strategy` 选共用图集，`avatars.variants` 可另指定这一套的头像 |
| 成员线与作品线 | `wires.agentWidth`、`wires.workWidth` 为正数。成员线更粗，虚线表示等待 |

画板上的像素猫与键盘一起绘制。按住头像左侧或右侧可以试敲。头像获得焦点后，按 S 和方向键可以分别试两只手，松开即收回。仅在画板内响应，不监听系统键盘。活跃成员的待办更新或可确认作者的作品变化会带来一次短促提示。开启「减少动态效果」会停用自动提示。头像动作不代表本人正在打字。自带贴图取代整块头像，不叠加键盘。

头像 SVG 请保留 viewBox，使用基本矢量图形与纯色填充。脚本、外链、滤镜或样式表不进入页面，复杂图形请用 PNG 或 WebP。

没有底纹或装饰图就保留 null。不要把颜色或本机路径写进业务代码。

## 调颜色和字级

极简纸白与基准黑用同一套字号、间距和猫的轮廓。基准黑反转图形和按键的明暗，保留封面、稿件和提醒的原意。`skin.json` 的可选数字 `order` 决定桌面外观菜单的顺序。1 和 2 是这两套基准，3 是 VFD 荧光机台。未填时排在后面，保留宿主提供的次序。

复制 `vfd-console` 可沿用 `"card": "instrument"` 的嵌入屏。屏面、框沿与凹槽分别由 `--paoe-display-surface`、`--paoe-display-line` 和 `--paoe-display-inset` 控制。暗色底用 `--paoe-pixel-rim` 勾出头像边缘，`--paoe-abs-surface` 控制外壳明暗。切换外观时卡片尺寸和手摆位置保持不变。

## 核对连线

一份作品只放一次。自动摆放时，个人作品贴在作者下方。同排相邻的作者共用一个宽底座。位置不够、隔列或已手动移出的作品保留细线。拖动作者，单人底座跟随。拖动作品空白处可单独摆放。已有手摆坐标不随换肤或展开待办改写。

默认「连线：聚焦」。指向成员查看分工、等待与作品，指向作品查看作者。成员间粗实线表示分工，粗虚线表示等待。底栏可切换「全部」和「隐藏细线」。筛项目时，共稿保留作者署名及原件项目号。按 F 全览。

## 其他外观

想要纸张纹理和衬线标题，可从 `warm-paper` 复制。像素边框参考 `pixel-studio`，用 `surfaces.nodeBorder` 指定九宫格贴图，保留 1 像素布局边框，避免切换时改变卡片尺寸。半透明面板参考 `glass-aurora` 的 `--paoe-card-surface` 和 `--paoe-surface-filter`。扫描线、等宽字体和深色高亮参考 `terminal-amber`。这四套都复用原有的键盘猫图形和活动状态。

在 1440 × 900 和窄窗口各看一次长标题、成员状态、线条交叉、选字、输入焦点、对照稿和编辑冲突。换肤前后应能看到同一位作者和同一条未发送意见。

## 随包交付

本地试用在已解压的 system-board/skins 下增加文件夹。要把新皮肤放进发行包，在画板的 `runtime.txt` 追加相对于 system-board 的文件名，每行一个，包括 JSON、CSS 和全部图片。无需改 JS、DOM 或安装构建工具。运行文件与用户草稿分开保存。
