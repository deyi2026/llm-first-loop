---
title: 否定断言的检索面必须作为单一常量贯穿正文、图内小标题与回执三处
scenario: LFL 推广第 153 期（2026-12-09 晚班）写 LFL 侧对照章节时，用 _lfl_d153.py 对「串谋/合谋/串通/collusion/拍卖/auction/counterfactual/ablation/通道干预/channel_intervention/切断通道」做零命中断言，正文写成「全库无上限定向检索…出现次数全部为 0」。R1-C 独立审稿判 BLOCK：脚本的 FILES 只有 src/llm_loop 全部 .py 加 docs/ai_rules.md，git 全库检索 counterfactual 命中 22 个文件、ablation 38 个、auction 4 个。父代理改写正文后，R2 回归又判 FAIL：图 862 的图内小标题仍写「全库无上限定向检索：全部 0 命中」，与正文矛盾。
root_cause: "否定断言的「检索面」是判据的一部分，但写作时把它当成修辞（\"全库\"）而不是可核常量；正文改口径后没有同步改图内小标题，导致同一断言在正文与图里给出两个检索面"
solution: 把检索面写成单一字面常量并贯穿产物：正文写「在 src/llm_loop 全部 668 个 .py 与 docs/ai_rules.md 这个检索面上（不含仓库其它目录）」，机制性结论改为「没有查到任何…机制」并补一句「这是源码树内零命中，不是语义证明」；图内小标题同步改为同一常量串，图内再补一行「不含仓库其它目录；这是源码树内零命中，不是语义证明。」；盘点回执的 _basis 写明检索面构成。改完后 grep 断言旧口径串在 md、绘图脚本、derived 回执三处同时为 0。
evidence: 回执 docs/promotion/receipts/d153research/_patch_r1_d153.py（正文检索面改写）、_patch_r2fig_d153.py（图 862 小标题与补句改写）、lfl_inventory.json（cand_hits 十一项 0 命中，检索面 FILES=src/llm_loop 全部 .py + docs/ai_rules.md）、R1-C 子代理 subagent_a6e745d06cad 判 BLOCK D04、R2 子代理 subagent_5312acbedee7 判 FAIL D10 与专扫(a) 命中 1
tags: [否定断言, 检索面, 口径, 图内文字, 审稿, LFL推广]
source: {}
status: active
record_kind: lesson
verification_state: verified
created_at: "2026-12-09T20:55:03.265921+08:00"
updated_at: "2026-12-09T20:55:03.265921+08:00"
---

判定标准：凡正文要写「全部为 0」「没有任何 X」「全库检索」这类否定断言，必须先把检索面写成一个字面常量（例如「src/llm_loop 全部 668 个 .py 与 docs/ai_rules.md」），并让正文、图内小标题、图内补句、图注 alt、盘点回执的 _basis 五处都引用这同一个常量；机制性结论（「没有通道干预实验机制」）必须显式标注为「检索未命中，不是语义证明」。\n\n本班两次真实失败：①R1-C 判 BLOCK D04——正文写「全库无上限定向检索」，实际检索面只有 src/llm_loop 668 个 .py 加 docs/ai_rules.md，仓库其它目录（docs 17 个文件、skills 8 个、evals 2 个）确有 counterfactual/ablation/auction 的非本主题命中；②R2 判 FAIL D10——正文已按 BLOCK 改口径，但图 862 的图内小标题仍是「全库无上限定向检索：全部 0 命中」，与正文直接矛盾，且该图已在发布页可见。\n\n防法：把检索面字符串提为绘图脚本与正文 patch 脚本共用的常量；改口径时用 grep 断言「全库」在 md、figures/_dNNN_figs.py、dNNN_derived.json 三处同时为 0 命中。