---
method_id: pre-registered-predicate-stop-rule-close-on-receipt-cc61f64e3a7b
name: pre-registered-predicate-stop-rule-close-on-receipt
description: 早前 checkpoint/task-state 已为当前目标预登记显式完成判据（点名待核回执字段＋满足后的收口动作）时，把判据本身当作停机规则：用唤醒后第一份权威回执逐条核对条款——动作终态、生效代/指纹一致、lag/屏障为空——全部对上即立即执行收口并作答。此后再用 list_evidence→hydrate→search 重新挖取已在手的同一事实（重读历史 checkpoint、命中同一 ref 的重叠片段）属 post-sufficiency 漂移，只增加轮次不改变结论。判据未满足时，它同时指明缺失条款，做定向补查即可；判据之外的面（如未 push 远端）单独声明，不借收口跳过。
aliases: 满足验收条件就直接结, 预先写好的停机线, 唤醒后一次核对即结项, 别重复确认已到手的事实, 定时器已触发就别再取消
status: candidate
source_model: minimax/DeepSeek-Flash
source_episode_refs: episode:b63978ff-d9ea-4e7f-a98d-11c3b84bf0ef:1024:b28f8b4d5de8e20eb4af
evidence_refs: learning:learn:48d8d0ffc4bb
created_at: 2026-12-19T22:47:41.011880+08:00
updated_at: 2026-12-19T22:47:41.011880+08:00
---
## Trigger
用户问『完成了吗/搞定了吗』类状态问题，且该目标的早前 checkpoint/task-state 已预登记显式完成判据——点名要核验的回执字段（动作终态、生效代/指纹、无滞后/无屏障）及满足后的收口动作；本轮唤醒后已拿到对应权威回执。

## Discriminator
逐条把预登记判据映射到当前回执字段：本集判据为『status 该 action 终态应 succeeded、四服务 git_head=目标值、lagging 空』，而首个 status 回执的 audit_summary 已含全部满足项——四 target verified_outcome=ok、verified_generation=目标代、effective_lag_generations=0、in_flight/orphan_barrier/waiting_timeout 全空。每条判据在当时回执中都有逐字对应字段，sufficiency 在进入证据库发现之前已达。

## Short path
- 发起早前预登记的那次核验查询（status/audit），只解决一个未知量：预登记动作是否终态成功、生效代/指纹是否一致、有无滞后或屏障
- get_goal / task-state 读回预登记判据原文与 goal 当前状态，确认判据未被取代
- 逐条比对判据与回执字段，全部对上即判定证据已足，停止一切发现类动作
- 直接执行预登记的收口动作（update_goal complete），理由与证据引用直接挂回执字段/ref
- 遗留哨兵/提醒清理最多尝试一次，『不存在/已触发』类回执即终态，不重试
- 写收口 state 并作答：每条断言挂已持有回执；判据未覆盖的面（如未 push 远端）显式声明为未做/未要求

## Stop conditions
- 预登记判据全部条款在最新权威回执中逐字满足 → 立即收口并停，不再打开证据库 list/hydrate/search 重复确认已满足条款或重取已持有的历史记录
- 任一判据条款在回执中无满足字段或被证伪（某 target 仍 lagging、终态非 succeeded、verified_action_id 与预登记不符）→ 不收口，仅针对该缺失条款做定向补查
- 哨兵/提醒清理回执为『不存在』类终态 → 该分支立即终止，不重试

## Verification
- 收口理由中能逐条指出判据条款在回执中的满足字段（终态、代/指纹、lag/屏障），而不是靠再枚举证据『再确认几个』
- 最终 state 与答案中每条事实断言可回指一个已持有的回执或稳定 ref；若需引用 ref，一次定点获取即可，不做全库扫描

## Counterexamples
- 判据条款未全部满足：audit_summary 显示某服务仍 lagging 或 verified_outcome≠ok——此时预登记判据恰好指明缺什么，应定向补查并保持 goal open，而非收口，也非宽枚举
- 预登记判据已过时/被取代：登记后又出现更高代部署、用户追加要求或 desired 变更——需重新推导判据，不得照旧收口
- 用户问题超出判据覆盖面（『完成了吗』隐含『推远端了吗』而判据未涉及）：判据只授权其覆盖面的收口，未覆盖面仍需分面核对并显式声明
- 目标没有任何预登记判据（无 checkpoint、口头新问）：此时才需要 is-done 分面核对与更宽的证据发现，本方法不适用
