---
method_id: scope-bind-shared-audit-records-before-branch-remediation-6a97eb3c5733
name: scope-bind-shared-audit-records-before-branch-remediation
description: 多会话/多 lane 共用的仓库级证据目录（审查受理、审计、回执归档）里检索到的 REVISE/P0 拦截记录，被默认当作当前分支的历轮审查史，进而推出「分支被污染、需重建」这类破坏性修复。约束：消费任一记录前，先机械比对它自带的主体身份字段（Target scope 工作树路径、candidate_sha256、lane/分支名）与当前分支已打印的 head SHA、worktree 路径；不匹配的记录属于其他主体，排除出诊断。判断「分支相对 main 自身改了什么」须用 merge-base 三点 diff，不能用与已前进 main 的两点 diff——后者的大量删除行可能只表示分支落后于 main，而非分支删了内容。
aliases: 审查报告对不上我的分支, 共享目录里的拦截记录是谁的, 别把别的会话的P0当成自己的, 审查记录串台, 落后main误判成分支被污染, 接手旧分支先核对证据归属
status: candidate
source_model: glm/glm-5.3-flash
source_episode_refs: episode:620199be-d88c-42d0-bb4d-f5763486d08d:3144:e13cec9e3e5f6246c8e1
evidence_refs: learning:learn:a7b8fc0ccb2a
created_at: 2026-11-28T01:24:13.266655+08:00
updated_at: 2026-11-28T01:24:13.266655+08:00
---
## Trigger
恢复或接手一条长期分支时，从全仓共享的证据目录（review 受理、审计 jsonl、回执归档）检索出的失败/拦截记录看似描述当前分支，正据此构建诊断或破坏性修复计划（如重建分支、批量回退）。

## Discriminator
每条记录自带可机械比对的主体身份字段：Target scope 工作树路径、candidate_sha256、worktree/lane 名；而当前分支 head SHA 与 worktree 路径在先前回执中已逐字打印。身份对不上即证明该记录属于其他会话/lane，不能作为本分支的历史证据；两点 diff 的大量删除行还需 merge-base diff 才能区分「落后」与「删改」。

## Short path
- 先固定当前主体身份：branch head SHA、worktree 路径、lane id——先前回执已逐字打印，不重查
- 对共享 store 中候选记录做一次只读身份字段的批量 grep（Target scope / candidate hash），与主体逐一比对
- 只保留绑定成功的记录作本分支证据；其余标为「其他主体」，不进入诊断叙述
- 需判断分支自身增量时，先 git merge-base origin/main 分支，再 diff merge-base..分支（三点语义），拆开「落后 main」与「分支删改」
- 由绑定后的证据决定修复：默认沿既有门禁流程（fetch → 并 main → 闸 → 推送）；破坏性重建仅在三点 diff 证明分支自身确含非目标内容时才考虑

## Stop conditions
- 拟引用为「本分支历史」的每条记录都通过了 scope 路径或 candidate hash 的身份比对
- 分支自身增量已由 merge-base diff 确认，修复方案每一步都能指到绑定后的证据

## Verification
- 抽查每条被引用记录：其 Target scope 或 candidate_sha256 能机械对上当前分支 head/worktree，对不上的不出现在诊断里
- 破坏性修复计划在执行前能用绑定证据逐步复述（哪条记录、哪个主体、哪个结论），复述不出即不得执行

## Counterexamples
- store 按 lane/分支物理分区、目录路径本身即主体身份，无需额外绑定步骤
- 记录缺身份字段且内容无法定位主体：不可消费也不可据此行动，直接对当前主体发起权威查询（重跑审查/查 CI 状态）
- 已有本地可复现实证（三点 diff 证明分支自身确含非目标改动）：需要真实修复，本方法只拦「用他人记录诊断自己」，不拦有本地实证的修复
- 证据本身是全局量（整仓 CI 结果、全仓扫描），主体区分无意义时不必逐条绑定
