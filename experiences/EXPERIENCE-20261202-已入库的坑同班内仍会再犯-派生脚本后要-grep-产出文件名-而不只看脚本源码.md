---
title: 已入库的坑同班内仍会再犯：派生脚本后要 grep 产出文件名，而不只看脚本源码
scenario: "LFL 推广第 132 期（2026-12-02 晚班）当天两次命中同一个坑：把上一班脚本 sed 派生成本班脚本时，`sed 's/d131/d132/g'` 改不到 \"daily131\" 形态的文件名。20:31 审稿回执一度写成 docs/receipts/20261202-daily131-review.json；20:38 公网验收回执再次写成 20261202-daily131-public-verified.json。后一次发生在本班已经把该坑登记为经验卡（EXPERIENCE-20261101-推广-sed派生脚本…须grep双检，并已做一次 adapted 记录）之后 20 分钟内。"
root_cause: ""
solution: "\"已入库的坑\"不会因为建了卡就自动不再踩：派生脚本后必须逐个 grep 产出文件名（不是只看脚本源码），因为错名只在运行后的回执文件里暴露。当前性验证：ls docs/receipts/ | grep daily132 应只出现 20261202-daily132-*；ls docs/promotion/receipts/ | grep d132 应只出现 d132-*，不应出现 daily131/d131 形态的 d132 期文件。"
evidence: "docs/promotion/receipts/20261202-daily132-public-verified.json（修正后）与 docs/receipts/20261202-daily132-review.json（round 1/2 记录）；两次命中分别发生在 20:31 的审稿回执文件名与 20:38 的公网验收回执文件名"
tags: [推广班次, sed派生, 回执命名, 重复命中]
source: {}
status: active
record_kind: lesson
verification_state: verified
created_at: "2026-12-02T20:37:30.325541+08:00"
updated_at: "2026-12-02T20:37:30.325541+08:00"
---