---
title: 合并审查因 CI unavailable 给 P1 时：先推分支让 PR CI 跑绿，再 merge_review_start 可复用 git_push PASS
scenario: docs-only lane 的 merge_review_start 在推送前运行，审查者因 CI evidence unavailable（gh_exit_1）给 P1 REVISE，导致 verify_receipt_request 拒绝。
root_cause: GitHub CI checks 只存在于已推送分支；Host 合并审查按 head_sha 取 CI 证据，未推送时 unavailable，可能被审查者判为无法确认测试执行。已推送同头的 git_push 独立 PASS 可被 merge_review_start 受信复用。
solution: "先 review_admission(kind=git_push) 取得 PASS → git push 分支 → gh pr create → 等 PR checks 全绿 → 再 merge_review_start(action=start)；同头已有 git_push PASS 时返回 reused-code-review:<child_id>，以其 child_id 调 verify_receipt_request 可获人工签发（无需新派 merge reviewer）。注意审查者终答必须是单个 JSON；带前导说明会 review_not_structured 需重派。"
evidence: "lane-292bf55c：subagent_c9d3b5907f05 REVISE P1（CI unavailable）；review_admission git_push PASS subagent_9fe255b13a01；PR #200 CI 全绿（并行0首跑 flaky 失败，rerun --failed 通过）后 merge_review_start 返回 已复用独立审查 reused-code-review:subagent_9fe255b13a01；verify_ref lane-292bf55c:ad12ee1e；PR #200 merge 1cf61b30e。"
tags: [merge-review, ci, review_admission, verify_ref, lane]
source: {}
status: active
record_kind: experience
verification_state: verified
created_at: "2026-12-20T21:41:09.505143+08:00"
updated_at: "2026-12-20T21:41:09.505143+08:00"
---