---
method_id: qualify-discovery-queries-with-task-pinned-revision-aad561ed3c17
name: qualify-discovery-queries-with-task-pinned-revision
description: 任务书指定某一冻结修订（commit SHA/发布快照/固定数据版本）为唯一证据与修改基准时，全部源码与工件发现必须在该权威面上执行：先一次解析pin到可查对象（分支/worktree/根路径），随后所有检索带限定符（如 git grep <sha>），命中自带SHA前缀即自证落在权威面；默认checkout上的搜索结果是另一棵树的事实，其负结果（'没搜到'）对权威面不构成不存在证据。凡涉及权威面内容的旧结论/旧断言，一律以限定符检索重裁；修改基底与运行面绑定也必须锚回同一SHA。
aliases: git grep 指定commit找代码, 别在默认分支上找冻结分支的文件, 任务指定SHA才是检索基准, 搜错树得到的没有不算没有, 冻结源上定位组件, 负结果先看查的是哪棵树
status: candidate
source_model: minimax/MiniMax-M4
source_episode_refs: episode:abad92e4-a3c8-4d61-b885-457cc461a56e:2825:c8fb015e694f5cdabf12
evidence_refs: learning:learn:c488f465eacc
created_at: 2026-12-06T07:03:43.111148+08:00
updated_at: 2026-12-06T07:03:43.111148+08:00
---
## Trigger
Owner/任务书明确以某个冻结修订为证据与修改依据（如'以C31冻结源383fbf28d为依据'），需要在该面上定位组件/配置/样式，或裁决上一轮关于'有什么/没有什么'的断言。

## Discriminator
发现类命令的查询面是否就是任务pin的权威面。本集在任务书已逐字给出冻结SHA、且助手已复述确认之后，第一条源码检索仍落在live checkout，据此得出'仓库里没有TasksCenter.tsx'；紧接着对383fbf28d的限定符grep立刻命中该文件与全部相关行（含既有.handoff样式规则）。负结果只有出自打在权威面上的查询才可采信。

## Short path
- 解析pin一次：git branch --contains <sha> / worktree list，得到权威面的分支与物化路径，只用于锚定后续读取与修改
- 所有发现检索带限定符执行：git grep -n <pattern> <sha> -- <scope>；命中行自带SHA前缀即自证查询面正确
- 按权威面命中行号直读文件，形成并检验缺陷假设（跳转链行为、是否已有专用样式规则等）
- 独立lane基于同一SHA建worktree做最小修复；运行面身份用receipt绑定（candidate_root/source_sha256）核对后再实机取证
- 需要宣布'不存在/未实现'时，先确认该结论的查询确实打在权威面上

## Stop conditions
- 权威面上已取得目标条目的精确路径/行号与内容，发现阶段结束
- 限定符检索在权威面上证伪了旧断言或排除了候选，转入修复或报告
- 权威面确证不存在且任务要求跨面溯源时，才改用跨修订发现（git log --all等）

## Verification
- 抽查命中输出：SHA前缀/路径根必须等于pin的SHA或快照根
- 每个'不存在'类结论回查其命令的查询面；查询面≠权威面即作废并重发限定符查询
- 修改基底与运行面绑定（receipt的candidate_root/source_sha256）均指向同一SHA

## Counterexamples
- 任务未pin任何修订、live工作树就是权威（如在main上fix-forward）：此时按旧SHA限定检索反而误导
- 被问的是运行中服务此刻加载/行为：权威是进程实际部署的副本，任何commit树都不能代表它，走另一方法
- 问题本身就是'main是否已包含X'（决定rebase还是移植）：对main的检索是正确面，只是不得把结论表述为对冻结面的判断
