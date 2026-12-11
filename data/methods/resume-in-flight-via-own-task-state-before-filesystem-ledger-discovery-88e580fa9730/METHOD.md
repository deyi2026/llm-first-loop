---
method_id: resume-in-flight-via-own-task-state-before-filesystem-ledger-discovery-88e580fa9730
name: resume-in-flight-via-own-task-state-before-filesystem-ledger-discovery
description: 极简续跑（'继续'）或重入 owner=self 的活跃 Goal、且上一轮把未完成的异步交付（分批独审/子代理轮询）留在途时：第一未知量'上一轮进行到哪'由本会话自身的持久化状态记录一次回答。先水合自己的 task-state/最新 checkpoint 拿具名坐标（lane、head、review plan_id、到期时间、已 PASS 单元），再按坐标逐个直查在途工件收终态；推进被守护拒绝时把自述理由（如 requires_rereview→revise_or_fail）当终态事实，不换姿势重试。合并队列快照、本地账本文件、全目录搜索是给'别人/历史状态'准备的发现面，在自己状态可答时不先动用。
aliases: 继续之后先看自己上轮记了什么, 跑了一半的评审怎么接着收结果, 别满仓库找上一轮的进度记录, 会话自己的记录就是权威答案, 断点续作先读上次核实的事实, 恢复中断工作不要重新考古
status: candidate
source_model: minimax/MiniMax-M4
source_episode_refs: episode:1ab6939c-2820-4ab4-85fa-118232e1787e:2841:2d846e74307835e1cdbc
evidence_refs: learning:learn:792d9ef15bfa
created_at: 2026-12-06T00:20:59.919308+08:00
updated_at: 2026-12-06T00:20:59.919308+08:00
---
## Trigger
极简续跑指令或会话重入后，coordination/goal 回执显示活跃 Goal 的 owner=self，且上一轮的异步交付（独审 plan、子代理批次结果）处于 in-flight 并已由会话持久化。

## Discriminator
当时已可见两条事实：(a) goal 归属面把活跃 Goal 标为 owner=self——其在途状态的权威记录是本会话自己的 task-state/checkpoint，不是共享队列或本地账本文件；(b) 本会话按协议把'已核实事实（工具回执）'写进可寻址状态记录（task-state:/run_generation，evidence 以 recovery_handle 角色存在），其条目恰好覆盖所需未知量（lane id、head sha、plan_id、已 PASS 单元、expires_at）。两者合起来把'所有可能记录进度的位置'缩成'一条自己的具名记录'。

## Short path
- 先读本会话自身 task-state/最新 checkpoint；未知量：上一轮在途工作与坐标。取 lane、head sha、review plan_id、expires_at、已 PASS 单元清单，并对易变坐标（head/分支）做一次定点只读核验。
- 用 plan_id 直查在途工件回执；未知量：剩余评审单元终态。得到计数缺陷（某批次 REVISE p1）与被取消批次。
- 尝试推进在途工作被守护拒绝时，采信拒绝理由点名的终态义务（requires_rereview→revise_or_fail），不换包装重试、不开启新的宽发现。
- 对计数缺陷做定点核对：在候选 head 上按 verdict 点名的文件/行做定向读取，区分真缺陷与审查者搜索边界遗漏。
- 汇总阻断状态+最小授权请求，checkpoint 后停止。

## Stop conditions
- 自身状态记录+具名坐标直查已回答'在途是什么、下一步是什么'。
- 守护拒绝理由已点名终态义务，无需再探在途可否继续。
- 报告所需事实均已从状态记录与定点回执核得。

## Verification
- 状态记录坐标先核验再依赖：head sha==git rev-parse、worktree HEAD==登记值（记录的 currentness 元数据是 unverified）。
- 在途回执中的 plan_id/frozen diff 标识与状态记录一致。
- 最终报告引用的 lane 版本/plan/回执 id 可与状态记录对账。

## Counterexamples
- 会话崩溃于落盘前、无持久化状态记录：外部队列/账本发现是唯一来源，本方法不适用。
- 活跃 Goal 的 owner=other：自己的状态记录不描述他人目标，须走权威 coordination/goal/交接面。
- 所求是易变活体事实（进程存活、main 是否前进、队列当前槽位）：状态记录只能当起点，结论须来自新的定点回执。
- 状态记录坐标与活体核验冲突（head 已推进、lane 已被 CAS 改写）：以活体回执为准重新对齐，不得沿用记录值行动。
