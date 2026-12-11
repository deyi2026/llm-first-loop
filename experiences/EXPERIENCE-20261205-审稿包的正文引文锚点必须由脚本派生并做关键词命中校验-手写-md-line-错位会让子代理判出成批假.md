---
title: 审稿包的正文引文锚点必须由脚本派生并做关键词命中校验：手写 md_line 错位会让子代理判出成批假 FAIL
scenario: 推广班内容审稿给独立子代理发「定性事实 + 正文原文 + 论文证据」的定点核对包（d139 起改用定点 ITEM 清单）。第 141 期（2026-12-05 晚班）B 组的 QUAL 表里手写正文行号，18 处错位（声称句在第 13 行却引第 11 行、声称在第 25 行却引第 21 行标题等），子代理按包内引文找不到声称句，判出 18 条假 FAIL；另有 1 条因两条 ITEM 编号重号（B27 出现两次）在 R2 被记为 P2a。
root_cause: 审稿包的正文锚点（md_line）是手写的，与「声称句」实际所在行不一致；子代理只能按包内引文判断，找不到声称句就判 FAIL。
solution: 生成审稿包时，正文锚点必须由脚本从正文派生，或至少对每个锚点做「该行确实包含声称句关键词」的机械校验，命中失败就报错、不发出包；R2 复核按论文行分组给全行原文 + 正确锚点。判据：审稿包生成后锚点命中率必须 100%，且条目 ID 唯一，否则不发。
evidence: docs/promotion/receipts/d141research/r1_findings_B_d141.md（B 组 18 条证据包缺陷 + 正确行号映射）、docs/promotion/receipts/d141research/r2_pkgE_d141.md（按论文行分组重给锚点）、docs/promotion/receipts/d141research/r2_findings_E_d141.md（30 条复核全 PASS）；生成脚本 docs/promotion/receipts/d141research/_mk_reviewpkg_d141.py 的 QUAL 表为手写 md_line。
tags: [审稿包, 锚点, 假FAIL, 推广, 子代理]
source: {}
status: active
record_kind: lesson
verification_state: verified
created_at: "2026-12-05T20:43:55.646511+08:00"
updated_at: "2026-12-05T20:43:55.646511+08:00"
---