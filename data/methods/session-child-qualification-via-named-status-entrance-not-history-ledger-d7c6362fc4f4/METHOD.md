---
method_id: session-child-qualification-via-named-status-entrance-not-history-ledger-d7c6362fc4f4
name: session-child-qualification-via-named-status-entrance-not-history-ledger
description: 本会话刚受理的异步审查子代理，其 live qualification 的唯一权威核对入口是受理回执点名的 status；child_id 由本会话生成，结构上不可能存在于既往会话的 history 账本，账本查询只会返回 found=false/historical_only=true 的空跳。status 给出终态、该 child 结果回执给出明细后任务已满足，不再用账本交叉复核资格；若已误查且 found=false，报告只需一句『账本不含本会话 child，资格以 status 回执为准』，不当作异常或负面证据展开。
aliases: 刚受理的审查任务去哪核实资格, 历史账本查不到本次审查正不正常, 终态拿到后还要不要再复核一遍, 子代理资格以哪份回执为准
status: candidate
source_model: minimax/MiniMax-M4
source_episode_refs: episode:2867d51d-de6e-466b-a095-6b2bce94f15e:1:58220af29512edae9df7
evidence_refs: learning:learn:83c3a5739b28
created_at: 2026-12-19T10:33:52.328705+08:00
updated_at: 2026-12-19T10:33:52.328705+08:00
---
## Trigger
异步审查/子代理任务在本会话内 start 受理，已按 waiting_protocol 用 status 拿到非 pending 终态与 qualification，并已从该具名 child 的结果回执取得全部要求明细；此后仍想再查 history/账本『确认 child 存在或资格可信』

## Discriminator
start 回执的 waiting_protocol 已点名 status 为资格核验入口（『唤醒后仍须 status 核验资格』），且该 child_id 是本会话 start 回执当场生成——它只存在于本会话的 status/结果通道，既往会话 history 账本对它结构性 found=false

## Short path
- 受理后按 waiting_protocol 轮询：status(有界等待)→pending 则一次有界 wait→再 status，直至 qualification 非 pending 且 artifact_reviewed=true
- 读该具名 child 的结果回执取发现明细与自报指纹，与 Host 回执 candidate_sha256 前缀核对
- 需要证据引用时，用 list_evidence 近窗列表按 source=工具:id 与 acquired_at 取本会话 refs
- 跳过一切 history/账本查询，直接按任务书要求字段组装报告，资格与范围均以 status 回执为准

## Stop conditions
- status 回执 qualification 非 pending、artifact_reviewed=true，且指纹与冻结 candidate_sha256 前缀一致
- 结果回执明细已逐条覆盖任务要求的返回字段（标识/指纹/裁决/分级/证据引用），无需任何第二通道补充

## Verification
- 结果回执 reviewer 自报 FINGERPRINT 与 Host candidate_sha256 前缀逐字符一致
- 报告每条证据引用都能对应 list_evidence 中本会话窗口内的具名工具回执 ref
- 若确已发生 found=false 的账本查询，报告中将其降级为一句边界说明，不进证据链

## Counterexamples
- 任务是审计或回收既往会话的历史审查记录——history 与 historical_only=true 正是预期且有用的结果，应当查询
- 点名的 status 入口自身失败、超时或 qualification 字段自相矛盾，需要第二通道佐证资格
- child 产生于更早会话、本会话仅做回收：应走结果回读/存档定位，而不是假设其在本会话 status 通道内
