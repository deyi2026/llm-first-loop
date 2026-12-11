---
method_id: repeat-guard-on-blocking-wait-means-ledger-delta-then-identical-resume-1e3f95050724
name: repeat-guard-on-blocking-wait-means-ledger-delta-then-identical-resume
description: 长阻塞等待（审批 escalation、长后台任务）中，非终态回执重复出现是正确姿势而非探索失败：立即逐字重发同一 wait。repeat_guard（同参调用第 3 次）不是停止或换工具信号，而是『自上次落账后已有新终态事实未持久化』的提示：恰做一次状态账本 delta 写（新 HEAD、exit0、门禁结果、job/request id、下一步），随后原样恢复等待直至终态回执。当下游动作全部依赖待等结果（凭证/门禁按 HEAD 与状态绑定）时，等待期间不插队探索、不重复核实。本集第二次 guard 被忽略，30 分钟测试窗内账本停留在『授权 pending』旧态；把此固化为不变式，可将中断后的多轮重推导压成零。
aliases: 同一调用重复三次的提示该怎么响应, 审批一直 pending 要不要换办法, 后台全量测试跑半小时该干嘛, 等待超时反复出现要不要先记状态, 长等待中断后怎么快速接上
status: candidate
source_model: glm/glm-5.3-flash
source_episode_refs: episode:90c63e89-f509-4036-b59a-5073aa5eb5e5:4876:307b7e3a840f48342d7e
evidence_refs: learning:learn:1de4aee22e02
created_at: 2026-11-27T15:34:59.438518+08:00
updated_at: 2026-11-27T15:34:59.438518+08:00
---
## Trigger
序列化阻塞等待（escalation 审批、受管长后台任务）的非终态回执连续重复（『仍 pending/running，可继续等待』），系统提示同一精确调用已第 3 次成功执行；且上次账本落点后已有≥1 个新完成的阶段事实（rebase exit0、新 HEAD、定向门禁绿、后台 job 已启动）仅存于易失上下文。

## Discriminator
等待回执自身已声明正确续作（『可再次 escalation_wait 继续等待』/『不要在无令牌状态下重试被阻断命令』）→ 重复同参等待本身正确，唯一需修正的是持久化状态的新鲜度：对照上次落账清点此后已终态但未入账的回执；有→恰一次 delta 落账后原样恢复等待；无→直接原样恢复。重复提示不是探索失败信号，不触发换工具、改查询或补做核实。

## Short path
- 收到非终态等待回执且无新信息：立即逐字重发同一 wait（同 request_id/job_id、同 seconds），不做任何其他调用。
- 重复提示触发：不换姿势、不探索、不重复核实；对照上次落账点，清点此后已终态回执（授权已消费、新提交链、ahead/behind 归零、定向门禁绿、job id）。
- 存在未入账终态事实：恰一次状态账本 delta 写——已确立/进行中/下一步各带引用 id（request_id、grant_id、job_id、新 HEAD），并清除已失效的旧 pending 项。
- 原样恢复同一等待，直至终态回执（approved/job_terminal）。
- 终态到达：停止等待循环，消费回执进入下游动作。

## Stop conditions
- 等待回执变为终态（approved / job_terminal / 带结果的 elapsed）→ 立即停止等待，消费回执。
- 回执显式提供替代路径（『或向用户说明后改期』）且 run 预算/租约受限 → 一次落账后转改期，不无限循环。
- 清点发现上次落账后无新终态事实 → 不写账（避免无信息写），直接恢复等待。

## Verification
- 重复提示触发后至多一次账本写；写后其『进行中/下一步』与最新终态回执一致（含 request_id/job_id/新 HEAD，旧『授权 pending』状态已被取代）。
- 相邻两次 timeout wake 之间无非等待类工具调用（提示触发的那一次 delta 写除外）。
- 恢复的 wait 与原调用逐字同参；参数变化只能由回执内容驱动（新 request_id/job_id 或终态到达）。

## Counterexamples
- 重复提示触发于真正的探索重复（同一检索反复 miss、同 source 换参数）→ 应换 query/source（检索卫生类方法处理），不是落账续等。
- 存在与待等事件无依赖、不会被其作废的独立可验证工作（如与被测树无关的文档任务）→ 交错执行优于纯等待；『零工作续等』仅当所有下游动作严格依赖待等结果（凭证/门禁按 HEAD 或会话状态绑定）。
- 等待期收到终态或失败回执（job failed / 请求被拒）→ 循环立即结束并处理失败，不得再发同一等待。
- 无持久化账本设施的场景：落账步骤替换为一次面向用户的简报，核心不变——重复提示=刷新外部状态一次后原样续等。
