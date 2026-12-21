---
method_id: push-outcome-verify-via-receipt-and-named-task-status-not-trace-tailing-903f5aab625f
name: push-outcome-verify-via-receipt-and-named-task-status-not-trace-tailing
description: 核实已发出的跨会话推进/协作请求是否生效时，裁决面是两条定点读取：按 request id 检索投递/wake/resolved 回执，再读任务书点名的目标任务 status/updated 并与上一轮快照差分。不要去 tail 或轮询对方会话的原始动作轨迹：trace 只产出中间活动信号、永远不给出终态，而其窗口参数自由（行数、since/limit）会诱导反复换参重取，把『等一个终态』变成无限加窗围观。只有权威面缺失或自相矛盾时才升级发现面。
aliases: 催办之后怎么确认对方收到并行动了, 别一直盯着别的会话日志刷, help_request 回执在哪查, 轮询对方会话动作记录划不来, 用任务 updated 时间戳差分代替围观, 跨会话任务推进结果复核
status: candidate
source_model: minimax/DeepSeek-Flash
source_episode_refs: episode:92e0a995-8245-4ace-a79b-97f9011d3902:441:5bce14bbcaf8495935bd
evidence_refs: learning:learn:d4bbe6a5c660
created_at: 2026-12-20T23:00:54.707142+08:00
updated_at: 2026-12-20T23:00:54.707142+08:00
---
## Trigger
已向另一会话发出带 wake 的推进/help_request（或进入该请求的定时复核周期），需要裁决『消息是否送达、对方是否实质推进』时。

## Discriminator
当时已在手的裁决面：① 请求自身可寻址的回执面——request id 可定点检索出 delivery/wake/resolved 回执；② 任务书明确点名的核对项——被点名任务的 status/updated 字段，且开局状态快照已给出旧值可差分；③ registry/goal 行已给出对方 last 活跃时间。这些权威字段合起来已足以回答终态问题，对方会话的原始动作轨迹对裁决没有增量。

## Short path
- 按已知 request id 定点检索回执（delivery/wake/resolved）——解决未知量『消息是否送达并被处理』
- task_get 任务书点名的目标任务，比对 status/updated 与上一轮记录的快照——解决未知量『对方是否实质推进』
- 若回执 resolved 或状态已变：记录证据与结论，登记下一复核点，本周期停止
- 若回执未 resolved 且状态未变：按任务书重发带最小请求的推进消息，挂好复核点，停止等待
- 仅当回执与任务状态互相矛盾或缺失时才扩大发现面，且先看 registry 的对方 last 活跃时间，仍不 tail 对方 trace

## Stop conditions
- 回执 resolved 且点名任务 status/updated 已按预期变化：本周期核实闭环
- 回执未 resolved 且状态未变：已按任务书重发推进并登记复核，本轮停止
- 两个权威面都取到答案即停，不因『对方看起来还在动』而继续加窗观察

## Verification
- 结论只能引用回执字段与任务 status/updated；对方会话 trace 只可作旁证，不得作为完成/未完成的裁决依据
- 每轮复核落一个 updated 时间戳快照，下轮只与它做差分，避免无基线的整块重读

## Counterexamples
- 目标是非受管外部进程、无回执面也无 goal/task 账本，只能靠其日志判断存活或进度时，tail/轮询 trace 是合法手段
- 任务是历史取证：要回答『对方当时具体做了什么、为何失败』，trace/审计流才是权威来源
- 请求是裸消息、无 request id 且通道无回执机制，只能靠对方 goal/task 状态间接推断（此时仍优先状态面，不 tail）
