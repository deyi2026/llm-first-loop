---
title: 批量改稿的 sed 模式命中多处时会重复插入段落，改完必须 grep 计数
scenario: "LFL 推广第 132 期（2026-12-02 晚班）按 R1 审稿意见补写\"论文 Broader Impact 两条风险\"时，用 sed -i '' -e 's|（第 503 行）。$|&\n\n论文的 Broader Impact ...|' 插入新段。该模式以行尾锚定的短句结尾，同时命中第九节伦理声明段与第十二节第三点两处，结果同一段被插入两次，形成 F5 类重复，靠改完读回文件才发现（随后删掉第十二节那一份，R2 复审确认全文仅剩一处）。"
root_cause: ""
solution: "批量改稿时：①sed 模式必须带足够长的上下文，不要用\"以行尾锚定的短句\"这类会多处命中的模式；②改完立刻 grep -c 关键短语确认唯一性，命中数大于 1 就删掉多余的那份；③需要在文中插入新段落时优先用 edit_file 精确替换而不是 sed 换行插入。当前性验证：grep -c 'Broader Impact' docs/promotion/20261202-lfl-daily-132.md 应为 1。"
evidence: docs/receipts/20261202-daily132-review.json（round 2 的 CHGC 条目：全文仅 L124 一处 Broader Impact 转述，第十二节无重复段，grep 无第二处）
tags: [推广班次, 改稿, sed, 重复内容]
source: {}
status: active
record_kind: lesson
verification_state: verified
created_at: "2026-12-02T20:34:51.152846+08:00"
updated_at: "2026-12-02T20:34:51.152846+08:00"
---