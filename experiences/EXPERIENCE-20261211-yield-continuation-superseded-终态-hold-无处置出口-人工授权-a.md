---
title: yield_continuation superseded 终态 HOLD 无处置出口——人工授权 absorbed 结清路径（CAS+审计保留）
scenario: "LFL 自动接续（yield continuation）条目被新人类输入 superseded 后落 FINAL_HOLD（终态），但账本层无任何终态处置入口：cancel 只接受 queued、recheck 重判死循环、投影无结清动作——HOLD 条目永久滞留待恢复视图，\"需人工处置\"名存实亡。"
root_cause: ""
solution: 人工授权 + 机械核验的 absorbed 结清路径：账本 CAS 方法 settle_continuation_absorbed（终态 HOLD 且无未结算面、handoff_id/facts_sha256 匹配、承接代次≠原代次、goal 绑定一致 → status=absorbed 终态，审计字段全保留）+ settle HTTP 端点 + 投影 settle_available/absorbed 展示。未结算面保持 fail-closed（不结清）。supersede 判据本身不放宽（fail-closed 保持），避免把未知意图的新输入自动放行或双启。
evidence: "job-477989f4c0504a2c9e41（10 absorbed 用例 + b7/gates 41 回归全绿）；job-afb18dcce75b44748182（joint_web/d20_b/b6 40 回归全绿）；routes/schemas/yield_continuation/human_turn_queue 导入冒烟 OK；账本方法回执 artifact://v1/f4832217401e4c03bd2ec54c935c6749；线上条目事实 dump evidence://v1/c01c24617ad5236cc462572067e4daa7d12146da36604be7800b21d4f18b8a77"
tags: [yield-continuation, handoff-hold, absorbed, fail-closed, v13, human-turn-queue]
source:
  lane: fix/chat-continuity-collapse-20261211
  session: 4d443578-66bf-4154-b0ef-0dd286411702
  worktree: .worktrees/chat-continuity-collapse-20261211
status: active
record_kind: experience
verification_state: verified
created_at: "2026-12-11T18:58:49.400765+08:00"
updated_at: "2026-12-11T18:58:49.400765+08:00"
---

现象（线上实测 2026-12-11，q_ea52255391d6/ycont_5255be7fe914，goal GOAL-20261210-e45cd68b）：原 run 让出后新人类输入抢先，supersede 判据（yield_fact_verdict：handoff seq 之后存在 message.appended(user)）→ RC_SUPERSEDED_BY_INGRESS ∈ FINAL_HOLD_REASONS → handoff_pending + handoff_hold_final=true 终态滞留。该条目无任何机械未完成面（unfinished 全零、obligations outstanding=0、unsettled=[]、pending_receipt_recovery=[]），但：
- cancel_with_item 仅接受 status=="queued" → 409；
- request_continuation_recheck（终态 HOLD→交回 tick 重判）重判仍命中 superseded → 死循环，不产生任何处置；
- 投影只有 reason_code/recovery_condition，无结清可操作项。
结果：待恢复视图永久滞留，"需人工处置"却无处置入口。

修复（V13-D2，lane fix/chat-continuity-collapse-20261211）：
1. HumanTurnQueue.settle_continuation_absorbed：唯一正规终态出口。机械前置 fail-closed（任一不满足零写入）：handoff_id+handoff_facts_sha256 精确匹配（CAS）→ status=="absorbed" 幂等分支（同代次 already_absorbed；异代次拒绝）→ 非 handoff_pending 拒绝 → 非 handoff_hold_final 拒绝（自然非终态让 tick 判据）→ 无未结算面（unfinished.pending_tool_declarations==0、obligations.outstanding==0、settlement 无 unsettled/pending_receipt_recovery）→ 承接代次 ≠ origin_run_generation（重放保护）→ facts.goal_id 非空且与请求 goal 一致（跨目标拒绝）。转移 status→"absorbed"，写 absorbed_at/by_run_generation/goal_id/evidence；hold_reason/held_at 历史保留。
2. POST /api/v1/chat/queue/continuation/settle（503/404/409/202 语义同 recheck）。
3. continuation_view：终态 HOLD 行 recovery.settle_available=True + settle_endpoint（可操作项）；absorbed 行 reason_code=RC_ABSORBED、wake_at=0.0、recovery.absorbed 块展示承接方/goal/证据。
4. 测试 test_yield_continuation_absorbed.py：10 用例（结清/幂等/未结算面/goal 不匹配/goal unknown/重放/非终态/CAS 错绑/投影/常量）。

关键边界：
- 不自动 admit（防双启：新 run 已在跑同一 goal，admit 会派发第二个 run）；
- 不重放、不重算预算、不删除事实（审计保留）；
- 未结算面（side_effects_unsettled 等）是非终态 HOLD（有界重查），等自动恢复收口后才可能终态化，不可被结清绕过。