---
method_id: gate-set-enumerated-remote-skip-off-path-local-repair-8aacb8ace5e8
name: gate-set-enumerated-remote-skip-off-path-local-repair
description: 当权威交接+一次门禁查询已把目标动作（如 GitHub 保护合并）的剩余门禁完整枚举、且全部门禁都在远端时，其他通道的治理性失败（如 lane CAS stale）与本地仓库漂移（本地 main≠origin/main）都属 off-path artifact：记入账本后直接沿枚举出的门禁等待与执行，不为它们做本地诊断或修复。lane 补齐按交接留给可信控制面/原 owner；本地 main 只在确需本地写入时用 merge --ff-only 同步（勿用 update-ref/branch -f/reset --soft 挪被检出的分支）。核验以 merge commit 双 parent、fetch 后 origin/main、run 级 CI 回执为准。
aliases: lane 报 stale 要不要管, 本地 main 落后 origin 要先同步吗, PR BLOCKED 先数还差几个门禁, 交接说等 CI 过了再合, 治理回执被拒算不算阻塞
status: candidate
source_model: glm/glm-5.3-flash
source_episode_refs: episode:60178c68-fce2-4139-ab20-8de4cd35fa3c:8862:20fc5b8816a4eaf810c4
evidence_refs: learning:learn:571f078c4287
created_at: 2026-11-29T13:56:10.152301+08:00
updated_at: 2026-11-29T13:56:10.152301+08:00
---
## Trigger
交接已给出权威路径（如'等全部远端 CI 通过后保护合并'），一次门禁查询已完整枚举该动作剩余门禁（mergeStateStatus=BLOCKED 且逐项具名 pending 检查、head/base 与交接一致）；此时另一通道的治理回执失败（如 lane_base_or_head_stale）或发现本地仓库漂移（本地 main≠origin/main）。

## Discriminator
目标动作的剩余门禁清单是否已完整枚举且全部落在远端（具名 pending CI 项），而被拒/漂移的 artifact（lane 元数据、本地 main 指针）不在清单上、且交接已把其修复路由给其他通道（可信控制面/原 owner）。两条件同时成立 ⇒ 该本地 artifact 不在目标动作的因果路径上，针对它的诊断/修复都是搜索空间扩散。

## Short path
- 一次门禁查询核对 head/base 与交接一致并枚举剩余门禁（mergeStateStatus + 具名 pending 项）；未知量：目标动作还差哪些门禁、是否已全部具名
- 门禁全在远端 ⇒ 把状态与未决记入 task_state 账本，进入等待；不诊断 lane stale、不查本地 main 漂移
- 复查 mergeStateStatus 至 CLEAN 且 head 未变；未知量：head 是否仍等于被钉住的 commit
- gh pr merge --merge --match-head-commit <pinned-head>；用 merge commit 双 parent（base+pinned head）和 fetch 后 origin/main 核验
- 盯主分支 CI 用含 in_progress 的 run 级查询（gh run list --branch main → gh run view <id>）；conclusion=success 即出回执停止
- 本地 main 同步只在确需本地写入/push 时做，且仅 merge --ff-only origin/main；lane CAS/verify_ref 补齐留给交接指定的可信控制面/原 owner

## Stop conditions
- mergeStateStatus=CLEAN 且 head 未变 → 立即执行保护合并，不再检查本地状态
- merge commit 双 parent 核对通过 + origin/main=merge SHA + 主分支 CI run success → 交付完结，停止一切探索
- 拒绝原因具名指向远端 PR 自身（base 前移/冲突/head 变化）→ 本卡不适用，转候选分支对齐路径

## Verification
- merge commit 的 parents == [交接 base, 钉住的 head]
- git fetch 后 origin/main == merge commit SHA
- 主分支 CI 以 run 级回执（status=completed + conclusion=success）确认，不以过滤掉 in_progress 的 check-runs 列表为准

## Counterexamples
- 本地检出就是交付对象宿主、后续要从它 push：main 漂移会阻塞路径上的 push，应先 merge --ff-only 对齐再继续
- 门禁查询无法枚举完整门禁（BLOCKED 但未列出 pending 项、required checks 未知）：本地 artifact 是否在路径上未知，应先诊断
- 拒绝原因指向远端候选本身（如远端 main 前移导致 base stale 需 rebase）：这是路径内工作，直接处理
- 交接未把 lane 补齐路由给其他通道、lane 本就归本代理负责：修 lane stale 属于在路径上，应处理
