---
method_id: queue-entry-cas-conflict-reread-preconditions-single-retry-1200f9852436
name: queue-entry-cas-conflict-reread-preconditions-single-retry
description: 对共享合并队列条目做 expected_version 型 CAS 写时，若入队回执里持久化快照与计算块不一致（enqueued.last_preflight={} 而 preflight 块已 pass），即系统异步写者即将回填条目、手头 version 已易过期：confirm 前先重读队列取当前 version 并复核安全前提（slot 仍空、本项 ready_for_confirm、stale=false）。撞到 version_conflict 时它判别的是'条目被并发推进'而非动作失效：重读一次，前提不变则以新 version 单次重试；前提被破坏（他人持槽/变 stale）则按边界停止上报，绝不重投 submit 或盲抢。
aliases: 合并队列确认报版本冲突怎么处理, 抢槽前先刷一遍队列状态, 乐观锁版本对不上, 回执里的版本号过期了, 机检回填顶掉条目版本
status: candidate
source_model: glm/glm-5.3-flash
source_episode_refs: episode:a880e99e-9067-4ac2-9159-0f4fa3fb97ee:108:00118bd2dde16971712c
evidence_refs: learning:learn:71a9eaaecad9
created_at: 2026-12-01T17:13:02.404035+08:00
updated_at: 2026-12-01T17:13:02.404035+08:00
---
## Trigger
任务要求用 expected_version 对共享合并队列/账本条目做 CAS 确认写（如 lane_queue_confirm 抢槽、lane_update 挂 verify_ref），且该条目存在系统侧异步写者（preflight 回填、状态机推进），早前回执里的 version 可能已过期。

## Discriminator
入队回执中持久化快照与计算块不一致：enqueued.last_preflight={} 为空，而回执另有完整 preflight pass 块——说明条目落库快照早于机检结果，version 在下一次 CAS 前几乎必被系统写者推进（本集 1→3，时间戳 17:09:38.245→.343 可证）；version_conflict 回执本身也是判别信号：条目被并发推进≠动作非法。

## Short path
- 提交后先比对回执内两个视图：enqueued 快照字段（last_preflight/version）vs preflight 计算块是否一致
- 不一致即视手头 version 为易过期值：下一次 CAS 写前先 lane_queue_status 取当前 version、slot_holder、本项 status/stale
- 复核安全前提未变：槽仍空闲、本项仍 ready_for_confirm、stale=false
- 以刚读到的 version 执行一次 confirm
- 若仍 version_conflict：再重读一次并重走前提复核+confirm；任何一步发现前提被破坏→停止上报

## Stop conditions
- confirm 成功进入 merging（或该工作流的授权目标终态）
- 重读显示前提被破坏：slot 被其他 lane 持有、本项 stale/closed/verify 失效——按任务边界停止并上报，不重试、不重投、不抢回
- 连续两次 version_conflict 且重读无法解释推进来源——上报人工，不做第三轮盲试

## Verification
- 成功回执的 entry.version 与紧邻状态读数一致，slot_acquired_at/slot_owner 归属本队列项
- 冲突回执→重读回执→成功回执三者的 version 严格递增、可对账
- 成功后 entry.last_preflight 已回填且 verdict=pass（机检证据落在条目本体而非仅回执）

## Counterexamples
- 单写者资源：条目无系统异步回填时，回执 version 即权威，直接 CAS，写前预读纯属多余动作
- 冲突/拒绝回执给出确定性原因码（stale、verify 失效、base 落后）：这不是版本竞态，重试无益，应走对应修复或停止路径
- 重读发现槽已被他人持有：正确动作是按'不干预其他 lane'边界停止上报；此时'以新版本再试一次'本身就是违规
- 一次性登记动作（如 lane_queue_submit）不适用本方法：version_conflict 语义属于条目更新型 CAS，不代表 submit 可重发
