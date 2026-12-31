# <img src="docs/images/continuum-mark.svg" width="48" height="48" align="middle" alt=""> Continuum 1.5

**Windows x64 正式版** · 在原 Codex 对话说明目标、边界和验收要求。主控判断哪些工作直接完成，哪些可以并行或复用。复杂任务固定版本后，由未参与制作的 Agent 独立核验。

[开始使用](#开始使用) · [派发偏好](#给-agent-选模型) · [核对耗时和用量](#查看进度) · [版本与兼容](docs/release-1.5.md) · [本机手册](desktop/live/LOCAL.md)

## 开始使用

1. 需要 Windows x64、.NET Framework 4.8、WebView2 Runtime 和 Python 3.11+（含 SQLite）。对照 `SHA256SUMS.txt` 核验并完整解压 `Continuum-Windows-x64-1.5.zip`。新装用 `start.cmd --install <新安装根>`，目标目录须不存在。已有 1.4 正式安装可按[升级步骤](desktop/live/LOCAL.md#分离安装和升级)保留原库。执行状态未决时不要切换。
2. 双击安装根下的 **Continuum.app/Continuum.exe**，核对标题 **Continuum 1.5 · 工作台**。正式版沿用 18769。R4 和上一试用版分别保留 18776、18775，安装与记录互相独立。
3. 新装从空库开始，点 **我的项目** 旁的 **＋** 添加项目。升级后先核对原项目与任务。在 Codex 打开同一目录，指定这份安装的 `Continuum.app/skills/continuum/SKILL.md`。交付和续改回到原对话。

关窗保留查看服务。彻底退出时，确认没有在途操作，在窗口底部点 **停止查看服务**，再关窗。下方两张截图来自 1.5 试用版的隔离测试项目。

## 给 Agent 选模型

在 **协作设置 → Agent 模型** 分别设置模型与推理强度。项目可继承全局，也可单独保存。智能由主控判断，继承交给宿主，严格指定无法满足时停止对应派发。用户当次要求优先。保存后只影响之后的原生子 Agent，不切换当前主控。

![试用版实际设置窗口，使用隔离测试项目](docs/images/monitor-models.png)

有配套程序时，主控先按[分工与回执](skills/continuum/references/dispatch.md)核对当次能力和预算，再按决策调用原生工具。保存偏好、请求参数、会话元数据与执行实报各自保留来源。宿主没有提供执行证据时显示未知。

## 查看进度

在 **运行监控 → Agent 协作** 选择任务，按对话、依赖或时间线核对。实况页用于观察，登记及独立验收决定是否结案。点击分工查看偏好、请求、上下文和可核实的用量。调试时优先查看退回轮次与前置依据。

![试用版运行监控里的任务与分工，隔离测试数据](docs/images/monitor-team.png)

已结束的本版专用任务可点 **核对本任务用量**，确认后才读取宿主元数据。总量为输入加输出，缓存属于输入，推理属于输出。非缓存量为总量减缓存，不能换算费用。主控占比以全组总量为分母。覆盖不足时不推算，不把窗口读数当消耗。没有跨任务可靠归属前，保留任务内明细，暂不提供全库消费页。

已交付任务可在已验收子节点点 **核对子对话回收**。查看范围后确认归档、延迟归档或恢复。预约仅在本次服务运行期间有效，触发前复核所有后代、关联任务和真实回合。主控、在途、交接或身份不明的对话保留。归档可恢复，不代表释放运行名额。

## 继续修改

先核对原件、版本、职责、权限与尚未结束的工作。同职责继续只传差异与证据位置。需要独立判断或状态已失效时换干净上下文。授权内由执行者连续完成实施、自检和局部修正，主控核实回传并裁决。独立检查、原件保护和关键复测始终保留。

## 控制返工

在 **协作设置 → 纠错策略** 管理全局与项目提示。按失败原因与有效进展决定下一步，先留出复测和验收额度。预算不足时保留最佳版本、失败证据与待办。只有同条件任务具备完整证据，控制台才比较协作方式。建议不会自动更改模型、权限或配置。

## 项目记录

日常工作使用原生协作。旧文件任务保留历史回执和版本核验，未交付稿先在原版本按原编号收尾。参见[历史文件记录](desktop/live/LOCAL.md#历史文件记录)和[运行与备份](desktop/live/LOCAL.md#运行与备份)。

## 在对话中使用

### 项目级安装

使用 `$continuum` 时，先核对实际加载的 [SKILL.md](skills/continuum/SKILL.md) 路径与版本。要保留已有安装，可以直接指定新版文件的绝对路径。

- **只用 Skill**　把便携包中的 `continuum/` 完整解压到目标项目的 `.agents/skills/` 下，确认入口为 `.agents/skills/continuum/SKILL.md`。
- **与 Windows 程序联用**　一体包已含同版本 Skill，完整解压一次即可。自行构建的独立桌面包需另外将 Skill 解压到该目录的 `skills/` 下。确认 `skills/continuum/SKILL.md` 与 `desktop/live/dialogue.py` 位于同一工作区。使用完整仓库时可直接用已有目录。
- **联接入口**　将目标项目的 `.agents/skills/continuum` 联接到可信安装中的 `skills/continuum`。各工作区的记录不会自动合并。

安装不会打开监测、建聊或条件审批。需要跨会话继续时，先读[交接步骤](docs/skill-guide.md#跨会话交接)。需要自动换聊时，再看[配置与权限](docs/skill-guide.md#桌面自动换聊)。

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
