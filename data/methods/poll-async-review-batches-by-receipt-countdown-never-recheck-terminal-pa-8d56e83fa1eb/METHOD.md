---
method_id: poll-async-review-batches-by-receipt-countdown-never-recheck-terminal-pa-8d56e83fa1eb
name: poll-async-review-batches-by-receipt-countdown-never-recheck-terminal-pass
description: 多批次异步审查/子代理并行推进时，每张非终态回执自带的时间预算字段（remaining_seconds、attempts 等）本身就是『下次该查的时刻表』：窗口未走完前重查同一批，必然返回同一种 pending，唯一变化是剩余秒数递减——纯零信息调用。终态回执含批次序号+候选内容指纹，一旦写入账本即永久关闭该项。按倒计时安排阻塞等待、按账本补位新批次、终态只记一次，全部关账后再做一次联合消费。把本类场景约三分之一的无信息重复查询压到每窗口至多一次。
aliases: 还在跑别急着刷结果, 等多久再查子代理, 倒计时到点再问一次, 审完一批就销账不再查, 重复查同一批次浪费调用, 多批次审查进度账本
status: candidate
source_model: deepseek/deepseek-v4-flash
source_episode_refs: episode:6aad9d83-5beb-41e2-873f-e148e7a1ef6b:4015:c81823fdbb33e58a35c3
evidence_refs: learning:learn:33bab0cb87e0
created_at: 2026-12-02T16:52:59.361705+08:00
updated_at: 2026-12-02T16:52:59.361705+08:00
---
## Trigger
多个审查批次/子代理异步并行且需逐批核验 status；回执为非终态 pending 并显式携带 reason=review_still_running 与 remaining_seconds/deadline 等时间预算字段（且 attempts 保持为 0），同时已收到部分批次的终态 PASS 回执需要防止重复核验。

## Discriminator
当时已可见的两类事实：① pending 回执自带 remaining_seconds=N 且 attempts=0——在 N 窗口走完前重查该批只可能得到同一种 pending，本集每张 pending 均如此，字段间唯一差异是剩余秒数递减；② 每张终态回执含 batch_index+candidate_sha256，足以唯一记账关闭该批；重复核验已记账批次不产生新信息（系统 repeat_guard 已两次提示同一精确调用已第 3 次执行）。

## Short path
- 受理每批后，把『该批何时可能有终态』的唯一依据定为回执里的时间预算字段，不立即补查状态
- 收到 pending 回执→读取 remaining_seconds，安排一次覆盖该窗口的阻塞等待，窗口内对该批不再发查询
- 收到终态回执→立刻把 batch_index+candidate_sha256+qualification 写入任务账本一次，此后该批零复查
- 每关闭一批即按在途上限补位下一未启动批次，保持流水不空转
- 账本显示全部批次终态 PASS→执行一次联合消费与远端核验，停止所有轮询

## Stop conditions
- 账本记录全部批次均为终态 PASS→进入联合消费，轮询全部停止
- pending 回执缺失任何时间预算字段（无 remaining/estimated/deadline）→倒计时调度对本 child 失效，改用终态唤醒注册或固定粗粒度退避
- 某批终态为 FAIL/拒绝→停止补位流水，转入失败处理分支

## Verification
- 每个非终态批次在每个倒计时窗口内至多一次状态查询；同 reason 同 attempts 的 pending 回执不得对同一批连续出现
- 已记账的终态批次复查次数为 0（repeat_guard 类『第 N 次执行』告警应为零）
- 联合消费前核对账本：批次数齐全且每条含 candidate_sha256 与 qualification
- 对比 run 级 duplicate_calls 计数（本集基线约 16/43）应显著下降

## Counterexamples
- pending 回执不含任何时间预算字段：无法推导下次查询时刻，倒计时调度失效，应改用绑定 child 的终态唤醒或粗退避
- 审查可能秒级快速失败（材料/参数校验错误）或用户要求尽早中止：等满窗口会延迟失败暴露，受理后应早查一次或订阅错误事件
- 被审对象可能被外部写者改动、或审查可被外部取消：状态变化不再受 child 自身时间线约束，外部事件到达时必须立即复查而非等倒计时
- 单个短时异步操作（几十秒级）：一次阻塞等待即可，多批账本调度属不必要开销
