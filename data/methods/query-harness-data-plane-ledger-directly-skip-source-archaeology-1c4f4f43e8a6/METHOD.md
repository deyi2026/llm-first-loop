---
method_id: query-harness-data-plane-ledger-directly-skip-source-archaeology-1c4f4f43e8a6
name: query-harness-data-plane-ledger-directly-skip-source-archaeology
description: 需要某条运行记录（lane/账本/审计条目）的当前状态来决定下一步时，若该 store 由运行环境自身维护——本回合回执已自证该子系统活跃（如 lane board 快照）、banner 已声明受管审计目录——且手上已有能唯一命名记录的精确 token（分支名/goal_id/SHA），就用该 token 对数据面做一次定点内容查找直接取记录；不要为找存储位置而枚举实现树文件名或 grep 源码反推存储布局。只有 token 在数据面无命中或账本疑似被轮转时，才升级为读声明寻址方案的源码/文档。
aliases: 记录现状去哪看最快, 别去代码里找文件路径, 分支名一把 grep 命中记录, lane 状态本子直接翻, 先查数据别读实现
status: candidate
source_model: minimax/DeepSeek-Flash
source_episode_refs: episode:5afccd41-1e22-4c1c-94f1-f8d9a82f4927:241:34dbd86506ad1ef5309b
evidence_refs: learning:learn:a43d8ef34067
created_at: 2026-12-21T20:40:48.039146+08:00
updated_at: 2026-12-21T20:40:48.039146+08:00
---
## Trigger
需要判定某条工作/账本记录的当前状态（用于给出下一步建议或收口动作），且目标 store 由运行 harness 自身维护：本环境回执已展示该子系统输出，banner 已声明受管审计目录；手上已有唯一命名该记录的精确 token（分支名/goal_id/SHA）。

## Discriminator
未知量是『记录的当前内容』而非『机制如何实现』；store 的存在与本地归属已由本回合回执/banner 自证（本地数据面 jsonl 账本）；精确 token 已在门禁回执或会话上下文中出现。三者齐备 ⇒ 一次数据面定点查找即可取到记录，实现面发现（文件名枚举/源码 grep 反推路径）不提供新信息，只增加往返与超时风险。

## Short path
- 门禁面一次定点查询（如 gh pr view --json 指定字段）拿门禁状态与 head SHA
- harness 自报面一次查询（队列/board 快照）拿本地队列与 main 指针
- 用精确 token 对数据面做一次内容定位（grep 账本文件，或 -l 全库定位文件后直读命中行），直接得到记录
- 解析该条记录，与门禁面对账（head_sha/paths/status 是否滞后于 PR）
- 需要远端基线时一次 ls-remote 钉死；对账完毕即停止并给出建议

## Stop conditions
- 记录内容已取得并与门禁状态完成对账，每条状态断言可指回某条本回合回执
- 精确 token 在数据面无命中且账本自述可能被轮转/裁剪——按账本语义报『不可安全判定』，不强行断言

## Verification
- 记录行确来自账本文件本身（含 version/last_activity 等账本字段，而非旧摘要或推断）
- 最终建议中每个状态断言都能映射到本回合某条工具回执
- 为定位 store 产生的实现面往返（文件名枚举/源码路径反推）次数为 0

## Counterexamples
- 要回答的是机制或故障原因（为什么报错、存储如何实现）——那是实现面问题，读源码/设计文档才是正路
- 手上只有模糊概念、没有唯一 token，或 store 完全不透明且只有精确路径读取工具——此时先解决寻址/命名方案，读声明该方案的文档
- 目标状态在远端面（PR/CI/远端 main）而非本地 store——用远端 API/ls-remote 定点查询，不 grep 本地文件
- 数据面 token 命中的只是历史/裁剪记录且账本声明可能轮转——不能当当前态使用，需另取权威面
