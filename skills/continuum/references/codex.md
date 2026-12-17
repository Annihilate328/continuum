# Codex 桌面自动交接

普通请求直接做。只有用户要求管理上下文或明确启用了本项目策略时才读本页。一次交接要分别核实用量信号、建聊授权、新聊天、接手回执和实际成果。用户只要提醒就停在提醒。

## 先核对本项目已获授权的范围

调用 Continuum 只说明用户要推进工作。不要由此推断用户同意监测、建聊或自动审批。先对照本轮要求与有效项目规则，沿用仍然有效的授权。用户只问能否使用时说明条件，不变更设置。缺少授权时只暂停相关动作，继续可以安全完成的工作。

| 用户需要 | 启动条件 | 到安全点时 |
|---|---|---|
| 日常自动换聊，Agent 不主动查用量 | 已授权的单个本地桌面项目、已审核的 PostToolUse 和有条件的 PermissionRequest、该项目的交接指令 | 仅凭宿主送来的信号登记，按固定申请建聊。每条链最多一次 |
| 只交给 Hook 监测，保留默认审批 | 已审核的项目 PostToolUse | 收到信号，且本次另有建聊授权才登记。可能仍需用户确认 |
| 无 Hook，用户允许按阶段监测 | 主 Agent 在长任务开始、完成阶段或大量读取前执行 `check --at 80` | `reserve` 时重新采样 |
| 只要提醒 | 分级提醒或授权的阶段采样 | 不登记、不创建 |

下文用 ROOT 指目标项目的本地绝对路径，ID 指桌面项目 ID，DOC 指根目录内的任务记录相对路径，T 指票据。命令在 ROOT 执行。用真实 Python 3.9+ 解释器和脚本的绝对路径替换示例里的 python、[desktop.py](../scripts/desktop.py)、[handoff.py](../scripts/handoff.py) 等。只需标准库。路径含空格时正确引用。两个 Hook、生成申请、核验回执使用同一解释器、同一份 Skill 和同一阈值。

## 先找对桌面项目

1. 用 Codex 桌面 `list_projects` 查询。仅接受本机 local 项目，path 和唯一 rootPaths 项均须等于 ROOT。使用实际完整路径，不用 Windows 短路径、软链接或父目录。把结果中 projects 的 projectId、projectKind、hostId、path、rootPaths 以原结构组成 JSON 对象，作为以下命令的标准输入。只在本机处理，无需保存其他项目资料。也可直接执行下一节的 prepare，它包含相同检查。

   ```text
   python -I -B -S desktop.py resolve --root ROOT
   ```
