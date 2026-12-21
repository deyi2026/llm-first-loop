---
method_id: resume-anchor-worktree-to-goal-named-lane-c629601d9f29
name: resume-anchor-worktree-to-goal-named-lane
description: 受管多 lane 多 worktree 仓库收到『继续修』类续跑指令时，唯一先决未知量是当前该修哪条 lane、在哪个工作树。答案就在刚取回的 goal/协调记录自身：checkpoint 文本点名 lane_id 与分支名，这是一条现成的身份 provenance 边。沿它走：用 worktree 列表把分支映射到目录，只核验该目录；不要凭上一轮记忆去摸旧 lane 或旁支工作树。lane_not_verifying 类拒绝是机械信号——被触 lane 不是活跃目标 lane，此时应重锚到 goal 点名的 lane，而不是在该 lane 上重试或继续翻它的残留产物。
aliases: 续跑时先看 goal 里点的是哪条 lane, lane_not_verifying 被拒说明摸错 lane, 多 worktree 仓库怎么找到这次要修的分支, 别去翻上一条 lane 的工作树, 继续修之前先对准分支和工作树
status: candidate
source_model: minimax/DeepSeek-Flash
source_episode_refs: episode:b5319fe8-3ce7-43bb-a8c5-fee0e6300d80:3068:ea18fcbffa1c6e7fb090
evidence_refs: learning:learn:f5951376c183
created_at: 2026-12-19T20:41:45.771594+08:00
updated_at: 2026-12-19T20:41:45.771594+08:00
---
## Trigger
续跑/继续修复类指令落在受管多 lane 多 worktree 仓库，goal/协调记录已取回且其 checkpoint 文本点名 lane_id 与分支名；第一个未知量是『活跃 lane 与其工作树在哪』。

## Discriminator
goal 记录自身文本已给出 lane_id 与分支名，无需任何额外探测即可定位；若有动作被 lane_not_verifying 拒绝，该拒绝码本身即机械证明被触 lane 非当前活跃目标 lane。

## Short path
- 只从刚取回的 goal/协调记录读出点名的 lane_id 与分支名，一次性解决『当前修哪条 lane』
- 用 git worktree list 一次调用把该分支映射到 worktree 目录，不做其他目录猜测
- 只对该 worktree 做 status/log/diff 核验身份：分支、head、base 与 goal 记录及 gate/policy 回执一致
- 身份闭合后再读代码动手；中途任何 lane 动作被 lane_not_verifying 拒绝 → 立即停止该 lane 上的一切动作，回到第 1 步重锚

## Stop conditions
- 被点名 worktree 的分支/head 与 goal 记录及 gate/policy 回执一致：身份闭合，转入修复
- 用户显式点名了不同 lane 或工作树：用户指针优先于 goal 记录
- goal 记录缺失或读不出 lane/分支身份：身份边断裂，此时才允许目录/列表枚举定位

## Verification
- 分支名与 goal checkpoint 文本逐字一致（尾部截断可接受，lane_id 必须完整匹配）
- gate/policy 回执中的 lane_id 与 goal 记录一致
- 收到 lane_not_verifying 后不复用旧 lane 句柄；重锚后的新动作必须落在 goal 点名 lane 上

## Counterexamples
- goal 记录损坏/截断到连 lane_id 都读不出：唯一身份边断裂，改用 worktree 目录枚举才合法
- 用户消息显式指定另一条 lane 或工作树：用户指针覆盖 goal 记录，不该套本方法
- 同一 goal 下多条 lane 同时 verifying：单点身份不足，需逐 lane 查状态分流
- 点名分支尚未检出任何 worktree：待解问题是 git worktree add，不是定位问题
