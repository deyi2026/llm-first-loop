---
title: 跨会话 Host Task Lease 不可激活：lease.owner_session_id 必须等于 goal.session_id 与 lane.owner_session_id
scenario: Owner 想把 Host Task Lease 签给「一次性专用会话」以避免绑定当前 Goal 的 owner 会话（方案A式安排）：lease.task_id 绑当前 Task、owner_session_id 绑另一个会话。签出后该会话的 run 会在激活门被 HOLD。
root_cause: "src/llm_loop/tools/task_runtime.py:37-56 `_task_lifecycle_validator` 要求 goal.session_id == claims.owner_session_id（否则 task_goal_inactive_or_mismatch）；:283-295 `resolve_signed_run_workspace` 要求 lane.owner_session_id == session_id（否则 task_lane_binding_mismatch）；lane_open 的 owner_session_id 取 bound session 且不在 _MUTABLE_FIELDS。现存 41/41 Host Task Lease 的 owner_session_id 与对应 goal.session_id 全等；官方 `--mode lane-request/issue-lane` 的 `_lane_snapshot` 同样硬性要求 lane.owner_session_id == session_id 且 goal.session_id == session_id。"
solution: 要让专用会话真正激活租约，必须让该会话自建 Goal+Task+Lane（goal.session_id == lane.owner_session_id == lease.owner_session_id == 该会话），再由 Owner 签给这一套；否则只能签给 goal 的 owner 会话本身。判断前先查这 4 个等式。
evidence: "代码行读自 main 1cf61b30e（src/llm_loop/tools/task_runtime.py:37-56, 283-295）；/Library/LFL-TaskHostIssuer/task-authority/leases/*.json 全量比对 goal 账本 41/41 相等；installed task_lease_issuer.py _lane_snapshot（lane_request_lane_mismatch / lane_request_goal_mismatch）"
tags: [host-task-lease, task-runtime, goal-session, activation-gate]
source: {}
status: active
record_kind: lesson
verification_state: unverified
created_at: "2026-12-20T23:17:11.428482+08:00"
updated_at: "2026-12-20T23:17:11.428482+08:00"
---