# 本地协调协议

[分发与裁决](dispatch.md)需要跨轮回收时才使用 [dispatch.py](../scripts/dispatch.py)。工具只登记状态、验证转换和传递本机反馈。宿主调用、权限审核、原件核实与停写仍由各方执行。只在受信任的共享项目和普通文件上使用。身份与摘要用于防止误操作，无法隔离能改环境或文件的进程。

## 读写约定

- 在项目根目录用 Python 3.9+、`-I -B -S` 和脚本绝对路径，位置参数为已有 UTF-8 Markdown 任务记录相对路径。首次登记前核实写入权。由宿主提供有效 `CODEX_THREAD_ID`，不得代填。缺少相应能力时使用原有记录与获准的通信渠道。
- 只传路径可读完整记录中的 `board` 和文件 `sha256`。分工区初始为空。先用 `--brief` 看主控、冻结、在途、待收、待决、失联和就绪编号。`--job` 加编号查详情。主控换聊先核对目标、待办和冻结摘要。
- 只有当前主控可用 `--expect` 加刚核实的摘要更新任务。接收者首笔更新只能接管已指定的记录。每次从标准输入传一个 UTF-8 JSON 对象，`op` 指定操作。除资源设置、主控核验与移交外，均需任务 `id`。文字字段为非空单行。返回新摘要后再做下一步。
- 只有本轮写入成功且得到 `dispatch_once`，才可按范围调用一次。冲突、回执丢失、超时或状态不明时回读原记录与宿主，禁止重发。分工区仅保存必要依据和原件入口，正文引用编号。

## 资源和派发

使用 [App Server](app-server.md) 时，通过适配器发起 `channel=server` 的 `launch`、`reconnect` 和 `wake`。该通道从宿主核对身份、回执和实际用量，不手动 `bind`、`ack`、`observe` 或 `--post`。`wakeable` 只表示状态允许核查续办，`waking` 表示须先核实上次操作。其他通道按下表执行。

| 操作 | 字段与条件 |
|---|---|
| `configure` | 可选。主控规则 `lead`、分工通用规则 `policy`、依据 `proof`。有主控选择时传 `candidates`。当前无全局等待且无活动派发时设置 |
| `check_lead` | 主控回读 `model`、`effort`、`proof`。需要重新选择时同时传 `candidates`。`check_lead` 状态为真时仅处理核实、收件、停写或恢复所需事项 |
| `plan` | `goal`、`inputs`、`check`、`limits` 指定目标、可读范围与输入版本、验收和边界。`needs` 是已登记的前置编号数组，`writes` 是独占写入的项目相对路径数组，只读为空数组。`limit` 为本项派发次数正整数上限。可选 `parent` 指定直属上级，`delegations` 为整条下属分支可使用的正整数派发额度，`policy` 约束本项及下级 |
| `launch` | `channel` 取 `native`、`desktop` 或 `self`。按需提供 `candidates`。桌面每次附 `authority`。下级须有 `manager_token` 指向上级当前轮次，`grant` 记录转派许可及已让出范围的证据。再次派发须加 `reason` 与 `route`。仅续办同一执行者时用 `route=continue`，更换执行者用 `route=new`。主控从其他执行者接回已停止的工作须同时指定 `channel=self` 和 `route=new`。返回 `token` 即本轮次 |
| `bind`、`ack` | 新执行者用 `token`、`worker` 绑定实际宿主标识。续派和主控自行接回已绑定。收件后以相同字段加 `proof` 登记 `ack`。若收到首份回报可直接登记结果 |
| `observe` | 按 `token`、`worker` 登记回读的 `model`、`effort`、`proof`。偏离请求时保留差异，活动分支请求停写，核实后另行处理 |

