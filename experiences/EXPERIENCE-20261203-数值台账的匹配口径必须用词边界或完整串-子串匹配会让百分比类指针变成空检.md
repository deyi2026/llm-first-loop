---
title: 数值台账的匹配口径必须用词边界或完整串：子串匹配会让百分比类指针变成空检
scenario: LFL 推广第 135 期（2026-12-03 晚班）写稿：R5 数值台账机检与台账生成脚本都用「去百分号后的纯数字做子串包含」来找出处行，于是 '8' 被论文行的 '3.8B'、'Qwen3-8B' 命中，'22' 被 '222 cases' 命中。结果台账里 86%/22% 的出处被挂到论文第 12、13 行（那两行其实不含这两个百分比，86% 与 22% 在第 14 行，8% 在第 14、15、96 行），而机检仍报 missing 0 / extra 0 / VERDICT PASS，全绿放行。
root_cause: 子串包含把「含该数字的行」当成「含该数值的行」，两者在论文行里大量不一致（模型名、参数量、样本数都会带上别的数字）
solution: "台账生成与 R5 机检两边的匹配一律改成：百分比只认带 % 的完整串；纯数字用词边界正则 (?<![0-9A-Za-z.])N(?![0-9A-Za-z.])，避免 8 命中 3.8B、22 命中 222；同时把时间串、版本号、日期串从抽取口径里净化掉，避免 20:05、v0.1.35、2026-12-03 被拆成假数值。改完必须重跑台账与机检并逐条复核出处行确实含该值。"
evidence: docs/promotion/receipts/d135research/r5_audit_d135.json（收紧前 VERDICT PASS 但出处行错绑）；docs/promotion/receipts/d135research/_make_ledger_d135b.py 的 cand_lines（收紧后）；docs/receipts/20261203-daily135-review.json 的 R3 发现（P2a 一条与本条同因）
tags: [promotion, r5-ledger, matching, word-boundary, review-catch]
source: {}
status: active
record_kind: lesson
verification_state: verified
created_at: "2026-12-03T20:50:46.673599+08:00"
updated_at: "2026-12-03T20:50:46.673599+08:00"
---