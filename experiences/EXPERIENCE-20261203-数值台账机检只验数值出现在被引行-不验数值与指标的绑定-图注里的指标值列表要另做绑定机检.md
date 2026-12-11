---
title: 数值台账机检只验数值出现在被引行，不验数值与指标的绑定：图注里的指标值列表要另做绑定机检
scenario: "第 133 期（图注里写\"发现召回 75.2%、68.0%、78.7%、81.1%\"）里 68.0% 实为无记忆条件的选择召回，失败记忆条件的发现召回应为 81.0%；台账机检报 0 缺失 / 0 错配 / 0 多余，仍全绿放行，直到 R3 独立审稿才被抓住。"
root_cause: 台账机检的设计目标是「数值↔出处行」，没有覆盖「数值↔指标」的语义绑定；图注把四个条件的发现召回并成一串写时，取错一格不会触发任何既有判据。
solution: |
  凡是「一组同结构读数 + 一个指标名」的写法（图注里的指标值列表、表格里的行），都要补一个绑定机检：把每个值逐格对回原文单元格，而不是只验它出现在被引行。本班补了指标↔数值绑定机检（正文四条件行 + 4 条图注 vs 论文表 2/表 4/第 200 行），实测 problems 0。
  当前性验证：跑 .venv/bin/python docs/promotion/receipts/d133research/_metric_binding_133.py 应输出「METRIC BINDING PASS problems 0」；故意把图注里的 81.0 改成 68.0 再跑应输出 FAIL 且指出 alt762:discovery。
evidence: docs/promotion/receipts/d133research/r1_findings_d133.md 之后的 R3 结论（subagent_ff05851bb72a，P1 一条）；docs/promotion/receipts/d133research/metric_binding_d133.json（METRIC BINDING PASS，problems 0）；docs/promotion/receipts/d133research/r5_audit_d133.json（同稿 0 缺失 0 错配 0 多余仍放行过）。
tags: [推广, R5 台账, 图注, 机检盲区]
source: {}
status: active
record_kind: lesson
verification_state: verified
created_at: "2026-12-03T09:16:28.105608+08:00"
updated_at: "2026-12-03T09:16:28.105608+08:00"
---