按[模型与工具选择](planning.md#选择模型与工具)准备候选。规则为可含 `models`、`efforts`、`tools` 允许清单和有序模型偏好 `prefer` 的对象，各值均为不重复的字符串数组。省略某清单表示该层未追加限制。硬限制取交集，偏好由本项向上再到通用规则。用户最新有效要求优先。规则或范围已失效时先暂停复核。

`candidates` 为按适用性排序的实际可用组合，每项含 `model`、`effort`、`tools` 数组和 `basis` 依据。先按硬限制筛选，再按偏好和顺序确定选择。有硬限制时必须提供候选。工具只筛选声明的组合，不能更改宿主、确认价格或约束真实工具调用。主控请求见 `selection`，派发请求见 `requested`。硬性模型或推理要求须另有实际回读。主控换聊后重新核实，执行者偏离请求不得直接验收。

## 反馈与暂停

| 操作 | 字段与条件 |
|---|---|
| `issue`、`submit`、`stopped` | 均需 `token`、`worker`、`proof`、停写依据或在途标识 `stopped` 和布尔值 `confirmed`。问题附 `problem`、`tried`、`proposal`。未确认停写时只报 `issue` 并置 `confirmed` 为假。确认后置为真。问题转待裁决，交付附 `result` 转待验收，有裁决时还要 `reply_to`。补报停写时有未决问题转待裁决，否则转已暂停 |
| `pause`、`lost` | 加 `reason` 请求停写或登记失联，覆盖活动下级。须另行联系并查证。失联与未确认停写仍占用原范围，不得另派 |
| `unsent` | 仅确认调用未发出时以 `token`、`proof` 和 `confirmed=true` 转已暂停 |
| `decide`、`resume`、`rework` | 分别处理待裁决、已暂停和待验收。用 `reason` 和 `proof` 记录决定后回到待派发，另核对再执行 |
| `ask`、`answer` | `ask` 用 `question` 和 `scope`，范围为 `local` 或 `all`。关联返回的 `question_id`。`answer` 需原 `question_id`、实际答复 `answer`、依据 `source`、处理方式 `outcome`。`return` 恢复原处理流程，`cancel` 仅在整支已停且无下级待答问题时结束该分支。全局等待解除后仍须收齐停写证据 |
| `accept`、`cancel` | 以 `reason` 和 `proof` 登记独立验收或终止依据。待验收才可接受，仍在执行不能终止。先处置下级，再收回上级。只有验收通过满足依赖 |

## 可跨会话回传的执行者

双方确认共享目录、反馈写入许可、真实身份、查询时机和等待期限。`link` 在收件后用 `id`、`token`、`worker`、`thread` 和 `proof` 将本轮绑定到核实过的宿主会话。原生句柄和会话标识须分别核实。无可靠身份或无法持续回读时，先收回工作再移交。

原生任务需要核对同一执行者跨主控的实际回传时，在 `link` 加布尔值 `feedback_only=true`。本轮交付、问题和停写确认只能由绑定线程投递。主控遇到失联可登记暂停或失联并保留占用范围，待核实后按原约定恢复通信或报告阻塞。主控用 `collect` 收录。省略或设为假时保留原有代登方式。其他通道不传此字段。

1. 执行者用 `--worker` 加编号查看 `owner`、`epoch`、`id`、`token`、`seq`、`paused`、`stopping`、`waiting`、`reserved` 和 `guidance`。写入前确认身份、轮次、暂停及已让出的范围。停写请求优先。若有 `pending`，按摘要核实已投递的原消息，先等收录。冻结时只回传已有证据或问题。启用 `feedback_only` 后，`paused` 期间只可投递 `issue` 或 `stopped`，与停写请求交错的在途问题或结果收录后仍须确认停写。
2. 用 `--post` 从标准输入回传 `op`、当前 `epoch`、`id`、`token`、`seq` 和对应内容。`query` 附 `problem`、`tried`、`proposal`、`proof`，保留本轮等候裁决。`issue`、`submit`、`stopped` 按上表，省去 `worker`。宿主提供实际身份。有裁决的交付须将 `reply_to` 设为当前 `guidance.reply_id`。
3. 主控按 `inbox` 所列编号与摘要，以 `collect` 加 `id` 和 `digest` 收录后再裁决。按 `questions` 查 `query`，权限内用 `guide` 加 `id`、`question_id`、`reason`、`proof` 回复。需人工决定走 `ask`。停写请求与问题交错时仍收录原问题，保留停写要求，继续查收停写回执。
4. 接管后按层核实 `recheck`。有旧裁决时，用旧 `reply_id` 作为 `question_id` 重新裁决。没有旧裁决且确认原授权、版本、身份及回传通道仍适用时，以 `reconnect` 加 `id`、`token`、`worker`、`proof` 确认继续。均不触发新派发。旧代已排队的结果仅供验收。
回读时若主控在任务快照与收件查询之间完成收录，工具会重新读取快照。连续变化时停止本次读取，核实当前序号后再继续。

5. 执行者在约定节点回读并核实新主控、代次和裁决。收件不唤醒会话。每轮同一时间限一条待收回传。未确认时保留原序号及证据，在约定期限内等待或核查，不重复提交。主控失联或时间耗尽时保全成果，按已约定的停止与备用联络方式处理。

启用 `feedback_only` 后，每次成功收录在 `run.receipts` 追加操作 `op`、序号 `seq`、投递代次 `epoch`、消息摘要 `digest` 和会话 `thread`。换主前可收录执行者的 `query`，留给接收方 `guide`。执行者核对新决定后再交付或提出下一个问题。已有裁决时，后续每条 `query` 和 `submit` 都用 `reply_to` 回应当前 `guidance.reply_id`。核实跨主控续办时，比对冻结前后的句柄、线程、轮次和派发次数，核对新决定、同代回执与原件。旧代投递在接管后收录仍属旧代。共享记录续办不能证明宿主已改挂原生子 Agent。

[反馈工具](../scripts/feedback.py)按需创建项目本机 `.pw-handoff/feedback.sqlite3`，协调投递与可能冲突的主控更新。每条内部事件上限 8 KiB。收录后按轮次和序号清除临时内容。中断后先看任务记录的收件序号，不按残留消息重做。目录不得对外发布。任务完成、无其他任务占用且无在途消息后，按本机清理权限处置。

## 主控移交与恢复

- `freeze` 前收拢分工，无法继续回传的在途工作逐项请求停写。交出方最后用 `proof` 与 `target` 冻结，目标为接收会话 ID 或 `ticket`。活跃执行者不能兼任接收者。冻结后原主控仅观察。
- `take` 用 `proof` 接管并递增 `epoch`。票据模式先按[桌面协议](codex.md)验票，再附 `ticket` 原票据，核对冻结摘要。先收未决反馈，再查旧裁决、失联与已让出范围。
- `thaw` 仅在确认移交未生效、各方停写且获明确授权时，由原主控以 `authority` 和 `proof` 撤回冻结。有未决票据须先按原协议处理。
- 文件上限 1 MiB，单次输入上限 64 KiB。避免链接和并行编辑。摘要变化、残留 `.dispatching` 或中断时先查原文件、暂存文件与写入进程，禁止自动覆盖或清锁。按[项目记忆](memory.md)保留生效约束与证据，结题后归档。
