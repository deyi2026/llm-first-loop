---
title: 台账「区间内字面命中」仍会同值不同义：图注大区间与表格竖排行必须逐值 OVERRIDE
scenario: "LFL 推广班的 R5 伴生数值台账用「正文行标注的出处区间内搜索字面含该值的第一行」绑定出处。本班（181 期）自建自查只筛 ADJACENT/GLOBAL（区间外命中），结果 R1-A 判出 20 条区间内错绑：正文第 67 行图注「MELON 静态 5 对」绑到 paper:457（MELON 行 Qwen 无攻击效用 82.5 里的 5）、「CausalArmor 静态 11 对」绑到 paper:430（spotlighting 行 Gemma 自适应 11/40）、图 994 的「ATTRACK Qwen 无攻击效用 80.4%」绑到 paper:546（citation only 行攻击下效用 80.4）、正文第 107 行新增的「6 对只读工具」绑到 paper:734（in 7, 6 and none）。"
root_cause: 生成器在正文行标注的出处区间内搜索「字面含该值的第一行」，同值不同义时仍会绑到区间内另一处同值；自建自查只筛区间外命中（ADJACENT/GLOBAL），区间内命中被判为 LITERAL 直接放过。
solution: |
  ① 小数值与中文数词 token 额外要求出处行含对应英文数字词或序数词（one/two/three、first/second/third），否则列为可疑；② 图注行给的是大区间（如第 419 行到第 572 行）时，逐值显式 OVERRIDE 到精确行，不依赖区间搜索；③ 表格式论文（Table 1/2 竖排展开成行文本）里的孤立数字行（如「0 |」「2 |」）必须 OVERRIDE，因为行文本把同一行的列标签与数值拆到不同行，区间搜索会跨列错绑。
  当前性验证：跑 `python3 docs/promotion/receipts/d181research/_sanity2_d181.py` 应输出 CN_TOKEN_SUSPECT 行供逐条复核；跑 `python3 docs/promotion/receipts/d181research/_r5_audit_d181.py` 应得 MISSING=0 EXTRA=0 SRC_FAIL=0 VERDICT=PASS。
evidence: 本班 R1-A 独立逐条核对判出 20 条 FAIL（PASS 267 / FAIL 20），全部是区间内字面命中但语义不同；父代理自建的 _sanity2_d181.py（只对中文数词 token 要求出处行含英文数字词）复现出 7 条，其余由 R1-A 逐条判出。修正后 R5 审计重抽 270 值 0 缺 0 多余、出处复核 278 条 0 失败。
tags: [R5台账, 同值不同义, 区间内错绑, 推广班, OVERRIDE]
source: {}
status: active
record_kind: lesson
verification_state: verified
created_at: "2026-12-19T14:04:21.036353+08:00"
updated_at: "2026-12-19T14:04:21.036353+08:00"
---