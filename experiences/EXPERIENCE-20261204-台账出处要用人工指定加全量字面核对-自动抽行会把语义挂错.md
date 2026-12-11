---
title: 台账出处要用人工指定加全量字面核对，自动抽行会把语义挂错
scenario: LFL 推广班次的 R5 数值台账环节：需要为正文每个数值登记「出处（论文行或回执路径）+ 观测时间」，并保证出处行确实承载该读数。沿用自动抽行的做法会产生语义错位的出处，而这类错位不会被现有机检发现。
root_cause: ""
solution: "台账出处改为「先查全部候选行 → 人工按语义指定 → 逐行实测该行字面含该值」三步；机检从随机抽 2 条升级为全量出处核对；匹配规则里写明 LaTeXML 抽取残留（零宽空格、\text{}、\,、\%）的清理与千分位归一。"
evidence: verified：台账 docs/promotion/20261204-daily-136-sources.md（128 行）；机检回执 docs/promotion/receipts/d136research/r5_audit_d136.json（VERDICT PASS，211 次出处核对 0 失败）；生成脚本 docs/promotion/receipts/d136research/_make_ledger_d136c.py；候选行查询脚本 docs/promotion/receipts/d136research/_where_d136.py
tags: [promotion, r5-ledger, audit, arxiv, machine-check]
source: {}
status: active
record_kind: experience
verification_state: verified
created_at: "2026-12-04T08:39:07.001770+08:00"
updated_at: "2026-12-04T08:39:07.001770+08:00"
---

背景：第 136 期 LFL 推广班次沿用上一班的 R5 数值台账做法——台账第一列是正文数值，第二列是出处，第三列是观测时间，第四列是说明；机检按「正文数值 token → 台账」双向比对，缺行=REVISE。

问题：上一班用「自动抽行」填出处（先在论文全文里找含该值的行，再优先取正文括注区间内的行），本班一开始照搬，生成出来的台账里出现语义错位：把「5 类危害」归到论文第 52 行（该行只写 83 个任务与跨部门，5 类危害在第 62 行）、「20」的说明引用了不在出处列的第 502 行、「25」的出处列多列了第 605 行（说明只对应另外两行）。这类错位不会触发任何机检告警。

改法：①先用 `_where_d136.py` 逐个数值在论文里按词边界查出**全部**命中行号；②由模型按语义人工指定出处行（可多行），不自动抽；③生成后逐行实测「该行字面含该值」，不通过即 FAIL 并人工改；④把机检从「随机抽 2 条复核」升级为「全量出处核对」。

本班结果：正文数值 124 个 → 台账 128 行；missing 0、extra 0；211 次出处全量核对 0 失败；随机抽 2 条实开来源复核均命中。

注意：口径上还需把 LaTeXML 抽取残留（零宽空格、\text{}、\,、\%）的清理写进匹配规则，否则「98.1 %」这类带空格写法会误判为未命中。

验证：机检回执 docs/promotion/receipts/d136research/r5_audit_d136.json VERDICT PASS（n_missing=0, n_extra=0, n_paper_line_checks=211, n_paper_line_fail=0）。