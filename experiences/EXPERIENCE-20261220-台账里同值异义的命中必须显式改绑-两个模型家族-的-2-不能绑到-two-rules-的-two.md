---
title: 台账里同值异义的命中必须显式改绑——「两个模型家族」的 2 不能绑到 two rules 的 two
scenario: d183 期 pins 生成器在引用区间内按字面 2→two 命中，把正文 111 行「两个模型家族」的 2 错绑到论文 242 行的 two rules。R1-A 判 FAIL。
root_cause: 数值字面命中只看「同值」，不看「同义」；区间内先命中的 two 属于另一句里的 two rules。
solution: 在 override_decl 里把该行 nth1 改绑 241 行（Claude-family agent 与 GPT-family model），nth2/3 改绑 253 行（appear twice each；two or more harness mechanisms），kind 用 ENUM_OK 并在 note 写明语义。当前性验证：先 python3 -I docs/promotion/receipts/d183research/_pins_d183.py 与 _r5_audit_d183.py，确认 ledger_rows 的 line 111 三条 2 的 src 分别是 241/253/253 且 VERDICT=PASS。
evidence: "R1-A 回执 subagent_261b40c39ef0；ledger_rows_d183.json line 111；r5_audit_d183.json（random_opened[0] 即此条）。"
tags: [promotion, 台账, R5, d183]
source: {}
status: active
record_kind: lesson
verification_state: verified
created_at: "2026-12-20T10:19:02.276743+08:00"
updated_at: "2026-12-20T10:19:02.276743+08:00"
supersedes: [EXPERIENCE-20261219-行级引用绑定的台账会在-一行多引用-时绑到第一个命中的引用-同值不同义的第三类来源]
---