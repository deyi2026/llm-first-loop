---
title: 图内标注的「口径归属」必须与论文的分列写法一致——某一基准的端点不能写进「跨代次/跨基准」的合并区间
scenario: "LFL 推广第 120 期（2026-11-28 午班）：把 arXiv:2611.33893v1 的成本倍数做进 fig701 信息图时，图内写成「成本倍数 2.6 到 3.8 倍（3 个模型代次）」。但该论文的结果段（第 371 行）是分列写法：跨三个模型代次是 2.6 到 3.2 倍（Table 4，ProgramBench），3.8 倍是 NL2Repo 单基准在默认模型下的读数（Table 3）。合并区间 2.6–3.8 只出现在引言（第 180 行）与讨论（第 594 行）。图内把 3.8 挂进「三代次」口径后，独立审稿人判 P2a 强制处置：读者会读出「三代次 2.6–3.8 倍」这个论文没有的口径。"
root_cause: ""
solution: ① 图内标注先按「这条数字属于哪个基准/哪个代次/哪个任务集」分列写，再决定要不要合并；合并只在论文自己给出合并写法时才写，且必须标出合并写法的出处段落（引言/讨论）与分列写法的出处段落（结果段）。② 图内文字一改，正文图注 alt 必须同步改（本班两处漏改由审稿当场抓出）。③ 改完重出图并用 read_image 复核新行是否完整显示（OCR 会把「模型代次」读成「模型代价」，以绘图脚本字面量为准）。④ 台账为合并区间的两个端点各补一行出处（引言段与讨论段各一行），不要只登记结果段的分列出处。
evidence: docs/promotion/STATUS-20261128-daily120.md（第 6 步 R1 P2a 1 与 R2 P2b 1）；docs/promotion/receipts/d120research/arxiv_html_2611.33893v1.txt 第 162/180/371/594 行；docs/promotion/figures/_d120_figs.py；审稿回执 subagent_a26160f79d8d（R1 REVISE）与 subagent_28bf0cf3d461（R2 PASS）
tags: [推广, 配图, 口径归属, 审稿, 论文引用]
source: {}
status: active
record_kind: experience
verification_state: verified
created_at: "2026-11-28T13:57:31.655892+08:00"
updated_at: "2026-11-28T13:57:31.655892+08:00"
---