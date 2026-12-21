---
method_id: read-contract-cited-anchors-first-verify-named-workspace-directly-534141d50307
name: read-contract-cited-anchors-first-verify-named-workspace-directly
description: 自主交付/续跑代码变更 Goal 的开局阶段：goal 描述与 acceptance 已逐字给出代码锚点（file:line、命名文件、涉及面清单），交接状态又指名工作区路径时，这些文本内引用就是对当前实现最窄的 provenance。第一步直读锚点与 acceptance 点名制品，把验收清单当发现地图逐项映射现状；search_docs、全库内容搜索、worktree 全列表枚举只留给契约未命名的真实未知量（历史设计文档、未知分支）。用自然语言短语去检索一个已定位到行的机制，几乎必然 miss 且徒增空间；与『精确标识符先搜再分流』互补：锚点已含位置时零检索直读。
aliases: 任务书里给的行号直接读, 验收清单当地图用, 别全库搜已点名文件, 开工先核对指名工作区, 自然语言搜已定位的代码机制必miss
status: candidate
source_model: minimax/DeepSeek-Flash
source_episode_refs: episode:5678b03f-10ec-4369-ba9c-3293d8263186:1544:190fac99cb284b31a006
evidence_refs: learning:learn:b68426543084
created_at: 2026-12-20T12:39:26.019877+08:00
updated_at: 2026-12-20T12:39:26.019877+08:00
---
## Trigger
开局需要建立『当前实现现状』事实的自主交付/续跑任务，而 goal 描述或 acceptance 文本已含逐字代码引用（file:line、命名文件或涉及面清单），可能另有指名工作区的交接状态。

## Discriminator
任何检索发生之前就已可见的事实：goal 描述逐字写明『goal.py:392-425』，acceptance 逐项点名 goal.py/goal_gates.py/tools_goal.py/task_center_projection/审计账本格式；后续 search_docs 回执自证近期文档全为无关安全主题，印证该机制知识在代码不在 docs。这些在文本内的引用当时就足以把『现状长什么样』从全库缩到几个直读目标。

## Short path
- 机械抽取 goal/acceptance 中的全部命名锚点（file:line、文件名、涉及面）；未知量：状态机/门禁/投影的当前行为。
- 按锚点直读：先读引用行段（含模块头的状态枚举与迁移表），再逐个读 acceptance 点名文件；未知量：各表面现状与契约描述是否一致。
- 工作区定位：交接状态已指名路径时，一次 git HEAD/状态核对即确认，不做全 worktree 列表枚举；未知量：在哪写代码。
- 建立 acceptance 条目↔已读事实映射表；仅对契约未命名的缺口做一次有界定向检索（如历史设计文档是否存在）；未知量：有无先前方案。
- 映射齐全即停止发现，进入设计/实现；若引用行号与当前 HEAD 漂移，以当前源码重新定位，不回退宽搜。

## Stop conditions
- acceptance 每一项都已有直读取得的现状证据（文件+行段）。
- 契约引用的行/符号在当前 HEAD 上核实存在且语义一致。
- 只剩契约未命名且直读答不了的问题时，才转入有界检索。

## Verification
- 每条 acceptance 能落到『文件:行段』级已读证据，无一条靠搜索命中数充数。
- 直读到的状态定义与 goal 描述引用一致；不一致则显式记录行号漂移并以当前源码为准。
- 开局只读类调用（goal/frontier/工作区核对）各一次，无重复无信息调用。

## Counterexamples
- 契约纯自然语言、无任何代码锚点——此时先做结构性/docs 检索才合理。
- 设计评审要求先查历史方案文档——search_docs 有正当性，但不替代直读代码锚点，且一次定向查询即止。
- 契约引用行号属旧版本、与当前 HEAD 漂移大——引用只作起点，须以当前源码重定位，不能拿旧行号当结论。
- 交接状态缺失或明示不适用且无法核对——工作区定位确是真实未知量，此时直接核对该路径仍优于全列表枚举，但不得把未验证的指名路径当已验证事实。
