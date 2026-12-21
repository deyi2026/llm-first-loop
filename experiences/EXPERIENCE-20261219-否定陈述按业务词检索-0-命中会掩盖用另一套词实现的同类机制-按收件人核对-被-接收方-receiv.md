---
title: 否定陈述按业务词检索 0 命中会掩盖用另一套词实现的同类机制——「按收件人核对」被「接收方/receive_id/白名单」证伪
scenario: 第 180 期第十四章要写「LFL 没有按收件人核对授权的实现」，按收件人、地址簿、名册、发件箱、假名、EMAIL_ 六个词检索 src/llm_loop 全部 0 命中，于是写成结论。R1-C 独立审稿指出该结论过宽：src/llm_loop/introspection/tools_feishu_outbound.py 有接收方白名单——发送前核对 receive_id 是否在 FEISHU_OUTBOUND_ALLOWED_USERS 集合内、默认拒绝、空集合不再放行所有人、显式逃生阀放行并记审计、审计用 _mask_id 把 receive_id 脱敏成前后各保留 4 个字符、模块默认禁用；实现用的词是「接收方 / receive_id / 白名单」，不是「收件人 / recipient」。
root_cause: 检索词取自业务表述（收件人、地址簿、名册），实现侧用的是接口参数与配置名（接收方、receive_id、FEISHU_OUTBOUND_ALLOWED_USERS、_mask_id）；两套词表不重合时，0 命中会被误读成「不存在」。
solution: 下全称否定前，除了按业务词检索，还要按实现侧的功能词反向检索一遍（receive_id、allowed_users、mask_id、白名单、outbound、send、preflight），命中后判读它是不是同一件事；把「最接近的一处」如实写进正文，并把否定收窄到真正成立的范围。本班改为「没有找到在脱敏日志之后核对智能体联系的人是否就是用户点名的人的实现」，并写明白名单是发送前的一道闸、不是论文那种独立解析点名者再与提交目的地对照的回执。
evidence: R1-C 结算回执第 12 条判 FAIL（结论过宽）；修订脚本 docs/promotion/receipts/d180research/_revise_r1c_d180.py；父代理自行读源码复核 tools_feishu_outbound.py 第 4、6-8、45-47、50-65、68-70、115-119、271-272、276-297 行与 feishu/rest.py 第 46-48、89-104 行；R2 复审确认第 178 行六个子主张与代码一致，R3 全量复审 P0=0/P1=0。
tags: [否定陈述, 全称否定, 检索词, 审稿, LFL落点]
source: {}
status: active
record_kind: lesson
verification_state: verified
created_at: "2026-12-19T08:48:14.360007+08:00"
updated_at: "2026-12-19T08:48:14.360007+08:00"
---