# Codex 桌面端自动交接

只在用户要求监测或换聊时用。自动换聊需要本次任务的明确授权、待办、可恢复的安全点和同一项目的桌面工具。用户只要求提醒时到提醒为止。参照[交接与协作](handoff.md)核对写入权与在途操作。

## 先选一种触发方式

用本机 Python 3.9+，只需标准库。下文用 `python -B handoff.py` 代指用可用解释器调用 [handoff.py](../scripts/handoff.py) 的绝对路径。ROOT 是本地项目绝对路径，DOC 是现有主记录的相对路径，默认 PROJECT.md。核实桌面项目 ID、路径与本机环境，不能唯一确认就不建聊。

| 场景 | 谁采样 | 到安全点如何登记 |
|---|---|---|
| 要求不用 Agent 主动检查 | 已经审核的项目 PostToolUse Hook | 仅凭宿主送达的本次信号，执行 `reserve --from-hook CODE` |
| 按阶段监测，或用户允许在无 Hook 时按阶段监测 | 主 Agent 在开始长任务、完成阶段、大量读取前执行 `check --at 80` | `reserve --at 80` 会重新采样 |
| 只要提醒 | 可选分级提醒或阶段采样 | 不登记、不建聊 |

两种采样都用[当前会话的本地记录](../scripts/context_meter.py)。取最近一次 token_count 中的 last_token_usage.total_tokens 除以 model_context_window，不使用累计量或账户额度，不按显示的舍入值判断。默认 80%，指定其他阈值时所有命令保持一致。最近一次请求可能滞后，数值可能与界面不同。超过 10 分钟、压缩后缺新数据、读不到或记录格式改变时保留进度，不能猜测用量或读取其他会话。不要设置或伪造 CODEX_THREAD_ID。

## 项目 Hook 只需配置一次

1. 在目标项目根目录运行下面的命令。把 SCRIPT 和 ROOT 换为真实的绝对路径，SCRIPT 指 [context_hook.py](../scripts/context_hook.py)。它只打印配置。使用受控的脚本目录，检查同目录的三个脚本及解释器。路径中有 Shell 特殊字符时选用简单路径。排障或验收可在最后加 `--audit`。

   ```text
   python -I -B -S SCRIPT --print-config --project ROOT --at 80
   ```
