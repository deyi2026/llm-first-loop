---
title: 台账自动锚定必须做 LFL 段落专项检查：字面命中会把 LFL 侧数值锚到论文同字面值行，IDENT 漏写时间部分会产出伪 token
scenario: "R5 数值台账由脚本自动锚定（正文数值 → 论文行 / 回执字段）。第 144 期出现三类错配：①LFL 段的 8（硬边界类别数）、87（紧凑描述条数）、38（RULE-AI 编号数）被锚到论文里同字面值的行（论文第 50、656、1348 行）；②IDENT 里 2026-12-06 先被日期模式剥离，剩余 T20:06:07+08:00 不被任何模式匹配，产出 20/06/07/08/00 五个伪 token；③人工 OVERRIDE 把「8 类硬边界」指向 safety.py:126（_CATASTROPHIC_PATTERNS 的定义行），而该行本身不含数字 8，若不改会被 R5 审计判 FAIL。"
root_cause: 自动锚定按「字面命中」选行，不看语义；IDENT 的 alternation 按书写顺序尝试，日期模式先匹配后，剩余的时间片段不再被任何模式匹配。
solution: 四条判据：①IDENT 必须对时间戳的「日期部分」与「时间部分」各写一条独立模式（只写日期会让剩余时间片段成为伪 token）；②正文行含 src/llm_loop、docs/ai_rules、lfl_inventory、lfl_catalog_grep 等 LFL 标识时，该行数值必须走回执字段或 LFL 源文件行出处，不得走论文行；③人工 OVERRIDE 指定 LFL 源文件行时，必须先验证该行字面含该值，否则改用回执字段（如 hard_boundary_pattern_count）；④自动锚定后必须跑一次「LFL 段落专项检查」——列出所有含 LFL 标识的正文行的锚定出处，标出指向 paper_ 的行并逐条判定。本班按这四条修完后，台账从 529 行降到 514 行（去掉伪 token）再回到 528 行（补上正确出处），LFL 语义错配从 15 处降到 0 处。
evidence: anchor_d144.json（n_unresolved=0）、r5_audit_d144.json（VERDICT PASS，n_missing=0/n_extra=0/528 次出处复核 0 失败）、_chk_anchor_d144.py 的 LFL 段落专项检查输出（修正前 15 处 LFL? 标记，修正后 0 处）、_fix_anchor_d144.py 与 _fix_ident3_d144.py 的修正记录。
tags: [R5台账, 自动锚定, 语义错配, IDENT剥离, 时间戳, 推广班]
source: {}
status: active
record_kind: lesson
verification_state: verified
created_at: "2026-12-06T20:27:03.573122+08:00"
updated_at: "2026-12-06T20:27:03.573122+08:00"
---

第 144 期（2026-12-06 晚班）写 528 行台账时，自动锚定先产出 529 行、0 未命中，看起来干净；专项检查后发现 15 处语义错配，全部修掉后 R5 审计才 PASS（528 行、528 次出处复核 0 失败）。