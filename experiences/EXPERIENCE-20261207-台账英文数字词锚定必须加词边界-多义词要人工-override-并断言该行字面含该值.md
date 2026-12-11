---
title: 台账英文数字词锚定必须加词边界，多义词要人工 OVERRIDE 并断言该行字面含该值
scenario: "R5 数值台账自动锚定要处理「英文数字词」：正文写「约 10 分以内」「1 分以内」，论文原文写的是 ten points / one point。台账脚本的 has_val 用 `WORD = {\"10\": [\"ten\"], \"1\": [\"one\"]}` 加 `re.escape(word) in line` 做子串匹配，于是 value 10 被锚到第 807 行（该行 written 里含 ten）、value 1 被锚到第 604 行（该行是 one annotator，与「1 分以内」语义无关）。R5 审计首跑报 2 条 src_fail。"
root_cause: ""
solution: 两处修正：①英文数字词加词边界（`\bten\b`），避免 written / often / listen 这类子串误配；②多义词（one 既是数字也是「一个」量词）不能靠字面命中锚定，必须对语义敏感的值做人工 OVERRIDE 指向确切行，并在 OVERRIDE 前断言该行字面含该值（本班 value 1 → 第 610 行 within one point）。同时把 has_val 收敛到 tokens 模块共用，避免台账生成与审计各写一份口径不一致（本班审计首跑的 2 条失败里有一条正是口径不一致造成的假失败）。
evidence: "R5 审计首跑 docs/promotion/receipts/d145research/r5_audit_d145.json 记 VERDICT=REVISE、src_fail=2，两条为 md_line 76 value 1 → paper_line_604、md_line 156 value 10 → paper_line_807；论文副本第 604 行原文「splits. Person–judge and person–person : share of pairs that give the same score, one」、第 807 行原文「All items and conversations are in English. About 40% of the items were written」、第 610 行原文「…on concession it was within one point on 97%」、第 814 行原文「ten points are within noise.」；修正后重跑得 VERDICT=PASS、src_fail=0、missing=0、extra=0；共用实现见 docs/promotion/receipts/d145research/_tokens_d145.py 的 has_val。"
tags: [R5台账, 数值锚定, 英文数字词, 词边界, 语义错配, OVERRIDE]
source: {}
status: active
record_kind: experience
verification_state: verified
created_at: "2026-12-07T08:56:29.027247+08:00"
updated_at: "2026-12-07T08:56:29.027247+08:00"
---

判据三条：①英文数字词必须用 `re.search(r"\b" + word + r"\b", line)` 而不是 `word in line`；②数字形式保留原有的「前一位不是数字、后一位不是数字」边界判断；③台账生成与 R5 审计必须共用同一个 has_val 实现，不能各写一份（口径不一致会出假失败）。
当前性验证：跑 `python3 docs/promotion/receipts/d145research/_r5_audit_d145.py` 应得 `VERDICT PASS` 且 `src_fail=0`；再故意把 `_tokens_d145.py` 里 has_val 的词边界正则去掉重跑台账，应能看到 value 10 重新被锚到第 807 行（`written` 含 `ten`）——如果这个反例不再出现，说明词边界逻辑被改坏，需要检查 has_val 是否还按 `\b` 匹配。