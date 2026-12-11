---
title: 两类夸大专扫的定点句子清单必须覆盖全部章节标题行与图注行：上限写成平值最容易藏在标题里
scenario: 推广班的两类内容级夸大专扫（C01 未测防护写成已验证、C02 实测区间取端点放大成单值）自 d139 起改为「定点句子核对」。第 141 期（2026-12-05 晚班）的 C02 清单是 6 句正文 + 文章标题，不含第四章标题「17% 的判定翻了，成功率只动 5 个点」；该标题把论文第 70 行的 up to 17% / at most 5 points 写成了平值，C02 扫不到，被 R1 的 A06 判 P1。
root_cause: C01/C02 专扫的定点句子清单是手挑的，漏了章节标题行；而上限类读数最容易在标题里被写成平值。
solution: "生成 C01/C02 清单时，把全部 `^## ` 章节标题行与全部图注 alt 行强制纳入，并对标题行做「含百分比或点数且无最多/不超过/最高/最大限定」的机械初筛。判据：清单里章节标题行的覆盖数必须等于 md 的 h2 数，图注行覆盖数等于图片行数。"
evidence: docs/promotion/receipts/d141research/r1_findings_A1_d141.md（A06 FAIL 正文错）、docs/promotion/receipts/d141research/_fix_a06_d141.py（修正后标题与 fig799 图内标题）、docs/promotion/receipts/d141research/r2_findings_D_d141.md（D1 PASS）。
tags: [夸大, C02, 章节标题, 上限, 推广]
source: {}
status: active
record_kind: lesson
verification_state: verified
created_at: "2026-12-05T20:43:56.163320+08:00"
updated_at: "2026-12-05T20:43:56.163320+08:00"
---