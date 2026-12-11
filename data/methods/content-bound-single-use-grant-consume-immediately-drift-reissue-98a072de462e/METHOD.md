---
method_id: content-bound-single-use-grant-consume-immediately-drift-reissue-98a072de462e
name: content-bound-single-use-grant-consume-immediately-drift-reissue
description: 单次提权 grant 若绑定目标工件的内容哈希（申请时 file_sha256 防竞态）且 TTL 自批准时刻起算，它就是易腐资产：消费动作自带的防竞态校验本身就是目标新鲜度的权威裁决，消费前的人工前置核验既冗余又可能自伤——git status/diff 这类'只读'命令会刷新 index 字节，亲手使 sha 绑定失效；长发现链则烧光 TTL 窗口。正确顺序：回执到手先算硬截止，按 request_id 点查冻结账本一次取回逐字命令+sha+TTL；跳过触碰绑定目标的核验；消费前一刻点检目标哈希是否仍等于冻结值，一致则立即消费，漂移则不烧这次机会、按同一逐字命令重申并冻结当前版本，秒级批准后消费。
aliases: 提权批准后隔太久执行被拒, git add 授权被拒 index 内容变了, 防竞态 sha 不一致改走重申, 单次令牌到期前先消费后核验, 批准和消费之间别碰目标文件
status: candidate
source_model: glm/glm-5.3-flash
source_episode_refs: episode:4d443578-66bf-4154-b0ef-0dd286411702:1945:d4f1be4070dbe481bea8
evidence_refs: learning:learn:87b00e8059d6
created_at: 2026-12-09T23:05:54.844113+08:00
updated_at: 2026-12-09T23:05:54.844113+08:00
---
## Trigger
收到已批准的单次 host-grant/一次性令牌，绑定面含目标文件内容哈希（防竞态绑定）与自批准起算的短 TTL；消费前还需找回冻结的逐字命令文本或核验前置状态。

## Discriminator
当时已在手的可组合事实：①回执明示'单次、过期时间见 grant 记录、绑定精确命令文本/cwd/会话/路径，任何一项不同都会被拒'；②冻结记录展示目标文件申请时 sha256（防竞态替换绑定）；③本会话前置核验用的 status/diff 会刷新绑定目标（index）字节，且 TTL 窗口以分钟计。三者足以在发出消费命令前预判：该次消费大概率被拒，正确动作是重申而非重试。

## Short path
- grant 回执到手→先算硬截止（批准时刻+TTL），倒排预算：唯一必办发现是按 request_id 点查冻结账本
- 一次读取冻结记录，同时拿回逐字命令文本、目标 file_sha256、TTL、会话/cwd 绑定——不做 evidence 关键词扫荡、不枚举全部 worktree
- 跳过会触碰绑定目标的'只读'前置核验；目标新鲜度交给消费时防竞态校验兜底
- 消费前一刻点检：目标当前内容哈希==冻结 sha？一致→立即 execute_command 单次消费
- 不一致或已过期→不发消费命令，用 host_access_request 按同一逐字命令重申、冻结当前版本，批准后秒级消费，再补核验与下游

## Stop conditions
- 消费回执 exit=0 且 grant 记录 consumed_at 落账——停止全部发现，进入下游
- 消费前点检发现目标哈希≠冻结 sha、或 TTL 窗口已过——不发消费命令，直接转重申通道

## Verification
- 消费回执 exit=0 且 grant consumed_at 已写
- 若走重申：新申请冻结的 sha==消费前实测哈希，且批准到消费间隔为秒级
- 消费后目标状态（如暂存区）与冻结记录 justification 的预期一致

## Counterexamples
- grant 只绑定命令文本/cwd/会话、不含目标内容哈希且 TTL 宽裕——核验顺序与是否触碰目标都无关成败，常规'全面核验→消费'即可，不必倒排预算
- 绑定目标是不会被例行动作改写的静态工件，且消费前核验为任务必需——可先核验后消费，无需 sha 点检
- 存在必须在消费前写同一目标的必需动作（例如要先暂存其他文件）——sha 必然漂移，正确路径是完成该动作后重申并冻结当前版本，而不是抢消费
- 授权可重复消费（非一次性）——防竞态拒绝后直接重试即可，不需要重申通道
