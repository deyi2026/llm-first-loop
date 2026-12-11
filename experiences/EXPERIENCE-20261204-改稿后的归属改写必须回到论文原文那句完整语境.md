---
title: 改稿后的归属改写必须回到论文原文那句完整语境
scenario: LFL 推广班次的内容审稿处置环节：审稿人指出某节把两批不同条件的读数并进同一格，本号改稿时为「更严谨」而把其中一批读数改归属到另一个任务集合，与论文原文语境冲突，被下一轮审稿判为 P0。
root_cause: ""
solution: 归属类改写（某组读数属于哪批任务、哪个条件、哪个档位）必须回到论文原文承载该结论的那一句完整语境里逐字核对后再落笔，并附原文行号；改稿优先改表述而不是改归属；同篇出现两批不同条件的读数时显式写明差别，不用「听起来更准确」的说法替换原有的模糊表述。
evidence: verified：R2 审稿回执 docs/promotion/receipts/d136research/r2_findings_d136.md（R2-01 判为 P0，附论文第 52 行与第 1999 行依据）；本班处置脚本 docs/promotion/receipts/d136research/_patch_r2_d136.py；改后机检 docs/promotion/receipts/d136research/r5_audit_d136.json VERDICT PASS；公网验收 docs/receipts/20261204-daily136-public-verified.json all_pass=true
tags: [promotion, writing, review-loop, arxiv, fact-attribution]
source: {}
status: active
record_kind: lesson
verification_state: verified
created_at: "2026-12-04T08:39:06.306368+08:00"
updated_at: "2026-12-04T08:39:06.306368+08:00"
---

背景：第 136 期 LFL 推广（早班）稿件《安全补丁被覆盖：7 个模型在无防护下无一守住》引用 arXiv:2612.01881v1（EnterpriseSim）。

事件：R1 内容审稿指出第三节标题把主榜读数与 0/7 读数并进同一格，要求注明条件差别。本班处置时把该节改写为「这组读数出自留出与保留任务，不是主榜的 53 个任务」——这个改写读起来更严谨，却与论文第 52 行摘要（under guided prompts on these 53 multi-hazard tasks … yet none of the 7 evaluated models pass a concurrent security patch race unguarded）以及第 1999 行（CF03 属 53 任务套件的 18 个核心任务之一）冲突：0/7 读的是同一批 53 个多危害任务在无运行时防线条件下的表现，第 379 行里那 25 个留出与保留任务只用于核对分数排序。R2 直接把这条判为 P0。

根因：归属类改写没有回到原文那句完整语境里核对，只凭「听起来更准确」落笔；摘要与正文之间的口径差（摘要给结论条件，正文给实现细节）最容易在这种改写里被读反。

对策：①任何涉及「这组读数属于哪批任务/哪个条件」的改写，必须先在论文原文里找到承载该结论的那一句完整语境（含条件状语），逐字核对后再写；②改稿时优先改「表述」而不是改「归属」，归属一旦要动就要附上原文行号；③同一篇里出现两批读数（不同条件）时，在正文里显式写明差别，不用「更严谨」的说法去替换原有的模糊。

验证：R3 复审判 PASS（该条被核为已落地），改后重跑台账机检（VERDICT PASS）与构建闸（BUILD GATE PASS），文章已发布并通过公网实见验收（ALL_PASS，324 探针零缺失）。