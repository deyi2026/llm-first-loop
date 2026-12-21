---
title: 引用论文表格数值时必须把统计口径与条件行名照原文转述
scenario: 第 182 期（2026-12-19 晚班）正文引用论文表 7（Windows 上迁移 16 个对象的时间）与表 6（冲突写/兼容写/崩溃三类条件）。正文只报数值（234/788 毫秒、3.32 倍），没写表题注的口径；表 6 的行名 Crash at send 被凭印象写成「崩溃发生在发送之前」。R1-B 独立复审判出 2 条 FAIL：表 7 缺口径（论文第 313 行 Times are six-batch medians、比值是 the median of the six within-round ratios）、崩溃条件被收窄（论文第 303 行写明删除前与删除后未落回执两种）。
root_cause: ""
solution: |
  引用论文表格数值时，先读表题注与行名，把统计口径（几批中位数、比值怎么取）与条件行名照原文转述进正文；条件行名不得凭印象收窄或改写。台账侧同步：口径里的批次数（六批、六轮）本身是可核数值，要进台账。
  当前性验证：写稿前先在论文行文本里 grep -n 'six-batch medians\|within-round ratios\|Crash at send'，确认表题注与条件行名仍存在再引用。
evidence: R1-B 回执 subagent_94295349f366（PASS 65 / FAIL 5，含 L131 与 L85 两条）；修订后正文 docs/promotion/20261219-lfl-daily-182.md 第 131 行与第 85 行；R2 复审 A4 PASS；R3 判 P0=0
tags: [推广班, R5台账, 论文表格, 口径]
source: {}
status: active
record_kind: lesson
verification_state: verified
created_at: "2026-12-19T21:04:57.800894+08:00"
updated_at: "2026-12-19T21:04:57.800894+08:00"
---

相邻既有卡：EXPERIENCE-20261102（引用论文表格里的括号差值前必须读表题注确认基线）。本卡与它的区别：20261102 讲的是差值基线，本卡讲的是统计量口径（中位数怎么取、几批）与条件行名的照原文转述。
当前性验证：写稿前先在论文行文本里 grep -n 'six-batch medians\|within-round ratios\|Crash at send'，确认表题注与条件行名仍存在再引用；台账侧核对该口径数值（六批、六轮）已进 ledger_rows。