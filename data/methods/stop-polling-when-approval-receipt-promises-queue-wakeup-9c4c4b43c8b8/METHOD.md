---
method_id: stop-polling-when-approval-receipt-promises-queue-wakeup-9c4c4b43c8b8
name: stop-polling-when-approval-receipt-promises-queue-wakeup
description: 向人工审批队列提交请求后，同步等待超时回执若为 pending 且明确承诺「批准后由队列唤醒」，该承诺即把终态获取方式定为系统推送：继续同步轮询是零信息增益的重复动作。正确动作是立即停止轮询，把已核事实、request_id、冻结的申请内容与批准后逐步接续序列写入 task_state/checkpoint，注册一个有界兜底定时器（防唤醒机制失效），再向用户如实汇报唯一阻塞。与『异步子代理轮询预算』卡互补：那边回执提示可再查→继续有界轮询；这边回执承诺推送→收口等唤醒。本集区分信号是第二次 pending 回执逐字出现『批准后由队列唤醒』，此后仍多等约两轮、直到外部 repeat_guard 提醒才收口，属于靠机械兜底而非自身判别收尾。
aliases: 审批一直pending别空等, 队列会自动唤醒就别反复查, 等Owner批准卡住怎么收口, escalation等待别空转, 人工审批pending正确姿势
status: candidate
source_model: glm/glm-5.3-flash
source_episode_refs: episode:d1fee8e0-a62f-4807-a41f-df2e865fe8b6:4097:45193ede09d65776a0c9
evidence_refs: learning:learn:2c603d85c823
created_at: 2026-12-09T23:52:02.452470+08:00
updated_at: 2026-12-09T23:52:02.452470+08:00
---
## Trigger
提交人工/Host 审批请求（host_access_request / escalation_wait 类）后，同步等待超时或复查返回 pending 状态，需要决定继续轮询还是收口。

## Discriminator
pending 回执文本中逐字出现『批准后由队列唤醒』类推送承诺（而非模型推断）——终态信息将由系统主动送达，任何额外轮询都不产生新信息、也无法加速批准。

## Short path
- 审批请求已登记（有 request_id），首轮同步等待超时属正常，不视为失败
- 做一次有界复查确认 pending 与回执语义（给人工响应留一个窗口）
- 逐字读回执：出现队列唤醒/自动接续承诺 → 立即停止发起下一轮等待
- 把已核事实+request_id+冻结申请内容+批准后逐步序列写入 task_state/checkpoint
- 注册一个有界兜底定时器（防唤醒失效）后如实汇报唯一阻塞，结束本轮

## Stop conditions
- 回执变为已批准/已拒绝等终态 → 按批准后序列立即执行或重新规划，不再等待
- 回执无唤醒承诺且明确提示可继续查询 → 切换为有界轮询预算分支
- 审批绑定 ttl/deadline 即将到期 → 到期前以相同冻结内容重发，不干等唤醒
- 兜底定时器到点仍 pending → 如实汇报阻塞，不新增空转轮次

## Verification
- 确认回执中的推送承诺是逐字文本，不是语义推断或默认假设
- task_state/checkpoint 同时含 request_id、冻结申请内容、批准后接续序列三要素
- 兜底 schedule 已注册且到期行为明确（复查状态，而非盲目重发请求）

## Counterexamples
- 回执只说「人工未处理，可稍后再次查询」而无任何唤醒/推送机制：轮询是唯一信息通道，应按预算继续有界轮询
- 授权 grant 有短 ttl 且自批准时刻起算：干等唤醒可能错过消费窗口，需在到期前主动复查或重发
- 等待对象是长任务执行结果而非审批队列、系统无完成推送：继续轮询才正确
- 回执仅报 pending、未提及唤醒方式：此时一次复查仍有信息增益，停止判据尚未成立
