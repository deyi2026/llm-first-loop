---
title: 知识结算两个机械失败：applied/adapted 的 experience 必须带非空 evidence_refs；只有评分侧车、无 experiences/ 正文的 ref 会 ref not found
scenario: 在 llm-first-loop-mirror 会话收尾调用 settlement_submit 批量结算 7 条（3 method + 4 experience，全部 self_reported=true、work_unit_id 空走 degraded(session)）时：3 条 method committed、1 条 not_applicable experience committed，3 条失败。
root_cause: "两个机械约束：(1) experience 的 use_decision=applied/adapted 强制要求非空 evidence_refs（method 不要求）；(2) 引用只有 data/knowledge_scores/cards/ 评分侧车、而 experiences/ 下无对应正文文件的 ref（本次为 experience:EXPERIENCE-20261124-受管合并-merge-review-start-的两个机械拒绝-lane-identity-inco），结算判 self_reported ref not found。"
solution: "提交前先本地校验：对每条 experience 查 experiences/ 下是否存在同名正文 .md（不存在就不要提交该 ref）；对所有 applied/adapted 的 experience 预先填好 evidence_refs（用本会话真实 evidence://v1/... 回执），不要留空。补提交后两条 applied 经验均 committed。"
evidence: settlement_submit 回执：committed=4 pending=0 failed=3；失败原因逐条为「applied/adapted 声明必须附非空 evidence_refs」×2 与「self_reported ref not found」×1；补提交（带 evidence_refs）后 2 条 committed。
tags: [settlement, 知识结算, evidence_refs, experience, 机械失败]
source: {}
status: active
record_kind: lesson
verification_state: verified
created_at: "2026-12-05T10:09:31.536824+08:00"
updated_at: "2026-12-05T10:09:31.536824+08:00"
---