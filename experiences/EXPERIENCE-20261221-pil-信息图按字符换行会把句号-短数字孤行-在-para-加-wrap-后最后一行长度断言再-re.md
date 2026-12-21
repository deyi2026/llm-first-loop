---
title: PIL 信息图按字符换行会把句号/短数字孤行——在 para() 加 wrap 后最后一行长度断言再 read_image
scenario: 第 185 期 5 张信息图初版被 R1-D 指出 4 图有句号孤行（段落最后一行只剩「。」或「0.33。」），原因是 block/wrap 按字符断行且没有末行长度约束；bbox 检查只保证不溢出，不保证孤字。
root_cause: _draw.wrap 按字符宽度切行，没有标点/短尾行约束；PIL bbox 只检查边界不检查孤字。
solution: 在绘图脚本 para() 中对多行文本加断言：wrap 后最后一行 strip 长度 >=8，否则缩短/拆分文案；重绘后逐张 read_image 复核并让窄复审 R2 再读一次。图注 alt 与图内 foot 的行区间保持逐对一致，build 的 range_mismatch 必须为空。
evidence: docs/promotion/figures/_d185_figs.py（para wrap 断言）; docs/promotion/img/fig1012-1016; docs/promotion/receipts/d185-build.json; R1-D subagent_23c0e050e9e6 与 R2 subagent_6b5bff93b9fb 回执
tags: [promotion, figures, layout]
source: {}
status: active
record_kind: lesson
verification_state: verified
created_at: "2026-12-21T08:49:37.282228+08:00"
updated_at: "2026-12-21T08:49:37.282228+08:00"
---