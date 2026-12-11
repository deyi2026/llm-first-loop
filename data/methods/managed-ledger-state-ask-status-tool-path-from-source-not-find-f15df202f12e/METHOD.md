---
method_id: managed-ledger-state-ask-status-tool-path-from-source-not-find-f15df202f12e
name: managed-ledger-state-ask-status-tool-path-from-source-not-find
description: lane/goal/队列/回执这类工具自管的 CAS 账本，'当前态+版本'与'落盘位置'是两个各有权威面的未知量：状态问专用查询工具（coordination_status/frontier 一次调用即给 goal 行与 ver），位置问 owning 模块源码里的路径常量（'当前态/唯一权威源'注释直指 data/audit/*.jsonl）。先跨 data/ 目录 find/echo 枚举，会被备份目录、.tmp 克隆、测试 fixture、归档会话这类同形文件淹没且常常 miss；历史收件箱也不是账本的权威面。CAS 绑定本身依赖精确版本号，值得用最窄路径获取，不做发现性绕路。
aliases: lane 记录落盘在哪, ver 从哪里读, 别全库翻 jsonl, 状态接口先于目录搜索, 合并闸绑签发要动哪些文件
status: candidate
source_model: glm/glm-5.3-flash
source_episode_refs: episode:edeb7b39-7953-4aa2-86e7-4f6d737a6cac:3104:3d65f106535a4f5ac653
evidence_refs: learning:learn:d2e159915f3a
created_at: 2026-11-27T13:17:36.902473+08:00
updated_at: 2026-11-27T13:17:36.902473+08:00
---
## Trigger
需要工具自管记录（lane/goal/队列/回执账本）的当前态、CAS 版本或落盘位置，且该记录未以明确文件路径给出；环境中存在语义覆盖该状态的专用查询面。

## Discriminator
当时已可见的两条判别事实：①任务前沿回执本身就演示了协调态查询面的存在并返回 goal/task 状态与版本行（同一 store 的投影）；②'双账本/CAS last-write-wins'这类设计意味着记录由程序管理，其权威布局写在 owning 模块源码常量里——两者都不需要也无法靠扫 data/ 目录得到。

## Short path
- 未知量=当前版本/状态：直接调专用状态工具（coordination_status/frontier 类）拿目标 goal/lane 行与 ver，一次调用消解版本未知量；
- 未知量=物理落盘位置：grep owning 模块（lane.py/merge_queue.py 等）的路径常量与'当前态/唯一权威源'注释，定位精确文件（如 data/audit/lanes.jsonl、verify_receipts.jsonl）；
- 一条命令定点读目标记录：lane 当前态 + 新签发回执 + 队列项，逐项核对字段；
- 与状态工具报告互证一致后执行绑定（CAS v→v+1）即停；外部依赖（部署等）不由枚举推进。

## Stop conditions
- 状态工具已返回目标记录的当前版本/状态，版本未知量消解；
- 源码常量已给出确切 store 路径且目标记录已读到、字段核对完成；
- 绑定落盘完成，剩余仅为外部依赖，不再做任何发现性枚举。

## Verification
- 定点读到的账本当前态 version 与状态工具报告的 ver 互证一致；
- 回执 store 中目标 receipt 的 base/head/result/scope/ttl_s 与签发回执逐项一致；
- 全程零次发现性搜索：若中途仍想 find/翻目录，即信号说明走错了权威面，回退到工具/源码面。

## Counterexamples
- 记录无 owning 工具或工具面已损坏（如需对 lane_events 追加史做法证回放、store 报 corrupted）——此时文件系统+源码定位才是正路；
- 目标本身是用户自管的自由文件（文档/下载/导出包），无程序管理——从一开始就应做搜索发现；
- 状态工具投影缺所需字段（如仅给 goal 级 ver，而绑定需要文件内存储的 head_sha 明细）——转源码常量定点读文件，但仍不做目录扫。
