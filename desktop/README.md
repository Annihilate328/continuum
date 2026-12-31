# Continuum 本机查看与协作

[快速开始](../README.md#开始使用) · [对话工具与版本管理](live/LOCAL.md) · [Skill 工作机制](../docs/skill-guide.md)

日常从原对话开始。主控按实际需要调用宿主的原生分工。用 [原生协作登记](live/dialogue.py) 核对派发、回收和历史数据。

## 独立窗口

在安装根下打开 `Continuum.app/Continuum.exe`，便携模式可在完整解压的可写目录打开 `Continuum.exe`。正式窗口标题为 **Continuum 1.5 · 工作台**。启动时核对工作区、接口与端口，已有窗口会恢复。关窗保留服务。正式版沿用 18769，端口被占用时先核实原服务及在途操作。R4 和上一试用版分别使用 18776 和 18775。升级或回退请按[安装手册](live/LOCAL.md#分离安装和升级)核对版本与记录。

[Windows 窗口](windows/Continuum.cs) 使用 .NET Framework、WinForms 和 WebView2。Python 3.11+ 与 SQLite 负责同一查看服务。窗口只允许本机工作台和用户主动点击的 Codex 对话链接，禁用下载、弹窗和宿主对象。参考 [Microsoft WebView2 安全指南](https://learn.microsoft.com/en-us/microsoft-edge/webview2/concepts/security)。正式版窗口缓存保存在本工作区的 `records/window/Stable-1.5`，不打包。桌面启动不注册后台服务，不自动审核、监测或派发。

[本机构建](windows/build.py) 需要 Windows x64、.NET Framework 4.8 的 C# 编译器和已下载的 [WebView2 SDK 1.0.2903.40](https://www.nuget.org/packages/Microsoft.Web.WebView2/1.0.2903.40)。在仓库根目录执行 `python -B desktop/windows/build.py <SDK包路径>`。构建器核对包摘要，将现有运行包与窗口程序、加载器和许可文件装入 `dist` 下按摘要命名的目录和 ZIP。Windows 程序和 Skill 各有自己的清单。使用 [Windows 一体包](live/LOCAL.md#分离安装和升级) 时只需完整解压一次。自行构建时，先运行 `python -B tools/package.py`。以桌面 ZIP 和 `dist/continuum.zip` 为参数，依次运行 `desktop/windows/verify_candidate.py` 和 `desktop/windows/package_download.py`，后者还需提供一个全新的输出目录，生成一体包、单独的 Skill 包和 SHA-256 校验清单。确认入口为 `skills/continuum/SKILL.md`，并直接指定该文件或按[项目级安装](../README.md#项目级安装)联接。该入口与同目录的桌面窗口共用一套记录。源码和解压目录的记录分别保管。

## 查看与调控

双击 `Continuum.exe` 打开工作台。先看哪些项目有工作在进行，哪些任务需要处理。在 **项目管理** 中按名称或路径搜索，点击卡片进入项目。完整界面见[操作图解](../README.md#查看进度)。

- **添加项目** 可指定目录和名称，设置 Agent 模型与推理强度、上下文提醒与交接、纠错策略。其他程序中的项目可[只读关联](live/LOCAL.md#查看另一套程序的记录)。
- **项目总览** 汇总当前分支、改动和最近任务。**任务列表** 展示分工、实测记录与交付结果。窄屏下详情移到列表下方。
- **运行监控 → Agent 协作** 显示当前主控与下级对话的关系。可切换至上下文、无人值守和交接时间线。
- **Git 版本** 可按分支查提交，或查看当前工作区的文件差异。默认只读本机 Git 数据。点 **分支 → 刷新远端分支** 可用已有 Git 身份查询 GitHub HTTPS 远端，对比本机记录，不拉取代码。提交和推送在对话另行确认。
- **协作设置** 可调整模型、交接和[返工上限](live/LOCAL.md#自主执行与纠错)。全局默认与项目策略分别保存。已开始的工作沿用原预算和权限。
- 项目右侧的 **⋯** 可管理目录和名称。本机项目可以移入回收站。只读项目可取消关联。两者均保留原项目文件和宿主对话。

服务只监听本机回环地址。打开页面不会派发任务、启动监测、接管对话或恢复旧队列。

## 开发与核验

从仓库根目录运行。以下命令不调用模型。

```sh
python -B desktop/live/verify_source.py
python -B desktop/live/tests/verify_creation.py
python -B desktop/live/tests/verify_creation_versions.py
python -B desktop/live/tests/verify_continuity.py
python -B desktop/live/tests/verify_file_tree.py
python -B desktop/live/tests/verify_retry_policy.py
python -B desktop/live/tests/verify_storage.py
python -B desktop/live/tests/verify_node.py
python -B desktop/live/tests/verify_portable.py
node --check desktop/live/monitor.js
node --check desktop/live/monitor_graph.js
node --test desktop/live/tests/monitor.test.cjs
```

`verify_node.py` 验证配套环境和 `PATH` 的优先级、项目目录排除、环境受阻和真实语法检查，实测部分需要本机已有 Node.js。`start.cmd --check` 会显示当前启动环境的 Node.js 来源、版本或受阻原因。详见[环境说明](live/LOCAL.md#检查-javascript-环境)。

多级目录的文件、版本和复用检查不需要宿主。获准在本机只读隔离环境执行项目测试时，给 `verify_file_tree.py` 加 `--sandbox` 可实跑 Python 和 Node.js 两套测试。单独核验开发写入边界时，`--write-boundary` 只在临时副本内写入探针，并核对同级副本和主工程拒绝写入。已有本机记录时，可用 `verify_observer.py` 在隔离副本验证进度投影。真实对话、派发、登录和权限变更单独授权。

日常验证使用独立临时目录。依赖项目路径检查或同卷发布时，在受控目录中单独暂存，结束后释放。`verify_storage.py` 离线检查备份去重、并发、恢复、写入中断和验收附件。整版核验只向 `release_checks.finish` 传入必要结果，需保留的截图以 `png` 字节提供，沿用当前预览的 1 MiB 上限。失败节选和截图按内容保存，路径与摘要写入原验收回执。测试原始输出和个人数据不进入发布包。

正式入口为 `desktop/live/monitor.html`。[运行监控](live/LOCAL.md#运行监控)按项目读取任务统计、协作与计量回执。项目管理页按需显示本地 Git 摘要。详细提交、文件差异和成果按需读取。管理脚本仍可读取原有数据库快照。旧文件任务只保留回执和历史核验。查看页不会读取其他宿主对话。

## 历史版本复验

旧控制台、旧截图及其配套测试按原始提交和验收清单在独立目录复验。保留原相对路径，不把旧资源覆盖到当前工作区。现行页面资源以 [server.py](live/server.py) 的 `FILES` 为准，发布范围以 [portable.py](live/portable.py) 为准。

当前查看页使用 `/api/observe`。`/api/state` 仍为旧维护客户端提供只读快照和历史回执，已停用的交付操作不再返回待执行项。独立恢复、缺失库恢复及备份命令见[运行与备份](live/LOCAL.md#运行与备份)。
