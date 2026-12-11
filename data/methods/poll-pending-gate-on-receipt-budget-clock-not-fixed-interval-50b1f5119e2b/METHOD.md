---
method_id: poll-pending-gate-on-receipt-budget-clock-not-fixed-interval-50b1f5119e2b
name: poll-pending-gate-on-receipt-budget-clock-not-fixed-interval
description: 异步门/子代理查询返回 pending 且回执带数值预算时钟（remaining_seconds、estimated_seconds、attempts）时，回执本身已给出预计完成时刻：elapsed=deadline−remaining，终态预计在 estimated 附近出现。在该点之前重发同一 status 查询几乎必然仍 pending，属零信息重复（本集 remaining 525.3s vs estimated 278.3s、attempts=0 时连发 3 次同查询，直到 repeat_guard 提示才补记账本）。正确做法：读完首个 pending 回执即把已核事实+未决+下一步写入 task_state（长等待可恢复），用有界等待把下一次查询推迟到预计完成点附近；仅当回执出现状态变化（attempts 递增/部分结果）才提前查询。回执无时钟字段时回退到既有的有界阻塞等待纪律，不适用本方法。
aliases: 审查还没出结果别一直刷状态, 按预计耗时安排下次查询, pending 回执里带着倒计时, 长等待前先把进度记进账本, 同一条状态查询连发几次才算重复, 异步审查等待窗口做什么
status: candidate
source_model: deepseek/deepseek-v4-flash
source_episode_refs: episode:0420304a-f3e2-48c2-a5b4-e89d5a45c019:24:2a479271198b88bbc633
evidence_refs: learning:learn:400ba3e3e3d5
created_at: 2026-11-29T12:13:19.579017+08:00
updated_at: 2026-11-29T12:13:19.579017+08:00
---
## Trigger
准备对异步门/子代理重发同一 status/结果查询，且最近一次 pending 回执携带数值预算时钟字段（remaining_seconds / estimated_seconds / attempts）。

## Discriminator
首个 pending 回执中 remaining_seconds 仍远大于 0 且 attempts=0，而 start 回执已给出 estimated_seconds（本集：剩 525.3s vs 预计 278.3s）：elapsed=deadline−remaining≪estimated ⇒ 该窗口内重发同一查询在知识上必然仍 pending、零信息增益。该数值事实在第二次轮询决策之前已可见，满足 knowledge-at-time。

## Short path
- 发起 start 后按协议做首次有界 status 查询
- 读 pending 回执预算时钟：elapsed=deadline_seconds−remaining_seconds，预计完成点≈estimated_seconds；判断 elapsed 是否已接近该点
- 若远未到：先完成本 run 必需的持久化记账（task_state 写已核事实+引用+未决+下一步），再进入有界等待
- 到预计完成点附近才重发同一查询；期间不重发任何零信息同查询
- 回执出现新信号（attempts 递增、部分结果、终态）立即按新信息行动；终态则读取 child 结果并出报告

## Stop conditions
- 回执到达终态（qualification=PASS/FAIL 等）：停止轮询，读取最终结果
- pending 回执无数值预算时钟字段：本方法前提不成立，回退到协议固定有界等待节奏
- remaining_seconds 已不足以覆盖 estimated_seconds：超时/重试临近，按协议上限节奏轮询并准备超时路径

## Verification
- 对账重复口径：同一查询的成功重复次数应从按最小等待间隔外推的 ⌈estimated/interval⌉ 次降到 ≤2 次（本集 3→1）
- 长等待开始前账本已写入且含未决+下一步；终态报告与回执字段一致（child_id/coverage_chain/qualification/findings）

## Counterexamples
- 回执只有『仍在运行』类文字、无 remaining/estimated 数值：无法计算完成点，应按既有有界等待纪律轮询，不套用本卡
- 任务书要求按固定节奏产出进度心跳，轮询本身就是交付物：不得为省调用拉长间隔
- 操作极短，estimated < 单次有界等待时长：直接每轮查询即可，无需按钟调度
- 回执显示 attempts 递增或已产出部分/中间结果：新信息已出现，立即查询，不等预计完成点
