---
title: 台账与正文引用的对外指针必须落在版本化目录（docs/receipts/），工作副本目录只作说明
scenario: LFL 推广班（第 129 期）正文与伴生台账里的对外可核指针全部落在 docs/promotion/receipts/ 下，而该目录被 .git/info/exclude 整目录排除，克隆仓库的读者打不开这些回执；独立审稿 R1 判 P2a、R2 再次指出台账副本的「出处」列仍指向被排除目录。
root_cause: ""
solution: 对外指针只落版本化目录：把盘点回执、检索摘要、审计回执、构建回执、台账副本与论文纯文本副本复制到 docs/receipts/（该目录不在任何 ignore 规则内），正文与台账的「出处」列一律改指版本化路径；本机工作副本路径只能在调研说明里以「该目录被 .git/info/exclude 排除、属本机工作副本」的方式出现。
evidence: docs/receipts/20261201-daily129-lfl-inventory.json、20261201-daily129-research-summary.json、20261201-daily129-r5-audit.json、20261201-daily129-build.json、20261201-daily129-sources.md、20261201-daily129-paper-2611.40259v1.txt 六份均存在且被正文/台账引用；自检回执 docs/promotion/receipts/d129research/selfcheck_e_d129.json E2 项 n_rows_pointing_excluded_dir=0；独立审稿 R3' 判 E1-E4 全 OK、PASS。
tags: [promotion, receipts, 可核指针, rule28, docs/receipts]
source: {}
status: active
record_kind: lesson
verification_state: verified
created_at: "2026-12-01T13:40:05.174900+08:00"
updated_at: "2026-12-01T13:40:05.174900+08:00"
---