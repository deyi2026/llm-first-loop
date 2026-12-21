---
method_id: resolve-receipt-pinned-object-by-keyed-identifier-query-c178ccabd2c3
name: resolve-receipt-pinned-object-by-keyed-identifier-query
description: 跨时段续跑时，交接/状态回执通常已用精确标识符（commit sha、lane id、record key）钉住目标对象。定位其容器（分支、worktree 路径、记录位置）时，用以该标识符为键的定点查询（如 git branch --points-at <sha>）加清单内已可见的命名映射规则（worktree 路径后缀==分支名）直接解析，而不是先全量 dump 分支表/worktree 清单再目视扫描。标识符隔了数小时可能失效时，先用一次键控存在性检查（git log -1 <sha>）验证仍有效再继续；键控查询失效、返回多条或不可用时，才退回全量枚举并按新事实重新锚定。
aliases: 已知 commit sha 反查分支和工作树, 别整页翻 git branch 清单, 续跑时怎么快速定位候选树, 回执里给的提交号怎么用, worktree 太多找不到目标路径
status: candidate
source_model: minimax/MiniMax-M4
source_episode_refs: episode:b5319fe8-3ce7-43bb-a8c5-fee0e6300d80:989:2f08f1d3481bf17cdf12
evidence_refs: learning:learn:7acc7b5c424c
created_at: 2026-12-18T15:21:54.735673+08:00
updated_at: 2026-12-18T15:21:54.735673+08:00
---
## Trigger
回执/交接已给出目标的精确标识符（candidate=<sha>、lane id、record key 等），需要定位它所在的分支/worktree/路径等容器，而当前上下文没有现成路径，且任务本体不是全局盘点。

## Discriminator
进入查找前，首条状态回执已逐字点名候选 sha（如 candidate=5b16511bd…）与 lane 名；首个 git worktree list 的输出本身就展示了「路径后缀==分支名」的映射样例（如 …/coordination-goal-chat-links-20261123 ↔ [feat/…-20261123]）；git 同时提供 sha→分支的键控查询（branch --points-at）。这三个当时可见的事实足以把候选空间从全部 488 行 worktree / 566 行分支缩成一次定点查询加一次路径推断，不需要目视扫描任何全量清单。

## Short path
- 从最近回执逐字提取精确标识符与次级 hint（candidate sha、lane 名、轮次词）
- 若标识符跨时段可能失效，先做一次键控存在性检查（git log -1 <sha>，两行回执即停）
- 用键控查询解析容器：git branch --points-at <sha> 得到唯一分支名
- 用清单已展示的映射规则推断路径（.worktrees/<分支后缀>），以一次 ls -d 做存在性核验
- 容器定位完成即停止发现类动作，转入任务本体（读夹具→补覆盖清单→跑一次）

## Stop conditions
- 键控查询回执唯一指向被查 sha，分支名到手
- 推断路径存在，且进入后分支/HEAD 与键控结果一致
- git log -1 证实 sha 已不存在/被 rebase：此时才允许转全量枚举，并按新事实重新锚定

## Verification
- branch --points-at 的输出必须包含被查询的完整 sha，防键错对象
- ls -d 确认 worktree 路径真实存在；git status --short --branch 确认分支与键控结果一致
- 定位阶段调用数应 ≤3；若已倾倒两次全量清单仍未点名目标，判定方法失效并回退

## Counterexamples
- 回执只有模糊指称（『round2 那条 lane』）而无任何精确标识符：无从键控，先全量盘点合法
- 任务本体就是全局盘点（worktree 清理/分支对账/审计）：全量清单本身就是交付物
- 键控查询不可用（存储无 by-key 索引、工具面只支持列表类操作）：只能枚举
- 同一 sha 被多分支共享（merge 提交多点到达）：--points-at 返回多条，此时需用回执里的 lane 名作次级键裁决，而不是盲目取第一条
