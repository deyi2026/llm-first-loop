---
title: 内容审稿子代理执行面恢复可用时，直接用授权指定的模型做多轮审，并与宿主准入并行发起
scenario: LFL 推广班次的内容审稿（事实与合规）需要独立审稿人。2026-11-29 早班因宿主审计目录 PermissionError，spawn 执行面不可用，只能改走 DSH headless 进程，模型被迫从授权指定的 MiniMax-M3.1-Flash 偏离成 DSH profile 的 deepseek-v4-flash；同日午班（第 123 期）同一执行面恢复可用，三轮内容审（R1 全量 / R2 窄复审 / R3 收口）全部由 MiniMax-M3.1-Flash 独立子代理完成，无模型偏离。
root_cause: ""
solution: 开工先用一个只读连通性探测子代理（1 行回执）确认 spawn 执行面可用，再用授权指定的模型派内容审稿子代理；宿主准入 review_admission 可与内容审并行发起（互为独立审查），但每次改稿后必须重跑准入并重写准入回执里的 frozen_md_sha（准入绑定的是当时的产物摘要，改稿后旧 PASS 自动失效）。审稿轮次按 D2 控制在 ≤3：R1 全量 → R2 窄复审（只核 R1 的问题 + 事实类全量清单兜底）→ R3 只收 P0/P1；R3 之后的最终产物交给宿主准入独立 Reviewer 覆盖审查。
evidence: 第 123 期（2026-11-29 午班）：child subagent_171341b9a351（R1）、subagent_5a76b5d9c3e4（R2）、subagent_1200e3beb123（R3）均由 minimax/MiniMax-M3.1-Flash 完成；宿主准入 child subagent_56692a046249（glm/glm-5.3-flash，宿主固定）qualification=PASS，candidate_sha256=50bd499b…，准入回执 receipts/d123-admission.json 的 frozen_md_sha=d672dcc3… 与主稿实际 sha 一致；三轮审稿回执 receipts/d123research/d123_r1_review.txt、d123_r2_review.txt、d123_r3_review.txt；对照第 122 期 STATUS 里登记的模型偏离（spawn 面 PermissionError → DSH 进程）
tags: [推广班, 审稿, spawn_subagent, 宿主准入, RULE-AI-28, MiniMax-M3.1-Flash]
source: {}
status: active
record_kind: experience
verification_state: verified
created_at: "2026-11-29T13:53:48.837391+08:00"
updated_at: "2026-11-29T13:53:48.837391+08:00"
---