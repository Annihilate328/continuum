# 任务分发与裁决

## 接入配套程序

Windows 从可信安装绝对路径用 `python -I -B -X utf8 <Skill目录>/scripts/workflow.py connect <项目绝对路径>`。不在目标项目寻找程序。普通核对只读。核实同源程序、项目、暂停状态和本对话已有任务。用最新回执，重入或状态变化才重查。不可用、禁止登记时继续原生协作并说明缺口。

复杂工作允许登记时，加 `--request-id` 和本次唯一 UUID。标准输入 UTF-8 JSON，含 goal、reason、required。profile 可省。仅有原始来源 UUID 时传 origin。有相同任务类型、风险、输入规模、模型条件、工具权限、验收和预算的对照才传可复核的同一 condition 标识。重试沿用原请求号，先核实原执行是否发生。1.4 程序依其手册登记支持字段。已有文件协作先核实交付、停写和原件，保留原环境与回执，不重新发起文件子回合。

## 自动采集原生协作

明确调用本 Skill 推进 Windows 项目时主控在派发前给 connect 加 `--skill`，可与登记合并。仅问答、只读、禁止采集、限定 Hook 或子 Agent 不加。核对 native.active，需要展示时用 native.url。服务按需启动，同一主控复用，手动停止跨重启保留。仅跟随本项目当前主控和启用后新建的下级。查看实况无需手工登记。交接成功后才关联下一主控。

阶段变化、回收和交付时按回执核对 native.context，必要时用 `python -I -B -X utf8 <program同目录>/native_watch.py status --project <项目绝对路径>`。normal 静默，checkpoint 补足进度，prepare 提醒交接或收尾，switch 或 urgent 按实测窗口和理由建议换主，urgent 先保存并暂缓新增大任务。固定设置按 warn、critical。同阶段不重复提醒，缺测不推算。停止用 stop，仅用户要求恢复才用 start。仅提醒不启用交接、Hook 或审批。

## 确定分工

1. 优先少往返。小改由主控连续做，必要时只派末次检查。复杂工作才拆分。已知的实施、自检、修正和复测一次交付。按依赖并行，等真实回传，不轮询。风险、冲突、预算或范围变化回主控。
2. required 只列必需职责，内置角色或含 role、kind（work 或 check）的对象。单人传空数组并说明理由。有分工必含独立检查。八种 profile 仅供参考。不得拆单规避验收。
3. 独立上下文只给所需输入与版本、权限、写入范围、禁止事项、验收条件、证据位置、停写条件和额度。隔离文件、别名与非文件资源。写入只给直属执行者，交回前不占用。保留原件摘要和恢复依据。
4. 续办先核对任务、职责、权限、写入范围、版本、依赖和空闲状态。沿用有效信息，只发差异和新证据。上下文过长、状态失效、重复失败或需独立判断时换人。每次调用、续办和重派各占对应额度，共享上限只扣一次。默认禁止转派，获准先登记。跨会话用[本地协调协议](coordination.md)。

## 原生分工回执

主控用 connect 返回的 program 绝对路径执行 `python -I -B -X utf8 <program> --record --project <项目绝对路径> --task <任务编号>`。一次一个 UTF-8 JSON 对象。start、finish 常规用 `--brief`。简报的 version、status 属于本轮分工，task_version 属于任务。接手或有疑点核完整回执。编号每轮唯一，实际工具与登记分开核验。

- **先选再派。** 1.5 新派前传 action=agent.plan、assignment_id 和 capabilities。按本轮宿主工具核实 models（模型标识映射至可用推理强度数组）、parent（主控模型或 null）、allow_model、allow_effort。未知能力传空映射或 false。模型和 reasoning_effort 分开，用户本轮明确要求放 override，智能判断放 choice，仅传相应字段。项目优先于全局。偏好不授予权限，不能改变在用主控。默认 fork_turns 为 none。完整继承 all 不覆盖模型和推理。复用传 reuse 为同任务已交回分工编号。有限额时同时传 remaining（调用前可用回合）及 reserve（本轮之后必要的修复、复测与验收）。ready 为假不能派发，说明 reason，禁止静默替代。
- **实派。** 按返回 dispatch.spawn 原样给 spawn_agent 加任务名与指令。复用前由主控按 dispatch.thread 核对身份、原授权、角色和写入范围，有变化不得续派。全部相符才用 followup_task，运行中补充用 send_message。每轮只派一次，同一任务同一主控下统一用路径或 UUID 登记。wait_agent 接收变更，list_agents 仅当前执行树可见。确认未派出才传 agent.failed、assignment_id、reason。回执丢失时查原标识，不能据超时重发。
- **收件。** 收到真实标识即传 action=agent.start、assignment_id、thread_id（真实 UUID 或路径）、role、title、实际 fork_turns（none、all 或 reuse）。有请求覆盖才传 model、reasoning，对应 spawn 的 model、reasoning_effort。定制角色首次声明 kind。可附 write_paths。parent 只用于真实下级，depends 只列已接受且实际使用的前置分工，retry_of 关联原退回。范围扩大先用 task.extend、expected_version、required、reason 补足职责。
- **裁决。** 按真实来源从下到上回收。主控核原件后传 action=agent.finish、assignment_id、thread_id、expected_version（start 回执）、status（accepted 或 rejected）、basis（实检摘要或版本）、report（下级依据）、evidence（主控复核）。失败核对副作用、预期、实况和触发条件，只有新增依据才返工。按纠错偏好 after、pause、minutes 和用户上限判断独立诊断、改变方法或暂停，保留最佳可用稿和未完事项。
- **结案。** 收回全部制作、研究和诊断，固定候选，独立检查只接收要求、原件和待验版本。改动后复验。核对 team.missing、pending、awaiting、unresolved 和 basis，用 task.transition、expected_version、status、evidence 和同一 basis 结案。受阻用 paused 说明恢复条件。登记时间、回合结束、对话归档都不能代替验收。
- **合并登记。** R4 同源程序中，主控已核准下一步时可在 accepted 的 agent.finish 内附 then，一次提交完整 agent.plan 或同 basis 的 completed 指令。检查 dispatch.ready 再实际派发，结案读 completed 返回的任务版本。两项同成同退，决策受限也会留记录。失败先查原编号，必要时单独登记收件，勿重派。
- **核量与回收。** 仅获准读取新任务树计量时，在明确归属的实测项目对同源 native_usage.py 执行 `--project <项目绝对路径> --task <任务编号>`。只核对宿主元数据，主控回合结束后再核全。窗口、偏好和请求不能冒充消费或实报。手动或延迟归档须在交付后经明确确认，在运行监控的 Agent 协作内核对整棵子树及回读。不能确认时原样保留。不删除、不代为释放资源。

## 主控更换

依[桌面协议](codex.md)分别核实监测、建聊、续发和审批。交接前保存实际权限、回合、待办和真实联络方式。原生执行树不复制、不改挂。需跨进程只读续办时另核[App Server](app-server.md)授权。接任者先核实控制能力，同名句柄不足以证明可联系。
