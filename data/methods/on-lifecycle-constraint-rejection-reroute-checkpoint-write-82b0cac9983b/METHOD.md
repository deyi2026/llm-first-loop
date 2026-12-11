---
method_id: on-lifecycle-constraint-rejection-reroute-checkpoint-write-82b0cac9983b
name: on-lifecycle-constraint-rejection-reroute-checkpoint-write
description: 安全收口/检查点退出需要持久化账本时，对 lane/goal checkpoint 等记账目标的写入或状态迁移被约束类回执拒绝（version_conflict 附 current、终态不可逆如 closed→verifying、目标不存在或非活动），该回执是对目标生命周期状态的权威宣告，不是瞬时错误。version_conflict 的『重读后用 current 重试』只在重读仍显示可写时成立；若重读暴露终态，该通道即死：停止对该目标的一切写入与迁移（不得为让写入合法而尝试重开），也不在下一个同样未核生命周期的目标上重复同类探测，改为把完整账本改路由到任务书点名的状态无关备用通道（task_state），拒绝回执原文与非终态 job 保留态一并作为事实写入账本；备用通道成功回执到手后立即交接并结束 Run。省掉终态重开尝试和对非活动目标的失败探测。
aliases: lane 写入被拒怎么办, checkpoint 目标存不进去, version_conflict current 已过期, constraint_violation 重开被拒, closed 之后还收到拒绝回执, 退出交接账本落哪里
status: candidate
source_model: glm/glm-5.3-flash
source_episode_refs: episode:90c63e89-f509-4036-b59a-5073aa5eb5e5:3282:5f9a150714c5e7988f09
evidence_refs: learning:learn:3128ab81ff14
created_at: 2026-11-26T22:04:55.451825+08:00
updated_at: 2026-11-26T22:04:55.451825+08:00
---
## Trigger
安全收口/检查点退出中持久化账本或 checkpoint；对记账目标（lane 更新、goal checkpoint）的写入或状态迁移返回约束类拒绝回执：version_conflict 且附 current 值、constraint_violation 声明终态不可逆（如 closed→verifying）、『目标不存在或非 active』；同时任务书/指令点名了备选持久通道（如 checkpoint/task_state）。

## Discriminator
拒绝回执的 reason 是状态宣告而非瞬时故障：version_conflict 的 current=9>expected=5 说明目标已被并发写者推进，须重读核状态；constraint_violation 直接点名『终态不可逆: closed → verifying』；checkpoint 拒绝自述『目标不存在或非 active』。这些事实在当时的回执里就已可见，一次重读即可把『往哪个目标持久化』从逐个试的多个记账目标收窄到指令点名的备用通道。

## Short path
- 被拒时先逐字读回执 reason 与附带的 current 值，当作该目标权威当前状态
- 按 version_conflict 提示做一次重读：若目标仍开放可写，用 current 原通道重试
- 若重读暴露终态或非活动：停止对该目标的一切写入与状态迁移，不尝试 closed→verifying 类重开
- 把完整账本（HEAD、文件清单、非终态 job_id 与未决态、拒绝回执原文、恢复入口）整体改路由到指令点名的状态无关备用通道
- 备用通道返回含可取回 state_ref 的成功回执后，输出交接摘要并自然结束 Run

## Stop conditions
- 备用持久通道成功回执到手且 state_ref 可取回
- 所有非终态后台 job 保留真实 job_id 与未决状态，不强杀、不重启动、不标 PASS
- 拒绝回执（终态、非活动目标）已按原文记为事实，未强行改写任何状态

## Verification
- 账本中含拒绝回执原文（lane 终态、goal 非活动等）与非终态 job 记录
- trace 中不存在对已确认终态目标的迁移尝试或重复写入
- 恢复入口能用 state_ref + 分支/HEAD 重开 lane 并定位工作树

## Counterexamples
- version_conflict 但重读显示目标仍开放可写：这是普通并发覆盖，应按回执建议用 current 重试原通道，不得据此放弃主通道
- 回执原因是超时/网络类瞬时故障、无任何状态宣告：按普通重试逻辑重试原目标，本方法不适用
- checkpoint 被拒仅因 id 写错且正确活动 goal 已知：应改写到正确 goal，而非降级到 task_state
- 任务书只点名唯一持久通道、无备用通道：不可改路由，须按回执 reason 升级用户裁决
