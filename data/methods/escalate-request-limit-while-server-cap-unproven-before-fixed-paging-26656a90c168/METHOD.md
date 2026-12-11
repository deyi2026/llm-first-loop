---
method_id: escalate-request-limit-while-server-cap-unproven-before-fixed-paging-26656a90c168
name: escalate-request-limit-while-server-cap-unproven-before-fixed-paging
description: 对带 range 元数据的证据/网页读取回执续读时，若回执显示 complete:false、next_start 存在、applied_limit==requested_limit 且 bounded_by_server_max:false，说明当前页大小是调用方自选而非服务端上限：下一次请求应直接加大 requested_limit 对准剩余区间，而不是按同一固定页大小机械翻页；只有当回执出现 bounded_by_server_max:true 或实际返回量小于请求量时，才承认上限为真并按其分页到 complete:true。何时停由回执游标与完整性字段决定。
aliases: 长文分段拉取太碎太慢, 一次把整篇读完再总结, 回执没说被服务端截断就该加大一次读取量, 固定4000字一页翻好多轮, hydration翻页续读
status: candidate
source_model: minimax/MiniMax-M3.1-Flash
source_episode_refs: episode:023387fb-6e46-4143-aa1f-ed846ebe41f9:1:ff586e2fc7e4f6b3271b
evidence_refs: learning:learn:c5f5902509e0
created_at: 2026-12-03T17:20:54.199924+08:00
updated_at: 2026-12-03T17:20:54.199924+08:00
---
## Trigger
任务需要完整读取一篇已成功抓取但分页返回的长文/长证据；回执带有 complete、next_start、bounded_by_server_max 等 range 元数据，需据此决定续读方式。

## Discriminator
读取回执中 bounded_by_server_max:false 且 applied_limit==requested_limit——页大小是自选的，没有任何服务端强制上限的证据；coverage 标 source_partial 说明后方仍有未读内容（本集首次续读回执即同时给出 complete:false/next_start:4000/bounded_by_server_max:false，却仍按 4000 重复请求了三次）。

## Short path
- 先读回执三要素：complete、next_start、bounded_by_server_max，确定剩余量与上限状态
- complete:false 且上限未被证明为真 → 下一次请求把 requested_limit 提到覆盖剩余（或显著加大），起点仍用回执给的 next_start
- 若新回执显示 bounded_by_server_max:true 或 count<requested → 上限为真，改按真实上限逐页推进
- 任一回执 complete:true 且 next_start 为 null → 停止读取，转入分析/总结，不重读已展示区段

## Stop conditions
- 收到的回执 complete:true 且 next_start 为 null，立即停止读取
- 出现 bounded_by_server_max:true 后不再加大请求，按该上限分页
- 任务实际只需要锚点片段或单一字段时，不做全文续读

## Verification
- 末页 complete:true、next_start 为 null；各页 blob_sha256 一致，range 连续覆盖 0..末尾
- 全文读取的调用次数应接近 ceil(总长/实际上限)；显著多于该值说明页大小被自设过小

## Counterexamples
- 回执已标 bounded_by_server_max:true：上限是服务端强制，加大请求只会被截断，应按真实上限分页
- 任务只需某锚点或单一字段（如查一个函数签名、一段引文）：按有界跨度定点读，不应也不能拉全文
- 剩余体量未知且可能巨大（整库、整书）：盲目加大 limit 会撑爆上下文，应先探测总长或按段推进
- 只为判断某内容是否存在、且当前 coverage 已足以支持存在性门控结论时，不适用全文续读
