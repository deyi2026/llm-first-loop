---
method_id: resolve-writer-worktree-before-hunting-prior-round-artifacts-0bf3421228d5
name: resolve-writer-worktree-before-hunting-prior-round-artifacts
description: 多工作树/lane 化仓库里定位上一轮产出的工件（验收文档、receipt、脚本）时，第一未知量是『产链写入根是哪棵树』，不是『文件在哪』。goal/任务元数据若已声明本链路运行在独立 lane，工件就落在该 lane 的工作树；在任何别的根（生产镜像/主树）查到的 not-found 只是该根范围内的负事实，不得据此宣布『与上轮声称矛盾』再升级成全仓 find、关键词换词扫荡。先做一次权威拓扑列举（git worktree list、lane 注册表）钉定工作树名，再按已知词根在其约定目录定向读取；一次根解析可复用给同批全部路径登记。
aliases: 上一轮产物在哪个工作树, 先跑 git worktree list 再找文件, 镜像树里查不到不等于不存在, 查错根目录误判不存在, find 全仓卡死换思路
status: candidate
source_model: minimax/MiniMax-M4
source_episode_refs: episode:abad92e4-a3c8-4d61-b885-457cc461a56e:1090:ad3c566ba57931d94628
evidence_refs: learning:learn:fd3a9cc2896c
created_at: 2026-12-05T02:21:26.455661+08:00
updated_at: 2026-12-05T02:21:26.455661+08:00
---
## Trigger
需要定位或登记同目标链上一轮产出的工件（验收文档、receipt、脚本等），而状态恢复失败、无直接路径指针；仓库存在多工作树/lane。

## Discriminator
查询时已可见的三事实：goal 元数据把本链路标为『独立 lane（工作树）』；被查路径位于生产镜像根（另一 lineage）；回执负缓存已登记该精确路径在此根不存在。合起来即判定 not-found 是根错配，而非全局不存在。

## Short path
- 先固定未知量：产链写入根是哪棵树（而非直接找文件）
- 一次权威拓扑列举（git worktree list / lane 注册表）拿到全部 lane 工作树名
- 在 lane 工作树的约定目录按已知词根定向读取（如 submissions 目录下 <轮次词根>*）
- 命中即登记路径并停止发现；同一根解析复用给同批其余工件，避免每条路径各扫一遍

## Stop conditions
- 拓扑列举所指工作树内命中目标工件并完成登记
- 拓扑列举无任何 lane 工作树：允许一次有界搜索或向用户求证；禁止全仓 find 兜底
- 同根同路径已在负缓存 TTL 内判不存在且无新建迹象：不再重读该根，改换根或换维度

## Verification
- 命中文件位于拓扑列举命名的工作树内，而非生产镜像/主树
- 文件内容与上一轮声称一致（轮次标识、章节、行数或 sha）

## Counterexamples
- 工件是共享权威文档（goal 标题直接引用的主树 docs），本就落在主树——先查主树正确，不套 lane 假设
- 单根仓库/无 lane：拓扑列举只返回主根，直接按词根搜索
- not-found 回执来自产链当初写入的同一根：这是真实矛盾，直接判上轮声称失效并重验，无需推拓扑
