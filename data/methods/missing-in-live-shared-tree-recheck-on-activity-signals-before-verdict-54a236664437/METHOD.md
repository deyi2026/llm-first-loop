---
method_id: missing-in-live-shared-tree-recheck-on-activity-signals-before-verdict-54a236664437
name: missing-in-live-shared-tree-recheck-on-activity-signals-before-verdict
description: 核实另一会话是否已把指定产物同步进共享组合树/共享工作树时，单时刻快照显示目标 blob 缺失或仍是旧基线哈希，不构成『未接收』终态。先用同一快照与近邻回执中的并发写入活性信号判别『未发生 vs 进行中』：staged/unstaged 计数相对对方上一 checkpoint 的增量、目标路径 mtime 逼近当前时刻、对方刚落地 checkpoint 或待 staging 协调项。信号存在→缺失与『进行中』兼容：不下终态结论、不代写（任务明令不重复开发时尤其），定点重读一次做逐字节 blob 等值比对；信号消失后的缺失才是终态缺失，转上报/协调。结论须分列『已到工作树』与『已进 index/基线』两层。
aliases: 共享树里文件还缺失是不是对方没同步, 核实别人有没有接收我的交付, 对方正在改组合树要等还是重读, 并发写入中的树别下未接收结论, 同步核实读到 MISSING 先看活性信号
status: candidate
source_model: minimax/MiniMax-M4
source_episode_refs: episode:df5fc59a-8e70-4a5d-b161-72c252c3bc7f:3421:a9e26793f81b8f98f5a8
evidence_refs: learning:learn:92fbf59c521c
created_at: 2026-12-05T19:22:39.038662+08:00
updated_at: 2026-12-05T19:22:39.038662+08:00
---
## Trigger
只读核实另一会话对共享组合树/共享工作树的接收或同步状态时，单次快照读取显示任务点名的目标产物缺失（MISSING）或仍为旧基线哈希。

## Discriminator
同一快照与更早回执中已存在的并发写入活性信号：unstaged/staged 计数相对对方上一 checkpoint 出现增量（如缺失读取的同一回执已标出『unstaged C21 delta』且文件数与对方 checkpoint 自报一致）、目标路径 mtime 接近当前时刻、对方刚落地的 checkpoint/协调项显示其在活跃推进——任一存在即『缺失=进行中』假设占优，无需宽枚举原因。

## Short path
- 读共享树一次：记录目标 blob 哈希与 dirty/staged/unstaged 计数（未知量：对方是否已接收）
- 读到缺失时不下结论，先在同一回执与近邻 checkpoint/help 状态中查活性信号（未知量：缺失是未发生还是进行中）
- 活性信号存在→不代写、不展开原因枚举，定点重读一次并做逐字节 blob 等值比对
- 比对全等→『已接收』成立即停止；同时核对是否已进 index/基线（未 staging 是另一事实，如实分列）
- 活性信号消失且复读仍缺失→按『未接收』上报或向对方发起协调，不动手代写

## Stop conditions
- 重读后目标 blob 与权威来源逐字节等值 → 已接收，停止核实
- 活性信号消失且复读仍缺失 → 终态缺失，转上报/协调，不再重读

## Verification
- 以 hash-object 级逐字节等值比对下『已接收』结论，不以文件存在性代替内容等值
- 结论分层对应证据：工作树已接收（blob 等值）与已进 index/checkpoint 基线（staged/计数）分列
- 核实期间状态若变化，两次读取均如实记录，不把中间态冒充终态

## Counterexamples
- 共享树无并发写者（自己的隔离 lane/独占树）：单次缺失即终态证据，直接修复或上报，不需活性判别与重读
- 对方 checkpoint 已声明完成而计数/mtime 均无变化：缺失是真缺失且与声明矛盾，走争议/协调路径，不等待重读
- 任务允许或要求自己补齐缺失（无『不重复开发』禁令）：活性判别确认对方停滞且超时后应接手代写，而非无限等待
