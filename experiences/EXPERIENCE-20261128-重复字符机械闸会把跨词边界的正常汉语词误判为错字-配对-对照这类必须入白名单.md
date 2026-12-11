---
title: 重复字符机械闸会把跨词边界的正常汉语词误判为错字：配对+对照这类必须入白名单
scenario: "LFL 推广稿 build 闸用正则 ([\u4e00-\u9fff])\1 检测「可疑重复字符」，把跨词边界的正常汉语词当成错字。例如正文里「配对对照」（= 配对 + 对照）含连续两个「对」，构建脚本直接 AssertionError 失败：suspicious duplicated CJK char: ('配对对照', '对对')。第 121 期（d121）在正文与图注 alt 都用了「配对对照」，构建被硬拦。"
root_cause: ""
solution: "把该跨词组合加入脚本的 LEGIT 白名单并在注释里写清是哪两个词跨边界造成的（本班加 \"对对\" 并注明「配对 + 对照，跨词边界重复，非错字」），而不是改正文去回避正常汉语。白名单只允许加「两个不同词各自合法、在边界处撞字」的组合；新增条目必须写出词源，避免把真错字放进去。当前性验证：先 grep -n '对对' docs/promotion/_d121_build.py 确认白名单条目仍在；复现：跑 python3 docs/promotion/_d121_build.py 应输出 BUILD GATE PASS（当前实测输出 BUILD GATE PASS 与 LFL EDITORIAL GATE PASS pointers=12 claims=4）。"
evidence: "d121 构建回执 docs/promotion/receipts/d121-build.json（BUILD GATE PASS）与脚本 docs/promotion/_d121_build.py 的 LEGIT 段（含 \"对对\" 条目与注释）；构建前一次运行确实以 AssertionError: suspicious duplicated CJK char 失败（见本班执行轨迹）。"
tags: [promotion, build-gate, mechanical-gate, false-positive, chinese-text]
source: {}
status: active
record_kind: lesson
verification_state: verified
created_at: "2026-11-28T20:24:35.231828+08:00"
updated_at: "2026-11-28T20:24:35.231828+08:00"
---