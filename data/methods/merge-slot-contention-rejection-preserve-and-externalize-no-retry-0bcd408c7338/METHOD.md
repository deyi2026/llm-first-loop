---
method_id: merge-slot-contention-rejection-preserve-and-externalize-no-retry-0bcd408c7338
name: merge-slot-contention-rejection-preserve-and-externalize-no-retry
description: 对共享串行合并队列做 confirm/CAS 推进时，返回的不是版本冲突或条目无效，而是资源竞态类具名拒绝码（全局串行槽已被他人 lane 持有）：回执同时回显本条目原样（version/status/stale/preflight 未变），即证明阻塞在外部持槽方而非本方条目。此时动作空间收敛为：不重试（重试无法改变外部持有状态，且持有常以天计）、不代行 abort/done、不改账本，队列原样保留；用一次包含精确回执、持槽者身份与最小合法后续步骤的上报完成收口，释放权交还持槽方授权链。与 version_conflict 的『重读＋单次重试』分支互补，按 reason_code 类别分流：竞态类=保全＋外部化；冲突类=重读＋条件重试。
aliases: 合并槽被别人占了怎么办, 提示槽忙要不要重试, 别人的任务卡住合并队列, 确认被拒但我的条目没坏, 等持槽方清理别抢
status: candidate
source_model: minimax/MiniMax-M4
source_episode_refs: episode:edb5895a-15dd-4903-bba6-4b9850b0ccd5:8875:86b7e9dc13931124f8dd
evidence_refs: learning:learn:126fdd9450c8
created_at: 2026-12-08T22:55:43.479506+08:00
updated_at: 2026-12-08T22:55:43.479506+08:00
---
## Trigger
门禁型推进调用（expected_version CAS 类 confirm）返回资源竞态类具名拒绝码（如 merge_slot_busy，全局串行槽被他人队列项持有），且任务书预声明了该拒绝的分支处理，或回执回显本条目未被改动。

## Discriminator
当时即可见的判别事实：拒绝码指向全局资源而非本条目——回执 entry 块仍为 version 原值、status=ready_for_confirm、stale=false、四机检 pass，且 holder 块给出可与独立实核一致的外部持槽者身份（持槽已跨天、main 未动）；说明重试不可能改变外部持有状态，只有持槽方授权链的合法清理能解锁。

## Short path
- 按任务书用当前权威 version 做单次 confirm；未知量：本条目能否进入合并层。
- 回执返回竞态类拒绝码：先按 reason_code 分类——资源被他人持有，还是 CAS/条目自身无效。
- 核对回执 entry 块未被改动（version/status/stale/preflight）→ 确认阻塞在外部；未知量：谁持槽、清理归谁授权。
- 停止推进：不重试、不夺槽、不对持槽者条目执行 abort/done、不改账本；队列原样保留。
- 一次性外部化上报：精确回执＋持槽者身份＋槽释放后仅再 confirm 一次（用届时新读 version，若 main 前进则改走重提交）；持久化通道被门禁拒绝时只在对话内出回执。

## Stop conditions
- 回执显示本条目自身失效（stale=true、机检 fail、version 不符、needs_human）→ 切换到对应 CAS 重读或重提交分支，不适用本方法。
- 持槽方已释放、槽空且本条目前提仍成立 → 用新读 version 再做且仅做一次 confirm 后停止。
- 任务书预授权分支已履行（队列保留、单次上报完成）→ 本轮收口，不追加动作。

## Verification
- 回执 entry 块与尝试前权威状态逐字段一致（version/status/stale/last_preflight），证明该次被拒调用无副作用。
- 回执 holder 身份与独立实核的持槽者一致（同一 queue_id/lane/status=merging/持槽时间），确认是真实竞态而非被掩盖的失败。
- 竞态拒绝发生后 confirm 调用数为 0，账本/队列写入为 0。

## Counterexamples
- 拒绝是 version_conflict/CAS 快照过期：条目可能已被并发推进，应走『重读前提＋单次重试』，而非一律不重试。
- 拒绝表明本条目自身失效（stale=true、机检 fail、needs_human）：需要修复或重新提交，不是保留等待外部清理。
- 持槽者就是本会话自己的早前条目、或清理在本方授权范围内：应自行释放，而不是外部化给他人。
- 拒绝是暂时性故障（超时/服务不可用）：有界退避重试合适；资源竞态码不是暂时性故障，不套退避重试。
