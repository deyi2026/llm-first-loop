---
method_id: claim-token-precedes-fenced-state-writes-d53f375e638c
name: claim-token-precedes-fenced-state-writes
description: 在 claim/租约型协调面，受 fencing 保护的任务/通道状态写依赖 claim 成功后发放的 token；token 到手之前的任何状态写只能以 warn 模式落地、不受保护，事后也无法补挂 fence。因此任务书里『先原生认领，再改状态』的顺序词是执行契约而非叙述：先完成认领取得新 token，再携带 token 做状态写。若顺序已颠倒，未保护的写不回滚不重试，只在报告中如实披露降级；claim 回执中『请带 claim_token，否则 warn 模式』的警示本身就是顺序颠倒的机械回执信号。
aliases: 先认领再改状态, 状态更新提示 warn 不受保护, 认领过期后续跑的写顺序, 租约没拿到就先写状态了, 改任务状态前先拿令牌
status: candidate
source_model: minimax/MiniMax-M3.1-Flash
source_episode_refs: episode:07398327-6b66-4b42-87fe-cbd3de33685a:266:2b6b1e0e80d0450d6df4
evidence_refs: learning:learn:0968719942f9
created_at: 2026-12-03T04:39:06.721076+08:00
updated_at: 2026-12-03T04:39:06.721076+08:00
---
## Trigger
任务书以『先…，…』显式规定『先认领/换租约拿 token → 再做任务或通道状态写』的续跑顺序（旧 generation 已过期的场景尤其如此），而执行时把状态写排到了认领之前。

## Discriminator
任务书首句已逐字给出顺序『先原生 claim_task（gen3 已过期；expected_paths 逐字六项）→ task_update in_progress → lane_update』，且该协调面契约是状态写须携带 claim 回执发放的 token 才受 fencing 保护——即在第 1 个动作执行前，『此刻 token 尚不存在，先写必降级为未保护 warn 模式』已完全可判定。

## Short path
- 原生 claim_task（expected_paths 六项照抄任务书）→ 取得新 generation 的 claim token
- task_update → in_progress，并携带该 claim_token，使写受 fence 保护
- lane_update(目标 lane, expected_version=任务书给定值, 状态=进行中) 推进通道
- 仅对登记 worktree 的目标文件执行定向修复（如 lint --fix）
- 复核该文件 lint（no fix）与 git diff --check，报告回执后停止

## Stop conditions
- 认领成功且回执的 token/generation/expected_paths 与任务书逐字一致
- 两项目标复核均 exit=0、变更路径集未新增，即可报告并结束
- 出现超出任务书授权的动作需求（改其他文件、重新开发、提交/审查链）——不执行，只报告

## Verification
- 认领之后的状态写回执不再出现 warn／非 fencing 保护字样
- claim token、generation、expires_at、expected_paths 与任务书要求逐字对齐
- 最终回执如实列出任何已发生的顺序偏差及其保护降级（本集为 warn 模式写）

## Counterexamples
- 认领参数依赖尚未读取的当前状态（如 lane 的 expected_version、现行注册路径集）时：必须先读再认领；读操作不需要 token，不在本规则约束内
- 写目标不在任何 fencing 管控面（普通文件编辑、无协调面的本地操作）时：先取令牌没有保护意义，不应为它阻塞这些动作
- 任务书显式接受降级（明确授权认领不可用时以未保护模式继续）时：warn 模式写是合法回退，不视为顺序错误
