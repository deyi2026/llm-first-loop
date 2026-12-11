---
method_id: handoff-termination-closure-checkpoint-first-children-before-goal-cas-6c4020cb7c94
name: handoff-termination-closure-checkpoint-first-children-before-goal-cas
description: 原属主会话收到『用户批准把自有 Goal/Task/Lane 集群正式交接给目标会话并终止』类指令时，按固定顺序收口：先并行原生只读核对（goal 版本/归属、任务 frontier、协调视图），以『任务仍 pending 且无接续迹象』判分支——已接续则复用并停止，不重复变更；未接续则先 checkpoint 记录交接批准与全部 provenance（目标会话、候选 HEAD、PR/CI、作废审批），再按子对象→根对象变更：任务 cancelled（交接语义非 done）、lane closed CAS（非 merged）、goal blocked（工具不支持 complete 时禁止虚报）；任一回执失败立即停止后续变更；最后只读回读终态与实际版本用于回报。终态语义映射是本方法核心。
aliases: 旧任务交接怎么收口, 移交新会话后旧线关闭顺序, 原属主会话收尾流程, goal 冻结不再派工怎么落账, 对方已接手就别重复变更
status: candidate
source_model: glm/glm-5.3-flash
source_episode_refs: episode:71f9cd02-d7fd-4b43-bcdb-2973cce75204:199:af2f9a8a849c805ab5f5
evidence_refs: learning:learn:85bd03a842f7
created_at: 2026-12-01T14:53:02.944235+08:00
updated_at: 2026-12-01T14:53:02.944235+08:00
---
## Trigger
用户明确批准本会话（原属主）把自有 Goal/Task/Lane 集群正式交接给指定目标会话并终止旧线，指令给出目标会话与各对象当前版本；这是一次性的单向收口，不是继续交付。

## Discriminator
变更前原生只读核对给出分支判别：任务仍 pending、归属仍 self、无目标会话接续迹象 → 本会话执行收口；任一项已变 → 复用既有终态、不再变更。终态由交接语义决定：cancelled/closed/blocked，而非 done/merged/complete；CAS 版本按指令值提交，冲突以回执当前版本为准。

## Short path
- 并行原生只读核对三面：goal（版本/归属）、任务 frontier、协调视图；确认任务仍 pending 且无接续迹象，否则转复用分支并停止
- checkpoint_goal（CAS 指令版本）记录交接批准与全部交接 provenance：目标会话、候选 HEAD、PR/CI、作废审批清单
- task_update 唯一旧任务 → cancelled（交接语义，非 done）
- lane_close（CAS 当前版本）→ closed（非 merged），reason 引用目标会话与候选保全
- update_goal → blocked；当前工具仅支持 complete/blocked 时不得虚报 complete
- 只读回读终态与实际版本，逐项回报后结束；任一步回执失败即停止后续变更

## Stop conditions
- 任何变更类回执非 success → 立即停止后续状态修改，如实报告已落地对象与版本
- 预核对显示目标会话已接续（任务非 pending 或归属已转移）→ 不执行任何变更，复用既有终态
- 指令点名的核对工具不存在 → 改用原生等价只读面并如实说明替代，不虚构回执

## Verification
- 每步仅以真实工具回执推进，不预支成功；有依赖的变更严格串行
- 终态用只读回读核验：goal 终态+实际版本、lane 终态+version、task 终态，与各步回执一致
- 报告中版本号全部来自回执，禁止由 checkpoint 计数或推断拼凑

## Counterexamples
- 预核对显示目标会话已完成接续（任务已非 pending 或归属已转移）→ 判别事实反转，走『复用不重复』分支，本方法不适用
- 用户语义是完成交付收口（done/merged/complete 推进）而非交接终止 → 终态语义相反，套用会把活线错误关闭
- 本会话不是集群 owner（归属非 self）→ 无变更权，应走接管/授权路径而非直接收口
