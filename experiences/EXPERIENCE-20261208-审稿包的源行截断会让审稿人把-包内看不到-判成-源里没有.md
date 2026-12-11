---
title: 审稿包的源行截断会让审稿人把「包内看不到」判成「源里没有」
scenario: 给独立审稿子代理发「预列核对项」审稿包时，父代理把论文源行截断到 200 字符以控制包体积；源行实际 707 字符，审稿人只看到前 200 字符，于是判定「正文新增的第三样背景知识缺乏源行支持」并报 FAIL。
root_cause: ""
solution: 审稿包里的源行要么给全文，要么在截断处显式标注并要求审稿人按「包内可见范围」判定，不要让审稿人把「包内看不到」当成「源里没有」。发现误判后的纠正路径：父代理先打印该行完整原文逐项核对（不是靠印象推翻审稿人），确认表述齐全后再用完整源行重跑单条复核（本班 R2c，1 条，包 2087 字节），由独立审稿人给出 PASS，而不是父代理自证。
evidence: "R2a 回执 subagent_9333539b3259 报「R2-01 FAIL: 包内第133行只显示 schema 经工具市场与 MCP 注册规范公开可得，未出现阈值可知…」；父代理打印 paper_2612.09306v1.lines.txt 第 133 行完整原文（707 字符），四项表述 knows or can estimate / documented defaults / observes the endpoint / strongest non-adaptive 全部 in_line133=True；重跑 R2c（完整源行）回执 subagent_639ea9e25bb2：「R2-01 PASS: 第 133 行完整原文逐项覆盖正文第三样的四点表述…无超出」。"
tags: [审稿包, 子代理, 误判, 源行截断, 推广发布]
source: {}
status: active
record_kind: experience
verification_state: verified
created_at: "2026-12-08T13:49:47.402682+08:00"
updated_at: "2026-12-08T13:49:47.402682+08:00"
---