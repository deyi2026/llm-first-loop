---
title: 正文写「每种 harness 各比一次」会与派生分母 264=66×4 冲突，比较次数类表述必须核分母构成
scenario: 第 140 期正文第 65 行写「把 12 个模型两两比较，一共 66 对，每种 harness 下各比一次，合计 264 次比较」。论文第 491 行原文是 under the bare harness and each end-user harness，分母 264 = 66×4（裸 harness 是基准、不计入）。按正文「每种 harness」字面 5 种算会得到 330，与 264 冲突。R1 A22 判 PASS 但附注指出该冲突。
root_cause: 把「基准 + 4 个对比项」压缩成「每种 harness 各比一次」，丢掉了基准项不计入分母这一限定，导致正文自述与论文分母不自洽。
solution: 写「每种 X 各比一次，合计 N 次」这类表述时，先核 N 的构成（这里是 66×4 而非 66×5），把基准项显式排除。改为「裸 harness 作基准、另外 4 种终端用户 harness 各比一次，合计 264 次比较」后与分母自洽。R2 复审 F2 核对通过（全文 264 仅出现在论文第 491 行）。
evidence: docs/promotion/receipts/d140research/r1_findings_d140.md 第 22 行（A22 附注）；r2_findings_d140.md 的 D4 与 F2 判定；paper_2611.37957v1.lines.txt 第 491 行「every pair of the twelve models (66 pairs)… 251/264 comparisons」。
tags: [promotion, fact-consistency, denominator, review]
source: {}
status: active
record_kind: lesson
verification_state: verified
created_at: "2026-12-05T13:40:34.678397+08:00"
updated_at: "2026-12-05T13:40:34.678397+08:00"
---