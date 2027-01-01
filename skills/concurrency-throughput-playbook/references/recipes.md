# 并发配方（按场景选，不混用）

## A. 批量 API / 限流 provider

适用：I/O 等待主导、请求彼此独立、provider 有 QPS/TPM/并发上限。

1. 先跑 `concurrency=1` 基线，记录单请求延迟、成功率、错误分类、p50/p95。
2. 分开配置：worker 数、每 worker 在途并发、全局请求间隔、队列上限。
3. 用 `scripts/ramp_planner.py --latency-ms ... --workers ... --global-rpm ...` 估理论上限；若 `raw_rpm > global_rpm`，先改全局 pacing 或降延迟，不加工人。若节流是最小间隔 `gap` 秒，先算 `60/gap` 次/分并与实测调用数/耗时对比：已达上限时加 worker 是空转，先缩间隔/降时延。
4. 放量 `1→2→4→8`，每档只改一个维度；闸门为无新增 429/5xx/timeout/重复副作用 + 吞吐接近预期 + p95/队列可接受 + 终态闭合。
5. 429/503 尊重 `Retry-After`，指数退避+抖动；不可重试错误直接进入失败分类，不无限重试。
6. 回执必须含：配置、实际并发、吞吐、p50/p95、错误分类、重试、重复检测、终态计数、产物路径。

## B. worker pool / 队列 / 流水线

适用：本地 CPU/IO 混合、任务可分片、需要背压。

1. 先分清 CPU-bound 与 I/O-bound；CPU-bound 不要用大并发掩盖单核瓶颈。
2. 有界队列 + 背压；worker 满载不再拉新任务。
3. 每个任务稳定幂等键；重试复用同 key 并带 attempt 序号。
4. 毒任务进 dead-letter 并标注原因，不静默丢；失败任务保留在分母。
5. 收尾顺序：停止派发 → 等在途终态/超时 → 汇总 completed/failed/cancelled → 释放资源。
6. 记录 dispatch 与 terminal 差额；`dispatched = completed + failed + cancelled + in_flight`。
7. 冻结单元（预注册/哈希/种子固定）需要并行时，只在外层把独立单元分给有界 worker；单元内部顺序、种子、制品保持冻结，所有 worker 共享全局 request-start gate。不要在单元内部加并发，否则破坏可复现性与预算口径。

## C. 多子代理 fan-out

适用：独立调研、独立审计、独立验证、可并行写作/复核。

1. 只派必要数量；任务书写清目标、输入、禁止项、写域、交付格式、验收项。
2. 写域互不相交，或只读；同文件/同会话状态不让两个写者竞争。
3. spawn 成功 ≠ 开始干活：核 child_id、lease、工具调用轨迹、首产物。
4. 父级不空转：spawn 后做自己的事，在 step boundary 批量 query；有界等待。
5. 终态分类：completed / truncated / failed / refused。截断且无结论时先查已落盘产物，不把半成品当结论。
6. 回执限长、结论先行、精确路径/SHA/未核项；详细内容落盘。
7. 跨会话用 help_request/help_inbox/help_resolve 留痕；pending ≠ 对方读到，必须核对真实回执。wake 日配额用尽时 pending 不会自动唤醒，需在对方 step boundary 或人工通道确认；不要重复刷屏或把消息发出当完成。

## D. 实验 cell（参数/工况/工具措施）

适用：多个独立条件需要同预算、同口径比较。

1. 每个 cell 独立 worktree/session/cache/输出目录/审计日志/经验写域；只读共享冻结件。
2. 预注册 `B_total` 与每 cell `B_i`，满足 `ΣB_i ≤ B_total`；并发不增加总预算。
3. 固定总预算时增加 cell 会摊薄每 cell 试验数；必须报告 `B_i/N_i/trials_per_cell/cost_per_valid_cell`。
4. 放量前先测全局 pacing；`1→2→4` 小 pilot 通过闸门才扩大。
5. 失败 cell、慢 cell、partial、未放行、缺失全部保留；不从分母删除。
6. 多比较做 Holm 校正或标 exploratory；禁止 best-of-many 对 baseline。
7. 并发不是处理变量；除非预注册专门对照调度方式，不比较并发 vs 串行的方法效果。
8. 并发只在外层：独立 cell 分给有界 worker，cell 内顺序/种子/制品冻结；所有 worker 共享全局 request-start gate，避免单元内并发改变预算或口径。
