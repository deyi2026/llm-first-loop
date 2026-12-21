---
title: 数值审稿子代理一次塞三步会烧尽轮数：拆任务书+只报计数+给足轮数（45 轮耗尽→80 轮 PASS）
scenario: 2026-12-20 晚班 d184：R1-A 数值审稿任务书一次平铺三件重活（独立重抽并写脚本 + ≥60 条抽检 + 94 条 override 依据逐条核），子代理 45 轮耗尽、exhausted_without_verdict，输出不能当结论；重派 R1-A2 仍做同三件事，但任务书缩成编号三步、写明「只做三件事务必收敛」「≤2000 字符」「每步给计数」并把 max_rounds 提到 80，结果 60 轮内 PASS（resample missing 0/extra 0、60 条抽检 0 失败、override 59/59）。
root_cause: ""
solution: 数值/台账类独立审稿的任务书：① 缩成编号 3 步（重抽对表 / 定数抽样 / override 依据），每步写清计数上限与可接受判据；② 明确输出上限（≤2000 字符、首行 VERDICT、FAIL 只逐条一行）；③ max_rounds 给到 80（一次 45 轮不够）；④ 若首派 truncation/exhausted，按指引重派窄化任务书并提高轮数，不把截断输出当结论。当前性验证：派发前检查任务书是否含编号步骤、输出字符上限与 max_rounds≥80；审稿结束用 subagent_result 核 child_state=completed 且首行有 VERDICT。复现：跑 ls docs/promotion/receipts/d184research/r5_audit_d184.json 应存在且 VERDICT=PASS。
evidence: docs/promotion/receipts/d184research/r5_audit_d184.json；docs/promotion/receipts/d184research/ledger_rows_d184.json；子代理 subagent_3c2d350ffd92（45 轮 truncated）→ subagent_df908a78fc51（60 轮 PASS）。
tags: [推广班, 子代理审稿, 轮数预算, R1-A]
source: {}
status: active
record_kind: lesson
verification_state: verified
created_at: "2026-12-20T20:55:21.691774+08:00"
updated_at: "2026-12-20T20:55:21.691774+08:00"
supersedes: [EXPERIENCE-20261114-审稿子代理任务书过宽会轮数耗尽或模型无输出-改成-n-个定点核对-每题一行-输出上限-后一次收敛, EXPERIENCE-20261201-审稿超窄轮必须写明轮数上限与只报级别-否则子代理会烧尽预算不收敛]
---

判据：重做会避免一次已发生失败的运作规则。本班 R1-A 首派 45 轮耗尽（rounds=45, child_state=truncated, exhausted_without_verdict），按父级指引重派窄化任务书（同三件事 + 输出≤2000 字符 + max_rounds=80）后 60 轮内完成并给 PASS 计数（missing 0/extra 0；60 抽检 0 失败；59/59 override 依据成立）。与此前 20261201 教训（审稿超窄轮写明轮数上限）同向，本卡补充「三步平铺会超预算 → 拆步 + 数字计数 + 输出上限 + 加轮数」的可操作版。当前性验证：派发前检查任务书是否含编号步骤、输出字符上限与 max_rounds≥80；完成后用 subagent_result 读 child_state 与 VERDICT。