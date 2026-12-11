---
title: 非正文段审稿包必须内联证据-否则审稿人无法判定只能全-fail
scenario: LFL 推广第 143 期（2026-12-06 午班）B2（非正文段：标题/引用块/图注/参考来源/标签）与 B3（两类夸大专扫）首版审稿包只给了正文片段与判据、没有内联任何证据，20 条核对项全部判「缺证据无法判定」。
root_cause: 把「非正文段」误当成「不需要证据的格式审」，只写了判据（是否含未测写成已验证、是否区间取端点），没给证据块；审稿人只能按「证据缺失」判 FAIL，等于这 20 条一次有效审稿都没做。
solution: 非正文段同样要给证据块：标题给论文结论行（如 seven of the nine models 所在行）、引用块给论文元数据回执字段（abs.license、html.lines、pdf 抽取字段）、图注给它自述的论文行区间、参考来源给回执字段与指针原文、标签给正文对应主题的证据。
evidence: 第 143 期 R1 的 B2 包 10 条全 FAIL、B3 包 12 条 FAIL（理由均为缺证据）；补证据后 R2/R3 的 N01-N10 与 S01-S20 全部 PASS，回执 docs/promotion/receipts/d143research/review_results_d143.json。
tags: [审稿包, 非正文段, 标题, 图注, 夸大扫描]
source: {}
status: active
record_kind: lesson
verification_state: verified
created_at: "2026-12-06T13:59:09.878375+08:00"
updated_at: "2026-12-06T13:59:09.878375+08:00"
---