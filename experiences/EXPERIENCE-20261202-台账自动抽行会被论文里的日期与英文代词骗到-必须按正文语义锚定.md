---
title: 台账自动抽行会被论文里的日期与英文代词骗到，必须按正文语义锚定
scenario: 第 131 期 R5 台账机检显示 0 缺 0 错配，但独立审稿人逐条实开后发现：数值 28 被自动归到论文第 319 行的日期「02-28」（真值在第 327 行的 R1 合并请求数），数值 1 被归到第 635 行的「We read every one」（真读数在第 657 行「Exactly 1 closed after」），中文数词行「两次」指向第 273 行（真句在第 274 行）。
root_cause: ""
solution: "台账自动抽行只能当候选，不能当结论：对被引区间内的命中行逐条实开、按正文语义确认承载该读数；对被否定的自动行显式丢弃（脚本里维护 DROP_AUTO），必要时按内容锚定手工指定行号（MANUAL_ROWS）；机检通过后仍要由独立审稿人核短数字与表格读数。当前性验证：跑 `python3 docs/promotion/receipts/d131research/_ledger_d131.py` 应输出 VERDICT: PASS 且 missing/extra/mismatch 全 0，再 `grep -nE '^\| (28|1|两次) \|' docs/promotion/20261202-daily-131-sources.md` 确认这三行的出处行号分别是 327、657、274。"
evidence: docs/promotion/STATUS-20261202-daily131.md 第 6 步（R3 发现 P2a-13/P2a-14、P2b-15/P2b-16）；台账 docs/promotion/20261202-daily-131-sources.md 现值 28→327、1→657、两次→274
tags: [promotion, R5, ledger, citation]
source: {}
status: active
record_kind: experience
verification_state: verified
created_at: "2026-12-02T14:04:36.431876+08:00"
updated_at: "2026-12-02T14:04:36.431876+08:00"
---