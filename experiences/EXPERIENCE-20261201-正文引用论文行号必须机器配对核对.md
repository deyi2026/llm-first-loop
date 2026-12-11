---
title: 正文引用论文行号必须机器配对核对
scenario: LFL 推广文章正文的论文行号引用由人工判断导致错位，靠事后机检发现
root_cause: ""
solution: 正文定稿前跑「引用—数值配对机检」，把每处「（第 X 行）」与其前文数值自动配对并逐条核对，输出可核回执
evidence: docs/promotion/receipts/d128research/ref_pairs_check_d128.json（本班抓出参考来源节 322/519 旧行号）；docs/promotion/receipts/d128research/_ref_pairs_d128.py、_ref_check_d128.py；STATUS-20261201-daily128.md 第 4 步与复盘要点。
tags: [promotion, 审稿, 行号引用, 机检, LFL推广]
source: {}
status: active
record_kind: lesson
verification_state: verified
created_at: "2026-12-01T09:18:12.126276+08:00"
updated_at: "2026-12-01T09:18:12.126276+08:00"
---

场景：LFL 推广班次写稿时，正文大量出现「（第 N 行）」形式的 arXiv HTML 纯文本行号引用；这些行号由人工判断，极易错位一格。

做法：写一个「引用—数值配对机检」——脚本从主稿逐行抽取形如「（第 X 行）」的引用，取该引用前文最近的数值 token，再按 X 去论文纯文本取该行（及区间起始三行），核对数值确实出现在那一行；同一行里属于 LFL 侧指针的括号块（docs/ai_rules.md 规则…第 N 行 / src/llm_loop…第 N 行 / registry.py 第 N 行）不参与论文读数核对。输出 JSON 回执（pairs / ok / bad）。

证据：2026-12-01 第 128 期（arXiv:2611.36974v1）。初稿把 5.4 段写成第 338 行、5.5 段写成第 340/341 行，实际为 337/338 与 341/342；参考来源节里规则二十/规则三十一行号仍为旧值 322/519（实际 323/520）。机检回执 docs/promotion/receipts/d128research/ref_pairs_check_d128.json 与生成脚本 _ref_pairs_d128.py / _ref_check_d128.py 均在仓库内。

边界：该机检只验「数值是否出现在所引行」，不验「该行是否是该数值的正确归属」——后者仍要靠人工审稿与表格按列核对。