---
title: arXiv 提交日期在三处口径不一致：以 abs 页 dateline 为准并把不一致写进正文
scenario: "LFL 推广第 132 期（2026-12-02 晚班）用 arXiv:2611.36802v1 写稿时发现同一篇论文的提交日期有三个口径：abs 页 dateline 写 [Submitted on 27 Nov 2026]，arXiv 官方检索页的条目显示 Submitted 26 November, 2026，而 arXiv HTML 渲染页的日期块（<div class=\"ltx_dates\">）显示 2026-11-22。三者互不相同，本号未查明原因。"
root_cause: ""
solution: "引用 arXiv 论文提交日期时以 abs 页 dateline 为准（那是 arXiv 自己写的提交历史），并在正文的未核验项里如实登记检索页与 HTML 渲染页的不同读数，不要只挑一个写。HTML 渲染页的 ltx_dates 不是权威提交日期。当前性验证：grep -n 'Submitted on' docs/receipts/20261202-daily132-paper-abs-2611.36802v1.txt 应命中第 13 行；grep -o 'ltx_dates[^<]*' docs/promotion/receipts/d132research/arxiv_html_2611.36802v1.html 应显示 2026-11-22。"
evidence: "docs/promotion/20261202-lfl-daily-132.md 第十二节第二点（登记三处不一致）；docs/receipts/20261202-daily132-paper-abs-2611.36802v1.txt:13 与 docs/promotion/receipts/d132research/arxiv_fetch_log_d132.json"
tags: [arXiv, 论文元信息, 日期口径, 推广班次]
source: {}
status: active
record_kind: lesson
verification_state: verified
created_at: "2026-12-02T20:34:27.111328+08:00"
updated_at: "2026-12-02T20:34:27.111328+08:00"
---