---
title: 台账 OVERRIDE 应按特征串定位而非硬编码 md 行号，否则改稿后整表失效
scenario: "LFL 推广班的 R5 台账生成器用 OVERRIDE 表修正「同值不同义」锚定。153 期的写法是 OVERRIDE = {(md行号, 值): (文件, 行)} 硬编码。本班 R1 审稿后做了 20 处 md 替换、2 处拆段，行号整体漂移；父代理在重建台账前发现按行号硬编码的表会整表失效。"
root_cause: "OVERRIDE 的语义是「这一行的这个值应该锚到这个出处」，绑定的是正文内容而不是行号。153 期按 (md 行, 值) 硬编码，本班 R1 修订插入/拆段后行号整体漂移，整张 OVERRIDE 表会静默错位或失效。"
solution: "把 OVERRIDE 改成按「特征串 + 值」定位：OVERRIDE_BY_NEEDLE = [(特征串, 值, 文件, 行), ...]，生成时遍历该表，取第一个「值相等且特征串出现在该 md 行」的条目。特征串取该行最具辨识度且不会随改稿漂移的片段（如「判定用单侧 CUSUM」「每 100 次交互 20 个问题单位」「与 0.7/2.2/0.9/1.7」）。OVERRIDE 前仍保留 fail-closed 断言「该行字面含该值」，断言不过即拦下生成器。当前性验证：先 grep -n 'OVERRIDE_BY_NEEDLE' docs/promotion/receipts/d154research/_make_ledger_d154.py 确认已改为特征串定位，再 python3 docs/promotion/receipts/d154research/_r5_audit_d154.py 应得 verdict=PASS 且 n_missing=0。"
evidence: 本班 9 条 OVERRIDE（md87 的「3」→687、md93 的「1」→718、md93 的「100」→717、md99 的「0.7」→827、md111 的「3」→840、md127 的「0.7」→336、md127 的「1.7」→480、md157 的「0.7」→336、md159 的「0」→1011）跨两次改稿与一次拆段全部稳定命中；R5 审计 r5_audit_d154.json VERDICT PASS（196 行、缺 0、多余 0、196 次出处复核 0 失败）；回执 _patch_r1b_d154.py、_make_ledger_d154.py
tags: [推广班, R5台账, OVERRIDE, 同值不同义, 改稿漂移]
source: {}
status: active
record_kind: experience
verification_state: verified
created_at: "2026-12-10T09:14:18.356568+08:00"
updated_at: "2026-12-10T09:14:18.356568+08:00"
---