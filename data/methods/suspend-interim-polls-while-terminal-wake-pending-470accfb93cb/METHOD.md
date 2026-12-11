---
method_id: suspend-interim-polls-while-terminal-wake-pending-470accfb93cb
name: suspend-interim-polls-while-terminal-wake-pending
description: 长时异步 child（审查/子代理/后台任务）等待期的调用节流方法：受理回执已声明 estimated_seconds，且已按协议注册绑定该 child 的终态唤醒之后，回执自带的两个数字（elapsed=deadline−remaining 与 estimated 的比值）足以判定：任何中途 status 轮询或短墙钟 wait 只能再次返回 pending、不缩小任何未知量——wait 的 elapsed 唤醒尤其被回执明示'只表示计时到点'。正确形态：初始 status 确认 pending 后即挂起轮询并收束当前 run；唤醒到达时做唯一一次 status，逐字段核对 child 身份（child_id/候选摘要与受理回执一致）后再分支下游动作。elapsed 追平估计、出现异常回执、或根本没有唤醒机制时才恢复轮询。
aliases: 审查还没出结果先别催, estimated时间没到查status白查, 异步子任务等待怎么省调用, wake没到就别反复干等, 长审查挂起等通知再核
status: candidate
source_model: deepseek/deepseek-v4-flash
source_episode_refs: episode:6aad9d83-5beb-41e2-873f-e148e7a1ef6b:3801:32881de732f7d31e82f6
evidence_refs: learning:learn:82d5ad9aac05
created_at: 2026-12-02T15:14:32.123217+08:00
updated_at: 2026-12-02T15:14:32.123217+08:00
---
## Trigger
异步 child 已受理且回执给出 estimated_seconds/deadline；已注册绑定该 child 的终态唤醒；协议要求的初始 status 已确认 pending——此时产生'再查一次 status 或再 wait 一小段'的冲动。

## Discriminator
用回执自己的数字判信息量：elapsed=deadline_seconds−remaining_seconds。当 elapsed 远小于 estimated_seconds（本集约 193s vs 2385s，<10%）、终态唤醒已绑定、且无任何异常回执时，中途轮询的返回值已被预测为 pending；真正终态会由已绑定唤醒主动送达，轮询不产生新信息。

## Short path
- 启动异步 child，从受理回执抄下 estimated_seconds/deadline 与 child 身份字段（child_id/候选摘要）
- 按协议注册绑定该 child 的终态唤醒，并留存注册回执（schedule/事件 id）作为挂起依据
- 完成协议要求的初始 status 确认 pending 后，停止轮询：不再发起短墙钟 wait+status 循环，保存状态并收束当前 run
- 唤醒到达时只做一次 status，核对 qualification 与 child 身份字段和受理回执逐字段一致
- 按核验后的资格分支推进下游动作（如启动正式门禁）或如实报告阻断

## Stop conditions
- 终态唤醒已触发：单次 status 核验后即分支，不回到轮询循环
- elapsed 已追平或逼近 estimated_seconds/deadline 仍无唤醒：视为异常，主动查询 status
- 出现任何 child 异常/错误/超时回执：立即查询，不受估计时间约束

## Verification
- 唤醒后的唯一 status 回执必须与受理回执逐字段核对 child 身份（child_id/候选摘要），不一致则按新事实重判
- 挂起轮询前确认终态唤醒的注册回执真实存在且绑定该 child，否则不得挂起

## Counterexamples
- 环境没有终态唤醒机制、只能靠轮询：本方法不适用，按协议做有界轮询循环
- 回执无时长估计、或估计为秒级短任务：中途轮询可能真捕到终态，'elapsed≪估计'判别不成立
- 协议本身规定每次轮询消耗预算/需计数回执（预算契约）：按契约轮询，不因'估计未到'拒绝查询
- 已收到失败/超时/错误信号：立即查询，估计时间条件被异常信号覆盖
