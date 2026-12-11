---
method_id: size-async-waits-from-recorded-prior-duration-when-budget-absent-73646db4332a
name: size-async-waits-from-recorded-prior-duration-when-budget-absent
description: 等待无计时预算回执的异步 job/审查时，若本 run 已从持久化状态取到同一命令上一轮在同一 target 的耗时记录，就以它定等待块大小：按历史耗时的 0.5~0.7 一次等一大块，而不是循环重发小默认增量（如 120s）。本集门禁上轮约 18 分钟已知，仍发了 8 次 120s wait，工具调用一半是空转轮次并多次触发 repeat_guard；同样信息 2~3 次等待即可拿到。回执自带预算时应改用既有的『按预算定等待』方法。
aliases: 后台任务轮询间隔怎么定, 门禁重跑要等多久, repeat_guard 重复调用提示, 120 秒超时等待循环, 没有预估时长时定等待块
status: candidate
source_model: glm/glm-5.3-flash
source_episode_refs: episode:a01b2fac-e88d-4664-9a09-bf7e0c1c9ee1:3147:596d0c1c93de2b0b0205
evidence_refs: learning:learn:bc81d9223f33
created_at: 2026-12-03T21:46:36.299873+08:00
updated_at: 2026-12-03T21:46:36.299873+08:00
---
## Trigger
异步 job/审查处于非终态，回执未暴露 estimated/remaining/deadline 等计时预算，而本 run 已从持久化状态取回同一命令上轮真实耗时；模型在连续重发相同的小默认等待，空转轮次/重复调用计数持续增长（repeat_guard 反复触发）。

## Discriminator
发出等待时已知的两条事实：①非终态回执不含任何计时预算字段；②持久化状态记录了同命令上轮耗时（约 18 分钟：20:44 启动、~21:02 终态 exit=1）。任一条都足以在等待前框定期望时长、放大单个等待块；repeat_guard 第 2 次触发本身就是『空等无信息增长』的机械信号。

## Short path
- 启动/接手异步 job 后先收集计时证据：回执的预算字段；缺失则查持久化状态里的同命令历史耗时
- 把 pending 的 job id 与期望时长写入任务账本一次（repeat_guard 触发时的正确响应是记账，不是原样重发）
- 按历史耗时的 0.5~0.7 一次 wait 一大块，并尊重任务书规定的等待尺寸/次数上限
- 非终态返回时先自问『证据是否修正了时长估计』，未修正才发下一次等待
- 终态返回后用权威 job_output 对账退出码与逐步摘要，记录真实终态并停止

## Stop conditions
- 拿到终态回执，退出码与逐步摘要对账一致并已落账本
- 新证据修正了时长估计或暴露挂死，按当前证据重新定块再等
- 任务书规定的轮询上限已到

## Verification
- 该 job 的空转唤醒轮次 ≤ ⌈历史耗时/等待块⌉+1（本集约 3 次即可，而非 8 次）
- 终态结论出自权威 job_output/终态回执（exit=0、五步摘要、全量 pytest 绿），不是从非终态回执推断
- 账本对 job/child/覆盖链与终态只记一次，无重复探索条目

## Counterexamples
- 全新命令：既无预算也无历史耗时，没有可定标的证据，适度探针节奏是正确默认
- 任务书/回执明确规定了等待尺寸或次数上限：合同优先，估计再长也不擅自放大等待
- 需要快速反应（疑似失控作业要尽快中止、用户在交互等待）：大块等待牺牲反应时延，应保持小块
- 中途回执已修正时长估计（如日志显示已到最后一步）：按当前证据定块，不沿用陈旧历史值
- 回执自带 estimated/remaining 等权威预算字段：走既有『按预算定等待』方法，不用本卡的历史耗时分支
