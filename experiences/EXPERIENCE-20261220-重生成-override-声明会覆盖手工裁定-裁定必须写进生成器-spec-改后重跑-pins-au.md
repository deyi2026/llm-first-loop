---
title: 重生成 override 声明会覆盖手工裁定：裁定必须写进生成器 spec，改后重跑 pins→audit 整链
scenario: 2026-12-20 晚班 d184：r5_audit 抓到 L47 的 0.0039（论文表原文 .0039 无前导 0）应改 OVERRIDE；我先 patch 了 override_decl_d184.json。随后为刷新改稿后的锚点重跑 mk_ov184.py（其 spec 里该条仍是 LITERAL），生成物被覆盖回 LITERAL，r5_audit 再次 VERDICT=REVISE（SRC_FAIL=1）。把补丁重新打上并整链重跑（pins→mk_ledger→r5_audit→build）后 PASS。
root_cause: ""
solution: "override 裁定（kind/src/note）只写在生成 spec 里（单一数据源），不要只对生成物 JSON 打补丁；任何改稿/改生成器后按顺序整链重跑并只看最后的 VERDICT：pins → mk_ledger → r5_audit → build gate → trim；锚点随 md 行文本变化时用生成器重算 anchor，不手写行号。当前性验证：grep -c '\"kind\": \"OVERRIDE\"' docs/promotion/receipts/d184research/override_decl_d184.json 应为 15，且 docs/promotion/receipts/d184research/r5_audit_d184.json 的 VERDICT 应为 PASS。复现：改稿后依次跑 _pins_d184.py（应 PROBLEMS=0 NEED_REVIEW=0）与 _r5_audit_d184.py（应 VERDICT=PASS）。"
evidence: docs/promotion/receipts/d184research/r5_audit_d184.json（最终 VERDICT=PASS，SRC_FAIL=0）；docs/promotion/receipts/d184research/override_decl_d184.json；docs/promotion/receipts/d184-build.json（BUILD_GATE=PASS）。
tags: [推广班, R5, override_decl, 单一数据源]
source: {}
status: active
record_kind: lesson
verification_state: verified
created_at: "2026-12-20T20:55:22.741418+08:00"
updated_at: "2026-12-20T20:55:22.741418+08:00"
---

判据：重做会避免一次已发生失败的运作规则。本班两处实例：(a) 0.0039 → OVERRIDE 的手工 patch 被重跑生成器覆盖（spec 仍 LITERAL），audit 立刻 REVISE；(b) 改稿后 override anchor（line.strip()[:40]）变化，需要由生成器按当前 md 重新计算。正确做法：把裁定固化进生成器 spec，改完按 pins→mk_ledger→r5_audit→build→trim 全链重跑并核 VERDICT。当前性验证：grep -c '"kind": "OVERRIDE"' docs/promotion/receipts/d184research/override_decl_d184.json 应为 15；打开 docs/promotion/receipts/d184research/r5_audit_d184.json 核 VERDICT=PASS。