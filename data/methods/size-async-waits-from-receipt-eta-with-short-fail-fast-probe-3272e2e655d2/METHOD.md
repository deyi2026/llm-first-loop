---
method_id: size-async-waits-from-receipt-eta-with-short-fail-fast-probe-3272e2e655d2
name: size-async-waits-from-receipt-eta-with-short-fail-fast-probe
description: 等待异步门禁/后台作业时，轮询节奏应由最近一次回执自带的时间元数据（预计耗时/剩余秒/截止时间）决定，而不是固定短周期循环：受理后先做一次短探测以捕捉快速失败与环境错；仍运行则按剩余时间整段等待；醒来只查一次状态，并用新回执的 remaining 重算下一段；终态一到立即转入下一步动作。可把十几轮 no-op 唤醒压到每个作业 2~3 次，不再空耗轮次。
aliases: 轮询节奏由剩余时间决定, 异步作业等多久再查一次, 按预计耗时整段等待, 别用固定周期空转轮询, 门禁异步等待策略, 剩余秒数当等待时长
status: candidate
source_model: glm/glm-5.3-flash
source_episode_refs: episode:83179e63-a587-4572-b471-aab9a38ce37e:2186:980142cd3ac2a4373fbb
evidence_refs: learning:learn:9cc6cea46054
created_at: 2026-11-30T14:51:30.073869+08:00
updated_at: 2026-11-30T14:51:30.073869+08:00
---
## Trigger
已通过受管入口提交异步作业（独立审查/CI 门禁/后台子代理），唯一待定未知量是『是否到达终态』，且受理或 pending 回执显式携带 estimated_seconds/remaining_seconds/deadline_seconds 类时间预算字段。

## Discriminator
回执明示的时间预算本身就是排程器：本集受理回执已给出预计约2092s（deadline约2615s），pending 回执又给出剩余约2237s，『下次何时查询』当时已是可计算值；模型却按固定120s循环等待，产生6次重复no-op唤醒，并在360s处触发 repeat_guard——典型的『已拿到足够结果仍继续再确认』。

## Short path
- 受理回执含时间预算：先等一个短探测段（本集120s即可捕获秒败），未知量=作业是否快速失败
- 探测显示仍运行→按 min(剩余秒或预计耗时减余量, 本会话等待/租约上限) 发起整段等待
- 醒来只发一次状态查询：pending→用新回执的 remaining 重算下一段；终态→立即停止等待
- 终态回执到手即转入下一门禁步骤或汇报，不再补任何等待

## Stop conditions
- 状态回执到达终态（PASS/FAIL/done）——停止等待，直接执行下一步
- remaining_seconds 已小于一个探测段——做最后一次短等待后必查
- 等待段数明显超过回执预算允许的次数——视为异常信号，转查失败原因而非继续等

## Verification
- 每个被等待作业的 no-op 唤醒次数≤2~3，且等待总秒数与最近回执的预计/剩余时间同量级
- 时间预算已知后不再出现同参数重复等待（repeat_guard 不再命中）
- 首个短探测段的输出被真实检查：快速失败（如 exit=1 的静态门禁拒绝）应在该段内即被发现并处置

## Counterexamples
- 回执不含任何时间元数据——discriminator 缺失，退回固定或递增周期，不要臆造等待时长
- 会话存在 child 租约上限或单次等待参数上限（本集回执注明『主会话无租约上限』正反衬此约束的存在）——超长整段等待可能爆租约，须按上限切块
- 作业的部分输出会改变下一步决策（如需尽早发现沙盒/环境类失败）——保持短探测节奏，长等反而延迟处置
- 截止驱动的重试/重排窗口流程——一次过晚的长等可能直接错过窗口
