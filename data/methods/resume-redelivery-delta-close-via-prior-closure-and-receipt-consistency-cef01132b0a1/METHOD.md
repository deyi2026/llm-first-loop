---
method_id: resume-redelivery-delta-close-via-prior-closure-and-receipt-consistency-cef01132b0a1
name: resume-redelivery-delta-close-via-prior-closure-and-receipt-consistency
description: 人工批准的 resume 按 request_id 重复送达时，若本 lineage 持久化 task_state 已含该请求的完整前次裁决（绑定 verify_ref、lane/台账终态核验、处置结论）且时间相邻，则重投的唯一新未知量是『批准→签发』的授权终态增量。只做一次权威接收动作（按 request_id escalation_wait）取回执，以回执 verify_ref 与前次闭口绑定逐项一致为门；一致则直接沿用前次处置收口（如旧 base 被取代产物不写入台账，事实留存回执审计链），不重做 lineage 再发现、也不重验消费侧台账。边界：无前次闭口走通用绑定-接收法；回执绑定不符、出现可消费令牌或待重放命令时，本方法失效，需全量重裁或转消费闭环收口。
aliases: 审批回执第二次送达怎么处理, 提权续跑上一轮已经收口过的情况, 重复的批准通知能不能沿用上轮结论, resume 再次处理旧审批单要不要重验台账, 重复单据的增量核收
status: candidate
source_model: glm/glm-5.3-flash
source_episode_refs: episode:4d443578-66bf-4154-b0ef-0dd286411702:9043:047ad3bf1ce9526fbdc9
evidence_refs: learning:learn:17f3d20d56e2
created_at: 2026-12-11T21:12:49.320236+08:00
updated_at: 2026-12-11T21:12:49.320236+08:00
---
## Trigger
带 request_id 的人工批准 resume 重复送达，且本 lineage 持久化 task_state 中已存在对该请求的完整前次收口裁决（绑定 verify_ref、lane/台账终态核验、处置结论），resume 文本本身不含新的授权事实。

## Discriminator
两段 knowledge-at-time：(1) 行动前——前次收口文本已记录该请求的绑定与 lane 终态事实（形如『某请求→lane:旧base（被取代，未入台账——正确）』及 lane merged/base/ver 值），足以断定 lineage 再发现与台账重验均为零增量；(2) 取回执后——回执 verify_ref 与前次绑定逐项一致，是沿用前次处置的门；不一致或出现待消费项即失效。

## Short path
- 读 task-state，确认该请求是否有前次收口及其覆盖面：绑定、lane/台账终态、处置结论；未知量=已裁决了什么
- 前次裁决完整且时间相邻 ⇒ 跳过 event_stream/记录检索等 lineage 再发现，把唯一未知量锁定为『批准→签发』的授权终态
- 一次权威接收动作：按 request_id 走 escalation_wait 取终态回执
- 逐项一致性核对：回执 verify_ref 对前次闭口绑定；一致则逐字沿用前次处置（如被取代旧 base 产物不写入台账，事实留存回执审计链）
- record_use 并持久化收口状态后停止；全程不做台账/消费侧重验

## Stop conditions
- 回执已取得且与前次绑定逐项一致、前次处置可直接沿用 ⇒ 收口完成，不再追加核验
- 回执显示存在待消费一次性令牌、待重放命令或 pending 消费态 ⇒ 退出本方法，转消费闭环收口
- 回执 verify_ref 与前次绑定不符，或 lane 此后有再 rebase/merge ⇒ 前次裁决作废，转入全量重裁

## Verification
- 回执 verify_ref 与前次闭口记录的绑定逐项 diff（精确一致，而非近似匹配）
- 回执明确否定 execute_command/host-grant 的措辞逐字留存，作为零令牌/零重放依据，不依赖历史阻断日志里的令牌重放指引推断
- 回看 action trace：task-state 读取与接收动作之间无 lineage 重检索、无台账重验等冗余动作

## Counterexamples
- task-state 中无该请求的前次收口（首次 resume 或状态丢失）：lineage 再发现是必要的，本方法不适用
- 回执绑定与前次闭口不同（改绑新 base）或 lane 其后被 rebase/merge：前次台账事实可能已过期，必须重验消费侧
- 回执显示可消费的一次性令牌或待重放命令：前次处置作废，必须走消费闭环收口路径
- 与前次收口间隔大、代次或 lane 状态已推进（跨代、新合并轮次）：前次事实只能作候选证据，不能直接沿用处置
