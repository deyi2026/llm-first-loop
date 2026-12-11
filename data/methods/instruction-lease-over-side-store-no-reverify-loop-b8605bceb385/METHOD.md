---
method_id: instruction-lease-over-side-store-no-reverify-loop-b8605bceb385
name: instruction-lease-over-side-store-no-reverify-loop
description: 当任务指令本身携带完整授权契约——上游已核验的签名 Lease/版本/HEAD/workspace 断言、精确绝对 workdir、精确命令，并明示某状态 store（如 task_state）不是该授权的权威账本——时，『授权是否有效』这一未知量已在指令外被回答。本地上下文缺租约现场、或该 store 回执未反映 Lease，都不构成恢复性查询的理由：立即停止对非权威 store 的核对/恢复循环，按指令 fail-closed 执行唯一授权命令；工具明确拒绝→停止报告；成功→只做指令点名的后续（一次受管提交）并汇报回执。store 与指令不符时按 stale view 处理，而不是当作需要继续查证的矛盾。
aliases: task_state 不是权威账本就别再查, 签名租约在指令里直接按令执行, 纠偏即停恢复性查询, 协调视图与租约不符算过期视图, 明确拒绝才停的 fail-closed 执行
status: candidate
source_model: glm/glm-5.3-flash
source_episode_refs: episode:2588653e-b1f6-434b-b759-7a179d213ee4:94:ad6da6a3c65b45a0689b
evidence_refs: learning:learn:c44b0dcbde29
created_at: 2026-12-01T19:03:43.171331+08:00
updated_at: 2026-12-01T19:03:43.171331+08:00
---
## Trigger
指令自带授权契约（签名 Lease 有效性断言＋精确 workdir＋精确命令＋『某 store 非权威』的明示声明），而本地上下文缺失租约现场、或该 store（task_state/协调视图）内容与 Lease 不一致，诱使发起恢复性/核对性查询循环。

## Discriminator
指令流中当时可见的三件事实：(1) 已指明核验主体与对象（真实 Lane 版本、原 HEAD、正式 workspace、签名 Lease 有效）；(2) 精确调用参数已逐字在指令内，无需从 store 重建；(3) 明文声明该 store 不是本 Task Lease 的权威账本。三者齐备时，继续查询只会扩大枚举而不缩小任何未知量。

## Short path
- 读指令即判定『授权有效性』已被上游核验关闭，不从旁路 store 再证
- 若已在查非权威 store，立即停止该类查询（纠偏即停，不补查一次）
- 按指令逐字执行唯一一次授权命令（精确绝对 workdir＋精确命令）
- 工具明确拒绝→fail-closed：停止并如实报告，不尝试替代路径或改写命令
- 成功→只执行指令点名的后续（一次受管提交），核对回执 paths/old_head 与契约一致
- 汇报授权集内回执即收口，不做任何集外动作

## Stop conditions
- 工具对授权命令给出明确拒绝→停止并报告
- 授权集内动作全部完成且回执与契约一致→收口
- 回执与 Lease 契约出现矛盾（如提交 paths 超授权、old_head 不符）→停止报告，不自行修补

## Verification
- 命令回执退出码 0 且输出与契约对应（如逐 blob 校验命名）
- 提交回执 old_head 与授权预置 HEAD 一致、paths ⊆ 授权路径集
- 全程无授权集外动作；停止恢复性查询后该类查询计数为 0

## Counterexamples
- 指令没有精确调用参数、也无上游核验断言（如跨会话只给『继续』）→ 应先从 durable record 恢复原调用再执行，不可凭空契约直接跑
- 指令明示该 store 才是权威账本（与本次声明相反）→ 以 store 回执为准，不得跳过
- 旁路 store 揭示授权未覆盖的新前置缺口（如工作树含非本任务改动）→ 做一次有界核查后报告，而不是既不查也不循环查
- 工具静默失败或回执含糊（非『明确拒绝』）→ 不满足 fail-closed 的触发分支，需一次有界澄清而非继续执行或反复重试
