---
method_id: refresh-base-bound-inflight-lanes-before-use-after-main-advance-8c6e3d9c3877
name: refresh-base-bound-inflight-lanes-before-use-after-main-advance
description: 本 run 自身的受管合并把 main head 推进后，其他仍在途、按 (base,head) 身份绑定的 lane/候选再被调用时会被确定性拒绝（lane_base_or_head_stale 类）。应把合并回执中的新 main head 当作即时判别输入：先与各在途制品的登记 base 比对（或读 lane 状态自带的 stale/stale_reasons 字段），不匹配者在发起依赖动作前先完成对齐（原 worktree merge --no-ff main + 按 version 更新 lane，对齐过程复用既有 lane-realign 方法），再启动审查/提交/签发。判别完全机械、零额外发现成本；当同类基线过期拒绝在会话中已复发时，收益是消除可预测的失败回合，而不是每次都靠门禁拒绝后才回头修。
aliases: 合并落 main 后先给在途分支对根, main 变了先把候选接上新基线, 别等门禁打了才回头挪基, 兄弟 lane 落后于新 head 先跟上, 提前把新 main 并进在途候选再用
status: candidate
source_model: glm/glm-5.3-flash
source_episode_refs: episode:4d443578-66bf-4154-b0ef-0dd286411702:4592:46a84e7a48823fe317a7
evidence_refs: learning:learn:5f9f04db75b0
created_at: 2026-12-10T19:33:12.694691+08:00
updated_at: 2026-12-10T19:33:12.694691+08:00
---
## Trigger
刚收到本 run 自身受管合并的终态回执（新 git_head、lane 终态 merged），且后续还要使用其他在途 lane/候选（审查 start、S0、签发类调用），其 base 绑定是否仍等于新 main 未知。

## Discriminator
本 episode 的机检已演示该门禁按 base_main_current 绑定校验（entry_base==main_head 才 pass）；合并回执已给出新 main head，而在途 lane 的登记 base 仍是旧值（或 lane 状态字段 stale=true / stale_reasons 非空）——据此可在调用前预判确定性拒绝，无需试错调用。

## Short path
- 合并回执到手，未知量：哪些在途绑定制品因 main 前进已失效？
- 用回执中的新 main head 与各在途 lane 的登记 base 逐一比对，或读 lane 状态的 stale/stale_reasons 字段，列出待刷新集合。
- 对待刷新 lane 先对齐：在原登记 worktree merge --no-ff main，按 expected_version 更新 lane，取回执确认新 base==main。
- 对齐确认后再发起依赖动作（审查 start / S0 / 签发）。
- 若比对全部相等或 preflight 已 pass，跳过刷新直接推进。

## Stop conditions
- lane 回执显示 base==当前 main head（或 stale=false 且 stale_reasons 空）：直接使用，不做刷新。
- 本 run 无其他在途绑定制品：合并后不做任何对齐动作。
- 依赖动作本 run 内不会发起：只把待对齐记入接力状态，不预先刷新（main 可能再次推进，白刷一次）。

## Verification
- lane 更新回执的新 base==最新 main head，version CAS 更新成功。
- 随后的审查/提交调用回执为 accepted，无 lane_base_or_head_stale 类拒绝。
- 若 lane 状态暴露 stale 字段，复核 stale=false、stale_reasons 为空。

## Counterexamples
- 单 lane 任务、无其他在途候选：合并回执不触发任何对齐动作，做了就是多余回合。
- 门禁不按 base/head 绑定、支持自动重对齐或容忍旧 base：盲目预刷新反而引入 merge 冲突风险（merge --no-ff 可能冲突），此时等门禁裁决更省。
- staleness 按路径范围判定且本 lane 与合并路径不相交（paths_disjoint、stale_reasons 空）：lane 仍有效，不整树刷新。
- main 推进来自他人且受影响集合未知：先读 lane 状态/stale 字段确定集合，不假设全部过期后批量重做审查。
