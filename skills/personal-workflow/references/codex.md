# Codex 桌面端自动交接

用于用户要求监控上下文或自动换聊的本机项目。自动交接只在有明确授权、仍有待办、工具可用且可安全移交时执行。先按[交接与协作](handoff.md)核对任务。支持 Python 3.9+，仅用标准库。

## 运行条件与采样

主 Agent 找到本文件同级上层的 [scripts/handoff.py](../scripts/handoff.py)。以下用 `python -B handoff.py` 代指以可用解释器调用该脚本的绝对路径。若解释器别名不可用，核实本机已有 Python。同一接力固定项目绝对路径 ROOT 和主记录相对路径 DOC（默认 PROJECT.md），不要把路径设为整个主目录。可用时从桌面项目清单核对当前项目 ID 和所属本地目录，ROOT 可以是其中明确授权的子项目。不能唯一确认就不建聊。

- 启动长任务、工作阶段结束、大量读取前及接到提醒后，执行 `python -B handoff.py check`。只检查当前会话，不要传入或改写 CODEX_THREAD_ID。到 75% 左右开始收束长输出、保存阶段成果。默认 80% 考虑换人。用户自定阈值时 check 和 reserve 都给相同的 `--at 整数百分比`。按原始比例比较，不按显示的舍入数字判断。
- [采样器](../scripts/context_meter.py)按当前会话 ID 在本地 Codex sessions 目录定位唯一记录，仅从文件末尾查找最近一次 token_count。按最近请求总量除以模型窗口估算，不使用累计费用、累计 token 或账户额度。它有滞后，可能不同于界面显示。[官方说明](https://learn.chatgpt.com/docs/hooks)指出会话记录格式可能改变。超过 10 分钟、格式不符、压缩后缺新记录或读不到时返回 unavailable。不要猜测、批量搜其他聊天或据此换人。行为退化时仍可先保存状态。
- check 不写状态。无需全局安装。没有运行中的 Agent 就不会自行建聊。普通会话用阶段采样，不用阻塞循环等自己的占用率变化。可选 Hook 只提醒，不授权、不调度。

## 原会话负责调度

1. **先判断。** 没有剩余工作就直接收尾。用户只要求提醒时不得创建聊天。确认用户明确要求在此范围自动新建聊天，确有对应桌面工具，旧工作可安全停止。核对最新用户要求，简短告知测量值、移交对象和下一步。暂停旧执行者相关写入与后台写入，保留必要的监控职责。
2. **保存当前状态。** 更新同一份本地记录，写明负责人已让出、可操作范围、验收、在途事项和禁止动作。只交接核实过的最少信息。用 `python -B handoff.py reserve --root ROOT --checkpoint DOC --at 80` 再采样。默认一条链只换一次。仅在用户明示连续轮换且平台允许时设 `--limit 2` 或 `3`。限制只能递减。子 Agent 不申请换人。
3. **只在 action 为 create_once 时创建一次。** 记录 ticket、source、sha256、remaining。用 Codex 桌面 `create_thread` 的 project / local 目标、已核实的项目 ID 和精简提示词创建独立新聊天。不要 fork 历史、建工作树或用子 Agent 假装新聊天。把接手请求直接作为新聊天首条提示词，包含下方全部要点。只在授权项目内交接。
4. **立即绑定。** 拿到新 threadId 后先执行 `python -B handoff.py bind --root ROOT --ticket T --target 新threadId`，然后才等待。旧会话此后只观察交接和完成验收。即使新聊天第一条消息显示接手，也须复查同一票据。
5. **核实结果。** 用 `wait_threads` 等待对应 threadId，并用 `read_thread` 或返回结果核对接手声明。执行 `python -B handoff.py status --root ROOT --ticket T`。只在 accepted 且来源、目标、票据、摘要均匹配，有接手者独立核验的依据时报告交接成功，给出新聊天入口。仍在运行的工作不宣称已完成。验收以实际成品、回执或测试为准。保留旧聊天，不自动归档或删除。

## 新聊天首条提示词要点

由原 Agent 把下列大写参数换成实际值，补充用户最新要求、限制和相关材料。提示词只传可共享事实。正常路径由工具直接发送，用户无需复制。

> 请用 SKILL_PATH 接手本地项目 ROOT 的 TASK。原执行者已停止写入。只允许 SCOPE。先按交接规则核实 DOC、原始材料、进行中的工作和写入权。交接来源为 SOURCE，票据 T，记录 SHA-256 为 HASH。运行 PYTHON -B SCRIPT accept --root ROOT --ticket T --wait 60。仅当本次返回 accepted、source 与摘要匹配、target 为本会话且资料无冲突时才能写入。简报核验依据和票据，然后实际完成 NEXT 并验证 DONE。若不一致，停写并说明。不得重做状态不明的动作，不擅自扩大授权。本次剩余轮换次数 REMAINING，若为 0 不再创建聊天。

## 异常分支

- monitor、unavailable、limit、duplicate、pending、blocked 都不能触发创建。创建超时或返回不明时先按 ticket 查原有聊天和状态。不能确认就停在待核实，不自动重试。已成功创建但尚未绑定时，仅在核实确切目标后补绑原票据。
- 接收端出现 await_binding、changed、expired、already_accepted 或错误结果时，不自动写入或重放工作。出现变动则重新核对新指令和文件。登记后 30 分钟仍未接手则票据过期，不自动清锁。交接失败时保留已完成成果和回退点。先核实双方均停止写入和所有在途动作，再按用户指示恢复。
- 本地协调记录位于 ROOT 下的 `.pw-handoff/local.sqlite3`，只存会话标识、相对路径、摘要、计数和时间，不存正文。不提交、不打包。不通过删除记录或改路径重置上限。登记能限制遵循协议的 Agent，但无法拦住外部编辑器，写入前仍需复查。
- 缺少 Python、当前线程标识、桌面建聊工具或可写共享目录时，明确缺失环节。输出可直接交接的最小摘要。只有授权允许时才采用其他方式，不能擅自启用全局 Hook 或后台进程。

## 可选事件提醒

`python -B context_hook.py --print-config` 只打印 [Hook 适配器](../scripts/context_hook.py)的配置建议。仅在用户选择启用时，核对可信项目路径、现有配置与 [Codex Hooks](https://learn.chatgpt.com/docs/hooks) 的审核要求，不覆盖已有设置。变更脚本位置后重新核对。未经信任不会运行。

UserPromptSubmit、PostToolUse 对根会话采样，75% 和 80% 分级提醒，同一档 15 分钟内去重。PreCompact 自动压缩前提示，SessionStart 的 compact 事件提示重新核实。它们不阻断压缩、不开新聊天。自定义交接阈值仍由主 Agent 在阶段检查时判断。
