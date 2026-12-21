---
method_id: audit-old-request-via-named-successor-chain-stop-at-terminal-observation-a37017365e9a
name: audit-old-request-via-named-successor-chain-stop-at-terminal-observation
description: 审计一个历史提权/审批请求"要不要重发/重做"时，不要全库考古：本 lineage 持久化 task-state 中已逐字点名的前驱失败详情、替代请求 id 与预设接续链，把剩余未知量坍缩为有限次定点探测——每个点名状态转移各查一次权威账本（后继是否 approved、lane 是否 merged）。即使该记录带过期/代际标记不能直接采信其断言，它仍可作为探针清单使用。首个终态观察（merged/complete）即关闭用户条件树的全部行动分支，停止发现并只做汇报；此后继续 ls 目录、跨文件关键字扫荡或重复解析同一账本都是零信息长尾。
aliases: 旧提权申请还要不要重新发起, 历史审批单现在是什么状态, 被替代的请求是否已办完, 重发凭证前先看有没有新单子, 过期审批要不要补办
status: candidate
source_model: minimax/DeepSeek-Flash
source_episode_refs: episode:92e0a995-8245-4ace-a79b-97f9011d3902:1299:b77a2516fa75c046d52c
evidence_refs: learning:learn:ef1ec0da44c7
created_at: 2026-12-21T08:45:33.838101+08:00
updated_at: 2026-12-21T08:45:33.838101+08:00
---
## Trigger
用户要求核对某个带精确 id 的历史提权/审批请求的原始任务与当前状态，并按条件树决定行动（pending→等待 / 凭证有效→继续 / 失效且操作未完成→重发）；本 lineage 已存在持久化 task-state 或事件流，其中逐字点名了该请求的失败详情、后继请求 id 与接续步骤序列。

## Discriminator
带代际标记的历史 task-state 虽不能直接采信结论，但它逐字点名的标识符（旧 id 的失败 detail、后继请求 id、lane id、等批准→verify_ref→入队→合并→回执的预设链）把"当前状态/是否已完成"从全库候选坍缩为一份封闭探针清单；且用户条件树本身含"已完成→不行动"分支，一旦权威源观察到终态，所有重发/重做分支即关闭，只剩汇报。

## Short path
- 按精确请求 id 对审批账本做一次定点检索，确认旧请求终态与失败 detail（未知量：该请求现在什么状态）。
- 读本 lineage 持久化 task-state/事件流，提取点名后继请求 id 与预设接续链（未知量：失败后是否已有替代、还剩哪些步骤）；只作探针清单，不直接采信其结论。
- 对链上每个未决转移各做一次定点探测：审批账本查后继 id 是否 approved；lane/队列账本或 git 主干查操作是否已达终态。
- 首个终态观察（如 lane.closed merged、goal complete）即停止发现，输出"已由后继取代并完成、无需重发、无需重做"的裁定，并逐条引用账本行。

## Stop conditions
- 旧请求 failed、点名后继 approved、操作终态（merged/complete）三者均由权威账本行确认——此时任何进一步核对都是零信息，只汇报收口。
- 链上任一环节探测显示未达成终态（后继仍 pending 或也失败、lane 未合并）→ 停止审计性探测，切换到条件树的"重新核验并按原类型重发"分支，而不是继续加查。

## Verification
- 每条裁定事实可指回一条带精确 id 的权威账本行/回执（旧 failed 行、后继 approved 行、lane.closed merged 行），无推断式结论。
- 带代际标记的 task-state 断言不作为裁定依据，只作探针清单；探针结果与记录断言冲突时以权威账本为准。
- 汇报与用户条件树逐分支对齐，并明确声明未复用过期凭证、未重放已完成操作、本轮仅只读核对。

## Counterexamples
- 后继链任一环节未达成（后继 pending/失败、lane 仍在 verifying、操作未完成）：终态未观察，不得套用"停止并裁定无需行动"，应走重发分支。
- task-state 未点名后继 id 或按点名 id 查无记录：探针清单失效，此时才需要事件流/请求账本的关键字或目录级宽发现。
- 请求不属于本 lineage（跨会话/外部请求，无本地状态链可用）：本方法不适用，按通用账本考古流程处理。
- 用户条件树不含"已完成"分支（例如要求无论完成与否都重发）：终态观察不关闭行动分支，停止条件须按该任务自己的树重设。
