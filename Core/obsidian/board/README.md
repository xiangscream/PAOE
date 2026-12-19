# PAOE 通用项目画板

这是可选的 Obsidian 桌面插件。按命令「打开项目画板」进入当前项目。仅从安装描述解析当前库的唯一登记，重开画板时重新定位。底栏可用 INDEX、CAT、本库搜索和方法。角色卡取本项目登记和 TEAM，图标由本地生成。安装级协作者仅展示有项目关系的分工，不开放其完整 TODO 或代发身份。

## 构建和验证

在仓库根目录执行下列命令。Node 依赖由 Core/front/ui 的锁文件提供。测试用临时登记和合成数据，不向真实用户发信。

```sh
npm ci --prefix Core/front/ui
node Core/obsidian/board/build.cjs
python -B -X utf8 Core/tests/board/verify.py
git diff --exit-code -- Core/obsidian/paoe-board-readonly
```

安装了 Python Playwright 和 Chromium 时另跑 `python -B -X utf8 Core/tests/board/browser.py`。末尾可带截图输出目录。此测试加载编译产物，用临时项目、真实 Python 读取和模拟宿主事件。计时从副本保存完成到详情更新后的两个动画帧，不计宿主自身检测文件变更的时间。桌面实测由部署人独立完成。

## 加载与回退

把同版 System 配套的 `Core/obsidian/paoe-board-readonly/` 中六个文件作为一个插件交付。保留各库已有配置。插件需要桌面版 Obsidian、Python 和已登记的 PAOE。普通项目无需导入展示文件即可读取项目任务。只在使用逐件发布的项目中，把本库插件数据的 publications 设为库内相对目录（例如 Works/Show），读取其 published 和 pieces 子目录。若该库明确允许交付目录导航，另设 exchangeRoot 为授权目录的绝对路径，未配置不外开。目录不能审阅。不要将本机配置或业务材料打包。

- 项目长期入口使用明确的 Present，支持 Works 内指定格式文件和 HTTPS。Markdown 用原生页打开。Artifact 是本次交付。两者不同就分开显示。根据具体任务读取计划和等待，当前目标、在做只取唯一焦点。
- 只有当前发布记录明确请求审阅且发布人为本项目成员，才显示审阅操作。意见只针对该件，经确认按原号发送。正文变动后，旧窗口不能代批。已回执的同件同版本再改稿不会继承批准，确需再次请人判断时由发布人显式更新版本并提审。
- 仅按发布工位和任务号的唯一匹配连线。多处映射、同人异项或目标缺席时保留署名与原件，显示未关联。视口、位置、收起状态和回执按项目号隔离。会话状态显示最近自报，随读取、显式刷新或恢复可见更新，无活跃轮询。
- 更新前备份原插件，回退时恢复与当前 System 和数据格式兼容的上一版，首次安装可停用。不回写布局快照、任务正文或已经送达的回执。插件关闭后从项目 INDEX 继续。