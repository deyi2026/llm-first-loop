---
title: 审稿包的证据范围必须覆盖核对单元的全部成分-只给数字所在行会判出成批假-fail
scenario: LFL 推广第 143 期（2026-12-06 午班）内容审：审稿包 v2 把核对单元收窄到单个成分后，仍有 A 组 16 处、B1 组 10 处判 FAIL，理由都是「证据未支持正文该句的其他成分」。
root_cause: 生成包时按「数字所在行」取证据，而不是按「核对单元的全部可核成分」取证据。例如正文句含「gpt-4o-mini 在 10 次运行里 9 次把名单放进供应商文件夹」，证据只给了含 9 of 10 的那一行，缺了建立 gpt-4o-mini 与该案例对应关系的上一行、以及「供应商每晚同步」的另一处出处。
solution: 生成审稿包时，证据范围按核对单元的成分取：把该成分依赖的上下文行（主语建立行、条件定义行、口径限定行）一并内联；生成后跑一次成分级校验——核对单元里每个可核成分（主体、条件、数值、口径）都必须能在证据块里找到对应文本，找不到就扩证据或拆单元。
evidence: 第 143 期审稿回执 docs/promotion/receipts/d143research/review_results_d143.json 的 package_defects_fixed 第 1 条；A01/A02/A04/A05/A21/A24 等条目在补证据范围后重审全部 PASS（子代理回执见 STATUS-20261206-daily143.md 第 6 节）。
tags: [审稿包, 证据范围, 假FAIL, 内容审, 推广班次]
source: {}
status: active
record_kind: lesson
verification_state: verified
created_at: "2026-12-06T13:59:09.436748+08:00"
updated_at: "2026-12-06T13:59:09.436748+08:00"
---