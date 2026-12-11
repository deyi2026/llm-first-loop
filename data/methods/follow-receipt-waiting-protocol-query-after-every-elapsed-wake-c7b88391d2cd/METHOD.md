---
method_id: follow-receipt-waiting-protocol-query-after-every-elapsed-wake-c7b88391d2cd
name: follow-receipt-waiting-protocol-query-after-every-elapsed-wake
description: 受管交付链等待异步依赖（独审子代理、push 闸审查、人工审批、远端 CI）时，闸/受理回执通常自带 waiting_protocol：先用指定 status 查询判定资格，仍运行才做有界等待，且『如使用普通 wait，每次返回后立即查 status，不连续只等墙钟』。本集 push 闸受理后先连发两次普通 wait，直到第 3 次触发 repeat_guard 才落账并切回规定协议，白耗约 240s；合并后复查 main CI 又出现 wait×3 连发。不变式：wake_reason=elapsed 只表示计时到点、零依赖状态，醒来后的下一步必须是依赖状态查询或真正独立工作，绝不 wait→wait 背靠背；多依赖（CI+审批）时每次醒来把全部 status 查询一并发出。
aliases: wait 醒来先查状态, 别连着两次普通 wait, 回执里的等待协议怎么执行, elapsed 只是计时到点, CI 审批双线轮询节奏
status: candidate
source_model: glm/glm-5.3-flash
source_episode_refs: episode:60178c68-fce2-4139-ab20-8de4cd35fa3c:7048:b7856f3d3d695ae05a05
evidence_refs: learning:learn:22e284082a2e
created_at: 2026-11-28T01:08:47.214967+08:00
updated_at: 2026-11-28T01:08:47.214967+08:00
---
## Trigger
正在等待异步外部依赖（子代理审查、准入闸、人工审批、远端 CI），且手中受理/进度回执给出了 status 查询通道或 waiting_protocol；或上一次普通 wait 仅返回 wake_reason=elapsed 而下一步又是同样的 wait。

## Discriminator
两个当时可见事实：①回执 JSON 中显式的 waiting_protocol/status 通道字段（指明查询工具与参数）；②普通 wait 回执只报『wake_reason=elapsed；等待期间未产生模型调用』——纯计时、不含任何依赖状态。因此连续第二个普通 wait 必然零信息，只有规定的 status 查询能缩小『依赖是否完成』这一唯一未知量。

## Short path
- 收到闸/审查/审批受理回执，先解析其 waiting_protocol：status 工具、参数、多审查并行说明
- 立即发起规定的 status 查询（如 review_admission action=status, child_id=…, wait_seconds=30）
- 回执仍 pending/running 才做一次有界普通 wait
- 每次 wait 返回 elapsed：下一动作是 status 查询；有并行依赖（如 CI+人工审批）则一次轮询全部
- status 给出终态（qualification=PASS / 审批已签发 verify_ref / mergeStateStatus CLEAN / check 全绿）→ 立即进入下一步交付动作
- 若 repeat_guard/重复告警已触发：先把已核事实+未决+下一步落账 task_state，再回到上述协议

## Stop conditions
- status 查询回执返回终态资格（PASS、签发、可合并、全绿）
- 阻塞式等待工具自身返回终态结果（无需再补等待）

## Verification
- 每次 wake 后的下一条工具调用是依赖状态查询或独立工作，绝非重复普通 wait
- 终态一律以 status/签发回执为准，不从已等待的墙钟时长推断
- 同一 run 内同一普通 wait 调用不应在协议切换前触发 repeat_guard

## Counterexamples
- 依赖无独立 status 通道、等待工具本身即阻塞事件等待（escalation_wait 超时返回）：原样重发同一等待调用就是正确的继续等待，不应夹插普通 wait 或换工具
- 等待调用自身携带终态（绑定完成唤醒直接返回 child_outcome=completed）：醒来即处理，无需再查
- 依赖纯定时、无任何查询手段：按 duration prior 定首查时刻，本条无从套用
- 存在真正独立可推进工作时优先做独立工作：本条只禁 wait→wait 连发，不要求放弃并行工作
