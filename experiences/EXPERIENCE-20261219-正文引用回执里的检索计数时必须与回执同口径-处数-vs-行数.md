---
title: 正文引用回执里的检索计数时必须与回执同口径（处数 vs 行数）
scenario: 第 182 期（2026-12-19 晚班）第十四章写「按「义务」检索命中 11 个文件、87 处，本班逐条看了命中最多的几个文件（host_verify_issuer.py 52 处、escalation.py 13 处…）」。52/13 来自本班另一个脚本按「含该词的行数」计数，而盘点回执 neg 段按「出现处数」计数（host_verify_issuer.py 57、escalation.py 16）。R1-C 与 R1-D1 两个独立通道同时判 FAIL。
root_cause: ""
solution: 正文引用回执里的检索计数时，必须与回执同口径（处数还是行数）；同一班次里若有两个脚本分别按行与按处计数，引用前先核回执字段，不能混用。
evidence: "R1-C 回执 subagent_85a3b29c20da 与 R1-D1 回执 subagent_ac2b52d6e81d（两个通道独立判出同一处）；回执 docs/promotion/receipts/d182research/lfl_inventory_d182.json 的 neg.义务.top=[host_verify_issuer.py 57, escalation.py 16, service_control.py 4, review_gate.py 3]；修订后正文第 169 行"
tags: [推广班, LFL盘点, 计数口径, 回执]
source: {}
status: active
record_kind: lesson
verification_state: verified
created_at: "2026-12-19T21:04:13.166976+08:00"
updated_at: "2026-12-19T21:04:13.166976+08:00"
---

同一班次里容易出现两个计数脚本：一个按「含该词的行数」（grep -c 形态），一个按「出现处数」（str.count 形态）。引用前必须打开回执字段核口径。