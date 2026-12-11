---
title: 审稿子代理做自由通读会烧尽输出预算——改成逐条核对清单才收敛
scenario: LFL 推广班次的独立内容审稿子代理（minimax/MiniMax-M4）。第 137 期（2026-12-04 午班）两次 spawn 都以 finish_reason=length 失败：第一次给「F1–F11 全量判定 + 两类夸大专扫」并让子代理自由通读 4 个审稿包（共约 11.6 万字符），输入 67188 token、输出预算 16000 token 全被推理占满、无结论；第二次收窄到「事实与数值」3 个包，输入 44752 token，同样推理占满 16000 输出 token 失败。两次都不是输入超限，而是**输出预算被推理吃光**。
root_cause: 任务形态与子代理输出预算不匹配：自由通读 + 全量逐项判定需要大量中间推理，而子代理的输出预算（16000 token）在产出结论前就被推理耗尽；输入侧（976K 上下文）并不是瓶颈。
solution: 不重复原样调用，把任务从「通读并给全量判定」改成**有界逐条核对**：先用脚本把每条关键读数预配成 ITEM（正文声称 + 被引论文行原文 + 行号），切成两个各 16 条的核对包，再在任务书里写死硬性输出约束（不要写推理过程、每条 ITEM 只输出一行结论、总输出不超过 40 行、工具调用不超过 2 次、没发现就只输出前两行）。改后三个子代理在 2 到 3 轮内收敛出结论（R1-A1、R1-A2 各 1 条 P2a，R1-B 1 条 P0 + 1 条 P1 + 2 条 P2a + 1 条 P2b），R2 窄复审一次 PASS。判据：子代理失败回执写明「请父代理据实际额度调整模型级输出预算或任务分工」时，先看是输入超限还是输出超限——输出超限就改任务形态（预配证据、逐条判定），不是加轮数或加文件。
evidence: 第 137 期回执 docs/promotion/receipts/d137research/r1_findings_d137.md 第 0 节登记两次失败（subagent_0ea83866fe99 输入 67188/输出 16000、subagent_4f93fbb57263 输入 44752/输出 16000，finish_reason=length）；核对包生成脚本 docs/promotion/receipts/d137research/_mk_factspkg_d137.py 产出 facts_pkg_A.md（24905 字符 / 16 条）与 facts_pkg_B.md（37446 字符 / 16 条）；收敛结果：subagent_5e706dfcec82（2 轮，输出 12078 token）、subagent_c51f8ce99dbb（3 轮，输出 5763 token）、subagent_8431e495dfc1（2 轮，输出 12414 token）、subagent_5805eb809ed8（R2，2 轮，输出 3317 token，PASS）。
tags: [审稿子代理, 输出预算, finish_reason=length, 逐条核对清单, LFL推广]
source:
  work_unit_id: daily137-publish
  note: 2026-12-04 第 137 期午班实测
status: invalid
record_kind: lesson
verification_state: verified
created_at: "2026-12-04T13:42:21.698260+08:00"
updated_at: "2026-12-04T13:43:30.134219+08:00"
---