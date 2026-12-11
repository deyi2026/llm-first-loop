---
title: 论文同一张表在同一游戏同一关的多轮取值不同，读数必须带轮次核对
scenario: 第 129 期稿件把论文 ARC-AGI-3 Table 2 里第二轮 VC33 第四关第一局写成 4/10→8/10，论文第 425 到 426 行实为 5/10→8/10；4/10→9/10 是**第一轮**同一关第一局的取值（第 398 到 399 行）。两轮数值相邻、同一游戏同一关，机器台账只能验证「值在某行」，验证不了「值对应哪一轮」，被独立审稿 R1 判 P1。
root_cause: ""
solution: 引用表格读数时必须带轮次/批次标注（如「第一轮」「第二轮单独用颜色提示」），并逐格核对论文对应行；对多轮同表场景，机器配对检查之外再加一道「同键不同值」扫描（同一游戏同一关在不同轮次出现不同取值时人工确认）。
evidence: docs/promotion/receipts/d129research/arxiv_html_2611.40259v1.txt 第 396 到 443 行；审稿回执：R1（P1 一处，改稿后 R2 判 D2 OK、R3' 判 PASS）；改稿后现稿 docs/promotion/20261201-lfl-daily-129.md 第 57 行。
tags: [promotion, 论文读数, 表格核对, 审稿]
source: {}
status: active
record_kind: lesson
verification_state: verified
created_at: "2026-12-01T13:40:06.012858+08:00"
updated_at: "2026-12-01T13:40:06.012858+08:00"
---