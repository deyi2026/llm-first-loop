---
method_id: coordination-artifact-id-first-payload-as-provenance-hub-8ff0c768b86a
name: coordination-artifact-id-first-payload-as-provenance-hub
description: 跨会话/多 lane 协作任务中，任务文本逐字给出对端协调工件（help_request/interop JSON/交接回执）的精确 id，以及对端已落地产物的模块路径时：第一动作是用精确 id 直达并读取该工件，而不是先做通用词文件名搜索或枚举 worktree。该工件的结构化 payload（lane_id、对端 session id、接口契约内的模块/函数名）是对端工作区与事故日志的 provenance 枢纽：lane_id 查正式 lane 登记表得对端 worktree；session id 定位事件日志核真实 wire 协议。文件名搜索仅命中 site-packages/第三方 SDK 即为噪声与搜索面盲区信号（sibling worktree 常不在索引面），不得据此断言目标缺失或升级为全量枚举。
aliases: 任务里给了单号先查单号, 先读对方发来的消息再动手, 消息里带着 lane 和会话号, 别把 worktree 挨个翻一遍, 搜出来全是 venv 第三方文件, 按登记表找对方工作区
status: candidate
source_model: minimax/MiniMax-M4
source_episode_refs: episode:df5fc59a-8e70-4a5d-b161-72c252c3bc7f:1007:0637a5a8ab08c87bf402
evidence_refs: learning:learn:487dc574f659
created_at: 2026-12-04T19:52:58.817497+08:00
updated_at: 2026-12-04T19:52:58.817497+08:00
---
## Trigger
跨会话/多 lane 协作任务：任务文本逐字给出对端协调工件的精确 id（如 help_request 编号）与对端已落地产物路径/函数名，而对端工作区位置（哪个 worktree）与事故日志位置尚未知。

## Discriminator
两条当时已可见的事实：(1) 逐字给出的协调工件 id 是结构化互操作存储的直接地址，一次精确定位即可命中；(2) 通用词文件名搜索的命中全部落在 site-packages/第三方 SDK 目录（如 anthropic 异常类型文件）→ 命中即噪声，且说明索引面可能不含 sibling worktree，不构成继续宽枚举的理由。

## Short path
- 用任务逐字给出的协调工件 id 做一次精确定位并直读该 JSON（未知量：对端接口契约与身份信息在哪）
- 从 payload 提取 lane_id、对端 session id、接口契约中的模块/函数名（未知量：对端工作区在哪、接口长什么样）
- 用 lane_id 查正式 lane 登记表得对端 worktree 路径，直读其中被点名的实现文件（未知量：实现是否真实落地）
- 需核事故真实协议时，用 payload 的 session id 定位事件日志，读 transport-opened 条目的 wire_protocol 字段，不按错误体 vendor 风格推断（未知量：事故走的哪条 wire 协议）
- 身份与接口契约齐备后立即停止发现，进入实现并回复该协调工件

## Stop conditions
- 已由精确 id 取得协调工件，并沿其 lane/session 边核到对端实现文件与事故日志 → 发现阶段结束
- 精确 id 在存储中无命中 → 如实报告缺口并停在明确候选/路径，不转为全目录或逐 worktree 枚举

## Verification
- 所读工件的 id 与任务文本逐字一致
- 对端 worktree 路径可由 lane 登记记录字段证实，而非来自枚举命中
- 后续引用的 session/事件日志路径可回溯到 payload 字段
- 错误体 vendor 风格与 wire_protocol 字段冲突时，以传输层事件记录为协议权威

## Counterexamples
- 任务只有症状/关键词描述、无任何逐字 id 或路径 → 宽发现是正当起点，本方法不适用
- 协调工件 payload 是纯自由文本、无 lane_id/session 等结构化身份字段 → 无边可沿，退回常规检索
- vendor/SDK 目录命中本身就是调查目标（如研究第三方异常类型的语义）→ 噪声判定失效
- 单仓单工作区、无 lane/worktree 体系 → lane 登记边不存在，只能直接定位文件
