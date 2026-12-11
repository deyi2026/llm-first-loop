---
method_id: task-terminal-rejection-verdict-old-lease-dead-request-new-lease-for-suc-32e084a6ac20
name: task-terminal-rejection-verdict-old-lease-dead-request-new-lease-for-successor-task
description: 按 Task 粒度签发授权的体系里，当前 Task 回执已转终态 done 后，为下一阶段做任何授权作用域动作收到 unauthorized task_not_in_progress，是裁决类信号：lease 有效性与 Task 生命周期绑定，授权窗口已随 Task 关闭，剩余 TTL 无意义。此时不应重试原调用、不应为满足『task 在跑』检查而拉起子进程（拒绝提示恰好会诱导这一步）、也不应续期或重签旧 lease——这些都属自授权风险。正确动作：登记真实缺项（Owner 为后继 Task 签发新 lease），并把下一阶段物化为带验收标准、范围与现行 issuer 实际能力一致的后继 Task 作为具体签发目标，然后停止本阶段授权动作等待签发。同样的拒绝若发生在 Task 存在但尚未启动时，则是调用方可修复的（先启动 task），不适用本方法。
aliases: Task 完成 lease 跟着作废, lease 没到期却用不了, 授权绑定 task 换任务要重签, 授权拒绝说任务已不在运行, 下一阶段卡住请 owner 签发新 lease
status: candidate
source_model: minimax/MiniMax-M4
source_episode_refs: episode:0a77ee6a-5b4d-4951-b14e-42c0d556a1ae:183:8914d467a23fd4141e14
evidence_refs: learning:learn:edba53a85df9
created_at: 2026-12-06T21:20:22.838659+08:00
updated_at: 2026-12-06T21:20:22.838659+08:00
---
## Trigger
当前 Task 的正式回执已转终态 done，继续用原 lease 为下一阶段执行授权/lease 作用域的动作或查询，收到 unauthorized task_not_in_progress（未启动子进程），且 goal 还有后续阶段待做。

## Discriminator
两个当时可见事实同时闭合：①紧邻的前置正式回执显示被绑定 Task 已到终态 done、无子进程在途；②拒绝原因命名的是被绑定对象的生命周期状态而非任何可设置参数，且附带『未启动子进程』这类易误读为可自行补救的提示。Task 终态 + 生命周期型原因 = 授权窗口随对象关闭，不是本次调用的参数差分。

## Short path
- 对照紧邻前置回执，确认被绑定 Task 已转终态 done 且无子进程在途
- 排除参数差分解释：原因未命名任何可填字段，判定为裁决类拒绝，不重试原调用
- 不拉起子进程、不续期/重签旧 lease；读出当前 lease 剩余 TTL 与绑定对象，记录『期内有效但绑定已失效』
- 登记真实缺项：Owner 为后继 Task ID 单独签发新 lease；同时把下一阶段物化为带验收项的后继 Task 作为具体签发目标
- 停止本阶段授权动作，输出边界声明与最小请求，等待新 lease

## Stop conditions
- 收到绑定后继 Task/会话的新 lease，且动作集与 TTL 与现行 issuer 实际能力一致，才继续下一阶段
- 重读回执发现 Task 实际未到终态（只是尚未启动）→ 改走『启动该 task』修复，本方法作废
- 拒绝原因实为可设置参数差分 → 改走合同差分翻译后原 lease 重签，本方法作废
- 确认 lease 绑定对象是 session/goal 级而非 task 级 → Task 终态不影响授权，继续用原 lease

## Verification
- 登记的真实缺项与拒绝原因码逐字对应，不转述放大
- 确认全程未自授权：未拉子进程满足检查、未重签/续期旧 lease、未使用未启用的授权形态
- 后继 Task 的验收与范围对照现行 issuer 实际能力核实，不照抄设计文档中自述未批准的拟议条款
- 新 lease 到手后核对其绑定 task_id 与会话匹配

## Counterexamples
- 拒绝原因是缺失字段/参数错误（如格式非法、缺字段）：属合同差分类，按既有 rejection-reason-as-contract-diff 方法机械翻译填补后重签，不升级到请求新 lease
- Task 记录存在但尚未启动（子进程未起且 task 仍 open）：task_not_in_progress 此时可由调用方修复（先启动 task），不得判定 lease 已死
- lease 因 TTL 到期失效而 Task 仍 open：走续期/重签路径，不是『随终态失效』
- 拒绝是超时/5xx 等瞬态错误：不是授权裁决，先验证宿主存活再决定是否重发
- goal 无后续阶段：Task 终态且无后继=收尾完成流程，不创建后继 Task 也不请求新 lease
