---
method_id: relay-verify-authoritative-surfaces-copy-scope-first-af72a3077880
name: relay-verify-authoritative-surfaces-copy-scope-first
description: 接手跨会话接力快照后需核验『来源会话做到哪、哪些用户指令已生效、外部副作用是否收敛』时：以快照头部声明的复制范围作检索先验（『消息未复制』⇒本地 evidence 对来源内容结构性缺席，search_evidence 必 miss）；用跨会话可读的权威状态面——Goal checkpoint 时间线、task frontier、争议任务验收原文——逐条裁决快照声明与指令落地差分，而非扫描全 workspace 事件流/协调视图/收件箱重建来源轨迹。按会话 ID 全文查事件流会命中其他会话提到该 ID 的行：先核对每行 session= 字段，第三方 trace 只可当接管先例背景，永不构成来源会话状态证据。权威面未覆盖的外部副作用用有界探针，命令面先最小 canary，超时即判面不可用、如实报『未核验』；需写权限的差分留给 owner 会话。
aliases: 接力快照怎么核实来源会话进度, 事件流按会话ID搜出来的是别的会话, 跨会话写被拒后还能查什么, 快照消息未复制先核哪里, 命令超时先echo探活再下结论
status: candidate
source_model: glm/glm-5.3-flash
source_episode_refs: episode:a9b5778e-4414-47cb-966f-b4616f7316fb:0:4519c8236d96f9d17cb4
evidence_refs: learning:learn:bdf5eb93c63c
created_at: 2026-11-28T09:17:32.315102+08:00
updated_at: 2026-11-28T09:17:32.315102+08:00
---
## Trigger
接手跨会话接力/交接快照，需要核验来源会话执行终态（推进到哪、哪些指令生效、外部副作用终态），且快照头部已声明来源消息未复制到本会话；Goal/Task 记录跨会话可读但跨会话写被拒。

## Discriminator
进入任何事件流/全库扫描之前就有三条事实把搜索空间收窄：①快照头部明示『消息 3354 条（未复制）』——本地 evidence 检索对来源内容结构性必 miss；②首个 get_goal 回执已自带 owner 归属、跨会话写拒绝码和权威 checkpoint 时间线（Wave-3 合入 main @01:18:31），与协调消息（PR118/main=4f1157055）构成双源；③task frontier 已给出全量任务态差分（B4/B7 done、B3 应 blocked 仍 pending）。『来源会话做到哪』由此从『全 workspace 线索』缩成『两个只读面＋一份差分清单』。

## Short path
- 读快照头部 copy-scope 声明与 Goal/Task 可读性，列出可用权威只读面
- get_goal：checkpoint 时间线逐条比对快照里程碑与协调消息，记录 owner 与写权限边界
- task_frontier + task_get（争议任务）：任务态与用户指令逐条比对，列出生效/未生效差分及验收依据
- 权威面未覆盖的外部副作用（部署终态、本地 Git/receipts）才动探针：命令面先 echo 最小 canary；canary 或目标探针超时即判该面不可用，结论记『未核验』而非猜终态
- 只读持久化核验结论（差分 + 待 owner 动作清单）后收口报告；git 层交付断言留给命令面恢复后按 named ref 裁决

## Stop conditions
- checkpoint+frontier 与快照声明/协调消息双源一致，且生效/未生效差分清单已列明
- 最小 canary 超时 ⇒ 该执行面不可用，停止重试真实命令
- 所需动作被权限拒绝（cross_session_write_denied）⇒ 记录待 owner 执行，不代写
- 用户所需事实已由权威回执闭合，停止发现，不做额外『再确认』

## Verification
- 每条结论标注回执来源与时间戳（get_goal/task_frontier/task_get），可复述可复核
- 事件流每行命中先核对 session= 字段，与被查会话 ID 不符的行不计入来源会话证据，只可作背景先例
- 未核验项（部署终态、Git 本地态）在报告中显式标为 unknown，不与已核结论混排

## Counterexamples
- 快照声明消息已复制、来源 evidence 本会话可读 → search_evidence 是合法首跳，不必绕开
- 门控未知量是『属主会话是否仍在活跃写』（checkpoint 时间可能落后于实际进度）→ 应先做属主 liveness 门控，再读终态面
- 断言是 git 层交付谓词（已合并/已推送/提交在某 ref）且命令面可用 → checkpoint 文字只是旁证，必须按 named ref 祖先关系裁决，不能凭双源文字宣布『已确认』
- Goal/Task 记录对读本会话也被拒或 checkpoint 被截断 → 权威面缺席，此时才退回事件流/协调视图兜底
