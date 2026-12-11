---
method_id: cas-version-conflict-reread-authoritative-current-single-retry-b2b02a99ff63
name: cas-version-conflict-reread-authoritative-current-single-retry
description: 对 CAS/乐观锁保护的受管动作（队列槽 confirm、lane 版本更新、deployment generation 等）提交后收到 version_conflict 类拒绝、回执自含 expected 与 current（或明示'先重读权威 status'）时：冲突回执本身就是当前事实快照，正确取值不在任务上下文（上下文持有的 expected 已过期）。先做一次且仅一次权威重读：既取最新版本，又核对语义状态未变（条目状态/head/base/stale 与本意图一致）；然后以回执 current 携带既有其余参数重试原动作一次。再冲突即存在真实并发写者，停止重试转查 owner。不要拿上下文旧版本原样盲重发（会循环冲突），也不要因单次冲突升级询问或重跑整个流程。
aliases: 乐观锁冲突先重读最新状态再重试, 队列单被并发改了怎么办, 版本号过期提交被拒, generation 冲突不等待直接用回执重试, 确认动作报并发冲突怎么处理
status: candidate
source_model: glm/glm-5.3-flash
source_episode_refs: episode:4d443578-66bf-4154-b0ef-0dd286411702:2606:99716102807cdbcb6f1e
evidence_refs: learning:learn:a658f8c25401
created_at: 2026-12-10T04:15:58.983377+08:00
updated_at: 2026-12-10T04:15:58.983377+08:00
---
## Trigger
CAS 保护的受管写入/确认动作返回 version_conflict / generation 冲突类拒绝，且拒绝回执自含 expected 与 current 两个版本值，或明示需先重读某个权威状态工具。

## Discriminator
冲突回执在当时已给出三条事实：current=权威最新版本、命名的重读入口（如 lane_queue_status/status）、'已被并发修改'的定性。这把 {原样重发旧版/重新入队/宽排查并发原因/等待询问} 的候选空间缩成单一动作——一次重读；且重读回执中的 status/head/base/stale 字段进一步确认这次只是版本推进、语义未变，使重试安全。

## Short path
- 从冲突回执机械提取三样：expected、current、命名的权威重读入口
- 做一次且仅一次权威重读：取最新版本，同时核对语义状态（条目仍为本意图所需状态、head/base 未变、stale=false）
- 语义未变 → 以 current 版本加既有其余参数重试原动作一次
- 重试回执成功即停止；仍失败则按新拒绝码分流，不再盲试

## Stop conditions
- 重试成功、进入下一流程状态（如 merging/confirmed）即停止
- 以重读所得 current 重试仍冲突：判定存在活跃并发写者，停止重试，转查 slot owner/租约/写者身份
- 重读发现语义状态已变（stale=true、base 被推进、状态已流转）：这不是单纯版本刷新，按真实状态走对齐/重评流程
- 拒绝码为具名缺失字段而非版本冲突：改走'拒绝即差分、按上下文补字段重发'的姊妹模式

## Verification
- 重试回执 ok 且其 version 与重读所得 current 一致，动作进入预期下一状态
- 重读回执的关键语义字段（status、head_sha、base、stale）与首次提交意图一致，未夹带静默变更
- 同一过期载荷未被原样重发超过一次；未产生重复入队或重复副作用动作

## Counterexamples
- service_control 类非终态 owner/barrier 冲突：拒绝与版本号无关，重试版本无用，需 release/adopt 或等待 requester 退出
- 拒绝是具名缺失参数（如 repo_root 未配置）：取值在任务上下文即可补齐，属补字段重发模式，无需重读 store
- 重读显示 base 已被他人推进或凭证不再覆盖新树：需正规 lane 对齐/证据复用裁决，不是版本号刷新能解决
- 本 run 对该 store 整体无写权限（统一 unauthorized 码）：任何版本重试都会再拒，应升级凭证层而非重试
