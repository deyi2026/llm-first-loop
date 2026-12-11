---
title: 台账自动选行会被论文的列表序号与脚注标号骗到，逐行指定必须按正文内容锚定而非行号
scenario: 推广稿的 R5 数值台账由脚本从正文抽数字 token，再在论文纯文本里自动挑出处行。第 123 期遇到两类假命中：论文里 METR 框架的编号列表第 4 条在纯文本中是一行孤立的「4.」，脚注标号在同一行渲染成「4 4」，数字 token 匹配会把这两种位置当成真读数；而「按正文行号指定」的做法在正文改稿后会整体漂移，指定立即失效。
root_cause: ""
solution: 自动选行先做数字 token 集合比对（把行切成数值 token 再比 core 值），不要用裸子串正则；把论文里的列表序号与脚注标号显式排除；对同一数值在不同正文行含义不同的情况，逐行指定改为按正文内容锚定（用正文行的特征子串做 key，而不是行号），并在论文侧给出手工指定的真实行号；改稿后重跑台账并逐行核对。
evidence: 第 123 期：自动选行把 METR「4 步」挂到论文纯文本第 76 行（内容是孤立的「4.」列表序号）、把「4 种攻击生成方法」挂到第 141 行（内容含脚注标号「4 4」），改为内容锚定后分别落到第 69 行（has four steps）与第 99 行（four attack generation methods），第 117 行（four examples）由英文数词分支命中；修正后台账 101 行、审计 receipts/d123research/r5_audit_d123.json n_missing=0 / n_mismatch=0；实现见 receipts/d123research/_auto_ledger_d123.py 的 LINE_OVERRIDE 与 cores()
tags: [推广班, R5, 数值台账, 出处锚定]
source: {}
status: active
record_kind: experience
verification_state: verified
created_at: "2026-11-29T13:53:49.174774+08:00"
updated_at: "2026-11-29T13:53:49.174774+08:00"
---