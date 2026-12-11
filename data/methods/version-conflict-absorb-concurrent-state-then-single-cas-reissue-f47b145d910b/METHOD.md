---
method_id: version-conflict-absorb-concurrent-state-then-single-cas-reissue-f47b145d910b
name: version-conflict-absorb-concurrent-state-then-single-cas-reissue
description: 多会话共写、带 expected_version CAS 合同的持久 store（goal/checkpoint/状态账本）写入被 version_conflict 拒绝时，回执本身已给出全部定位信息：冲突维度、真实当前版本、并发 owner 及其最近记录摘要。正确路径：停发相同调用 → 对该 store 做一次权威读，取回当前版本与并发方已登记事实 → 把对方状态合并进载荷（本 run 更新的终态事实覆盖对方较旧陈述）→ 以 expected=读到值只重发一次。冲突是 world-state 变更信号，不是可暴力重试的瞬时错误；盲改版本号、原样重发或丢弃对方事实都会产生脏记录或写不进去。
aliases: checkpoint 提交说版本不对怎么办, goal 写入被别的会话抢先改了, expected version 过期写入被拒, 并发写状态冲突先取最新再重发一次, 版本冲突回执里已有最新状态线索
status: candidate
source_model: deepseek/deepseek-v4-flash
source_episode_refs: episode:6aad9d83-5beb-41e2-873f-e148e7a1ef6b:4198:44081ee70d1b7005c6f6
evidence_refs: learning:learn:5d55315d35d1
created_at: 2026-12-02T19:50:13.936208+08:00
updated_at: 2026-12-02T19:50:13.936208+08:00
---
## Trigger
向带 expected_version CAS 合同、多会话共写的持久 store 写 checkpoint/状态记录时，写入被拒且回执 reason_code=version_conflict，给出 expected 与 current_version 的差距、并发 owner 线索及其最近 checkpoint 摘要。

## Discriminator
回执已含全部定位信息：所需未知量（真实当前版本号与并发方已登记的事实）不在任务上下文、无法猜测补值，但被明确指向 store 内一处，一次权威读即可取齐。因此既不是缺字段类拒绝（可从上下文补值后重发），也不是瞬时故障（原样重发必然再撞同一版本）。

## Short path
- 首次写被拒后立即停止原样重发，把冲突回执当状态差分读：expected、current、owner、对方最近记录摘要
- 对该实体做一次权威读（如 get_goal），取回真实当前版本号与并发方已登记的全部事实
- 合并载荷：用本 run 更新的终态事实覆盖对方较旧状态（例如用 'R9 已 FAIL（5 条 NEW-RED）' 覆盖对方 '已启动 R9'），expected_version 设为读到的 current
- 只重发一次；核对回执 recorded 版本与读到值一致、最终内容包含合并事实，即停止

## Stop conditions
- 写入回执确认成功，且 recorded 版本等于上次权威读到的 current_version，无版本间隙
- 重同步后再次冲突，或读到的状态显示本 run 拟记录内容已被对方取代/目标本体已变更 → 停止写入，转入上报或重新裁决，不进入重试循环

## Verification
- recorded 版本等于读取到的 current_version，两次动作之间无他人再写入
- 最终记录是合并视图：既含并发方已成立的事实，也含本 run 的更新终态，无互相矛盾的陈述

## Counterexamples
- 对方记录表明目标本体已变更或被取代（goal 已 blocked/取消、候选线已更换）→ 不应合并重发自己的旧载荷，先重新裁决要记录什么
- 拒绝回执无 reason_code、无 owner、无版本信息（不透明拒绝）→ 判别面缺失，改走只读排查定位原因
- 写入目标是非版本化的 append-only 日志（无 expected_version 合同）→ 不存在冲突对齐问题，直接写即可
- 重同步后短时间内再次冲突（current 快速推进）→ store 处于高竞争，停止重试，改为协调或让位
