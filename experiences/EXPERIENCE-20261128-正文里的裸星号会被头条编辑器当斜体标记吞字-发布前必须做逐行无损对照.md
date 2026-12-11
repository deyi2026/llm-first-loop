---
title: 正文里的裸星号会被头条编辑器当斜体标记吞字：发布前必须做逐行无损对照
scenario: LFL 推广稿正文里出现裸星号（本班是转述论文的通配规则 rm -rf * 与 rm *），用 ClipboardEvent('paste') 注入头条 ProseMirror 后，编辑器把两个 * 之间当成斜体标记，整段文字被吞掉：编辑器字数 10429、图注数 4、h1 数 9 全部正常，VERIFY GATE 也 PASS，只有逐行无损对照（编辑器正文 vs 预览抽屉正文）才暴露——50 条实义行探针里第 61 行整段 missing（missing 1/1，verdict=DIFF）。
root_cause: ""
solution: 写稿阶段避免裸星号：转述通配规则时改成文字描述或等义表述（本班改成「存下一条更宽的 rm 规则，它盖过了 operator 那条只禁 rm -rf 的规则」），不要把 * 放进正文。发布链里必须保留「编辑器 vs 预览抽屉逐行无损对照」这道闸（missing 0/0 才算 SAME），因为字数、图注数、h1 数这些计数闸抓不到这种丢字。当前性验证：先 grep -n '\*' docs/promotion/20261128-lfl-daily-121.md 确认无裸星号；复现：跑 python3 docs/promotion/receipts/d121research/_d121_preconfirm_check.py 应输出 n_missing_in_panel=0、n_missing_in_editor=0、verdict=SAME。
evidence: d121 无损对照回执 docs/promotion/receipts/d121research/_d121_preconfirm_check.json（首次 missing 1/1、verdict=DIFF，改写后 missing 0/0、verdict=SAME）；改写记录 docs/promotion/receipts/d121research/_fix_star_d121.py；重粘后编辑器 VERIFY 回执在 docs/promotion/receipts/d121-toutiao-local.json。
tags: [promotion, publish, toutiao, content-loss, preconfirm, markdown]
source: {}
status: active
record_kind: lesson
verification_state: verified
created_at: "2026-11-28T20:45:52.655857+08:00"
updated_at: "2026-11-28T20:45:52.655857+08:00"
---