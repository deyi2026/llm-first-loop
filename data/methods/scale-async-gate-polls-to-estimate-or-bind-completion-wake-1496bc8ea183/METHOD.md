---
method_id: scale-async-gate-polls-to-estimate-or-bind-completion-wake-1496bc8ea183
name: scale-async-gate-polls-to-estimate-or-bind-completion-wake
description: 轮询异步审查/子代理闸门的真实终态时，用 start 回执自带的观测元数据定观察策略：提取 estimated_seconds/deadline 与完成唤醒绑定选项，把 wait 设到接近预估剩余时长或直接绑定完成唤醒，而不是固定短间隔原样重发同参调用；pending 回执唯一增量是倒计时时即为无信息重复。repeat_guard 触发后先把已核事实写入状态账本，再换观察动作，不盲目续发。约束：任务书逐字规定的轮询参数优先；无预估时长且无唤醒选项时不缩放；终态资格以 status 回执为准，wake_reason 不算资格。
aliases: 审查子代理迟迟不出结果怎么等, 别对同一个查询连发三次, 按预估耗时一次等到位, 完成就叫我别干等, 被重复提醒后先记账再换路子, 等异步审查终态
status: candidate
source_model: deepseek/deepseek-v4-flash
source_episode_refs: episode:56e66e01-0405-49b8-81d0-6667601bb244:0:7d30aca10faf192be8b7
evidence_refs: learning:learn:43877a239997
created_at: 2026-11-29T17:59:14.635132+08:00
updated_at: 2026-11-29T17:59:14.635132+08:00
---
## Trigger
已按合同启动异步审查/子代理闸门（start 已 accepted、child 已具名）后查询真实终态：此前一次或多次同参短等待轮询只返回 pending＋倒计时，正准备原样重发同一调用；而 start 回执已披露预估时长与完成唤醒绑定选项。

## Discriminator
当时已见的三个事实：(1) start 回执 waiting_protocol 明示『完成唤醒可绑定 review_terminal』且『pending 才继续查询、不连续只等墙钟』；(2) review_budget 给出 estimated_seconds≈192.6/deadline≈385.3，故 30s 粒度可预测出多次同参重复；(3) 各 pending 回执唯一增量是 remaining_seconds 倒计时，无资格信息。三者齐备即应换观察策略而非重复同一调用。

## Short path
- start 成功后先读回执的 waiting_protocol 与 budget：提取 estimated_seconds、deadline、唤醒绑定选项
- 据此一次设定观察策略：绑定完成唤醒，或把 status 的 wait_seconds 取到接近预估剩余时长，而非固定 30s 短轮询
- 若中途 repeat_guard 触发：先把已核事实＋未决＋下一步写入状态账本，再换观察动作，不原样重发同参调用
- 唤醒或长等待返回后，按合同仍用一次 status 核验 qualification 与 artifact_reviewed（wake_reason 不算资格）
- 终态后只读一次该 child 的结果补 P0/P1/P2，如实报告即停；HOLD/REVISE 原样上报不重试

## Stop conditions
- status 回执 qualification 为 PASS/HOLD/REVISE 且 artifact_reviewed=true：停止轮询，进入报告
- 任务书逐字规定轮询参数（如固定 wait_seconds=30）：不缩放等待，只在 guard 触发时走记账换路分支
- start 回执无预估时长且无唤醒绑定选项：保留短间隔轮询，本卡缩放分支不适用
- guard 两次触发且无合法换策略空间：如实报告当前 pending 状态与剩余预算，不继续循环

## Verification
- 终态资格以 status 回执为准：qualification 与 artifact_reviewed 在同一回执在场，不以 wake_reason=elapsed/completion 推断
- 报告中的 child/model/candidate/P0-P2 与被轮询 child 的一次结果读取一致
- 本轮同参轮询次数不高于按预估时长推算的必要次数（≈ceil(estimated/wait)），terminal 之后无任何轮询
- guard 触发后有账本写入记录（state 引用可查），且其后无同参重复调用

## Counterexamples
- start 回执未给预估时长、也未提供完成唤醒绑定：短固定间隔轮询是唯一信号源，不要拉长等待（可能错过快速完成或违反合同）
- 任务书逐字规定 wait_seconds=30 等具体参数：按合同原样执行，缩放分支禁用，只保留 guard 触发后的记账换路
- 每次轮询返回实质新内容（进度字段、部分发现、新增资格信息）：轮询是有信息观测，不属于本卡范围
- 唤醒已绑定且已触发（完成类 wake_reason）：直接 status 核验即可，根本无需轮询，缩放分支无意义
- 多个审查并行在途：不同 child 的查询本就不是同参重复，按 waiting_protocol 并行查询，不套本卡
