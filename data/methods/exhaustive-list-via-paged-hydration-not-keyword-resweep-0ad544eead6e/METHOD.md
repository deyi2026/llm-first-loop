---
method_id: exhaustive-list-via-paged-hydration-not-keyword-resweep-0ad544eead6e
name: exhaustive-list-via-paged-hydration-not-keyword-resweep
description: 当任务要从一篇已入库（有 evidence ref）的长文章/文档中提取完备清单（如全部代码指针、全部文件引用）时，若 hydration 回执已给出 range 元数据（next_start、complete、blob_sha256），就把“读完整 blob”当作唯一获取通道：沿 next_start 分页（或调大 requested_limit）直到 complete=true，再在完整文本上一次性提取清单。不要把关键词检索当文章阅读器、对同一篇反复换词捞片段——检索命中只能证明某片段存在，无法证明清单已取全，每次换词都是新一轮枚举并可能 miss。仅当只核实单条、文档未入库、或做跨文档相关性筛选时才应使用检索。
aliases: 指针清单怎么拿全, 换关键词搜同一篇还是漏, 检索拼不出完整清单, 长文章提引用先读完全文, evidence 回执给了分页句柄就该用
status: candidate
source_model: omlx/Qwen4-35B-A3B-oQ4e-mtp
source_episode_refs: episode:3fde83c7-5a78-40b3-8968-43263ae45725:169:b04ba6f32bb2470145ff
evidence_refs: learning:learn:ae16a18395ce
created_at: 2026-12-19T11:56:37.624169+08:00
updated_at: 2026-12-19T11:56:37.624169+08:00
---
## Trigger
需要从某个已有 evidence ref 的长 artifact 中提取完备清单（文章的全部代码指针/引用/条目），而非核实单条是否存在；且当时已看到 hydration 回执显示 complete=false 并给出 next_start。

## Discriminator
hydration 回执的 range 元数据（start/applied_limit/next_start/complete/blob_sha256）已在手：它表明该 artifact 是一个可按范围顺序读取的完整 blob，完备性由“读到 complete=true”机械保证；而 search_evidence 按词命中返回片段，不提供任何“已取全”的信号。

## Short path
- 确认未知量是完备清单后，读最近 hydration 回执的 range 元数据，确认 next_start/complete 可用
- 沿 next_start 顺序水合（必要时调大 requested_limit，回执已示 bounded_by_server_max=false），循环到 complete=true，期间不对同一篇换词检索
- 在完整文本上一次性机械提取全部指针/条目，落盘清单
- 对清单逐条在任务指定权威版本（如基线 commit）上独立核对
- complete=true 且清单核对完毕即停止；个别条目在权威来源查不到时才定点检索补证

## Stop conditions
- 水合到达 complete=true，完整文本在手
- 清单提取并逐条核对完毕，可出报告
- 元数据无 next_start 或 blob 不可分页时才退回检索通道，并在报告中声明完备性受限

## Verification
- 清单条数与完整文本中指针/条目出现次数一致，防漏提
- 水合循环显式终止于 complete=true，而非凭印象认为片段够了
- 每条指针在指定基线版本上独立验证并记录逐字/结构匹配结果

## Counterexamples
- 只需核实某一条指针/某段是否存在：定点 search_evidence 一步命中即可，水合全文是浪费
- 文档尚未入库、首次抓取即截断且无分页句柄：此时才需要重抓或改用检索
- 目标是跨多文档的相关性筛选（哪份材料与查询相关）：检索本来就是正确工具
- 文档极长而目标集中在已知章节：按范围/锚点直读该区间即可，不必全文读完
