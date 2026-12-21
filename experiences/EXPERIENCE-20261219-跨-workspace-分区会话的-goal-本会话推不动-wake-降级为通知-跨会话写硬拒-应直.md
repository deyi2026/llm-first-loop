---
title: 跨 workspace 分区会话的 Goal 本会话推不动：wake 降级为通知、跨会话写硬拒，应直接请用户切分区由 owner 会话执行
scenario: 目标 Goal/会话属另一 workspace 分区（如 --Users-<user>-Project--，会话 30185322-292a-47a4-8486-fb2bb8f4cefe）：本会话 /api/v1/sessions 列表不含它。曾尝试 schedule wake 向该会话投递任务，也尝试过跨会话写入。
root_cause: "session 列表按 workspace 分区隔离；schedule wake 因 runner_admission_failed_retry_cap 被降级为通知（17:02:43）；跨会话写返回 cross_session_approval_unverified 硬拒。"
solution: |
  判定为跨分区后立即停手，不重试 wake、不绕行跨会话写。改为向用户说明，请用户在 Web UI 切到该会话所在 workspace 分区、由 owner 会话自行执行指令。需要留痕/通知时走 help_request（L3 收件箱，可用）但不能替代执行。
  
  当前性验证：跑 coordination_status(window_hours=24) 看目标会话是否仍 owner=other（self=False），并确认本会话 /api/v1/sessions 列表仍不含该会话 id；若已同分区可见/可写，本教训不适用。复现：对另一分区会话调 schedule 投递会得 runner_admission_failed_retry_cap 降级记录，跨会话写会得 cross_session_approval_unverified。
evidence: "本会话工具回执：schedule wake → runner_admission_failed_retry_cap（2026-12-19T17:02:43 降级为通知）；跨会话写 → cross_session_approval_unverified；/api/v1/sessions 列表不含 30185322-292a-47a4-8486-fb2bb8f4cefe。"
tags: [cross-session, workspace, wake, lesson]
source: {}
status: active
record_kind: lesson
verification_state: verified
created_at: "2026-12-19T17:28:45.574570+08:00"
updated_at: "2026-12-19T17:28:45.574570+08:00"
---