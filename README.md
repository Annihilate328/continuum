# Continuum

**让下一位 Agent 从已验证的进度继续工作。**

Continuum 是一套面向个人与团队的中文 Codex 工作流。它把项目目标、已验证的结果和下一步留在同一份记录里，让接手的 Agent 知道哪些结论可靠、哪些操作仍在进行。两个 Skill 可以独立使用，也可以共用一张任务单。

[快速开始](#第一次使用) · [实验决策](#实验决策) · [自动交接](#codex-桌面自动交接) · [验证和打包](#验证和打包)

| 你现在要做什么 | 从哪里开始 | 最后应拿到什么 |
|---|---|---|
| 写方案、调研、学习、开发或整理资料 | [personal-workflow](skills/personal-workflow/SKILL.md) | 可直接使用的成果、核验依据和剩余限制 |
| 做竞赛、科研或工程优化 | [experiment-workflow](skills/experiment-workflow/SKILL.md) | 采用、补证、研究、回退或关闭的决定与理由 |
| 接手旧项目或切换 Agent | [交接与协作](skills/personal-workflow/references/handoff.md) | 已核对的进度、明确的写入权和下一项实际成果 |
| 让 Codex 桌面端在上下文变长时接力 | [项目级自动交接](skills/personal-workflow/references/codex.md) | 同一项目的新聊天、接收回执和独立验收结果 |

## 第一次使用

把仓库克隆或解压到本机。**不用全局安装，也不用先启用 Hook。** 在本仓库根目录运行下方命令，复制输出到要处理的项目聊天里，在末尾加上任务和限制。

```sh
python -B tools/start.py
```

[启动工具](tools/start.py) 会填入这台机器上的 Skill 绝对路径。它只打印提示词，不写项目文件、不联网、不启动聊天。其他入口按需选一个。

| 命令 | 什么时候用 |
|---|---|
| `python -B tools/start.py` | 新任务或继续当前工作 |
| `python -B tools/start.py resume` | 换人或断线后接手。附上现有记录的位置 |
| `python -B tools/start.py experiment` | 比较候选方案、选择基线、判断能否交付 |
| `python -B tools/start.py desktop` | 仅在准备授权某个可信项目自动换聊时使用，发送前先读下方条件 |

没有 Python 也可以直接告诉 Agent 读取对应的 `SKILL.md`。在下面的示例里把路径换成你自己的，按需修改任务。

> 请按 `<仓库目录>/skills/personal-workflow/SKILL.md` 处理本项目。核对上周报名表的最新修订，写一份给现场负责人的物料清单。说明人数怎么算、还差什么。只交草稿，不下单、不外发。

**使用便携包时**，先解压整个 ZIP，直接指向其中的 `personal-workflow/SKILL.md` 或 `experiment-workflow/SKILL.md`。脚本和参考文件需保留相对位置。仓库里的启动工具不需要随包分发。

## 用最少的记录推进工作

- **当天能完成**　简单问题直接回答。需要比较或跟踪时复用已有 Issue，或选[通用任务单](skills/personal-workflow/assets/TASK.md)。
- **要跨会话**　在[项目主页](skills/personal-workflow/assets/PROJECT.md)或已有记录中原地更新当前版本、证据、在途动作、写入权和下一步。日志、原件只留定位信息。参见[项目记忆](skills/personal-workflow/references/memory.md)。
- **要交付**　从收件人的使用方式检查实际成果。区分已生成、已发送、已收到和已复现。参见[验收与复盘](skills/personal-workflow/references/delivery.md)。

### 实验决策

以下数字来自仓库中的[模拟任务](tests/cases/requests.md)。具体门槛应由每个项目的验收要求决定。

| 情况 | 先核实 | 对应决定 |
|---|---|---|
| [预处理从 10 ms 降到 6 ms](tests/cases/service.csv) | 整机吞吐从 1,000 降至 940 请求/秒，低于 980 下限 | 保留 r2。已有硬约束失败，停止无助于改变决定的补测 |
| [云机临近到期还差一轮](tests/cases/lease.csv) | 查旧作业和结果，倒扣回收、核验与资源释放时间 | 续跑最迟 13:15。13:16 仍不清楚旧作业状态时，不重复启动 |
| [候选在验证集领先](tests/cases/holdout.csv) | 数据是否独立，调参期间是否接触评测信息 | 先限定为探索结果，冻结方案后再用独立数据验证 |

可在对话中直接填写[实验任务单](skills/experiment-workflow/assets/TASK.md)。若要保存在磁盘，在仓库根目录执行下方命令，将 `../my-project` 换成已存在的项目目录。已有同名记录不会被覆盖。

```sh
python -B skills/experiment-workflow/scripts/workflow.py task ../my-project T01 "候选版本能否替换当前基线"
```

[实验手册](skills/experiment-workflow/references/WORKFLOW.md) · [项目主页](skills/experiment-workflow/assets/PROJECT.md) · [交付单](skills/experiment-workflow/assets/DELIVERY.md) · [模拟任务复核依据](tests/cases/expected.md)

## Codex 桌面自动交接

普通任务和手动换人都可跳过这一节。自动接力需要本机桌面工具、Python 3.9+、当前会话的本地用量记录、可写项目目录，以及用户对指定项目的明确授权。

1. **核对项目。** 在要启用的项目里发送 `tools/start.py desktop` 输出的授权提示。按[设置手册](skills/personal-workflow/references/codex.md)确认桌面项目和唯一根目录。若列表缺项，先打开本机工作区再查，不借用 App Server 的项目 ID。
2. **审核范围。** 核对项目配置差异和命令。PostToolUse 在受支持的工具返回后采样。可选的 PermissionRequest 仅处理匹配真实信号、来源、项目、票据、记录摘要和固定指令的建聊申请。其他操作仍由原审批流程处理。只需要提醒时请直接说“仅提醒，不建聊”，不要发送自动建聊授权。
3. **正常工作。** 在已启用项目的新聊天中直接布置任务。默认达到 80%、仍有待办且能安全暂停时，原 Agent 保存进度并停止相关写入。接手者验票、核实原件后继续。原聊天等候回执并检查实际成果。条件审核下每条任务链最多换一次。
4. **排查或停用。** 创建结果不明时先查已有聊天和回执。停用只撤回本项目新增的处理器和交接指令。保留用户已有设置和未决记录。

**本机验证范围**　Windows 桌面端已用 3% 测试阈值和普通任务跑通一次无人接力。80% 边界在解压包内用模拟事件验证。没有运行中的 Agent、工具事件或有效样本时不保证触发。只看到新聊天或接手成功，无法证明没有人工审批。复测见[桌面验收步骤](tests/personal/desktop.md)。

### 接力停住了怎么办

在目标项目根目录执行下方命令，将脚本路径换为实际位置。只读检查不要求知道完整票据，不采样、不写入，也不会重试建聊。

```sh
python -I -B -S "<仓库目录>/skills/personal-workflow/scripts/handoff.py" pending
```

| 返回结果 | 下一步 |
|---|---|
| `clear` | 没有未接收的票据。仍需确认已接手者和后台作业是否在写入 |
| `reserved` | 按票据前缀核对已有聊天，确认创建结果后再决定能否补绑 |
| `bound` | 已绑定目标，检查接手者的验票结果 |
| `expired=true` 或 `blocked` | 暂停重试，保留现场，核实双方状态。不要删库解锁 |

**团队共用时**，只共享规则、模板、必要的任务状态和可复核的成果。每台机器单独确认路径和信任范围。不要提交 `.pw-handoff/`、本机 Hook 命令、聊天记录、凭据或个人绝对路径。不要覆盖团队已有的 `AGENTS.md` 和项目配置。

## 验证和打包

仓库工具只依赖 Python 3.9+ 标准库。在仓库根目录运行。单元测试使用本地模拟数据，不会新建真实聊天或授予信任。

```sh
python -B -m unittest discover -s tests
python -B tools/package.py personal-workflow
python -B tools/package.py experiment-workflow
```

输出为 `dist/personal-workflow.zip` 和 `dist/experiment-workflow.zip`。打包器只收录清单中的运行文件，核对内容并打印 SHA-256。便携包按需本地生成，仓库不跟踪 `dist/`。

修改工作流时，先给执行者[独立测试任务](tests/personal/requests.md)，复核时再看[判断依据](tests/personal/expected.md)。改动交接机制后，还要区分离线模拟、App Server 自检和桌面实测。真实建聊会使用模型额度，只在获准的模拟项目中运行。
