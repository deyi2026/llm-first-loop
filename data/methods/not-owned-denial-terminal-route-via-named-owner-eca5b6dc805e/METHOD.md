---
method_id: not-owned-denial-terminal-route-via-named-owner-eca5b6dc805e
name: not-owned-denial-terminal-route-via-named-owner
description: 门禁/资格审查返回 DENIED 且 reason 归到『归属』维度（如 review_child_not_owned），或任务书已明示受审 child 的真实 owner 是另一 session 并给出 sanctioned 路由（owner queue）时：归属是持久事实，不是可重试的瞬态——重发同一 gate 调用零信息增益。正确动作是把该腿标记为非本 session 腿，一次性路由到任务书点名的 owner/queue（或留置 owner），把预算转到本 session 在范围内的腿（本地 worktree HEAD/脏态预检等）。与 rejection-reason-as-contract-diff 互补：那张卡管可自填字段的差分；本卡管不可自填的 owner 维度。
aliases: 别人的审查child怎么续, 资格审查被拒重试无效, 门禁说不是owner该找谁, 跨session续审走原队列, 归属类拒绝能重试吗, 别抢别人session的审查
status: candidate
source_model: glm/glm-5.3-flash
source_episode_refs: episode:60178c68-fce2-4139-ab20-8de4cd35fa3c:9041:78ecbed6dda584383271
evidence_refs: learning:learn:e9f9b2fb5855
created_at: 2026-11-29T16:15:30.057018+08:00
updated_at: 2026-11-29T16:15:30.057018+08:00
---
## Trigger
门禁/准入调用被拒且 reason 指向归属（*_not_owned 类），或任务书开篇已明示某受审 child/工件的真实 owner 为另一 session、且续审已在该 owner 的队列中推进

## Discriminator
拒绝 reason 或任务书本身已把阻塞维度钉死为『谁有权调用』：owner 归属在两次调用之间不会变化，因此重复同一 gate 调用是确定性再拒绝；且任务书已同时给出 owner id 与 owner queue 的合法路由，证明该 gate 腿根本不属于本 session 的行动面

## Short path
- 解析任务书中的路由事实：owner id、owner queue、哪些腿已由 owner 接管、本 session 剩余在范围内的腿是什么
- 首次 *_not_owned 拒绝即归类为归属裁决：不再重发引用同一 child 的 gate 调用（至多一次探针，且仅当工具映射确实不明）
- 把该腿记入 task_state 为『owner 腿，路由=<queue>』一次，之后不在本 session 侧推进它
- 预算转投本 session 在范围内的腿：本地 worktree HEAD/暂存态预检、等待外部回执等
- 收尾如实汇报：区分 own legs 与 owner legs，未决的 owner 腿不报成本 session 阻断

## Stop conditions
- 该 gate 腿已路由到任务书点名的 owner/queue，或明确留置 owner 等回执
- 本地在范围预检暴露阻断性漂移（HEAD 不符 + 暂存残留等）→ 立即停止并请求决策，不伪造推进、不做修补性 git 操作

## Verification
- trace 中同一 *_not_owned 拒绝至多出现一次（任务书已预答归属时应为零次）
- task_state 账本含 owner id/queue 的路由记录，其后无对同一 foreign child 的 gate 重发
- 最终报告能逐腿标出：本 session 可动/已动腿 vs owner 腿，未决项归属正确

## Counterexamples
- 拒绝 reason 是可自填差分（命名缺失字段/参数取值错）→ 按差分补参重发一次即可能过，归属卡不适用
- 瞬态失败（timeout/限流/5xx）→ 允许重试，不是归属裁决
- 归属可经显式 handoff/委派工具转移且尚未执行 → 先做一次 handoff，而不是无限重发或直接放弃该腿
- 本 session 明明是 owner 却收到 not_owned → 先核对 child id 是否抄错，而不是路由给他人
