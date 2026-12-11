---
title: 跨方法取端点的标题必须写明端点各自来源的区间，且排序性断言要覆盖论文全文含附录
scenario: 推广稿的标题与正文常引用论文的两个读数区间，例如「漏报率从 0.5% 到 23.0%」——0.5% 来自强化学习在不同优化档位上的区间下界，23.0% 来自不同方法各自最优档位的区间上界，是跨两个区间取的端点；正文若再补一句「论文里最低的一次单点读数是 0.2%」，就会把一个场景（IaC）下的读数说成全论文最低，而论文附录 F 的另一场景（LinuxArena）存在 0.0% 的读数。
root_cause: ""
solution: 标题跨区间取端点时，正文必须紧跟一句写清两个端点分别来自哪两个区间（第 64、188 到 189 行）；任何「最低/最高/唯一/第一个」这类排序性断言，必须先确认它在论文全文（含附录 F 等附录场景）范围内成立，而不是只在当前读到的段落里成立；场景不同的读数（IaC 与 LinuxArena）要在同一句里分开写，并各自给出论文行号。
evidence: 第 123 期：R2 审稿回执 receipts/d123research/d123_r2_review.txt（R2-③ 要求补端点出处）与 d123_r3_review.txt（R3-P0/P1 指出附录 F 第 868、869、873 行有 0.0% 读数，原句「论文里最低的一次单点读数是基础提示的 0.2%」被推翻）；处置脚本 receipts/d123research/_apply_r2_fixes_d123.py 与 _apply_r3_fixes_d123.py；最终稿正文第 11 段与「结果是（IaC 场景）」句；台账 101 行审计 receipts/d123research/r5_audit_d123.json n_missing=0 / n_mismatch=0；公网验收 receipts/20261129-daily123-public-verified.json all_pass=true
tags: [推广班, 标题规范, 口径, 论文转述]
source: {}
status: active
record_kind: experience
verification_state: verified
created_at: "2026-11-29T13:54:04.861213+08:00"
updated_at: "2026-11-29T13:54:04.861213+08:00"
---