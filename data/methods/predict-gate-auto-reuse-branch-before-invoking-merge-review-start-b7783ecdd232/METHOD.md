---
method_id: predict-gate-auto-reuse-branch-before-invoking-merge-review-start-b7783ecdd232
name: predict-gate-auto-reuse-branch-before-invoking-merge-review-start
description: 通用形：当一次受管门禁调用的『未命中/else 分支』恰好是合同禁止动作（如重做审查），而『命中分支』是期望的凭证复用时，先读实现再调用，把分支选择变成调用前可预测的键级判断。本集实例：start_review 内建 reusable_push_pass_for_merge(base_sha,head_sha,worktree,paths) 条件复用，命中→child_id=reused-code-review:… 且不起新 Reviewer；未命中→同一次调用落入新起审查分支，即被禁动作就是这次调用的另一分支。用本回合回执（lane 账本 base/head、worktree 核验、paths）逐键预测命中后再发起；TTL、reviewer 身份、policy digest 等其余绑定维度交 Host 消费路径裁决，不逐项预核，也不盲调赌命中。
aliases: 会不会偷偷重跑一次审查, merge_queue 复用旧凭证, 凭证对不上会新起审查吗, 发起合并闸门前先读实现, 复用命中的回执长什么样
status: candidate
source_model: deepseek/deepseek-v4-flash
source_episode_refs: episode:63ac6c28-533d-4f7a-98f3-0b4e311f6fee:143:2cb499c4359273cc0410
evidence_refs: learning:learn:3c965121f56d
created_at: 2026-11-30T10:08:18.343478+08:00
updated_at: 2026-11-30T10:08:18.343478+08:00
---
## Trigger
收口/合并任务合同授权『merge_review_start 应先尝试复用有效 push PASS』且明确禁止重做审查/重复独审，而该门禁调用尚未发起；对『这次调用会不会自动复用、miss 时会不会触发被禁的新审查』尚无本回合证据。

## Discriminator
门禁实现的 start_review 中存在内建条件复用查找：reusable_push_pass_for_merge(base_sha, head_sha, worktree, paths)——命中则 child_id=reused-code-review:… 且不起新 Reviewer；未命中则同一次调用新起审查。该分支结构可由一次源码定位读取获得，配合 lane 账本与 worktree 回执即可在调用前逐键预测走向。

## Short path
- 一次 grep 按注册名定位门禁工具实现（merge_review_start 所在源码），读 start_review：确认有无内建复用查找、其键集、miss 分支行为
- 用本回合已有回执逐键对照：lane 账本 base_main_sha/head_sha、worktree git 核验值、变更 paths——预测复用查找是否命中
- 全键可预测命中→正常调用 merge_review_start；实现无自动复用或任一键预测 miss→不调用，报出键级确切原因转 HOLD/人工
- 调用后从回执 child_id=reused-code-review:<交接点名的原 subagent_id> 验证未起新审查，并记录冻结有效期
- TTL、reviewer 身份、policy digest 等剩余绑定维度不逐项手工预核，由 Host 消费路径裁决

## Stop conditions
- 回执 child_id 以 reused- 开头且逐字绑定交接点名的原审查者 id → 复用成立，继续 verify_receipt→queue→confirm→合并链
- 实现中无自动复用查找，或任一复用键预测为 miss → 不发起调用：发起即触发被禁的新审查，报出具体键差异转人工裁决

## Verification
- child_id=reused-code-review:<原 subagent_id> 与交接点名审查者逐字匹配，证明未 spawn 新 Reviewer
- 每个复用键（base/head/worktree/paths）各绑定一条本回合工具回执值（lane 账本、worktree git 核验）
- 回执含冻结有效期字段，且链路中无任何新审查/新模型调用记录

## Counterexamples
- 门禁实现中不存在复用查找（无条件新起审查）且合同禁止重做审查 → 根本不调用该工具，转 HOLD/人工，而不是寻找替代调用方式
- 本回合回执已显示任一键必不匹配（如 lane.head≠凭证 head、worktree 路径不同）→ 预测 miss，直接不发起
- 合同不禁止重审、审查成本低 → 无需先读实现，直接调用门禁即可
- 在手凭证是 Host merge verify_receipt 而非 push PASS → 复用语义不同，勿套用本卡的键级预测
