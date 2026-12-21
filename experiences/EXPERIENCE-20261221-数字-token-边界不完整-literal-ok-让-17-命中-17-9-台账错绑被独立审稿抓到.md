---
title: 数字 token 边界不完整：literal_ok 让 17 命中 17.9，台账错绑被独立审稿抓到
scenario: 第 186 期 R5 伴生台账生成器把正文图1020 图注「17 个防御」的 17 绑到论文表 8 的「17.9/0.0」行（1120 行）；r5_audit 的 literal_ok 只验相邻是否数字，17 把 17.9 的前缀当命中，仍判 VERDICT=PASS。独立审稿 R1-A 抽检 59 条实开来源时抓到（阻断 B-01）。
root_cause: literal_ok 的边界条件只把 isdigit 当边界，小数点和逗号被当作分隔符；机检 PASS 只说明字面命中，不说明同值同义。
solution: 数字 token 边界同时拒绝：前一字符是数字；前一位是「.」且再前是数字；后一字符是数字；后一位是「.」且再后是数字。改绑用 override（17→paper 802）后重跑 pins/ledger/audit/build。抽检必须覆盖标题/图注/非正文段并实开来源。
evidence: docs/promotion/receipts/d186research/r5_audit_d186.json；ledger_rows_d186.json；override_decl_d186.json；R1-A 报告（subagent_af9536aa24de B-01）；R2 窄复审（subagent_4fc302cebe1c PASS）
tags: [promotion, r5-ledger, numeric-boundary, audit]
source: {}
status: active
record_kind: lesson
verification_state: verified
created_at: "2026-12-21T13:55:12.039270+08:00"
updated_at: "2026-12-21T13:55:12.039270+08:00"
---

d186 实例：line 93 val 17 nth 1 → paper_2612.25397.lines.txt:1120（17.9/0.0）为错绑；改为 802（17 existing defenses run in all）。加严后 audit 复跑时还抓到 59 行「3」命中的是 gemini-3.1-pro-preview 的 3.1（同型子串），说明此检查也应连带复核英文数词（第三=third）与版本号。