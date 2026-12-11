---
title: arXiv API 403 时改用官方检索页倒序翻页加本地日期过滤
scenario: LFL 推广班次的 arXiv 调研环节：export.arxiv.org/api/query 返回 HTTP 403（Fastly 拦截），且 arXiv 检索页的日期过滤参数实测不生效
root_cause: ""
solution: "不退到通用搜索引擎，改用 arXiv 官方检索页 https://arxiv.org/search/：带 order=-announced_date_first 倒序翻页（size=50），按每条结果自带的 Submitted 日期在本地过滤出目标窗口；解析时取标题、作者、摘要、Comments、Subjects 并按 arXiv id 去重。实测本班 8 组检索、窗口 2026-11-18 至 12-02、候选池 490 篇。"
evidence: docs/promotion/receipts/d130research/research_d130c.log（8 组检索 in_window 计数与 past_window 停止）；docs/receipts/20261202-daily130-research-summary.json（method 字段记录倒序翻页 + 本地日期过滤）；curl 实测 export API 三种 UA/Accept 组合均 403、arxiv.org 本体 200
tags: [arxiv, 调研, 403, 检索降级, 推广班]
source: {}
status: active
record_kind: lesson
verification_state: verified
created_at: "2026-12-02T09:02:42.402348+08:00"
updated_at: "2026-12-02T09:02:42.402348+08:00"
---