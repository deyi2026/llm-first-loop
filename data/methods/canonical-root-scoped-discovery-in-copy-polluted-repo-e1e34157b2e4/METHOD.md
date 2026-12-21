---
method_id: canonical-root-scoped-discovery-in-copy-polluted-repo-e1e34157b2e4
name: canonical-root-scoped-discovery-in-copy-polluted-repo
description: 工作仓根部堆积大量 clone/worktree 副本树（work/*-clone、.tmp-commit-clone、.worktrees 等）时，仓库级文件名/内容检索会先返回成串副本路径并被截断，真正需要的规范根命中可能不在可见结果里；逐个副本读文件消歧只会放大枚举空间。『这份代码行为是什么』的权威是当前 checkout 的规范根（src/ tests/ tools/ docs/ scripts/）；『在哪棵树里执行门禁/测试』的权威是 lane/task 点名的那棵树。因此发现类检索从第一步就限定规范根；已有宽结果时按路径根前缀机械丢弃副本命中，不做副本内消歧。
aliases: clone 副本污染搜索, worktree 副本干扰定位, grep 只扫 src 目录, 多份代码副本哪份是权威, 文件名搜索全是 work 克隆路径
status: candidate
source_model: minimax/DeepSeek-Flash
source_episode_refs: episode:d1cb12f8-dad5-4d8a-af5e-5a4bba2a84f8:1049:e89a9fbd4a2a7df7df06
evidence_refs: learning:learn:6ca56319bf1f
created_at: 2026-12-20T23:16:15.949909+08:00
updated_at: 2026-12-20T23:16:15.949909+08:00
---
## Trigger
需要在一个根部含多份 clone/worktree 副本的仓库里定位实现或行为事实，且检索结果（或 git status 未跟踪清单）已可见副本根前缀（work/、.tmp-commit-clone/、.worktrees/ 等）混入或排在前面。

## Discriminator
命中/候选路径的根前缀机械二分：规范根（src/tests/tools/docs/scripts 等当前 checkout 自有目录）= 权威；副本根（work/*、.tmp-commit-clone/、.worktrees/* 等未跟踪兄弟树）= 对当前 checkout 行为无作证力的噪声——除非当前问题明确点名某棵树（如 lane 指定的 worktree）。

## Short path
- 开局一次性确认权威根与噪声根集合：cwd 即当前 checkout，git status 未跟踪目录清单给出副本根前缀
- 定位实现时直接对规范根做定点内容检索（grep -rn <契约token> src tests tools），跳过仓库级文件名扫描
- 若已有宽检索结果，按根前缀机械过滤：丢弃副本根命中，仅保留规范根命中，不在副本内逐个消歧
- 执行类动作（测试/门禁/R9）按 lane/task 点名的树（如指定 worktree）运行，与发现用的权威根分开
- 从规范根命中直读定义/实现，取得目标事实即停

## Stop conditions
- 规范根内已读到与目标契约 token 一致的定义/实现
- 规范根检索为空而副本根存在命中——副本命中此时升级为线索（特性可能只存在于某克隆/分支），转入逐副本核验

## Verification
- 所有进入结论的读取来源路径均在规范根（或任务点名的树）内
- 抽查关键结论的来源路径前缀，确认不属于噪声根集合

## Counterexamples
- 任务本身针对副本树（如在 lane worktree 内跑 R9/CI、对比克隆间差异）——该树是这一问的权威，不能套用『副本=噪声』
- 规范根内不存在目标文件/特性、只在某克隆或分支存在——副本命中是线索而非噪声
- 仓库根干净、无副本兄弟树时，无需此分诊，正常全域检索即可
