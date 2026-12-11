---
title: 跨期派生脚本后必须 grep 回执输出路径，dailyNNN 这类形态不会被 dNNN 替换覆盖
scenario: LFL 推广班每期都从上一期的脚本派生本班脚本（sed 替换 dNNN→dNNN+1）。第 152 期派生公网验收脚本 `_d152_public_verify.py` 时，sed 规则只覆盖 `d151`→`d152`，而回执输出路径里写的是 `20261209-daily151-public-verified.json`（`daily151` 不是 `d151`），结果首跑把本班的公网验收回执写进了上一期的文件名下。
root_cause: ""
solution: "派生脚本后必须核对回执输出路径与本班期号是否一致再跑：`grep -n 'daily1[0-9][0-9]' docs/promotion/_dNNN_public_verify.py` 应只出现本期期号。若已跑错，`mv` 回执到正确文件名并回改脚本里的路径，然后重读回执确认 item_id 是本篇的 PGC ID（内容本身通常没错，只是文件名错）。同理适用于 build / publish / poll / pgc 等所有派生脚本的输出路径。当前性验证：派生后先 `grep -c 'dNNN' <脚本>` 与 `grep -n 'dailyNNN' <脚本>` 两条都跑，确认无上一期残留；复现：跑 `DNNN_ITEM_ID=<pgc> python3 docs/promotion/_dNNN_public_verify.py` 应得 ALL_PASS True 且回执文件名含本期期号。"
evidence: 第 152 期（2026-12-09 午班）：`_patch_pubverify_d152.py` 派生脚本首跑把回执写到 `docs/receipts/20261209-daily151-public-verified.json`；父代理 `mv` 为 `20261209-daily152-public-verified.json` 并回改脚本路径（grep 计数 1）；重读回执确认 item_id=7717173695965430310、all_pass=true、n_probes=204。回执路径：docs/promotion/receipts/d152research/_patch_pubverify_d152.py、docs/receipts/20261209-daily152-public-verified.json
tags: [推广班, 脚本派生, sed替换, 回执文件名, 公网验收]
source: {}
status: active
record_kind: experience
verification_state: verified
created_at: "2026-12-09T13:50:19.706256+08:00"
updated_at: "2026-12-09T13:50:19.706256+08:00"
---