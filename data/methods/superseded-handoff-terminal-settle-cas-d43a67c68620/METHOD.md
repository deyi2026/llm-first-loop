---
method_id: superseded-handoff-terminal-settle-cas-d43a67c68620
name: superseded-handoff-terminal-settle-cas
description: 对 FINAL_HOLD 终态接续条目的正规结清：人工授权 + 六道机械前置 CAS（身份/幂等/终态/无未结算面/代次/目标绑定）→ absorbed 终态，审计保留。防双启、防重放、防跨目标、防掩盖未结算面。
status: candidate
source_model: glm/glm-5.3-flash
source_episode_refs: episode:4d443578-66bf-4154-b0ef-0dd286411702:8170:c563f5f36a9bef2e2fab
created_at: 2026-12-11T18:59:06.936940+08:00
updated_at: 2026-12-11T18:59:06.936940+08:00
---
适用：任何「终态 HOLD（FINAL_HOLD_REASONS）接续/恢复条目」的人工处置场景；不适用非终态（有界重查窗口内的自然 HOLD——由 tick 判据收口，不抢先）。

机械前置检查顺序（全部 fail-closed，任一失败零写入）：
1. CAS 身份：queue_id+origin + expected_handoff_id + expected_facts_sha256（handoff_facts_sha256(facts)）精确匹配——错绑即 facts_changed；
2. 幂等先查：status=="absorbed" → 同承接代次 already_absorbed=True（不重复变更）；异代次拒绝（不改绑不覆盖）；
3. 状态：仅 status==handoff_pending 且 handoff_hold_final==True（终态）可结清；
4. 无未结算面：unfinished.pending_tool_declarations==0 ∧ obligations.outstanding==0 ∧ tool_settlement 无 unsettled/pending_receipt_recovery；
5. 重放保护：absorbed_by_run_generation ≠ facts.origin_run_generation；
6. 目标绑定：facts.goal_id 非空且 == 请求 absorbed_goal_id（跨目标/unknown 拒绝）。

动作语义：status→absorbed 终态 + absorbed_at/by_run_generation/goal_id/evidence；hold_reason/held_at 历史保留（审计不丢）；不签发凭据、不启动 run、不重放、不重算预算。

关键取舍：不自动 admit——superseded 的新输入可能是继续/补充/替代/无关，机械无法判定意图；宁可保持 HOLD+可操作项，由权威人工授权后按上述判据结清。admit 接续会与承接 run 双启同一 goal，必须避免。

验证：10 正反例（含未结算面→非终态→不可结清、恢复后→终态→可结清的全链）+ 81 回归全绿。
