# 个人 AI 工作流

两个可以独立使用的中文 Codex Skill。仓库沿用原名，已有实验工作流的路径、用法和便携包保持不变。

| 你现在要做什么 | 入口 |
|---|---|
| 新开项目、推进任务或更换 Agent | [personal-workflow](skills/personal-workflow/SKILL.md) |
| 选基线、设计实验、比较候选或验证复现 | [experiment-workflow](skills/experiment-workflow/SKILL.md) |

## 在目标项目中使用

把下方示例改成实际路径后贴到目标项目的聊天里。两个 Skill 都可按路径使用，无需全局安装。使用 ZIP 时先解压，再指向其中的 `SKILL.md`。把实际任务和限制补在提示词前后即可。

**开始或继续工作**

> 请按 `E:/experiment-workflow/skills/personal-workflow/SKILL.md` 推进当前任务。先看已有成果和本轮要求，能直接完成就直接交付。复杂工作按需调研和分工，先做最能改变结果的一步，再完成和验收。只维护一处当前状态，需要换会话时提前准备接手信息。

### 让 Codex 桌面端在一个项目里自动交接

**首次启用时**，在目标项目的新聊天中使用下面这段话。按需修改 Skill 路径和阈值。只在自己信任且能控制写入者的项目使用。

> 请按 `E:/experiment-workflow/skills/personal-workflow/SKILL.md` 为当前本机桌面项目配置自动交接。先核实桌面项目 ID 和唯一根目录，只在这个项目设置。允许 PostToolUse 在工具返回后监测上下文，用量达到 80%、仍有待办且到了安全点时，每条任务链自动新建一次同项目独立聊天。允许用 PermissionRequest 仅审核匹配本次真实信号、来源、项目、票据和固定接手指令的建聊申请。其他请求保留原审批。按手册用 `desktop.py prepare --review-create` 生成预览，保留已有配置并说明需审核的具体命令。不要改个人配置、全局安装或代我授信。

按[设置与验收步骤](skills/personal-workflow/references/codex.md)完成初次审核。若只需要提醒，直接说“仅提醒，不建聊”，无需开启条件审核。项目指令和 Hook 不随便携包自动安装。

**日常使用时**，在已启用项目的新聊天里直接描述任务。收到信号后主 Agent 保存一处状态，通过桌面工具建聊并绑定，新聊天验票接手，原聊天回读结果。无需手动复制提示。用户临时要求本次不要换聊时遵从该要求。配置或审批条件不符时会停留在原来的审批流程。

**监测边界**　Python 3.9+ 标准库读取本机当前会话最近一次用量，首个工具事件可能没有样本。无工具事件、没有运行中的 Agent 或宿主不提供桌面建聊工具时，无法靠 Hook 自行启动聊天。占用率是近似值。用量监测、条件放行、接手与完工分别验收，只有最后两项不能证明无人操作。

**排查与停用**　桌面列表缺项先打开对应工作区并重新匹配，勿借用后台项目 ID。可用 [desktop.py](skills/personal-workflow/scripts/desktop.py) 的 `receipt` 查看决定和接手状态。停用时只撤回本项目新增的处理器及交接指令，保留用户设置与未决记录。[独立验收说明](tests/personal/desktop.md)区分真实桌面测试和可选的 App Server 自检。

### 没有配置 Hook 时按阶段监测

> 请按 `E:/experiment-workflow/skills/personal-workflow/SKILL.md` 推进当前项目并监控本会话上下文。在安全点检查实际用量，达到 80% 且还有工作时，允许在本机同一项目内自动新建一次独立聊天并传递必要任务。保存当前状态、交出写入权，核对新聊天的接手回执。无需我手工建聊或复制。不要重复外部操作，不要删除或归档原聊天。

把这段授权和需要完成的任务一起给主 Agent。已启动的 Agent 用 [Codex 自动交接协议](skills/personal-workflow/references/codex.md)在关键节点采样，达到阈值时先提醒，再通过桌面工具创建和绑定新聊天。默认一条链最多换一次。继续交接只在用户明确指定次数、宿主工具允许时进行。授权限本次任务。

