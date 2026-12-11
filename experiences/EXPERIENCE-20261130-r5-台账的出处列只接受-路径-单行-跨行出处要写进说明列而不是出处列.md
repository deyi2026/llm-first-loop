---
title: "R5 台账的出处列只接受「路径:单行」——跨行出处要写进说明列而不是出处列"
scenario: "R5 台账的出处列被机检按「路径:单行」解析，若把跨行出处写成「论文纯文本:792 到 793」，正则匹配不到，会被判 UNPARSED_SOURCE。"
root_cause: ""
solution: 出处列只写数值真正所在的那一行；跨行表述写进说明列（如「表述跨第 792 到 793 行，数值落在 792 行」）。当前性验证：跑 R5 审计机检，n_mismatch 必须为 0；mismatch 里出现 UNPARSED_SOURCE 即说明出处列写成了多行。
evidence: "第 125 期 R2 审稿抓到 P2b：台账「12 | 论文纯文本:792 | 另有的 MCP 集成用例数量」——数值 12 在 792 行，但「MCP 集成用例」的表述跨到 793 行，审稿人要求出处写成「792 到 793」；但 R5 机检的出处列只接受「路径:单行」正则，多行写法会落成 UNPARSED_SOURCE。处置：出处列保持 792，把跨度写进说明列（「表述跨第 792 到 793 行，数值落在 792 行」），R3 复核通过。"
tags: [推广, R5, 台账, 出处指针]
source: {}
status: active
record_kind: experience
verification_state: verified
created_at: "2026-11-30T08:51:16.624872+08:00"
updated_at: "2026-11-30T08:51:16.624872+08:00"
---