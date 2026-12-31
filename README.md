# <img src="docs/images/continuum-mark.svg" width="48" height="48" align="middle" alt=""> Continuum 1.5

在一条 Codex 对话里提出需求、查看分工、验收成果，再接着修改。**Continuum 是一个可独立使用的 Skill，也提供 Windows 工作台**，方便你查任务进度、协作关系和用量。

[快速开始](#开始使用) · [从 1.4 升级](#升级已有安装) · [核对 Skill 版本](#核对-skill-版本) · [查看进度](#查看进度) · [选择模型](#给-agent-选模型) · [1.5 版本说明](docs/release-1.5.md)

## 1.5 有哪些变化

- **原生协作**　小任务由主控直接处理。连续修改优先复用同一位 Agent，只传变化和证据位置。需要分工时，一次委派覆盖实施、自检和局部修正，固定成果后由未参与制作的 Agent 独立验收。
- **派发核对**　分别查看模型偏好、实际请求和宿主回报。严格指定的模型或推理强度无法满足时，停止该次派发。
- **用量与回收**　可以核对已结束任务的主控占比、回合重叠和返工，再按范围归档已验收的子对话。证据不足时保留缺口。

新任务使用 Codex 原生 Agent。1.4 的文件协作记录仍可核查，旧任务不会自动转成原生任务。[兼容范围与限制](docs/release-1.5.md#兼容与限制)

## 开始使用

| 你需要什么 | 使用哪一份 | 从哪里开始 |
| --- | --- | --- |
| 只在 Codex 里协作 | 仓库的 [`skills/continuum/`](skills/continuum/SKILL.md) 或 `Continuum-Skill-1.5.zip` | 按[项目级安装](#项目级安装)配置后输入 `$continuum` |
| 在 Windows 查看任务和分工 | `Continuum-Windows-x64-1.5.zip`，已含同版 Skill | [安装工作台](#安装工作台)，在 Codex 打开同一个项目 |
| 继续使用 1.4 正式版的项目与历史 | 1.5 正式版 Windows 一体包 | 核对任务、停服、备份后[原地升级](#升级已有安装) |

使用压缩包时，先对照随包的 `SHA256SUMS.txt` 核验文件。使用仓库源码时，可直接指定 [SKILL.md](skills/continuum/SKILL.md) 的绝对路径，或按[桌面构建说明](desktop/README.md#独立窗口)制作一体包。

### 安装工作台

Windows x64 需要 .NET Framework 4.8、WebView2 Runtime 和能从 PATH 找到的 Python 3.11+（含 SQLite）。1.5 与 1.4 正式版都使用本机端口 `18769`，安装或升级前请确认端口空闲。下列命令在 PowerShell 中运行，尖括号及其中的文字请替换为加引号的本机绝对路径。

1. 将一体包完整解压到项目和安装根以外的目录。在解压目录运行 `.\start.cmd --install <新安装根>`，目标目录须不存在。程序放在 `Continuum.app/`，记录单独保存在同级的 `records/`。
2. 双击安装根下的 `Continuum.app/Continuum.exe`。确认窗口标题为 **Continuum 1.5 · 工作台**。
3. 新装从空库开始。点 **我的项目** 旁的 **＋** 添加项目。在 Codex 打开同一目录，指定这份安装中的 `Continuum.app/skills/continuum/SKILL.md`，说明目标、允许的操作和验收要求。

直接双击解压目录里的 `Continuum.exe` 会以便携模式启动，记录留在解压目录。关窗后查看服务仍会运行。完全退出前先确认没有在途操作，点 **停止查看服务**，再关窗。

### 升级已有安装

仅适用于 **1.4 正式版分离安装**。先在原版按原任务编号收尾，确认没有未决的派发、交接或待保存稿件。停止查看服务并关窗，备份项目文件，在原 `Continuum.app` 中运行 `.\start.cmd --backup-new`，保存备份编号与摘要。

在新解压的 1.5 正式版目录运行 `.\start.cmd --upgrade <原安装根>`。原安装根是同时包含 `Continuum.app/` 和 `records/` 的目录。保留回退编号和对应的 `saved-` 目录。重新打开原入口，核对项目、任务状态和历史回执。不要为修改版本号而重命名安装目录或单独移动记录。

试用版和正式版各用自己的安装与记录。便携安装、旧库导入和程序回退见[安装与恢复手册](desktop/live/LOCAL.md#分离安装和升级)。

### 项目级安装

- **只用 Skill**　将完整的 `continuum/` 文件夹放在目标项目的 `.agents/skills/` 下，入口为 `.agents/skills/continuum/SKILL.md`。这种方式不提供 Windows 工作台和本机实况。
- **与工作台联用**　指定安装中的 Skill，或将项目的 `.agents/skills/continuum` 联接到安装根下的 `Continuum.app/skills/continuum`。不同工作区的记录各自保留。

安装不会自动开启 Hook、条件审批或换聊。需要跨会话继续时，先读[交接步骤](docs/skill-guide.md#跨会话交接)。

### 核对 Skill 版本

调用名一直是 `$continuum`。在 Codex 输入后，候选名称应为 **Continuum 1.5**。原地升级会沿用已有目录名，路径里的旧版本号不能单独说明加载了哪个版本。

如果新弹出的候选仍显示旧名称，先核对实际入口。该目录中 [SKILL.md](skills/continuum/SKILL.md) 的标题和 [agents/openai.yaml](skills/continuum/agents/openai.yaml) 的 `display_name` 应同为 `Continuum 1.5`。检查项目级和全局入口是否指向不同副本。两处内容正确时，保存草稿，重新打开 Codex 再输入调用名。也可直接指定新版 `SKILL.md` 的绝对路径。

## 查看进度

在 **运行总览** 选择项目，进入 **运行监控 → Agent 协作**，选中要核对的任务。下方两张图来自 1.5 试用版的隔离测试项目。

![Agent 协作页中的任务、主控和分工关系](docs/images/monitor-team.png)

| 想了解什么 | 在哪里看 |
| --- | --- |
| 谁在处理，谁负责验收 | **对话关系** 查看父子对话，点开分工核对职责和回执 |
| 哪一步影响交付 | 对照 **分工依赖** 和 **执行时间线**，查前置任务、重叠区间与退回轮次。回合间隔不能直接算作空闲 |
| 长对话是否需要交接 | **上下文** 显示窗口占用和来源。提醒与交接分别授权，窗口占用不等于累计用量 |

### 核对用量与归档

经授权启用的原生实况可跟随当前主控和新建的子对话，读取回合状态并采样上下文。任务结束后，选择符合条件的本机任务，点 **核对本任务用量** 并确认，按任务汇总计量。完整核对后按钮会隐藏。交接、缺测或跨任务共用主控时，不推算全组消耗。

**总 Token = 输入 + 输出**。输入已含缓存，输出已含推理。总量减缓存输入得到非缓存量，不能直接换算费用。主控占比按全组总量计算。看耗时要核对实际重叠，父子回合时长不能直接相加。

交付后，在已验收子节点选择 **核对子对话回收**。核对全部后代和关联任务，再确认归档、延迟归档或恢复。主控、在途、交接中及身份不明的对话会保留。延迟预约依赖本次服务，归档可恢复。[运行监控说明](desktop/live/LOCAL.md#运行监控)

## 给 Agent 选模型

在 **协作设置 → Agent 模型** 分别设置模型和推理强度。项目可继承全局设置，也可单独保存。智能模式由主控判断，继承模式跟随宿主。用户当次要求优先，设置只影响后续派发。

![项目的 Agent 模型和推理强度设置](docs/images/monitor-models.png)

点开分工，分别核对偏好、请求、上下文方式和宿主实报。保存偏好无法证明实际执行使用了该模型。宿主未报告的结果显示为未知。[派发与回执](skills/continuum/references/dispatch.md)

## 继续修改

回到原对话，指出要改的部分和要保留的成果。主控先核对原件、版本、权限和在途分工。同一职责只传差异。需要独立判断，或已有上下文失效时，改用干净的上下文。

## 控制返工

在 **协作设置 → 纠错策略** 设置独立评审、人工暂停和时长提示。预算紧张时，先给复测和验收留出余量。只有同条件记录充分时才会比较协作方式，失败和返工也计入投入。建议不会自动修改模型、权限或配置。

## 项目记录

原有任务可按编号核对进度和后续操作。已验收但尚未保存的旧版文件任务，仍需在原版按原编号收尾。[历史文件记录](desktop/live/LOCAL.md#历史文件记录) · [运行与备份](desktop/live/LOCAL.md#运行与备份) · [核对现场与续办](desktop/live/LOCAL.md#核对现场与续办)

<details>
<summary>免安装使用、验证与打包</summary>

使用指令和模板无需 Python。仓库工具和交接脚本需要 Python 3.9 或更高版本。以下命令在仓库根目录运行。

[启动工具](tools/start.py)会打印带有本机路径的提示词。把输出和任务要求发给能访问此目录的 Codex 对话。

```sh
python -B tools/start.py
```

运行含桌面端用例的自动化测试需 Python 3.11 或更高版本。

```sh
python -B -m unittest discover -s tests
```

生成 `dist/continuum.zip`。此包只含 Skill 运行文件，Windows 控制台需单独获取。

```sh
python -B tools/package.py
```

</details>

[分工与裁决](docs/skill-guide.md#分工与裁决) · [模型与工具](docs/skill-guide.md#模型与工具) · [项目记忆](docs/skill-guide.md#项目记忆) · [运行与维护](docs/skill-guide.md#运行与维护) · [Codex 调用配置](skills/continuum/agents/openai.yaml)
