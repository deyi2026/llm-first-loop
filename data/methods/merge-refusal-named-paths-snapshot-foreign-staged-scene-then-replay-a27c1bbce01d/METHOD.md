---
method_id: merge-refusal-named-paths-snapshot-foreign-staged-scene-then-replay-a27c1bbce01d
name: merge-refusal-named-paths-snapshot-foreign-staged-scene-then-replay
description: 在共享 main worktree 上执行 git merge 被原子拒绝且回执点名具体路径时，这份点名清单本身就是『本地暂存现场 × 本次合并写集』的精确交集，不需要再用 merge-base/ls-tree/diff 计数等考古命令重新推导。若点名路径全部属于合并前 porcelain 已读到的他人 staged 现场、且与本任务登记改动面逐字无交集，则障碍纯属外来现场：把现场整体做无损快照（stash 带语义标签、注明 owner may claim），原样重放同一 merge，读到成功回执即停。preflight 已证过的事实（base 一致、merge_tree 干净）也不必用命令复测。
aliases: 合并报错会覆盖已暂存文件, staged 别人的卡片挡住 merge, 共享主工作区合并撞现场, merge 前暂存区怎么清, 合并撞上他人未提交内容
status: candidate
source_model: glm/glm-5.3-flash
source_episode_refs: episode:9370aa26-f1b0-426f-b1de-2e84977f4f83:1056:db3167b018cbc71f7803
evidence_refs: learning:learn:9127102d3a99
created_at: 2026-11-29T16:37:12.149490+08:00
updated_at: 2026-11-29T16:37:12.149490+08:00
---
## Trigger
共享/受管 main worktree 中 git merge 被拒，回执明示会覆盖本地已暂存改动并逐个点名路径；此前已用 git status --porcelain 读到存在非本任务的 staged 现场。

## Discriminator
三个当时已在手的事实合起来已完整回答『拒在哪、挡了谁』：(1) 回执点名的路径与 porcelain 已见的他人 staged 集合同域；(2) 点名路径与本 lane 登记改动面交集为空（可逐字核对，无需工具）；(3) preflight 已给出 base_main_current 与 merge_tree_clean 双 pass。三者齐备即无树关系考古的必要。

## Short path
- 合并前先读 porcelain：确认 staged 集合归属（他人现场 vs 本任务文件）
- 直接尝试 merge 作为原子安全探针；被拒则把回执点名的路径清单当作交集事实读入，而不是当作待解谜题
- 逐字比对两问：点名路径是否都属于 staged 他人现场？是否与本 lane 登记改动面零交集？（必要时仅一次 grep 定点核对本 lane 的具体路径）
- 把外来 staged 现场整体无损快照：stash push 带语义标签（内容类型+条数+owner may claim+恢复指引）
- 原样重放同一 merge，读到成功回执（生成 merge commit）即停

## Stop conditions
- merge 重放成功且回执给出新 merge commit/树 SHA
- 点名路径中出现本 lane 登记改动面内的文件——这不是外来现场问题，转入真实冲突比对，不套用快照重放
- staged 现场归属不明（分不清是他人工作还是本任务早前工作）——先归属再动手

## Verification
- merge 成功回执的 head/tree SHA 与队列条目登记的 head_sha 一致
- stash 快照回执的条数与 porcelain 计数一致，标签含恢复方式
- 复核点名路径无一属于本 lane 的 paths 列表

## Counterexamples
- 点名路径包含本任务自己登记的改动文件：staged 内容可能是本任务自身工作或真实内容冲突，快照重放会掩盖冲突，应先比对内容归属
- porcelain 显示的是 tracked 文件的未暂存修改（M 类）而非他人新增（A 类）：M 类会被 reset/hard 类操作抹掉，需按在途工作保护流程处理，不能一 stash 了事
- 点名路径在合并前的 porcelain 里根本没出现（如行尾幻影脏、子模块指针）：交集假设断裂，此时才值得做树关系调查
- 目标操作换成 reset --hard/clean 等非原子保护的操作：不会有安全拒绝和点名回执而是直接破坏现场，方法前提不存在
