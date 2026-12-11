---
method_id: verify-receipt-resume-close-consumption-loop-via-named-verify-ref-3d70b6054018
name: verify-receipt-resume-close-consumption-loop-via-named-verify-ref
description: 延迟/重复到达的 verify_receipt 类审批 resume（回执已声明『专用宿主签发已完成；无需 execute_command 或 host-grant』并逐字点名 verify_ref=lane:base_sha）到来时，『原授权内是否还有未执行事项』的唯一未知量是凭证的消费闭合：签发完成且无 shell 令牌 ⇒ 不存在可消费令牌或可重放命令。以回执点名的 lane/receipt 标识为键，对消费侧权威账本（凭证行 result=pass；队列事件终态 merged 及 merge_commit）各做一次定点检索，再用 git 祖先核验 merge_commit 已进 main，即可裁定无未执行事项并落账。不要改用请求侧单号去请求账本考古、也不必先拉全量协调上下文——『是否已批准』已知，请求记录只重复它。
aliases: 重复的提权恢复通知如何裁定收尾, 凭证有没有被队列真正用掉, 合并提交是否已进主干快查, 批准后延迟到达的续办怎么一次对账, 无需命令的审批回执还有没有剩余动作
status: candidate
source_model: glm/glm-5.3-flash
source_episode_refs: episode:4d443578-66bf-4154-b0ef-0dd286411702:8036:c19dfbed356ba56083ae
evidence_refs: learning:learn:306fe5973d05
created_at: 2026-12-11T17:41:26.301193+08:00
updated_at: 2026-12-11T17:41:26.301193+08:00
---
## Trigger
人工批准的审批/提权单延迟或重复 resume 到来，且回执已声明签发完成、无需 execute_command/host-grant，并逐字给出 verify_ref（lane:base_sha 形态）——verify_receipt 类，无 shell 令牌。

## Discriminator
当时已在手的三件事把候选空间从『全部账本』缩到一次闭合检查：(1) 回执点名的 verify_ref 就是消费侧账本的连接键（凭证账本 receipt_id=lane:base_sha、队列事件 lane_id）；(2) 上一轮 task_state 已载明同型 ESC 的消费路径模板与 audit 账本文件名清单；(3) 回执声明签发已完成 ⇒ 义务只剩『凭证是否已消费、合并是否落地』。

## Short path
- 恢复 task_state：取同型裁定模板、audit 账本文件名、当前 main 位置
- 解析 resume 回执：确认『签发完成、无需 execute_command/host-grant』⇒ 无令牌可消费、无命令可重放；逐字取 verify_ref
- 以 lane/receipt 标识为键，对凭证账本与队列事件账本各做一次定点内容检索：凭证行存在且 result=pass；队列终态 merged，记 merge_commit
- git merge-base --is-ancestor <merge_commit> main 核验落地
- 裁定无未执行事项，落账 task_state（后续同类 resume 直接引用）；停止

## Stop conditions
- 凭证行 result=pass ∧ 该 lane 队列终态 merged ∧ merge_commit 为 main 祖先 ⇒ 义务闭合，停止
- 任一环节断裂（无凭证行 / abort 后未重入队 / 未 merged / 非祖先）⇒ 义务未闭合，转入授权内的真实待办处置或上报，而非走忽略分支

## Verification
- receipt_id 与回执 verify_ref 逐字一致且 result=pass
- queue.merged 的 merge_commit 通过 git 祖先核验（ANCESTOR_OK）
- 全程零令牌消费、零命令重放，与 resume 约束一致

## Counterexamples
- 回执未点名 verify_ref，或显示凭证未签发/令牌未消费 ⇒ 套用会漏掉真实待办；先解析请求记录确认义务类型与待执行项
- ESC 属 execute_command/shell 令牌类 ⇒ 义务是令牌消费本身，verify_receipt 消费链不适用
- 凭证已签发但队列项 abort 后未重入队，或 merged 提交并非 main 祖先 ⇒ 非『已服务』，需在授权内接续而非直接裁定闭合
- 任务目的就是举证请求元数据（批准人、审批时间线）⇒ 请求侧账本检索本身即目标，不是摩擦
