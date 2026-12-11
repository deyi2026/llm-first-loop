---
method_id: scope-miss-rebind-workspace-retry-identical-ref-f1ba8da11aec
name: scope-miss-rebind-workspace-retry-identical-ref
description: 按用户给的精确接续引用（task-state:/lane:/receipt 类）恢复任务时，首次加载报『not found in current session/workspace』类错误：错误回执点名的是查找范围这一维度失配，而非引用不存在或格式错误。第一假设应是作用域绑定错位：用任务文本中已出现的仓库/工作区路径先锚定归属 workspace（cd 或显式传 workspace 参数），再逐字重试同一引用；命中后原样采用回执中的冻结事实继续，不重新检索、不从零重建状态。仅当换域重试仍失败才判定状态真缺失，改走权威工件（git/账本）重建或回报。
aliases: task-state 引用接不上, 跨 worktree 恢复断点状态, 状态不在当前会话工作区, 接续 ref 第一次加载失败, 断点状态找不到别急着重建
status: candidate
source_model: minimax/MiniMax-M4
source_episode_refs: episode:edb5895a-15dd-4903-bba6-4b9850b0ccd5:3456:54c897d3e2a883ffd03d
evidence_refs: learning:learn:b1efc01cf7c7
created_at: 2026-12-05T13:40:29.693075+08:00
updated_at: 2026-12-05T13:40:29.693075+08:00
---
## Trigger
任务要求按用户逐字提供的精确接续引用恢复在途工作，首次加载失败且错误点名查找范围是当前 session/workspace。

## Discriminator
错误文本自身点名失败维度是作用域（'not found in current session/workspace'），而引用是精确 ID、任务上下文已指明归属仓库/worktree 路径——说明缺的是作用域绑定，不是标识符本身或状态存在性。

## Short path
- 把失败按错误文本分类：scope-miss / malformed / not-exists；仅 scope-miss 走本方法
- 用任务中已出现的路径（仓库根或 worktree）锚定归属 workspace（cd 或显式 workspace 参数）
- 逐字节相同地重试同一引用；当前未知量：该状态是否存在于归属作用域
- 成功后直接采用回执中的状态与冻结 SHA/义务账本继续，不重推导、不重检索

## Stop conditions
- 换域重试命中状态 → 恢复结束，按回执接续原任务
- 换域重试仍失败或错误为 malformed/not-exists → 判定状态真缺失，转权威工件重建或回报，不再枚举作用域

## Verification
- 重试所用引用与用户所给逐字一致；成功回执显示归属 workspace（仓库根），而非 worktree 相对作用域
- 载入状态内容与任务引用的交接一致（前阶段已完成、含冻结 SHA），据此继续前先核对

## Counterexamples
- 错误为引用格式/校验失败（malformed）→ 换作用域无效，应修引用本身
- 只有模糊续跑意图、无精确引用 → 属发现问题，用发现类方法，不套用本方法
- 引用可载入但内容与当前授权冲突（代际过期/授权不符）→ 不得盲目接续，需重新裁决授权
- 各合理作用域各重试一次后仍缺失 → 判定真丢失，从 git/账本等权威工件重建，不循环换域
