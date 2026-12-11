---
method_id: resolve-authoritative-main-ref-before-ancestry-then-cas-ref-fastforward--a02ae15c5a3d
name: resolve-authoritative-main-ref-before-ancestry-then-cas-ref-fastforward-managed-merge
description: 多 worktree 共享仓库中，把已验证 lane 提交并入受管 main 时，合并语义的对象是分支引用 refs/heads/main，不是主工作树的（可能 detached 的）HEAD。先一次 rev-parse 钉死引用位置再做任何祖先/分叉分析；若引用恰等于 lane base 且 head 是其后代、提交恰好只改声明路径、无检出占用 main 分支，则受管合并坍缩为槽位内 CAS 引用快进（update-ref 带期望旧值），完全不触碰任何工作树检出，他人未提交变更零接触。对着 detached 工作树 HEAD 做祖先分析会虚构分叉异常并触发成串无谓枚举。
aliases: 多worktree共享仓库怎么合并不弄脏别人改动, 把detached工作树HEAD当成main误判分叉, 受管槽位里的引用级快进合并, main指针和检出不一致先查哪个, update-ref带旧值校验的安全快进
status: candidate
source_model: glm/glm-5.3-flash
source_episode_refs: episode:1598e0e4-1823-42dd-a1de-d019bb3e79ce:657:43f3d97ca4bb75e232a2
evidence_refs: learning:learn:a76d3381bc4f
created_at: 2026-12-02T23:28:26.826741+08:00
updated_at: 2026-12-02T23:28:26.826741+08:00
---
## Trigger
任务要求把具名 lane/提交精确合并进共享 main（或等价受管分支），仓库为多 worktree、main 检出工作树含他人未提交变更且可能 detached；用户明令不 stash/reset/覆盖他人变更。

## Discriminator
回执中主工作树 branch 段为空、worktree 列表显式标注 detached（HEAD 停在别的历史提交）——这说明『分支引用位置』与『工作树检出位置』是两个独立事实；决定合并姿势的唯一未知量是 refs/heads/main 指向哪，而不是工作树 HEAD 在哪。

## Short path
- git rev-parse main 一次钉死分支引用真实位置（未知量：受管分支在哪）
- 核引用==声明 base 且 head 是其后代（merge-base --is-ancestor / rev-list count），消除或证伪『分叉』假设
- git show --stat 核提交恰好只改声明路径集合，与 porcelain 脏文件清单求交集确认零重叠
- git worktree list 核没有任何检出持有 main 分支引用
- 受管队列序列 lane_merge_request→lane_queue_submit→lane_queue_confirm；遇 version_conflict 按回执重读当前版本后重发一次
- 槽内 git update-ref refs/heads/main <head> <base> 完成纯引用快进；confirm done 落终态账本，报告实测 SHA/tree/lane 态

## Stop conditions
- refs/heads/main 实测恰等于声明 base、head 为其后代、路径集合精确匹配、脏文件零重叠、全局槽已持有 → 执行 CAS 快进并停止全部进一步发现
- ref ≠ base 或 head 非其后代 → 快进前提被证伪，改走真实合并/按指令报告，不得 update-ref
- 队列拒绝、槽被他人持有或 version_conflict 重读后仍不可入 → 立即报告，不绕过不枚举绕行

## Verification
- CAS 期望旧值必须等于写前 rev-parse 实测值；写后 rev-parse main == head
- 快进前后主工作树 HEAD 与 porcelain 清单逐项不变（他人未提交变更零接触）
- 队列机检四项（base_main_current / merge_tree_clean / paths_disjoint / verify_covers_base）全 PASS 后才动引用
- worktree list 无任何以 main 分支检出的工作树

## Counterexamples
- refs/heads/main 已前移、不等于 lane base（真实分叉）→ 纯引用快进会伪造合并历史，必须走真实 merge 流程
- 某工作树以 main 分支检出（worktree list 出现 [main]）→ 改引用会让该检出与 HEAD 脱钩，需 worktree 感知的合并或协调
- 脏文件与目标路径集合重叠 → 快进后工作树与 HEAD 不一致，按冲突报告而非静默继续
- head 非 ref 后代（需要 no-ff merge commit）→ update-ref 不适用，走队列真实合并