- **使用条件**　Python 3.9+、可读的本机 Codex 当前会话记录、同项目可写目录，以及桌面建聊和回读工具。占用率取最近一次请求总量除以模型窗口，是近似值。无法采样时不猜测。
- **本机记录**　登记回执保存在目标项目的 `.pw-handoff/local.sqlite3`，不含对话正文。请排除该目录，不把数据库提交或打包。只接收一次，文件变更、重复回执或超时均停止自动重试。记录不能代替文件锁。
- **只要分级提醒**　用 `python -B skills/personal-workflow/scripts/context_hook.py --print-config` 生成提醒配置。它和项目换聊模式二选一。[Codex Hooks](https://learn.chatgpt.com/docs/hooks) 需要信任审核。阶段采样无此依赖。

### 当前聊天变长，准备手动交出

> 请按 `E:/experiment-workflow/skills/personal-workflow/SKILL.md` 在安全点准备换人。保存当前成果，更新现有记录，写明未完成动作、写入权、持续限制和证据位置。给我可直接贴到新聊天的接手提示词，交出后停止相关写入。

### 接手已有项目

> 请按 `E:/experiment-workflow/skills/personal-workflow/SKILL.md` 接手当前项目。先核对最新要求、进度记录、实际成果和在途任务。确认写入权后，简报核验依据并继续完成下一步。状态不明的外部动作不要重做。

手动交接时应附上当前项目记录的位置或旧会话生成的提示词。新会话拿不到旧文件时，改用可移交的必要事实和正文。通用[交接步骤](skills/personal-workflow/references/handoff.md)也适用于没有桌面工具的环境。

简单任务可只用对话。跨阶段协作可复用已有记录，或选用[项目主页](skills/personal-workflow/assets/PROJECT.md)和[任务单](skills/personal-workflow/assets/TASK.md)。[记忆管理](skills/personal-workflow/references/memory.md)区分长期偏好、项目状态、任务状态和原件，避免把某次特例当成长期要求。

## 实验专项工作流

[Skill 入口](skills/experiment-workflow/SKILL.md) · [工作流手册](skills/experiment-workflow/references/WORKFLOW.md) · [一页任务单](skills/experiment-workflow/assets/TASK.md) · [模拟场景](tests/cases/requests.md)

### 实验启动提示词

> 请按 `E:/experiment-workflow/skills/experiment-workflow/SKILL.md` 处理当前项目。先读现有需求、代码和最近结果，复用已有记录。用一张任务单写明待决问题、主指标、必过条件及来源、对照和停止条件。没有基线就先跑通最简对照。先做授权范围内最能改变决定的低成本验证，核对改动是否实际生效，再给出保留版本、证据入口、结论边界和下一步。未授权的付费、外发和清理先不执行。

如果只需判断，直接在对话里填任务单。多轮协作时再用[项目主页](skills/experiment-workflow/assets/PROJECT.md)维护共用约定和当前状态。发布或验收时用[交付单](skills/experiment-workflow/assets/DELIVERY.md)区分实测、发送、接收、回读与复现。

### 选对第一步

| 眼下的难题 | 先判断什么 | 可能的决定 |
|---|---|---|
| 竞赛云机快到期，结果还差一轮 | 查原作业，扣除回收、释放和风险余量后还能否补齐 | 最迟启动点已过就保全已有结果，保留已验收版 |
| 科研候选在验证集上更好 | 独立样本是否跨集合，验证集是否参与调参 | 只报告探索结果，冻结方案后用独立数据复核 |
| 局部更快，端到端更慢 | 真实请求是否命中，正式结果是否触发预先约定的否决条件 | 关闭这版候选，保留诊断发现，写明重开依据 |

### 实验记录工具

模板可以手填。需要自动创建记录或校验制品时，在仓库根目录使用 Python 3.9 及以上版本，只需标准库。将 `../my-project` 换成已有项目目录。

```sh
python -B skills/experiment-workflow/scripts/workflow.py task ../my-project T01 "是否值得替换当前方案"
```

这条命令只创建 `records/T01.md`，已有同名文件会保留。其他命令见[手册第八节](skills/experiment-workflow/references/WORKFLOW.md)。

## 维护与打包

在仓库根目录使用 Python 3.9+ 标准库。以下命令分别运行自动化测试、生成个人包和实验包。

```sh
python -B -m unittest discover -s tests
python -B tools/package.py personal-workflow
python -B tools/package.py
```

生成的 `dist/personal-workflow.zip` 和 `dist/experiment-workflow.zip` 各含对应技能的运行文件。打包工具输出字节数和 SHA-256，排除测试数据与项目记录。新增运行必需的文件时同步检查打包清单。

**通用性和 Agent 交接复测**　按[请求与模拟材料](tests/personal/requests.md)安排独立会话，再对照[行为复核要点](tests/personal/expected.md)检查实际结果。另有[桌面自动换聊实测方法](tests/personal/desktop.md)。自动化测试覆盖采样、提示、票据、并发、输入准备和打包，无法代替独立会话。

行为复测时，给新的会话提供 Skill 路径、[一个模拟请求](tests/cases/requests.md)和对应 CSV，保留[判断依据](tests/cases/expected.md)用于事后复核。解压后可用 `python -B tests/test_workflow.py <解压后的技能目录>` 对便携版单独跑命令行测试。
