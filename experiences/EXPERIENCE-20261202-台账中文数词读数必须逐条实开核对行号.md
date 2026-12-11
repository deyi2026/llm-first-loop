---
title: 台账中文数词读数必须逐条实开核对行号
scenario: LFL 推广班次的 R5 数值台账：正文用中文数词表述（如「三条轨迹」「两个标签命令」）、论文原文用英文数词或并列清单表述时，机器归因容易落到语义无关的行，且这类读数不在纯数字 token 集合里、容易漏登记
root_cause: ""
solution: "台账机检分三条规则处理：①符号归一（core 去正负号/百分号/千分位）；②词形归一（论文行先做英文数词映射，命中即标注「该行以英文数词表达该值」）；③带符号 token 必须字面出现在论文行才命中（修掉 --3way 的 3 被归到 three editors 那行）。中文数词读数单列【中文数词读数】行并给行号出处，另做随机抽 2 条实开复核。本班据此核出 7 处行号偏移与 1 条事实错误行。当前性验证：跑 `python3 docs/promotion/receipts/d130research/_ledger_d130.py`（或同目录下一期的 _ledger_*.py）应输出 VERDICT: PASS 且 n_missing=0；改动论文行号后必须重跑。"
evidence: docs/receipts/20261202-daily130-sources.md（中文数词读数行）；docs/receipts/20261202-daily130-r5-audit.json（n_derived_or_cn=20，n_mismatch=0）；docs/promotion/receipts/d130research/_ledger_d130.py（CN_ROWS 行号与三处口径改进）
tags: [台账, R5, 行号核对, 数值审计, 推广班]
source: {}
status: active
record_kind: lesson
verification_state: verified
created_at: "2026-12-02T09:03:17.409990+08:00"
updated_at: "2026-12-02T09:03:17.409990+08:00"
---