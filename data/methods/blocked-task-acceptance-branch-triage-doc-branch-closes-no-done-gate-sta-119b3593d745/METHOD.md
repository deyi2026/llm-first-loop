---
method_id: blocked-task-acceptance-branch-triage-doc-branch-closes-no-done-gate-sta-119b3593d745
name: blocked-task-acceptance-branch-triage-doc-branch-closes-no-done-gate-stays
description: 续跑收口类 Goal 时，open 任务常是 blocked。不要把 blocked 一律当『等解除条件』，也不要试图替外部解除：先逐字读每个 blocked 任务的 acceptance 与 blocked_reason，按验收分支分流——含『若仍被阻塞则记录阻塞清单与零副作用事实』式文档分支的任务，分支被执行（点名阻塞者新鲜复核＋一次真实重试回执＋零副作用证据）即构成 done；含『窗口/条件未满不得标 done』硬门的任务只能做验收明示允许的动作并保持 blocked。任务详情本身就是本轮工作清单，无需重读自身 goal 状态、他人 goal、协调视图或历史方案文档来重新发现该做什么。
aliases: blocked任务怎么标完成, 被别人lane卡住怎么收口, 解除条件没到也算done吗, 验收里的仍被阻塞分支, 续跑先读任务验收再动手, 观察窗口没满不能结
status: candidate
source_model: minimax/DeepSeek-Flash
source_episode_refs: episode:92e0a995-8245-4ace-a79b-97f9011d3902:1941:adb0c68779debe4f1243
evidence_refs: learning:learn:98496439d716
created_at: 2026-12-21T10:40:05.838326+08:00
updated_at: 2026-12-21T10:40:05.838326+08:00
---
## Trigger
续跑一个有活动 Goal 的收口/承接任务，frontier 显示存在 blocked 任务，且各 blocked 任务的详情（acceptance 原文 + blocked_reason 回执）已可读取。

## Discriminator
acceptance 文本自身的分支结构（run 开局已见，无需任何额外发现）：有『仍被阻塞→记录清单与零副作用』式文档分支者本轮即可闭合；有『未满不得标 done』式硬门者只能保持 blocked 做允许动作。blocked_reason 已逐字点名的阻塞者清单（9 条他人 lane）直接给出定点复核目标与零改动边界。

## Short path
- 读 frontier 与每个 blocked 任务的 acceptance/blocked_reason；未知量『本轮还剩什么』的答案已在文本里
- 分流：文档分支任务（T3 型）→ 闭合流程；硬门任务（T2 型）→ 只做允许动作（追加采样/核对哨兵），不改状态
- 对点名阻塞者做一次定点状态复核（清单变化 9→5 照实记录），随后真实重试同一命令取得拒绝/成功回执
- 落零副作用证据：HEAD 未变、diff --cached=0、不手改他人对象，lane_reap dry-run conclusive=0 作辅助事实
- 文档分支任务标 done 附 verified 证据；硬门任务保持 blocked；checkpoint 后作答，不再扩散读上下文

## Stop conditions
- 每个 blocked 任务按其分支处置完毕且证据落账（done 或保持 blocked＋允许动作完成）
- 定点复核显示 gate 已释放 → 改走真实重试分支，成功取得回执后闭合
- 发现阻塞属本会话自身可修复的缺陷（非他人 live lane/外部窗口）→ 转修复路径，不套用本方法

## Verification
- done 任务证据三件齐：新鲜阻塞者状态回执 + 真实重试回执 + 零副作用事实（HEAD/diff 未变），verification=verified
- 硬门任务未被标 done；到点哨兵/解除条件登记仍在
- 报告中的阻塞者数量与 fresh probe 输出一致（如 9→5），无凭空增减
- 全程无对他人 lane/worktree 的写操作

## Counterexamples
- acceptance 只有『窗口未满不得标 done』硬门而无文档分支（本集 T2）：套『记录=done』即虚报完成，必须保持 blocked 只做允许动作
- 定点复核显示 gate 实际已释放：唯一合法路径是真实重试到成功，不能用文档分支提前闭合
- blocked_reason 已过期且点名阻塞者无法定点复核（探测通道缺失）：文档分支的事实前提不成立，先重建阻塞现状
- 阻塞源于本会话自身可修的问题：应修复而非记录后闭合
