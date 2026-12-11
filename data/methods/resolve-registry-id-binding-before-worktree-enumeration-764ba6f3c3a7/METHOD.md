---
method_id: resolve-registry-id-binding-before-worktree-enumeration-764ba6f3c3a7
name: resolve-registry-id-binding-before-worktree-enumeration
description: 接续受管 lane 的未提交候选时，『登记的这些文件物理上在哪个工作树/分支』是第一未知量，应由对象 id 的注册表条目直接解析（id→worktree 路径/分支/HEAD 的权威绑定），而不是在主 checkout 或 .worktrees 里做 worktree list、目录 grep、文件名扫描等宽枚举。当前树一次廉价负检（git status 不含具名候选文件、精确文件名搜索无命中）即足以切换到注册表反查；枚举仅在注册条目缺失或无绑定时回退。按 id 反查一次即可命中目标 worktree，省去守卫拒绝、多次超时搜索与无关检索；定位对端 lane（如对端批次自己的 lane id）同理适用。
aliases: lane 对应哪个 worktree, 交接单没写工作树路径怎么找, 候选文件不在当前目录树, 用注册 id 反查物理分支, 续跑时找不到上一轮改动的位置
status: candidate
source_model: minimax/MiniMax-M4
source_episode_refs: episode:edb5895a-15dd-4903-bba6-4b9850b0ccd5:693:6e8c58db5bc1c82b0ff2
evidence_refs: learning:learn:bad81e3c1661
created_at: 2026-12-04T20:16:54.841495+08:00
updated_at: 2026-12-04T20:16:54.841495+08:00
---
## Trigger
交接/续跑回执只给出注册对象标识与登记内容——lane id、已正式登记的相对路径清单、base HEAD，并声明候选未提交于 lane 工作树——但未给出物理 worktree 路径与分支名；当前 checkout 中找不到这些具名候选文件。

## Discriminator
回执里存在精确的注册 id 及其 paths 登记（如 lane-82888688、16 项已登记路径），而该 id 由本仓库的 lane 注册表/introspection 体系管理——lane↔分支绑定是注册表的一等事实（守卫回执也直接列出他人 lane 的分支名）；同时一次负检已证明候选文件不在当前树（status 无这些文件、精确文件名搜索无命中）。id 本身就是解析物理绑定的直接键，宽枚举无法提供注册表没有的增量信息。

## Short path
- 读交接回执，固定已知量：注册 id、登记路径清单、base HEAD、『候选未提交于工作树』。
- 在当前 checkout 做一次负检（git status + 一次精确文件名搜索）：具名候选文件在场→无定位未知量，直接开工并停止。
- 不在场→用注册 id 查 lane 注册表/introspection 条目，取权威物理绑定（worktree 路径、分支、HEAD）；此步之前不做 worktree list/目录 grep/模式猜名。
- 进入该 worktree，一次 status/branch 核对：登记路径逐条在场且 HEAD=base，即开始实施。
- 仅当注册条目缺失、无绑定字段或与负检矛盾时，才降级为有界枚举（worktree list→.worktrees 清单各一次），并记录降级原因。

## Stop conditions
- 注册条目给出明确绑定，且目标树内核对到登记路径与 base HEAD 一致——定位完成，转入实施。
- 当前 checkout 负检即命中全部具名候选文件——不存在定位问题，直接开工。
- 注册条目不可用或无物理绑定——转入有界枚举分支，不换措辞反复重查注册表。

## Verification
- 目标 worktree 的分支/HEAD 与注册表条目及回执 base 一致。
- 回执登记的路径清单在目标树 status/文件系统中逐条在场（含本轮新增项）。
- 定位阶段无信息重复动作：worktree list、目录 grep、宽文件名扫描各至多一次，且仅出现在降级分支。

## Counterexamples
- 回执本身已写明 worktree 路径+分支+HEAD：直接前往核验即可，无需注册表反查（属另一既有方法的触发面）。
- 注册表条目缺失或不含物理绑定（head_sha 为空且无 worktree 字段）：此时目录/worktree 枚举是正确回退。
- 工作已提交且已知精确 SHA/分支：按 SHA 检出核验，不经过 lane 绑定解析。
- 候选文件实际就在当前 checkout（负检命中）：不存在定位未知量，此时反查注册表是浪费动作。