2. 仅在用户同意启用的项目，把输出合并进 ROOT 下的 `.codex/hooks.json`。保留原有定义，检查其他层和 config.toml，避免同一命令注册两次。不写全局设置，不把本机路径提交进仓库。将 `.pw-handoff/` 排除在版本管理和打包外。
3. 让用户审核目录与具体命令。可在本机以 `codex -C ROOT` 进入，输入 `/hooks` 复核来源和 PostToolUse 定义。项目未受信任时配置可能完全不可见。更换路径、参数或脚本内容后重新核对。不得替用户授信、编辑信任记录或绕过审核。见 [Codex Hooks](https://learn.chatgpt.com/docs/hooks)。
4. 从该目录启动本机桌面任务。项目模式严格匹配根目录，跳过子 Agent。每次受支持的工具返回后，Hook 同步运行一次，读取当前会话样本。首个事件可能还没有用量。达到阈值会显示提醒，并通过 `hookSpecificOutput.additionalContext` 把一次性代码送给运行中的 Agent。普通工具输出、文件、用户转贴的代码都不能代替宿主事件。Hook 不调用建聊工具。空闲、纯文本生成、宿主退出或事件缺失期间不保证触发。
5. 如果用户要求仅用 Hook，不运行 `check`、不手动调用 Hook、不轮询用量、不自行查找或生成代码。未收到事件可继续安全工作并保存进度。需要换人但没有信号时说明缺口。验收环境下不得用主动采样补做后声称通过。

不带 `--project` 的 `--print-config` 是另一种可选的分级提醒。UserPromptSubmit 和 PostToolUse 在 75% 和 80% 提醒，15 分钟内同档去重。PreCompact 和 SessionStart 在自动压缩前、压缩恢复后提示复核。该配置不发交接码，不与项目模式重复安装。

## 需要验证本机能否自动接力时

仅在用户明确要求真实测试时使用[自检脚本](../scripts/verify_hooks.py)。准备独立的本地模拟项目，单一根目录，只有本 Skill 的一条已审核 Hook。仅在该项目用 `--project ROOT --at 3 --audit` 生成测试配置。确认脚本和解释器的绝对路径。不要为了测试改变真实项目的阈值。

```text
python -I -B -S VERIFY --root ROOT --at 3
python -I -B -S VERIFY --root ROOT --at 3 --live
```

VERIFY 是自检脚本绝对路径。第一条只做预检，核对项目与审核状态。第二条会用模型额度，通过本机 [Codex App Server](https://learn.chatgpt.com/docs/app-server) 启动原会话，收到真实信号并成功登记后才新开一个接手会话。它为模拟任务提供受限的读写和交接工具，不给普通项目常驻安装工具。需要 CLI 支持项目、动态工具和 Hook 事件。命令找不到 Codex 时用 `--codex` 指定已安装的可执行文件。CLI 提示缺少独立后台服务时可用 `codex --no-daemon -C ROOT` 进入审核。

自检按根目录匹配唯一项目，不会注册新项目。若有多个匹配，可用 `--project-id` 指明。检查另一份解压包时，`--hook-dir` 可指向模拟项目内已审核、三个脚本完全相同的 scripts 目录。自检只用虚构的读书会报名表，在 ROOT 的独立 `hook-trial-*` 子目录留交接说明和结果。

仅 `verified` 表示两端正常结束、信号和票据匹配、完成并回读。核对结果是否先查旧预约。用 `hook_ms` 评估同步等待开销，工具调用密集的项目先测再决定是否启用。没有信号、只创建聊天、出现中断时按实际阶段报告。桌面侧边栏与 App Server 可能不同步，自检通过不能代替对具体桌面项目的建聊能力验证。测试结束停用低阈值配置，不把模拟文件或数据库加入版本管理。

## 原会话负责调度

1. **核对并交出。** 没有剩余工作就直接收尾。确认最新要求、授权、项目和工具。通知用户测量值、接手内容和下一步。暂停相关写入和后台写入。只更新一处记录，写明负责人已让出、可操作范围、验收、在途事项和禁止动作。不能安全停止就先保全进度，不强制换人。
2. **在 ROOT 登记。** 将命令中的大写参数换成真实值。事件模式执行 `python -B handoff.py reserve --root ROOT --checkpoint DOC --at 80 --from-hook CODE`。阶段模式省略最后两个参数。仅当用户明示连续轮换且平台支持时增加 `--limit 2` 或 `--limit 3`，否则一条链只换一次，余量只能递减。子 Agent 不申请换人。
3. **仅在 action 为 create_once 时建一次。** 事件模式还须返回 `trigger=PostToolUse`。记录 ticket、source、sha256、remaining。用 Codex 桌面 `create_thread` 的 project / local 目标和已核实的项目 ID，把必要信息直接作为新聊天首条提示词发送。不要 fork 历史、建工作树或用子 Agent 模拟新聊天。不传交接码。
4. **先绑定再等待。** 拿到 threadId 后立即运行 `python -B handoff.py bind --root ROOT --ticket T --target 新threadId`。旧会话此后只观察接手和验收。用 `wait_threads` 等待该 threadId，核对返回结果或 `read_thread` 的接手声明。
5. **回读。** 执行 `python -B handoff.py status --root ROOT --ticket T`。只有 accepted 且来源、目标、票据、摘要匹配，有接手者独立核验的依据，才报告交接成功并给出新聊天入口。另验收实际成品或测试结果，不把接手当作完工。保留旧聊天，不自动归档或删除。

## 新聊天首条提示词

由原 Agent 填好以下参数并直接发送，补充最新要求、限制和相关材料。不要复制原对话。

> 请用 SKILL_PATH 接手本地项目 ROOT 的 TASK。原执行者已停止写入。只允许 SCOPE。先核对 DOC、原始材料、进行中的工作和写入权。交接来源为 SOURCE，票据 T，记录 SHA-256 为 HASH。运行 PYTHON -B SCRIPT accept --root ROOT --ticket T --wait 60。仅当本次返回 accepted、source 与摘要匹配、target 为本会话且资料无冲突时才能写入。简报依据和票据，然后实际完成 NEXT 并验证 DONE。若不一致，停写并说明。不得重做状态不明的动作，不扩大授权。触发方式为 MODE，剩余轮换次数 REMAINING，若为 0 不再创建聊天。

## 异常与退出

- 信号只在本项目、来源会话及指定阈值有效。样本和信号最多有效 10 分钟，新的低用量或不可用事件撤销未登记信号。重复、过期、无匹配、不可用、达到上限或有未决交接时均不创建。不要改阈值、补发旧码或清锁重试。
- 创建超时或返回不明时先按 ticket 查原有聊天和状态。已确认创建但未绑定时仅补绑确切目标。出现 await_binding、changed、expired、already_accepted 或错误结果时不重放工作。登记后 30 分钟未接手则过期。核实双方均停止写入和所有在途动作后再按用户指示恢复。
- `.pw-handoff/local.sqlite3` 只记录本地协调所需标识、摘要、用量、时间和计数，不存聊天、工具正文或交接码原文。可选 `--audit` 为每个会话保留事件数和最近状态，便于区分未加载、无样本、未达阈值和已发信号。协作记录无法阻止外部编辑，也不能作为对抗恶意本机修改的凭证。
- 缺少运行条件时指出具体缺口，交付可恢复的最小摘要。不擅自启用全局 Hook 或后台进程。停用时仅在已授权的项目中移除自己添加的处理器，保留其他 Hook 和未完结的交接记录。
