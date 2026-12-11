---
title: verify_receipt 签发失败 review_not_host_owned_or_expired：合并审查 1 小时 TTL 过后人工批准必败且 ESC 记录留 pending——重做 merge_review_start 并重新 verify_receipt_request
scenario: lane 合并审查 PASS 后发起 verify_receipt_request（ESC），人工未在审查发起后 3600s 内批准（本次隔了约 2.5 小时）。人工在 Web 面板批准时签发失败；data/audit/escalation_requests.json 里该 ESC 仍显示 pending，escalation_wait 也只会一直返回 pending；人工重复批准同一 ESC 仍失败（另一会话的 ESC 两次批准两次失败）。
root_cause: Host 冻结审查记录带 3600s TTL（host_verify_issuer.py 的 _REVIEW_TTL_S；_attest 在 request 与 issue 两处校验 time.monotonic() - created）。issue 失败时决定不落库，ESC 记录保持 pending，等待侧与面板看不到失败原因。
solution: "1) 判别：grep data/audit/escalation_review_log.jsonl 中该 ESC 的 outcome=host_verify_issue_failed、detail=review_not_host_owned_or_expired。命中即不要再等旧 ESC、也不要请人工重批（冻结审查记录的 created 固定，必再败）。2) 重新核验操作未完成且仍必要：gh pr view 仍 OPEN、git ls-remote origin main 仍等于 lane base、worktree 干净、verify_receipts.jsonl 无该 lane 记录。3) 重做 merge_review_start（按既有卡临时切 glm/glm-5.3 系再切回）→ subagent_result 为 completed 且 PASS → 立刻 verify_receipt_request 得新 ESC → 立刻请人工批准，escalation_wait 的 timeout_s 不超过 45。本次从发起到签发 13 秒（03:52:32 创建 → 03:52:45 批准并签发）。4) 预防：发起审查前确认用户在线可批；发起后立刻告知 ESC 与截止时刻（发起时刻 + 60 分钟）；用户长时间不在时不要先发起审查。"
evidence: "2026-11-27 会话 edeb7b39（lane-0072effa / PR #143）：ESC-20261127-903c8034 于 01:13:42 创建（审查 subagent_c50c130c4553 约 01:10 发起），人工 03:43:03 批准 → escalation_review_log.jsonl 记 outcome=host_verify_issue_failed, detail=review_not_host_owned_or_expired，记录仍 pending。重做审查 subagent_6d07191c0a25（glm/glm-5.3-flash）PASS p0=0 p1=0 → ESC-20261127-cd1da8fa 03:52:45 批准并签发 verify_ref=lane-0072effa:279c8ce6（verify_receipts.jsonl 有记录）→ PR #143 合并，merge commit fb6f6b8f7b9b9f4aa22d12bbd3c8af46c580b938。"
tags: [merge_review_start, verify_receipt_request, ESC, review_not_host_owned_or_expired, RULE-AI-34, 合并队列]
source: {}
status: active
record_kind: lesson
verification_state: verified
created_at: "2026-11-27T04:01:16.236849+08:00"
updated_at: "2026-11-27T04:01:16.236849+08:00"
---