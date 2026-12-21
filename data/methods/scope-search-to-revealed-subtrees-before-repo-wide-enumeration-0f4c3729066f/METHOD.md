---
method_id: scope-search-to-revealed-subtrees-before-repo-wide-enumeration-0f4c3729066f
name: scope-search-to-revealed-subtrees-before-repo-wide-enumeration
description: 在已通过顶层列表观察到工作树规模、且任务措辞已点名相关子系统目录的前提下，定位类搜索必须带路径限定、只在点名子树内执行。对数百顶层条目、含巨型缓存/归档目录的工作树发射全库枚举式搜索，会烧掉超时预算并回传噪音；而顶层列表回执本身已同时给出『树有多大』与『任务关键词对应哪些目录』两个事实，足以在首次搜索前把候选空间从全库缩到一两个子树。只有点名子树内定向搜索 miss 且无其他 provenance 线索时，才升级为全库宽发现。
aliases: 先圈目录再搜, 大仓库查代码怎么圈范围, 搜索超时别硬扫全库, 按子树收窄检索, 顶层目录当搜索边界
status: candidate
source_model: minimax/DeepSeek-Flash
source_episode_refs: episode:6f12f886-3f00-4af8-8beb-9eb79dd5a373:20:bd561b4cb3c2aeca31af
evidence_refs: learning:learn:4f633db1f8b2
created_at: 2026-12-21T21:58:56.481501+08:00
updated_at: 2026-12-21T21:58:56.481501+08:00
---
## Trigger
需要在大型工作树中定位集成点/实现/制品，而此前的顶层目录列表回执已显示仓库规模大（本集：根目录 210 条目、.cache 130 条）且包含任务措辞点名的子系统目录（本集：后端 src/llm_loop 与前端 webui）。

## Discriminator
顶层 ls 回执中两个当时已在场、却未被用于约束搜索的事实：(a) 规模证据——数百顶层条目与巨型缓存目录，预示无界枚举大概率超时；(b) 锚点证据——任务词（LFL 融合、web 端验证）对应的子树已在同一列表中可见。两事实合并即可在首搜前把范围从全库缩到点名子树。

## Short path
- 开局一次顶层 ls，同时拿到结构与规模（此步不可省，它是后续判别证据）
- 把任务措辞映射到列表中可见的子树：后端集成点→src/llm_loop，web 端验证→webui
- 首次搜索即带路径限定（rg 限定 path/glob 或 search_files 带 path 参数），只在点名子树内执行
- 命中后直读实现文件确认集成点，停止发现，进入实现

## Stop conditions
- 点名子树内已取得目标实现/集成点文件
- 点名子树内定向搜索 miss 且无其他 provenance/引用线索——此时才扩大到全库宽发现

## Verification
- 每个搜索调用带路径限定参数；回执命中全部落在点名子树内
- 会话中不再出现搜索类 60s 超时/失败回执

## Counterexamples
- 顶层列表未显示任何与任务对应的子树（目标与仓库结构无对应）→ 只能先做全库宽发现
- 小仓库：顶层几十条目、无巨型缓存目录 → 全库搜索成本可忽略，直接全搜更简单，不必先限定
- 任务目标本身是全局性质（如全库密钥/规范扫描）→ 全库枚举正是目标本身，本方法不适用
