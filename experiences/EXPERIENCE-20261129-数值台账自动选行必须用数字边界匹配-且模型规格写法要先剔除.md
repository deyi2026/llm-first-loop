---
title: 数值台账自动选行必须用数字边界匹配，且模型规格写法要先剔除
scenario: 数值台账由脚本从正文抽 token 再自动选论文行做出处。子串匹配让 0.0 命中 70.0、5 命中 2.5；模型名与规格写法（Qwen2.5-0.5B、Gemma-3-1B、H100）会抽出一堆无意义片段（-0.5、1.5、7、3、00）；整行启发式（行内出现 src/llm_loop 就判为 LFL 侧）会把论文读数错挂到盘点回执并标成派生计数。
root_cause: ""
solution: "① 抽 token 前先剔除模型规格写法（Qwen2.5*、Gemma-3-1B、N B 规格、H100）；② 选行用数字边界匹配 (?<![\d.])v(?![\d.])，并在同值多候选时选命中最专一的那一行；③ LFL 侧盘点值改用「值级白名单 + 行内含 src/llm_loop」判定，而不是整行判定；④ 只有源行确有该英文数词时才标「源文以英文数字表达」。当前性验证：先跑 python3 docs/promotion/receipts/dNNNresearch/_auto_ledger_dNNN.py 重生成台账，再跑 _r5_audit_dNNN.py，输出应为 VERDICT: PASS 且 missing 0 / mismatch 0；再用 grep -n 'lfl_inventory.json' 台账文件，行内应只剩真正的 LFL 侧盘点值（源文件数、提交数、硬边界类别数等）。"
evidence: 2026-11-29 第 122 期：首版台账 257 行里 67 行论文读数错挂 lfl_inventory.json；两轮修复后 receipts/d122research/r5_audit_d122.json VERDICT=PASS（missing 0 / mismatch 0），台账 217 行、派生 3 行；独立审稿两轮均点名 2.0%@969、9@1168、00/5、7.6% 缺 L232（d122_dsh_review.txt、d122_dsh_review_r2.txt、d122_dsh_review_r3.txt）。
tags: [R5, 数值台账, 正则边界, 模型规格]
source: {}
status: active
record_kind: experience
verification_state: verified
created_at: "2026-11-29T08:53:42.495674+08:00"
updated_at: "2026-11-29T08:53:42.495674+08:00"
---