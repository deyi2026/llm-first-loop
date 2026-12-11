---
method_id: pending-human-escalation-cap-identical-polls-then-prescribed-blocker-fal-198737084530
name: pending-human-escalation-cap-identical-polls-then-prescribed-blocker-fallback
description: 动作被人工审批门禁拦截、escalation_wait 连续返回逐字相同的 pending（人工未处理）回执时，重复轮询已无法缩小『何时批准』这个未知量——人工延迟无界且不随查询次数改变。把连续 2~3 次内容零变化的 pending 回执当作轮询预算耗尽的判别信号：先完成唯一有用的并行动作（把冻结命令与真实阻断回执写入账本，使批准后可零推导续跑），随即执行任务指令里已预设的卡点预案（引用真实审批回执产出收束报告、Goal 保持 active），而不是继续空转等待。对照：后台机器任务（退出码必然到来）的有界等待不适用本卡。
aliases: 审批一直没人批要等到什么时候, 卡在人工批准上空转轮询, 升级单迟迟不批如何交代, 凌晨无人在班时的卡点处理, 无进展等待改出收尾报告
status: candidate
source_model: glm/glm-5.3-flash
source_episode_refs: episode:90c63e89-f509-4036-b59a-5073aa5eb5e5:3599:4fe705438c5e5f86373f
evidence_refs: learning:learn:7382b8787922
created_at: 2026-11-27T06:29:17.659702+08:00
updated_at: 2026-11-27T06:29:17.659702+08:00
---
## Trigger
写动作需人工审批/升级令牌，escalation_wait 连续多次返回内容逐字相同的『pending（人工未处理）』回执，无进度变化、无 ETA。

## Discriminator
两条当时已知事实：（1）回执文本自身已标明 pending 属人工未处理——延迟无界、与查询次数无关，且部分回执明确给出替代出路『可再次等待，或向用户说明后改期』；（2）任务指令开头即预设了卡点预案『如有卡点返回真实审批/任务/候选回执，Goal 保持 active』。二次轮询后这两条事实均已在场，足以把『还要等多久』缩成『按预案收束』，无需任何事后信息。

## Short path
- 提交一次精确有界审批前，先把命令文本与边界冻结进账本（供批准后零推导续跑）
- escalation_wait 第一次：区分『立即批准』与『人工未见』
- 第二次仍 pending 且回执给出『向用户说明后改期』类替代项：确认延迟为人工无界，停止轮询
- 完成唯一有用的并行动作：把冻结命令+真实 pending 回执写入 task_state 账本
- 按指令预案产出收束报告：引用真实 request_id 与冻结命令 ref，Goal 保持 active 后结束本轮

## Stop conditions
- 回执变为 approved：消费 grant，回到原链路继续
- 回执变为 rejected/expired：按其语义处理，不重发被拒命令
- 连续 2~3 次逐字相同 pending：轮询预算视为耗尽，触发预案收束
- 回执内容出现任何实质变化（状态/备注/处理进展）：新信息出现，计数重置

## Verification
- 收束报告引用真实 pending 的 request_id 与已冻结命令的账本 ref，可供续跑者直接恢复
- 无令牌状态下未尝试任何被阻断的写动作
- 会话/goal 按指令保持未关闭，账本+回执足以独立续跑

## Counterexamples
- 后台机器任务的等待（如全量测试后台作业，退出码与 FAILED 实文必然到来）：应继续有界轮询至终态，不得用 2~3 次上限截断——同一 run 中此类作业合法等待十余次才完成
- pending 回执带实质进展变化（排队位、处理备注、部分批准）：每次查询都在缩小未知量，固定上限不适用
- 指令未定义卡点预案、阻断步骤在关键路径上且无其它可做之事：应以一次有界询问用户代替自动收束，但轮询仍须设上限
- 第一次等待即批准：直接消费 grant 继续，永远不会进入本方法
