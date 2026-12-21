---
method_id: status-d5b5abe7db91
name: 受管服务收敛裁决：status 逐服务代次/终态字段为准，不做多渠道考古
description: 需要裁决某受管服务是否已收敛到目标代、或先前受理的重启/变更动作是否终态成功时，权威 status 回执的逐服务字段（matches_desired_generation、verify.generation/outcome、restart_required、receipt_lag_generations、terminal_action_barrier、audit_summary.generation_lag 点名的 lag target）就是裁决面。一次读取＋对点名的 action_id 做一次定点终态查询即可得到「谁失败、为何失败、还剩什么」；不要用 git 历史、全量合并队列、事件流扫荡、跨库关键词搜索或审计目录 grep 去重建同一结论，也不要把 freshness=unknown 的陈旧 runtime snapshot 当作当前状态。重发与等待门遵循既有两阶段门方法（受理即止＋挂唤醒＋请求静默），不在本 run 阻塞。
aliases: web 重启到底成没成功怎么判断, 服务有没有收敛到新代看哪里, generation lag 判断重启结果, 重启动作终态失败原因去哪查, 受理不等于生效, 别翻 git 和队列查重启
status: candidate
source_model: minimax/MiniMax-M4
source_episode_refs: episode:199b94b0-bbf2-469a-8088-fe7524aadc6c:2321:4ef52b2b906385205cf8
evidence_refs: learning:learn:10470de9f881
created_at: 2026-12-17T21:25:02.490620+08:00
updated_at: 2026-12-17T21:25:02.490620+08:00
---
## Trigger
需要回答「某受管服务是否已收敛到目标代 / 先前受理的重启或变更动作是否终态成功、为何失败」，且能一次获取权威 service_control status 回执时。

## Discriminator
status 回执本身已内含裁决事实：audit_summary.generation_lag 直接点名 lagging target（本集首个回执即示 target=web、lag_generations=1，535 vs 期望 536），逐服务的 matches_desired_generation/verify.outcome/restart_required/receipt_lag_generations/terminal_action_barrier 标明收敛与终态；deployment 字段已把 code_root 绑定到 git_head，无需再以 git log 复核「部署的是哪一版」。

## Short path
- 一次 service_control status（view=targets/full）：解决未知量「谁未收敛、当前部署代与其 git_head 绑定」。
- 一次读 task_state / goal checkpoint：解决未知量「原授权内还剩哪些事项、此前核验结论」（本集即 TASK-004=web 重启受理并由唤醒 run 核验）。
- 对 status/checkpoint 点名的 action_id / svc id 做一次定点终态查询（status action_id 或 event_stream query=<该 id>）：解决未知量「失败原因与阻塞者」（本集=web 上 3 个会话持续运行导致目标非空闲、动作终态 failed）。
- 需重发时按既有两阶段门方法执行：受理即止、挂一次性唤醒、请求用户在窗口内保持静默；本 run 不阻塞等待。
- 向用户逐条汇报，并对与上一轮口头状态冲突的结论显式更正（「已受理」≠「已生效」，以终态回执为准）。

## Stop conditions
- 权威回执的逐服务终态字段与 task_state/goal checkpoint 一致，「谁失败/为何失败/还剩什么」三问已齐。
- 失败原因已有点名回执（阻塞会话清单、非空闲原因等），无需第二来源复核。

## Verification
- 最终答复中每条结论都可映射到 status 回执的具体字段，或点名 action_id 的终态回执。
- 未引用 freshness=unknown / verified_current=false 的陈旧快照作为当前状态依据（本集曾水合一份含旧 live_git_head_mismatch 的 runtime snapshot，不可当裁决面）。
- 若本轮结论推翻本会话先前对用户的陈述，须显式更正而不是沿用旧措辞。

## Counterexamples
- status 回执不可得、被截断到无法覆盖目标服务，或其 producer/freshness 标记不明——先取得可信来源再裁决。
- 问题是「代码为何行为异常/渲染为何错」这类需要读实现与 git diff 的诊断——收敛裁决面答不了，本方法不适用。
- status 回执与其他独立回执冲突、无法按字段与代次判定新旧——此时才升级为多渠道核对，并按代次/时间戳排序裁决。
