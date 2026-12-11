---
title: 发稿前必须查已发历史主题，而不只是查当期稿件：同论文重复会毁掉一整班
scenario: "推广班次开工选题后，写稿期间或投稿前才发现该论文/选题本号以前发过：第 133 期（2026-12-03 早班）初选 arXiv:2611.34934v1，写完稿后只读刷新头条作品管理页才发现本号 2026-11-29 13:39 已发布第 123 期《漏报率从 0.5% 到 23.0%，取决于攻击剧本怎么写》，用的正是同一篇论文。"
root_cause: 查重动作只覆盖了「同名同正文」，没有覆盖「同一论文/同一选题的历史发布」；而历史发布不在当期作品管理页的首屏卡片里，只能靠编号清单或标题关键词回溯。
solution: |
  发稿前把查重做成两层：一层查当期作品管理页（有无同名同正文），一层查历史已发主题——列出近 40 期 STATUS 用过的 arXiv 编号作查重清单，再按论文/选题去比对，而不是只查当期卡片。本班据此放弃初选论文，改用未被发过的 arXiv:2611.33612v1 重写全文（不是换标题的二次发布）。
  当前性验证：grep -rn 'arXiv:2611.34934' docs/promotion/STATUS-*.md 应能看到第 123 期的记录；grep -c 'arXiv:2611.33612' docs/promotion/STATUS-*.md 在第 133 期 STATUS 落盘前应为空。
evidence: "docs/promotion/receipts/d133research/cards_refresh_d133.json（只读刷新读到 11-29 13:39 同题文章）；docs/promotion/STATUS-20261129-daily123.md（确认为第 123 期、用 arXiv:2611.34934v1）；docs/promotion/STATUS-20261203-daily133.md 第 0 步与「教训入库」段。"
tags: [推广, 选题查重, 发稿, 头条号]
source: {}
status: active
record_kind: lesson
verification_state: verified
created_at: "2026-12-03T09:16:19.003741+08:00"
updated_at: "2026-12-03T09:16:19.003741+08:00"
---