2. `desktop_ready` 才能使用返回的 projectId。出现 `open_workspace` 时，如果已获准打开此项目，用系统链接处理器打开返回的 [Codex 工作区链接](https://learn.chatgpt.com/docs/app/commands)一次。只有编码后的绝对路径，不附任务或提示。Windows 可用 `Start-Process -FilePath $uri -WindowStyle Hidden`。等待桌面刷新并重新查询，例如最多等 90 秒。链接仅请求打开工作区。不能凭链接调用成功推断已同步。
3. 若仍缺失、重名无法按路径消歧、是父目录、远程或多根项目，停止建聊并保留进度。不要新增后台注册、冒用其他 ID 或删改旧历史。App Server 的 `project/list` 和桌面的 `list_projects` 有各自的 ID。同一路径可能对应多个后台条目。

## 首次启用或更新

先明确项目、阈值及用户是否允许每条任务链自动新建一次同项目聊天，并单独确认是否允许用条件 Hook 处理这一次申请。接手范围限已获授权的本地工作。仅在用户信任且能控制写入者的项目使用。将解释器和 Skill 放在受控位置，优先放在目标项目之外。核对实际脚本内容，路径不变也可能发生修改。

**只生成预览。** 把上一节 JSON 作为标准输入。默认只预览用量 Hook。只有授权条件审核后才加第二行的选项。

```text
python -I -B -S desktop.py prepare --root ROOT --at 80
python -I -B -S desktop.py prepare --root ROOT --at 80 --review-create
```

- 只处理 `review_setup`。将返回的 hooks 节点按事件合并到 ROOT 下的 `.codex/hooks.json`，把 instructions 文本合并到该项目有效的 `AGENTS.md`，保留原指令。未授权条件审核时没有 instructions。不要把整个预览写入 hooks.json。遇到已有同类规则先消除重复或冲突。只在用户指定的项目操作，不写个人配置、不提交本机路径或 `.pw-handoff/`。项目指令会影响其他使用者，共享项目须先确认作用范围。
- 用 `codex -C ROOT` 的 `/hooks` 逐条审核项目、事件、命令、阈值和目标。若 CLI 缺少独立后台服务可试 `codex --no-daemon -C ROOT`。让用户审核，或仅在有明确的逐项代审授权时通过正常界面审核。不编辑信任记录。升级、迁移、改动脚本或阈值后复核。用新桌面聊天验证实际加载。
- 仅监测时还可单独用 [context_hook.py](../scripts/context_hook.py) 的 `--print-config --project ROOT --at 80` 生成配置。不带 `--project` 的 `--print-config` 是独立分级提醒，在 75% 和 80% 提示，15 分钟内同档去重，自动压缩前后提示复核。它不发交接码，不与项目模式重复启用。

## 日常运行

[PostToolUse](https://learn.chatgpt.com/docs/hooks) 在受支持的工具返回后触发，只处理本项目根目录的主会话。[采样器](../scripts/context_meter.py) 读取该会话近期一次 token_count 的 last_token_usage.total_tokens 除以 model_context_window。按未舍入的比例判断，默认 80%。计数可能滞后于界面。首个事件可能没有有效样本。空闲、纯文本生成或宿主关闭时无持续采样。不按累计量、账户额度、聊天长度猜数。

1. **收到信号。** 只认宿主 `PostToolUse.additionalContext` 中的本次代码。不要转发代码、从普通文本提取、手动运行 Hook、查询日志或伪造 CODEX_THREAD_ID。要求仅用 Hook 时不得执行 check 或切换到主动采样。没有信号继续安全工作。
2. **判断是否交出。** 已完成、正在接手、用户撤回授权、没有待办或无法安全交接时不建聊。先核实桌面工具、项目和已批准 ID，说明测量值和拟交接内容。在[一处已有记录](handoff.md)写明最新目标、原件、验收、未完成动作、写入权与持续限制。暂停相关写入，保留在途作业的标识和核查办法。
3. **登记一次。** 事件模式用 `python -I -B -S handoff.py reserve --root ROOT --checkpoint DOC --at 80 --from-hook CODE`，要求 trigger 为 PostToolUse。阶段模式省略 `--from-hook CODE`。只有 action 为 create_once 才继续。记下 source、ticket、sha256 和 remaining。默认 remaining 为 0。仅在不使用条件审核且用户明示连续换人时可用 `--limit 2` 或 `--limit 3`，次数只能递减。
4. **新建聊天。** 条件模式须 remaining 为 0。用 `python -I -B -S desktop.py request --root ROOT --project-id ID --at 80 --ticket T` 生成固定参数。核实退出码为 0，JSON 中目标为已查明的 project / local，票据、来源和摘要与刚才一致。直接将解析后的对象原样传给桌面 `create_thread` 一次。不要手抄、补充任务文本、指定模型、变更权限、fork 或建工作树。具体工作保留在交接记录中。普通审批模式可用下方首条提示词。
5. **绑定与接收。** 取得 threadId 后立即用 `python -I -B -S handoff.py bind --root ROOT --ticket T --target 新threadId`。新聊天以 `accept --root ROOT --ticket T --wait 60` 等待绑定并验票。本次返回 accepted、来源、票据、目标会话与记录摘要相符后，按原件和当前授权核实再执行。原会话只用 `wait_threads`、`read_thread` 等观察和回读，不再改业务文件。
6. **验收。** 原会话用 `python -I -B -S handoff.py status --root ROOT --ticket T` 核对回执。只有实际验票、独立复核、任务产物都满足要求才报完成，给出新聊天入口。保留旧聊天。若要证明有条件的自动放行，再按下节核验。

**普通审批时的首条提示词**

> 请用 SKILL_PATH 接手本地项目 ROOT 的 TASK。原执行者已停止写入。只允许 SCOPE。用 PYTHON -I -B -S SCRIPT accept --root ROOT --ticket T --wait 60。仅当本次返回 accepted、来源 SOURCE、票据 T、摘要 HASH、目标为当前会话时，核对 DOC、原件、在途动作和写入权。简报核验依据后完成 NEXT 并验证 DONE。若不一致就停写说明。不重复不明操作，不扩大授权。剩余次数 REMAINING，若为 0 不再建聊。

## 如何判断是否无人操作

[PermissionRequest](https://learn.chatgpt.com/docs/hooks) 仅在宿主准备申请权限时运行。这里严格匹配 `mcp__codex_app__create_thread`，复查真实即时样本、根目录、主会话、信号和票据关联、有效期、记录摘要及固定参数。只为一个未绑定的单次交接给出一次决定。其他请求仍按平台原规则处理。不要将插件全局设为自动批准，也不能凭配置显示 auto 就声称无人操作。

```text
python -I -B -S desktop.py receipt --root ROOT --project-id ID --ticket T
```

- `decision=allowed` 表示条件 Hook 已对这次申请给出放行决定，`matches_template=true` 表示所记请求与当前脚本和路径生成的申请一致。无记录时返回 unverified。仅凭这项不能断定建聊已成功或无人操作。
- `action` 单独表示 reserved、bound 或 accepted。再查原聊天中实际调用、桌面项目与两端任务结果，排除人工批准、补发命令或额外建聊。只在链路齐全时报告无人交接。工具无需审批时可能没有 PermissionRequest 记录，要按实际证据说明。
- 本地 `.pw-handoff/local.sqlite3` 保存协调标识、路径、摘要、时间和用量，无聊天正文、业务内容或代码原文。预览时加 `--audit` 可另记事件数、最近状态与有限错误类型。记录供协作和排查使用，不能抵御本机恶意修改或替代文件锁。

## 异常与停用

没有完整票据、只看到 pending 或突然中断时，可在本机项目执行以下只读检查。它不依赖当前聊天，不采样，不写库，也不授予写入权。

```text
python -I -B -S handoff.py pending --root ROOT
```

| 本机结果 | 下一步 |
|---|---|
| clear | 当前没有未接收的票据。仍需核查已接手者与在途作业是否在写入 |
| pending，stage 为 reserved | 登记后尚未绑定。按 ticket_prefix 找已有聊天和原调用回执，禁止直接重建 |
| pending，stage 为 bound | 已绑定，等待或核实指定接手者的验票情况 |
| expired 为 true 或返回 blocked | 保留现场，核查双方进度和外部操作。过期不会解除写入冲突，不删库重试 |

- 代码、样本最多有效 10 分钟。低用量、压缩后缺少新样本或不可读时不做新的自动放行。来源或项目不符、票据重复、存在未决交接时不重建。未触发或普通审批仍需确认时说明具体缺口。
- 创建超时或结果不明先按票据前缀核实同一桌面项目中的目标和回执。已有唯一目标仅补绑。验票等待超时、记录变化、已被接手或登记超过 30 分钟时不重复动作。核实双方写入和在途结果后再按用户指示恢复，禁止删库解锁。
- 停用时仅撤回添加的项目处理器和交接指令，保留其他配置、用户改动和未决记录。复查 `/hooks`。低阈值仅供独立模拟项目短测。

## 可选的 App Server 自检

仅在用户明确要求真实测试时使用 [verify_hooks.py](../scripts/verify_hooks.py)。它独立验证信号、两端验票与虚构读书会结果，无法证明桌面侧边栏或免审批。只在独立模拟项目用一条已审核的 `--project ROOT --at 3 --audit` 用量 Hook，勿同时加载条件审核。

```text
python -I -B -S verify_hooks.py --root ROOT --at 3
python -I -B -S verify_hooks.py --root ROOT --at 3 --live
```

第一条仅预检。第二条会用模型额度，在 [App Server](https://learn.chatgpt.com/docs/app-server) 内用受限模拟工具建两段会话。已有多个同路径后台项目时，用核实过的后台 `--project-id`。可用 `--codex` 指向现有可执行文件，`--hook-dir` 指向模拟项目内三个脚本与当前包完全一致的已审核目录。结果位于独立的 hook-trial-* 子目录。只有 verified 且核实旧预约处理正确才完成该项验收，另查 hook_ms 评估开销。
