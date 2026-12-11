---
title: 静态检索的关键词计数会被跨词边界子串命中污染；写「全部是 X」之前必须逐行核并落分类回执
scenario: LFL 推广稿的「LFL 侧对照」章节常写「本班对 src/llm_loop 下 N 个 .py 做了静态检索：某词命中 M 行、K 个文件，全部是 X」。计数用 `name.lower() in line.lower()` 子串匹配。本次（d147，2026-12-07 晚班）检索「权重」得 16 行 6 个文件，父代理据此写「全部是打分权重」；检索「refusal」得 72 行 13 个文件，据此写「全部是 refusal_detail 和 allow_refusal_escape，没有一行是模型的安全拒绝」。R1 独立审稿（包 A 与包 B）各判 FAIL：审稿包只内联了 cand_hits 的前 6 条样例，全称判断无字面出处；父代理逐行实核后发现两处实质错误——「权重」的 16 行里有 2 行是 event_log/model.py 第 532/533 行的「授权重连」（授**权重**连，跨词边界子串巧合）、1 行是 video/runtime.py 第 162 行的「H3 视频权重」（模型权重字段，不是打分权重）；「refusal」的 72 行里只有 7 行是 refusal_detail、5 行是 allow_refusal_escape，其余 60 行是宿主准入/子代理运行器/桌面操作/预算与策略层的程序拒绝。
root_cause: 计数与语义分类被当成同一件事：子串匹配给出的行数被直接当成「这些行都属于同一语义」的证据，而子串匹配既会跨词边界误命中（授权重连含权重），也会把不同语义的行混进同一个计数（视频模型权重 vs 打分权重；程序拒绝 vs 模型安全拒绝）。审稿包只内联前 6 条样例，使审稿人无法自行核全称判断，只能按包缺陷判 FAIL。
solution: "1) 任何静态检索计数出来的数字，只写计数本身（多少行、多少文件），不写「全部是 X」这类全称判断，除非逐行核过。2) 要写全称判断时，先跑一个逐行落盘脚本（每条命中的 文件:行号 | 原文 全部写进 allhits_*.json），再按语义分类并把分类计数写成独立回执（如 d147_hitclass.json 的 n_weight_score / n_weight_model_field / n_weight_substring / n_refusal_detail / n_refusal_escape / n_refusal_rest），正文与台账都引用该回执字段。3) 审稿包里必须内联全量命中，不内联前 6 条样例——只给样例会让审稿人按「找不到字面出处即 FAIL」判 FAIL，父代理再补证据重跑一轮。4) 中文关键词的子串匹配要预期跨词边界巧合（如 授权重连→权重），命中数与语义分类必须分开记账。"
evidence: docs/promotion/receipts/d147research/allhits_d147.json（权重 16 行、refusal 72 行全量逐条命中）；docs/promotion/receipts/d147research/d147_hitclass.json（n_weight_score=13 / n_weight_model_field=1 / n_weight_substring=2 / n_refusal_detail=7 / n_refusal_escape=5 / n_refusal_rest=60 / n_refusal_model_safety=0）；R1-A 审稿回执 A131 FAIL、A134 FAIL；R1-B 审稿回执 B53 FAIL、B54 FAIL、B75 FAIL；修订脚本 docs/promotion/receipts/d147research/_apply_r1a_d147.py 与 _apply_r1b_d147.py
tags: [静态检索, 子串匹配, 全称判断, 审稿包, 逐行核, LFL推广]
source: {}
status: active
record_kind: lesson
verification_state: verified
created_at: "2026-12-07T20:29:37.750823+08:00"
updated_at: "2026-12-07T20:29:37.750823+08:00"
---