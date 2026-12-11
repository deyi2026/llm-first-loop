---
title: 批量改稿的字符串替换必须带命中次数断言
scenario: LFL 推广班次写稿后用 Python 脚本做多轮定点改稿（每轮对应一轮独立审稿的发现清单）
root_cause: str.replace 在锚点不匹配时静默返回原串、不抛错；当脚本只做「写回文件 + 打印 patched N edits」时，漏改与成功改动的外部表现相同。
solution: "脚本里对每个替换写成 (锚点字符串, 期望命中次数) 并 assert count == 期望值；锚点尽量取「足够长且上下文唯一」的整句而不是短片段。落盘后再加一道自检：对上一轮的旧写法做 grep 式断言，确认没有残留。凡是「处置表写已改、但稿件里找不到」的条目，先怀疑脚本替换没命中，而不是怀疑审稿人看错。本班实测：R1 轮因锚点写法与正文实际写法不一致，两处替换静默未命中，R2 轮审稿人抓到其中一处 P1，R2 轮改为断言式替换后一次改齐。"
evidence: docs/promotion/receipts/d134research/_patch_md4_d134.py（无断言版）与 _patch_md5_d134.py（断言版 + 陈旧引用自检）；R2 审稿回执 docs/receipts/20261203-daily134-review.json 的 R2 轮 P1 条目
tags: [推广发稿, 改稿, 审稿闭环, 静默失败]
source: {}
status: active
record_kind: lesson
verification_state: verified
created_at: "2026-12-03T13:32:44.897809+08:00"
updated_at: "2026-12-03T13:32:44.897809+08:00"
---