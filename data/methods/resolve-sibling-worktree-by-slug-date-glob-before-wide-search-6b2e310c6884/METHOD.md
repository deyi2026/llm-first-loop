---
method_id: resolve-sibling-worktree-by-slug-date-glob-before-wide-search-6b2e310c6884
name: resolve-sibling-worktree-by-slug-date-glob-before-wide-search
description: 多工作树仓库中，兄弟 lane 的工作树不是无结构文件空间，而是一个名字编码了 lane 标识与日期的小目录集；协调快照/goal ID（GOAL-YYYYMMDD-*）已给出各 lane 的 slug 与统一会话日期。先做一次按日期或 slug 过滤的有界 glob 把候选缩到几个目录，再进树做定点检查；把对整个镜像仓的全树内容搜索视为另一个大得多的空间——本集实测 search_files 在此 >60s 超时。仅当映射断裂时才退回一次过滤的 git worktree list。
aliases: 跨会话代码树怎么定位, 全仓检索超时后换目录级定位, 镜像仓几十个 checkout 里找对端会话的树, 用 goal 编号反查另一棵树的路径, 先按会话日期列一遍树根目录
status: candidate
source_model: minimax/MiniMax-M4
source_episode_refs: episode:edb5895a-15dd-4903-bba6-4b9850b0ccd5:1716:13d82a9abaa950fc22ad
evidence_refs: learning:learn:7927e0a3f658
created_at: 2026-12-04T23:54:57.313353+08:00
updated_at: 2026-12-04T23:54:57.313353+08:00
---
## Trigger
任务需要读取、核验或复用兄弟 lane 的制品（对方源码、被点名的脚本），但任务文本与回执只给了 lane/goal 名称（如 V12-D9、C4、D2-01），没有给出这些树的路径。

## Discriminator
goal ID（GOAL-YYYYMMDD-*）与协调快照已暴露各 lane 的 slug 和统一会话日期；仓库把各 lane 树集中在同一约定根下，目录名形如 <slug>-<日期>（首份列表回执已可见）。一次按日期/slug 过滤的有界 glob 即可把候选从几十个工作树缩到少数几个；而全仓内容搜索是在含几十个 checkout 与 release 树的镜像上运行，属于另一个大得多的空间（实测 search_files >60s 超时）。

## Short path
- 从任务文本与已读 goal/协调回执提取所需 lane slug 与统一日期后缀（未知量：兄弟树在哪）。
- 对约定根目录做一次按日期（或 slug）过滤的有界 glob，得到少数候选目录。
- 按目录名把候选映射回 lane；每个目标树用一次 head/status 轻量检查确认身份，不做内容搜索。
- 对被点名的制品在已定位树内走直接相对路径存在性检查（如 scripts/ 下某 precheck 脚本）。
- 仅当映射断裂（slug 无对应目录或同名歧义）时，升级为一次过滤的 git worktree list。

## Stop conditions
- 所有被引用的兄弟树均已定位，且 head/分支与各 lane 回执声明的候选一致。
- 点名制品在其预期相对路径上存在，可进入实际核验/复用阶段。

## Verification
- 核对树 head/分支与该 lane 回执声明的候选 head 一致（同一基点时代）。
- 只读性质的对端树保持零写入：定位后其 status 输出与进入前一致。
- 点名文件存在于定位树内的预期相对路径，一次存在性检查即可，不需要全树搜索。

## Counterexamples
- 树目录名不编码 slug（被改名或不透明命名）：日期/slug glob 映射失效，应改用一次过滤的 git worktree list，而不是换过滤词反复重列。
- 目标制品不限定于某个 lane 树（可能存在于主 checkout、.releases 或外部 tmp 目录）：slug/日期 glob 会漏检，此时更宽的发现面是正当的。
- 没有协调快照或 goal 元数据（全新仓库，无 lane 名称与统一日期可映射）：无从构造映射，只能走常规宽发现。
