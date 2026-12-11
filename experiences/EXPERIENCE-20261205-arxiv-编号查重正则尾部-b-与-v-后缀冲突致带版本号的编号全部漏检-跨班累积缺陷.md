---
title: arXiv 编号查重正则尾部 \b 与 v 后缀冲突致带版本号的编号全部漏检（跨班累积缺陷）
scenario: "推广班每期开工都要扫 docs/promotion/*-lfl-daily-*.md 建「已用 arXiv 编号」基线做查重。历史脚本用 re.compile(r\"\b(2[3-6]\d{2}\.\d{4,5})\b\") 抽取编号。这条正则在正文写作「arXiv:2611.35727v1」时匹配不到任何东西——数字与字母同为 \w，7 与 v 之间没有 \b 边界。"
root_cause: "正则尾部 \b 假设「编号后面是非单词字符」，但正文写法是「arXiv:2611.35727v1」，v 是单词字符，数字与字母之间不构成 \b 边界，于是所有带 vN 后缀的编号整体漏匹配。总数 119 看起来合理，缺陷因此跨班累积。"
solution: "把正则换成 (?<![\d.])((?:2[3-6]\d{2}|2\d{4})\.\d{4,5})(?![\d])，前不接数字或小数点、后不接数字（允许后面跟 v），并记录版本后缀。d139 重算后 used_ids 从 119 升到 195，一次找回 76 个编号（含最近三期已用论文）。派生这类正则时必须先用已知样本断言「应命中的一定命中」，不要只看总数是否合理。当前性验证：跑 python3 docs/promotion/receipts/d139research/_fix_baseline_d139.py 应输出 OLD used=119 NEW used=195 RECOVERED=76；或对任意新稿先断言其 arXiv 号在 used_ids 里，再从候选池取题。"
evidence: d139 实测：baseline.json n_used_ids_old=119 → n_used_ids=195，n_recovered_by_fix=76，recovered_ids 含 d136 用的 2612.01881、d137 用的 2612.03697、d138 用的 2611.35727。修正后 shortlist 里这三条全部被剔除（修正前它们都在候选池里）。回执 docs/promotion/receipts/d139research/baseline.json、_fix_baseline_d139.py、dup_check_d139.json。
tags: [查重, 正则, arXiv, 推广班, 跨班累积缺陷]
source: {}
status: active
record_kind: lesson
verification_state: verified
created_at: "2026-12-05T08:29:01.980808+08:00"
updated_at: "2026-12-05T08:29:01.980808+08:00"
---