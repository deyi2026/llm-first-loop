---
method_id: running-child-receipt-becomes-backoff-wait-not-repoll-689d27cc6c54
name: running-child-receipt-becomes-backoff-wait-not-repoll
description: 等待异步子任务（委派独审、后台 job）结果时，非终态回执（child_state=running/尚未结算/『可稍后再次查询』）本身就是等待信号：子任务的进度粒度与其委托工作量的时间尺度同阶，秒级原样重发同一查询是可预测的 no-op。正确做法：首次查询确认已创建并取状态+id；随后把已观测状态和时间写入 task_state 账本（防中断丢失，也阻断重复探索）；用阻塞 wait 按预期完成时长等待并逐次拉长间隔，只在 wait 返回后再查询；收到终态回执即停止处理；逼近次数/租约上限时改走 steer 或升级，而不是紧密循环。本集 3 次连续同查询触发 repeat_guard 后才改为 60→90→120s 等待，反事实可省约 4 次空转调用。
aliases: 子代理还在跑别一直刷查询, 子任务轮询要退避拉长间隔, 可稍后查询就是先等待再问, 轮询太频繁触发 repeat_guard, 用 wait 等子任务完成别连续重查
status: candidate
source_model: glm/glm-5.3-flash
source_episode_refs: episode:e9269691-b09a-44e7-ad22-5c1fe4997231:1197:8351880d4f67e071fad7
evidence_refs: learning:learn:5a79b3aaaf1f
created_at: 2026-11-26T23:54:45.790377+08:00
updated_at: 2026-11-26T23:54:45.790377+08:00
---
## Trigger
正在等待异步子任务（如委派的独审 subagent）产出，已收到非终态回执：child_state=running、『尚未结算；可继续父级工作、steer 或稍后再次查询』。

## Discriminator
回执已完整回答了当前未知量——子任务已创建且仍在运行、刚起步不久；而委托工作的已知规模（多维审查、多工具多轮）决定其进度粒度是分钟级。因此秒级间隔的原样重查在发出前即可预测返回相同状态；『可稍后再次查询』是等待指令，不是立即重查指令。

## Short path
- 先查询一次，确认 child 已创建并记录 state+id（区别于『未创建需重发射』的分支）。
- 收到首个非终态回执时，把『child id+state+观测时间+下次检查计划』写入 task_state 账本，作为本轮对子任务状态的唯一权威记录。
- 发出一次阻塞 wait，时长按预期完成时间估计（首查 60~90s）。
- wait 返回后再查询一次；若仍 running，按 90→120s 逐步拉长间隔，不连续原样重发。
- 收到终态回执（completed/failed）立即停止等待并处理结果。

## Stop conditions
- 查询返回终态（completed/failed），转入结果处理。
- wait 次数或 run 租约上限逼近，改用 agent_message steer 或升级，不再紧密轮询。
- 回执出现 cancel_requested=true 或任何取消/终止信号。
- 等待时长已数倍超出预期完成时间且无状态变化，转入子任务失败分诊而非继续加长等待。

## Verification
- wait 之后的下一次查询应显示状态变化或终态；两次查询之间的同签名重复调用 ≤1 次。
- 本 run 未触发 repeat_guard 类重复护栏；账本中有该 child 的已核状态与时间戳记录。
- 最终消费的子任务结果回执中的 child_id 与账本记录一致，未混入重复发射出的第二个 child。

## Counterexamples
- 查询已返回终态或失败回执——直接处理结果，不得套用等待-退避。
- 任务书明确定义了轮询预算契约（等待参数+次数上限，每次查询消耗预算）——按该契约阻塞计数，不自行退避。
- spawn 超时后拓扑回执显示 active_children=none（child 根本未创建）——这是重发射分支，进入等待轮询只会空等不存在的任务。
- 需要改变子任务行为（纠偏、补充输入）而非单纯等完成——用 steer 发消息，等待无法替代。
