# Continuum 本机查看与协作

[快速开始](../README.md#开始使用) · [对话工具与版本管理](live/LOCAL.md) · [Skill 工作机制](../docs/skill-guide.md)

日常从原对话开始。主控按实际需要调用宿主的原生分工，或使用 [dialogue.py](live/dialogue.py) 提供的本机文件协作工具。两种方式都不需要启动浏览器或查看服务。

## 查看与调控

双击根目录的 [start.cmd](../start.cmd) 打开本机页面。左侧切换项目，中间选择任务，右侧核对真实分工和检查结果。已有的多分支协作继续显示依赖箭头。窗口窄时详情移到列表下方。

- 通过 **＋** 登记本机目录，或指定独立程序和项目目录来[只读关联](live/LOCAL.md#查看另一套程序的记录)。不复制任务。项目右侧的 **⋯** 可调整名称、打开目录、查看模型与交接偏好。只读关联须回原程序调整偏好。查看页不会启动监测或建聊。
- 点项目概览中的 **纠错策略** 或项目菜单 **⋯ → 自主执行与纠错**，调整[自检、独立评审和人工暂停](live/LOCAL.md#自主执行与纠错)。全局默认和当前项目分别编辑，只保存当前选中的范围。已开始的任务沿用原预算。
- 本机项目的 **⋯** 菜单保留回收站入口，可在回收站恢复或永久清除记录。只处理本机记录，不删除项目文件、备份或对话。
- 查看页根据本地 Git 记录显示分支、提交、改动数与上游差异。可从任务查看已核对的成果、原对话和交接历史。提交和推送在对话另行确认。
- 启动查看服务不会派发工作、重放审批、接管对话或恢复旧队列。查看服务只监听本机回环地址。

## 开发与核验

从仓库根目录运行。以下命令不调用模型。

```sh
python -B desktop/live/verify_source.py
python -B desktop/live/tests/verify_creation.py
python -B desktop/live/tests/verify_creation_versions.py
python -B desktop/live/tests/verify_continuity.py
python -B desktop/live/tests/verify_file_tree.py
python -B desktop/live/tests/verify_retry_policy.py
python -B desktop/live/tests/verify_portable.py
node --check desktop/live/monitor.js
node --check desktop/live/monitor_graph.js
node --test desktop/live/tests/monitor.test.cjs
```

多级目录的文件、版本和复用检查不需要宿主。获准在本机只读隔离环境执行项目测试时，给 `verify_file_tree.py` 加 `--sandbox` 可实跑 Python 和 Node.js 两套测试。已有本机记录时，可用 `verify_observer.py` 在隔离副本验证进度投影。真实对话、派发、登录和权限变更单独授权。

正式入口为 `desktop/live/monitor.html`。浏览器只请求任务概览、当前详情和选中项目的 Git 信息。管理脚本仍可读取原有数据库快照。文件协作与原生进度登记复用同一份任务库。查看页不会读取其他宿主对话。

旧版页面、离线演练和对应的浏览器回归脚本仅供历史版本维护。它们不在当前网页路由和程序包内。发布文件集以 [portable.py](live/portable.py) 的程序清单为准。
