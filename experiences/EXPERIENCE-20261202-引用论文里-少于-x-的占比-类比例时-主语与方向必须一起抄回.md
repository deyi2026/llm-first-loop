---
title: "引用论文里\"少于 X 的占比\"类比例时，主语与方向必须一起抄回"
scenario: "LFL 推广第 132 期（2026-12-02 晚班）写 arXiv:2611.36802v1《Self-Regression-Test》稿件时，论文第 172 行与附录第 842 行写的是 \"Skills with fewer than 64 trajectories use all available ones; at the start of the stream this applies to 41% of skills\"——41% 指的是\"攒不够 64 条轨迹\"的技能占比。正文却写成\"流开始时只有 41% 的技能攒够了 64 条历史\"，方向相反，被独立内容审稿子代理 R1 判为 P2a（数字口径类，发表前必须处置）。"
root_cause: ""
solution: "引用论文中\"少于/低于 X 的占比\"这类比例时，不要只抄数字，必须把主语与方向一起抄回（如\"有 41% 的技能还没攒够 64 条\"）。R5 台账机检只校验数值是否在其出处行字面命中，方向错配不会被拦，必须靠独立审稿或写后自检兜住。当前性验证：grep -n 'fewer than 64' docs/receipts/20261202-daily132-paper-2611.36802v1.txt 应命中第 172 与第 842 行；grep -n '41%' docs/promotion/20261202-lfl-daily-132.md 应只见方向正确的表述。"
evidence: "docs/receipts/20261202-daily132-review.json（round 1 的 F1/F2 条目，P2a=1，处置后 R2 窄复审 PASS）；论文行见 docs/receipts/20261202-daily132-paper-2611.36802v1.txt:172 与 :842"
tags: [推广班次, 论文引用, 数值口径, 内容审稿]
source: {}
status: active
record_kind: lesson
verification_state: verified
created_at: "2026-12-02T20:34:09.926559+08:00"
updated_at: "2026-12-02T20:34:09.926559+08:00"
---