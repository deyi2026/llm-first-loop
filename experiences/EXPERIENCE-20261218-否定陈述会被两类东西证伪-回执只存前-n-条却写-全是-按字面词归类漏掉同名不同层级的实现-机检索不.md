---
title: 否定陈述会被两类东西证伪：回执只存前 N 条却写「全是」、按字面词归类漏掉同名不同层级的实现——机检索不出，独立复审按 P0 判
scenario: LFL 推广班次写「本班没有在代码里找到 X」这类否定陈述前，先跑放宽词干检索（_recheck_neg_dNNN.py），把命中写进回执 recheck_neg_dNNN.json，再据此在正文里下全称判断。
root_cause: "否定陈述的证据链有两处断裂：一是检索回执为控制体积做了 `hits[:60]` 截断且按路径排序，存下的样本集中在字母序靠前的目录，据此做全称判断等于用偏样推全量；二是判读时按「字面词」归类（grounding、审计、内容），而同一词在不同功能层级有不同实现（浏览器寻址接地 vs 证据充分性打分 vs 工具返回内容解析），按词归类会把异层级实现误判为同一类或直接漏掉。"
solution: |
  下全称否定前必须先过三道核对，缺一道就不要写「全是/没有」：
  ① **确认回执有没有截断**。检索脚本常写 `hits[:60]` 控制体积，命中总数（n=478）与存下条数（60）不是一回事；按路径排序时存下的样本偏向字母序靠前的目录。回执里必须同时记 n 与存下条数，正文引用时要写「命中 N 条，本班没有逐条判读，回执只存下前 M 条」。
  ② **按功能层级判读，不按字面词**。同一个词（grounding、审计、supported、evidence）在不同层级有不同实现：浏览器寻址接地、经验卡证据充分性打分、工具返回内容解析。判读时问「这个实现做的是不是我要否定的那件事」，不是「它含不含这个词」。
  ③ **全称判断降级为有限陈述**。拿不准就写「本班没有找到」「在本班的检索范围里没有找到等价物」，并写明检索式没覆盖什么；不要写「LFL 没有」「没有等价物」。R2 还指出「论文测的组合检查在 LFL 里没有等价物」这句无回执支撑（检索式未覆盖规则∪交叉这种组合形态），已补「本班的词干检索没有覆盖这种组合形态」。
  ④ 独立复审把「回执未逐条判读」当 P0 事实错误判，不是措辞问题——否定陈述被证伪的代价高于少写一句。
evidence: "第 179 期（2026-12-18 晚班）实测：父代理按 jq group_by 看了 recheck_neg_d179.json 的 n1 命中（478 条）前 18 个文件与「非 browser 命中」，得出「命中的 grounding 全是浏览器页面寻址那一层」，写进正文第 150 行。R2（subagent_7ec3c2f22c87）用同一正则复扫得同样 478 条，指出其中 knowledge_score（p_evidence_sufficient / EVIDENCE_SUFFICIENT_QUESTION）、tools/v13_risk_plan.py:150（insufficient evidence）、semantic_logic（grounding_ref 事实溯源）、tools/builtin/smx_perceive.py 等均非浏览器寻址层，且回执自身第 0 条命中就是 assurance/p18_bounded_reviewer.py:86——判 P0 事实错误。另一处「本班也没有在代码里找到对工具返回内容做内容审计的实现」被 task_quality/fix_loop.py:164 证伪（check_result 来自 execute 工具调用，第 164 行 error_locator.locate(check_result.content, check_command) 解析其内容并经 to_injection_text() 注入修复子代理）。修订后正文改为「本班没有逐条判读——回执只存下按路径排序的前 60 条」「本班也没有找到对工具返回内容做支持性审计的实现；最接近的一处是修复循环解析工具返回内容做错误定位」。回执：docs/promotion/receipts/d179research/recheck_neg_d179.json、parent_selfcheck_r3_d179.json。"
tags: [否定陈述, 回执截断, 同名不同层级, P0, 审稿, 推广班]
source: {}
status: active
record_kind: lesson
verification_state: verified
created_at: "2026-12-18T20:47:16.405189+08:00"
updated_at: "2026-12-18T20:47:16.405189+08:00"
---