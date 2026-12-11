---
method_id: authorization-coupled-rejection-check-signing-authority-then-fallback-ch-28af732acc53
name: authorization-coupled-rejection-check-signing-authority-then-fallback-channel
description: 确定性参数拒绝的 reason 形如『P requires FLAG』且 FLAG 是授权能力（如 wake 类续跑签发）而非可填补的数据字段时，唯一未知量是『本 run 类型能否签发 FLAG』，答案就在工具 schema 的授权条款里。先对照签发主体与当前 run 类型再行动：可签发→带 FLAG 单次重试；不可签发→该通道重试空间为空，任何参数重排重试都注定失败，应一次性降级到主任务回执已写明的备用协议（本集为审查受理回执的 waiting_protocol 有界轮询至终态），并记录通道不可用。本集把授权拒绝误读成缺配套参数，多烧一次注定失败的重试才降级。
aliases: wake 授权只有真实用户 run 能签发, requires 型拒绝是授权问题不是缺参数, 后台会话不能自我唤醒就降级轮询, 参数被拒先查签发权限再决定重试, 唤醒通道用不了改走等待协议
status: candidate
source_model: glm/glm-5.3-flash
source_episode_refs: episode:1598e0e4-1823-42dd-a1de-d019bb3e79ce:729:7f8f4df79ec3cf99f0c3
evidence_refs: learning:learn:059323483010
created_at: 2026-12-03T00:35:21.880349+08:00
updated_at: 2026-12-03T00:35:21.880349+08:00
---
## Trigger
执行派工异步任务时，某工具调用被确定性参数约束拒绝，reason 将某参数与授权旗标耦合（如 event_predicate requires wake=True），且主任务回执已写明备用等待协议

## Discriminator
拒绝文本点名的是授权旗标而非缺失数据（『requires wake=True』+『谓词不携带授权语义』），且 schema 当时已写明签发主体：一次性续跑仅在当前真实用户 run 可签发、后台续跑不能递归再唤醒、定时会话与子代理不得递归签发——第二次尝试前即可确定本 run 无法签发该旗标，重试空间为空

## Short path
- 收到『P requires FLAG』型拒绝：先判定 FLAG 是数据字段还是授权能力（读 schema 授权条款），不急于补参数
- 把唯一未知量定为『本 run 类型能否签发 FLAG』，与 schema 写明的签发主体（真实用户顶层 run）逐条对照
- 不可签发：对本通道不做任何参数重排重试，一次性切换到主任务回执已写明的备用协议（status 有界轮询至终态）
- 可签发：带 FLAG 做一次重试；若仍被拒则按上一条降级
- 在账本/回执中记录『该唤醒通道本 run 不可用』及实际使用的降级路径

## Stop conditions
- 备用协议到达终态（qualification=PASS/FAIL 且 artifact_reviewed=true、指纹回显一致）即停止轮询
- schema 证实 FLAG 可由本 run 签发时，只做一次带 FLAG 的重试，不做参数变体循环
- 既无签发权也无已文档化备用协议时，向派工方如实报告通道限制，不自行发明重试循环

## Verification
- 重读拒绝原文：要求项确为『requires <授权旗标>』而非自描述缺失数据字段，才归类为本方法
- 引用 schema 授权条款的签发主体，与当前 run 类型对照，作为放弃通道的书面依据
- 降级后必须走与回执 waiting_protocol 一致的权威终态核验，并核对指纹/SHA 回显

## Counterexamples
- 拒绝 reason 是命名缺失数据字段且取值可从任务上下文获得（缺 child_id/workdir 等）→ 走补字段差分单次重发，不适用本卡
- FLAG 在当前 run 类型内本就可签发（真实用户顶层 run 的 wake、或无需授权的 remind 模式）→ 直接带 FLAG 单次重试即可，无需降级
- 准入闸拒绝的是覆盖参数组合不合法（如 scope=patch 对某 kind）→ 按覆盖放宽换维度重发，与授权签发无关
- 拒绝源于护栏语义误分类（只读命令被当写操作拒）→ 用拒绝标签与命令真实语义的矛盾作判别事实，不是授权问题
