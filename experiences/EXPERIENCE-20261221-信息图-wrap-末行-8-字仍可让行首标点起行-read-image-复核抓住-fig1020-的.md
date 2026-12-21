---
title: 信息图 wrap 末行≥8 字仍可让行首标点起行：read_image 复核抓住 fig1020 的「。」孤行
scenario: 第 186 期 fig1020 底部说明改写后换行第二行以「。」起行；para() 的 wrap 断言只检查末行长度≥8，未检查行首标点，lint 通过但 read_image 复核显示孤行/悬挂。
root_cause: wrap 按字宽切行不避标点，断言仅测末行长度；文本框宽度固定掉落在句号前。
solution: 对图内说明文案在改后重跑 wrap 检查并读「每行首字符不是标点」；修改措辞（改变前段长度）使断点落在文字而非标点前；重绘后 read_image 复核。
evidence: docs/promotion/receipts/d186research/ledger_rows_d186.json（fig1020/1021 相关）；docs/promotion/figures/_d186_figs.py；R1-C 报告（subagent_4ec99b3213fe F-04）；R2 复核（subagent_4fc302cebe1c）
tags: [promotion, figures, read_image, typography]
source: {}
status: active
record_kind: lesson
verification_state: verified
created_at: "2026-12-21T13:55:14.269207+08:00"
updated_at: "2026-12-21T13:55:14.269207+08:00"
supersedes: [EXPERIENCE-20261221-pil-信息图按字符换行会把句号-短数字孤行-在-para-加-wrap-后最后一行长度断言再-re]
---