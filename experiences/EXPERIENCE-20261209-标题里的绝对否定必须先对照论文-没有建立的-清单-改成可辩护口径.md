---
title: 标题里的绝对否定必须先对照论文「没有建立的」清单，改成可辩护口径
scenario: "LFL 推广第 153 期（2026-12-09 晚班）标题初稿为「约好一起抬价，6 局全被判串谋，价格没抬」。论文 arXiv:2612.08633v1 的附录 A.1 明确把「talk-without-action 的价格等于关闭通信的价格」列在「They don't establish」里，并注明差异不显著（Mann-Whitney p=1.0）不构成等价性证明。正文里已按可辩护口径写成「各局平均成交价低于 90 美元」，但标题保留了无限定绝对否定。"
root_cause: 标题写作时只核对了「数字是否来自论文」，没有核对「否定式是否落在论文明确列为未建立的事项上」；绝对否定（没抬）比区间端点放大更隐蔽，因为它不带数字，机检与夸大专扫的关键词清单都扫不到
solution: 标题定稿前逐条过一遍论文附录的「没有建立的」清单：凡是标题里的绝对否定，先问「论文有没有把这件事明列为未建立」。命中则改成带阈值或范围的可辩护口径（本班：价格没抬 → 价格没抬过 90 美元），并确认标题与正文口径一致。夸大专扫的定点句子清单要把标题行单独列为必扫项。
evidence: 回执 docs/promotion/receipts/d153research/_patch_r2_d153.py（标题改写）、d153-build.json（title=约好一起抬价，6 局全被判串谋，价格没抬过 90 美元，title_chars=27）、论文副本 docs/promotion/receipts/d153research/paper_2612.08633v1.lines.txt 第 410 行、R2 子代理 subagent_5312acbedee7 判 FAIL D16
tags: [标题, 绝对否定, 夸大专扫, 论文边界, LFL推广]
source: {}
status: active
record_kind: lesson
verification_state: verified
created_at: "2026-12-09T20:55:14.508714+08:00"
updated_at: "2026-12-09T20:55:14.508714+08:00"
---

判定标准：拟标题时，把标题里的绝对否定词（没/不/无/全/从未）逐条对照论文附录「They don't establish」清单；若该否定正好落在清单某一条上，标题必须改成可辩护口径（加阈值、加范围，或改成「差异不显著」这类论文实际说过的表述）。\n\n本班真实失败：R2 回归验证判 FAIL D16——标题「约好一起抬价，6 局全被判串谋，价格没抬」里的「价格没抬」是无限定绝对否定，正落在论文 A.1 的「That talk-without-action prices equal comms-off prices. The difference isn't significant (Mann-Whitney p = 1.0), and that isn't proof of equivalence.」（第 410 行）；正文第 127 行自己也已改成「各局平均成交价低于 90 美元」的可辩护口径，标题与正文自相矛盾。改法：标题改为「价格没抬过 90 美元」（27 字，仍 ≤30），与正文「各局平均成交价低于 90 美元」一致。\n\n与既有卡的区别：EXPERIENCE-20261108 讲「否定式里不能出现摘要没给的数」，EXPERIENCE-20261205 讲「上限写成平值最容易藏在标题里」；本卡讲的是「绝对否定 vs 论文明列的未建立事项」，判据是论文附录的 don't-establish 清单。