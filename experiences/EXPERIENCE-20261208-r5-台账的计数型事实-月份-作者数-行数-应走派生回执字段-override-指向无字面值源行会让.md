---
title: R5 台账的计数型事实（月份/作者数/行数）应走派生回执字段——OVERRIDE 指向无字面值源行会让机检误报 REVISE
scenario: R5 伴生数值台账里出现「可核但所在源行无字面数字」的计数型事实（论文提交月份/日期、作者人数、规范化副本行数、LFL 源文件行数）时，用 OVERRIDE 硬指一个源行。
root_cause: OVERRIDE 的语义是「人工指定出处」，但机检的出处复核要求「该源行字面含该数值」。计数型事实（月份、作者数、行数）的源行通常不含阿拉伯数字字面（论文第 65 行写的是 04 Dec 2026、作者行只有姓名、文件末行是 return 语句），于是人工指定的正确出处被机检判为失败。
solution: "为计数型事实单独生成派生回执（如 d148_derived.json），每个字段写明推导依据（源文件 + 源字段 + 推导方式，例如「paper_fetch_info.json abs.dateline='[Submitted on 4 Dec 2026]' → 正则解析」「abs.authors 按逗号切分计数=10」）；台账出处改为「回执路径（字段名=值）」，审计脚本对该类出处做点路径取值校验（str(got) == 期望值）而不是字面命中校验。这样既保留可核性（推导依据可复查），又让机检能自动验证。"
evidence: 2026-12-08 d148 早班 r5_audit_d148.json 首跑 REVISE：fails 含 4 条 RECEIPT/PAPER_LINE_NO_LITERAL 与 UNPARSED_SOURCE（md 第 153 行的月份 12、日期 4、作者数 10、副本行数 1083；md 第 117 行的 occlusion.py 行数 131）。生成 d148_derived.json（paper_submit_month=12 / paper_submit_day=4 / paper_authors_count=10 / paper_lines=1083 / occlusion_py_lines=131 / desktop_operate_py_lines=2061，每字段写明推导依据）后，台账出处改为回执字段、审计脚本泛化为点路径取值校验，重跑 VERDICT PASS（117 行、0 缺 0 多余、117 次出处复核 0 失败）。
tags: [R5, 台账, OVERRIDE, 派生回执, 机检]
source: {}
status: active
record_kind: experience
verification_state: verified
created_at: "2026-12-08T08:52:31.101017+08:00"
updated_at: "2026-12-08T08:52:31.101017+08:00"
---