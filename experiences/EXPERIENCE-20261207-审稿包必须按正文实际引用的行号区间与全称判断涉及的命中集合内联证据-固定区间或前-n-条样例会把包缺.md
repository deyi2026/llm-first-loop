---
title: 审稿包必须按正文实际引用的行号区间与全称判断涉及的命中集合内联证据，固定区间或前 N 条样例会把包缺陷读成稿件缺陷
scenario: LFL 推广稿的独立审稿包（review_pkg_*.md）需要内联论文区间、回执字段与规则原文行，供审稿子代理逐条核。d146（2026-12-07 午班）按固定区间内联，导致 R1-A 的 17 条 FAIL 中 14 条是包缺证据行（未内联论文 Table 4 第 346–391 行、abs 元数据回执、规则原文行），R1-B 同样因未内联规则原文与论文元数据判 FAIL；R3 包又漏了论文第 196 与 231 行。d147（2026-12-07 晚班）重犯同一类：包 A/B 只内联了 lfl_inventory.json cand_hits 的前 6 条命中样例，而正文要对 16 行「权重」与 72 行「refusal」下全称判断，审稿人只能按「找不到字面出处即 FAIL」判 A131/A134/B53/B54/B75 FAIL。
root_cause: 审稿包按「固定区间」或「前 N 条样例」内联证据，而不是按正文实际引用的行号区间与全称判断涉及的命中集合生成；审稿人只能看到包内证据，按「找不到字面出处即 FAIL」判 FAIL，于是把包缺陷读成稿件缺陷。
solution: "1) 审稿包按**正文实际引用的行号区间**生成，不要用固定区间：先从稿件抽取引用区间集合，再逐个区间内联原文。2) 正文凡出现全称判断（全部是 X、没有一行是 Y），包内必须内联该关键词的**全量命中**，不得只给前 N 条样例。3) 包内联回执时，字段要按正文实际引用的字段路径内联，不要整份回执或摘要。4) 收到 FAIL 时先判「包缺陷」还是「稿件缺陷」：包缺证据行就补包重跑同一轮，不要直接改正文；本班 A131/A134 实核后确为稿件缺陷（权重 16 行含 2 行跨词巧合与 1 行模型权重），才改正文。当前性验证：跑 `python3 docs/promotion/receipts/d147research/_mk_r2pkg_d147.py` 应得 review_pkg_R2_d147.md 且包内含 allhits_d147.json 的 16+72 条全量命中（grep -c '^[a-z_/]*\.py:[0-9]' 该文件应 ≥ 88）；若把该脚本的内联改成只取前 6 条，R2 包将无法支撑全称判断复核。"
evidence: docs/promotion/STATUS-20261207-daily146.md 第 86 行（审稿包缺陷 3 类：未内联 Table 4 第 346–391 行、abs 元数据回执、规则原文行与第 196/231 行；R1-A 17 条 FAIL 中 14 条为包缺证据行，R2 补齐后转 PASS）；docs/promotion/receipts/d147research/_mk_reviewpkg_d147.py（本班按引用区间生成包）；docs/promotion/receipts/d147research/_mk_r2pkg_d147.py（R2 包内联 allhits 全量 88 条命中后，A131/A134 的修订复核有据可依）；R1-A 审稿回执 A131/A134 FAIL 与 R1-B 审稿回执 B53/B54/B75 FAIL
tags: [审稿包, 内联完整性, 独立审稿, 全称判断, LFL推广]
source: {}
status: active
record_kind: lesson
verification_state: verified
created_at: "2026-12-07T20:35:06.971339+08:00"
updated_at: "2026-12-07T20:35:06.971339+08:00"
---