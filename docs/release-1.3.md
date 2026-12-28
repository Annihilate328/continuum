# Continuum 1.3 发布说明

## 下载

[Windows x64 一体包](https://github.com/Annihilate328/continuum/releases/download/v1.3/Continuum-Windows-x64-1.3.zip) 含桌面程序、同版本 Skill 和快速开始说明。完整解压后双击 `Continuum.exe`。需另备 Python 3.11+（含 SQLite）、.NET Framework 4.8 和 WebView2 Runtime。只用 Codex 时可下载 [Skill 包](https://github.com/Annihilate328/continuum/releases/download/v1.3/Continuum-Skill-1.3.zip)。

可在 PowerShell 中运行 `Get-FileHash .\Continuum-Windows-x64-1.3.zip -Algorithm SHA256`，与 [SHA256SUMS.txt](https://github.com/Annihilate328/continuum/releases/download/v1.3/SHA256SUMS.txt) 中同名文件的值核对。

## 本版内容

- 点击同一项目可收起子菜单。项目总览汇总当前任务、协作成员和最近活动，Agent 协作图直接展示角色、协作类型、模型及运行状态。
- 项目运行监控整合无人值守、上下文与交接时间线。可单独暂停或恢复项目派发。全局暂停优先，恢复派发不会自动恢复已暂停的任务。

- 分别核实项目偏好、上下文读数和换聊授权。交接保留原任务、写入权、回传与验收依据。
- Windows 窗口和浏览器共用本机工作台。运行总览区分已登记和实际执行，告警保留原事项，支持关联已验收的后续修复。
- 实验指导补充模型质量、耗时、资源和回退的比较方法。

## 升级与回退

升级前备份本机管理库和项目文件，保留原版本及备份。先结束或核实在途交接、审批和分工，再使用新版本写入。回退使用旧版备份，详见 [运行与备份](../desktop/live/LOCAL.md#运行与备份)。

## 验收范围

离线回归、隔离库升级与回退、浏览器和 Windows 窗口可分别核验。真实宿主的连续 48 小时三次自动换聊验收尚未完成，已有中断记录不能拼接计时。宿主审批策略和 Hook 信任状态需在实际项目中单独核实。
