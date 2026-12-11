---
title: R5 数值审计必须覆盖中文数词读数（四个模型/三个模型这类也是可核断言）
scenario: "推广稿正文里的数字不全是阿拉伯数字：论文读数转述成\"另有四个模型差异并不显著\"\"三个 Gemini Flash 模型\"时，中文数词同样是可核断言，但只抽阿拉伯数字 token 的 R5 审计会完全漏掉它们，台账缺行也不会报 REVISE。本班首轮审计正是这样漏掉了两处中文数词读数。"
root_cause: ""
solution: "在 R5 审计脚本里加一层中文数词覆盖检查：正文用正则抽取\"中文数词+量词\"组合（如\"四个模型\"），再检查台账的说明列是否包含对应中文写法，缺则计 n_cn_missing 并判 REVISE。配套做法：台账的\"正文数值\"列允许写论文原文的英文数字短语（如 four show no significant difference）作为锚点，说明列写中文，这样出处仍然精确到论文行号。当前性验证：跑 python3 docs/promotion/receipts/d115research/_r5_audit_d118.py，回执 json 里应有 \"n_cn_missing\" 字段且为 0；改一行正文中文数词后再跑，应出现 n_cn_missing 大于 0。"
evidence: "本班实测：首轮 _r5_audit_d118.py 报 n_missing=0 但正文含\"四个模型\"\"三个模型\"；加入中文数词检查后 n_cn_missing 规则生效，补台账两行（论文 191 行锚点）后 VERDICT=PASS。"
tags: [experience, R5, 数值台账, 审计, 推广写稿]
source: {}
status: active
record_kind: experience
verification_state: verified
created_at: "2026-11-27T08:39:21.531827+08:00"
updated_at: "2026-11-27T08:39:21.531827+08:00"
---