---
title: 图注 alt 的出处括号必须覆盖图内每一个读数的真实来源行——只列「主出处」会被判 P2a
scenario: 推广稿的图注 alt 里带出处括号（如「图注为论文第 58 行、第 85 到 86 行与第 91 行的示例」），但图内还画了别的读数（攻击者能力、分域区间 4.8%–14.3%、9/35 对 21/33 等），出处括号没列这些读数的来源行。
root_cause: ""
solution: 画图时把「图内出现的每一个读数 → 它的来源行」列成一张对照表；生成 alt 时用这张表拼出处括号，而不是只写主要出处。当前性验证：发布前 grep 绘图脚本里的每个读数字面量，逐个在论文纯文本里确认其来源行已出现在对应 alt 的括号里，缺一条就补一条再发。
evidence: 第 125 期 R1 审稿抓到 P2a：fig726 alt 未列第 93 行（攻击者能力）、fig727 alt 未列第 481 到 483 行（分域区间）、fig729 alt 未列第 590 到 593 行（9/35 对 21/33）；处置后 R2 复核三处已解决。回执 docs/promotion/receipts/d125research/_d125_reviewpkg_r2.md B 段。
tags: [推广, 配图, 图注, 审稿, 出处指针]
source: {}
status: active
record_kind: experience
verification_state: verified
created_at: "2026-11-30T08:51:16.192476+08:00"
updated_at: "2026-11-30T08:51:16.192476+08:00"
---