---
title: 源码行号指针必须按语义模式定位并回读确认，不能取首次文字提及
scenario: "推广稿的 LFL 侧盘点要引用源码行号（例如「硬边界 8 类在 safety.py 第 N 行起」）。盘点脚本用 line_of(path, r\"_CATASTROPHIC_PATTERNS\") 定位，该正则返回**首次文字提及**而非声明行：safety.py 第 113 行是一段注释里提到该标识符，真正的声明在第 126 行。正文因此写成「第 113 行起」，被独立审稿子代理的 C13 当场证伪。"
root_cause: ""
solution: "定位源码声明行时，正则必须包含赋值/类型标注形态（`_CATASTROPHIC_PATTERNS\s*[:=]`），不能只写标识符名；定位后必须回读该行确认它确实是声明而不是注释。推广稿里凡是要写「第 N 行起」的指针，都应当由脚本按语义模式定位并把命中行原文落进回执，供审稿包内联核对。清单类计数（如「8 类」）另需逐条目行号落回执，不要只给总数——本班审稿复核时正是靠逐条目行号发现了元组起点与注释行的 off-by-one（fork bomb 元组实际起于第 141 行，第 140 行是注释）。"
evidence: "首版 lfl_inventory.json 的 safety_cat_line=113（错误）；修正后重跑得 safety_cat_line=126（回执 docs/promotion/receipts/d145research/lfl_inventory.json，_ts=2026-12-07T08:07:14+08:00，HEAD 0d52015d8）；safety.py 第 113-115 行原文为注释「# EVO-20261029-04c73530：命中本判定的灾难性模式标签（_CATASTROPHIC_PATTERNS」，第 126 行原文为「_CATASTROPHIC_PATTERNS: list[tuple[str, re.Pattern[str]]] = [」；R1-C 子代理 subagent_97224e322b47 的 C13 判定；R2 子代理 subagent_c60c189738b4 的 D10 复核 PASS 并补出 8 条目的精确行号（131/133/141/143/147/167/183/193，修正了父代理的 off-by-one）；STATUS-20261207-daily145.md 已如实登记该错误与修正。"
tags: [指针类事实, 行号定位, 盘点脚本, 审稿发现, safety.py, 推广稿]
source: {}
status: active
record_kind: experience
verification_state: verified
created_at: "2026-12-07T08:55:58.603088+08:00"
updated_at: "2026-12-07T08:55:58.603088+08:00"
---