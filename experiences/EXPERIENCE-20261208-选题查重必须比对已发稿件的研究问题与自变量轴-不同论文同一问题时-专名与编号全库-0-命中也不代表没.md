---
title: 选题查重必须比对已发稿件的研究问题与自变量轴：不同论文同一问题时，专名与编号全库 0 命中也不代表没写过
scenario: "第 150 期（2026-12-08 晚班）初选 arXiv:2612.09551v1《I Told You Not To: Coding Agents Break Owner Rules They Can Still See》。按既有口径做了三层查重：全库 arXiv 编号基线（146 个 md、206 个已用编号）、主题词全库命中（owner rule / rule file / visible rule / ask me before 全部 0 文件）、6 个候选编号全库提及 0 次——三层都「干净」。直到标题级扫描才发现 2026-11-03 第 57 期《你交代的规矩，AI 聊着聊着就不听了》（arXiv:2611.03223）已经写过同一研究问题与同一自变量轴（规则在上下文里是否被遵守、规则送达渠道、压缩策略）。若照初选写稿，就是一期主题重复稿。"
root_cause: 查重口径只覆盖「同一篇论文」与「同一个专名」，没有覆盖「不同论文但同一研究问题与同一自变量轴」这一类主题重复。
solution: "查重在「编号 + 专名 + 主题词」三层之外必须再加一层：把候选论文的「自变量 + 因变量」压成一句话（这篇操纵的是什么、测的是什么结果），拿这句话去比对已发稿件的标题与开头引用块，而不是只比专名。实操上先跑一次标题级关键词扫描（对 docs/promotion/*-lfl-daily-*.md 的 # 标题行），再人工读最近 10 期标题；命中同构研究问题即换题，不要等写完再换。换题后必须同步作废上一候选的全部机制与探测事实（见跨论文断言归属卡的 adapted 用法）。"
evidence: docs/promotion/receipts/d150research/topicdup_d150.json（6 候选编号全库提及 0）、topicdup2_d150.json（owner rule/rule file/visible rule/ask me before 均 0 文件）、_fetch_paper_d150.out 的 TOPIC_DUP 段（标题级扫描命中第 57 期）、adj_d150.json（第 57 期标题与章节：规则合规 × 上下文压缩 × 送达渠道）、_research_d150.out（候选池与已用编号基线）
tags: [推广, 选题查重, 主题重复, arXiv]
source: {}
status: active
record_kind: lesson
verification_state: verified
created_at: "2026-12-08T20:36:11.173507+08:00"
updated_at: "2026-12-08T20:36:11.173507+08:00"
---