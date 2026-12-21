---
method_id: named-lane-binding-selects-worktree-shared-token-cohits-are-distractors-94a6e487b2db
name: named-lane-binding-selects-worktree-shared-token-cohits-are-distractors
description: 多会话共享仓库中并发 lane 并存、且任务书已点名本方 lane/分支时：用『任务绑定名↔分支名↔worktree 路径』精确匹配选中操作对象；一次定向 worktree/main 探测只要打印出权威 main head 完整 sha，『操作位置』与『对齐目标』两个未知量即告清空，应直接进入该 worktree 执行对齐与合并流水线。同次探测里仅靠共享日期等弱 token 命中的他方 lane（分支名与绑定名不符）是干扰项：不对其 id 做内容搜索、不进其 worktree、不读其 reflog——那是别家会话的历史，对本方对齐零信息量。全库 find/search 在此类仓库会被镜像副本淹没且慢，定向 git 探测才是可靠首跳。只有具名分支缺席列表或合并槽位被他方占用时，才把调查扩大到该阻塞项本身。
aliases: 并发 lane 挑错工作树, git 一查出来好几条分支听谁的, 别家会话的分支别去翻历史, main 对齐目标已知就别再扫库, 多会话仓库怎么定位自己那条分支
status: candidate
source_model: minimax/DeepSeek-Flash
source_episode_refs: episode:5863bcab-ac16-4163-b37c-73aac1c39251:0:157f126e4c62a50cd516
evidence_refs: learning:learn:1a51bd23236c
created_at: 2026-12-21T08:39:17.439382+08:00
updated_at: 2026-12-21T08:39:17.439382+08:00
---
## Trigger
多会话共享仓库、并发 lane 场景：任务书点名了本方 lane id 与分支名，而组合过滤的 git 探测/队列回执同时列出多个 lane 命中，他方命中仅靠共享日期等弱 token 入列。

## Discriminator
摩擦发生前已在场：协调状态回执已把 goal 绑定到本方 lane id↔分支名；worktree 列表输出已打印权威 main head 完整 sha 与本分支 worktree 精确路径；其余命中行的分支名与绑定名不符。『操作对象是谁、对齐到哪、还要不要继续发现』三问均已闭合，此后的 lane 状态枚举不缩小任何任务未知量。

## Short path
- 从任务书与协调状态取出本方绑定（lane id↔分支名↔goal），作为已知量，不再搜索
- 一次定向 worktree 列表过滤：读出权威 main head 完整 sha 与本分支 worktree 路径；分支名与绑定不符、仅共享日期 token 的命中按干扰项丢弃
- 进入该 worktree：确认工作树干净→rebase 到刚读出的 main head→跑受影响面的 scoped 测试
- 按任务书流水线推进：独立审查→签发申请→等人工批准→队列提交/确认
- 到达 pending 的人工审批即停下汇报，不对已闭合未知量补做发现动作

## Stop conditions
- 具名 worktree 已定位且权威 main head 已读出→发现阶段结束，进入执行
- 流水线推进到人工审批 pending（带有效期）→停止并交还用户
- 仅当具名分支不在 worktree 列表、或槽位被他方 lane 实际占用时才扩大调查，且对象限定为该阻塞项本身

## Verification
- rebase 后分支父链包含探测读出的 main head sha，本方提交在新基上重放
- scoped 测试通过且工作树干净
- 独审子代理回执 PASS 且 base/head/lane 与账本精确一致
- 全程未对『main 是多少/我的 worktree 在哪』这类已闭合未知量产生重复调用

## Counterexamples
- 他方 lane 实际占用合并槽位、或与本次改动路径声明重叠：它就是阻塞未知量，必须主动核查，不能按干扰项丢弃
- 任务书未绑定 branch/lane 名（只有模糊目标）：无法按名匹配，需先做发现，本卡不适用
- 评审/签发回执绑定旧 (base,head) 需要对齐时，rebase 还是 merge 保回执祖先链是另一层机制决策，本卡只管『在哪做、何时停止发现』，不替代它
- 命中分支与绑定名一致但注册字段冲突（同一 lane 的重登记/重试）：须核对身份一致性，不能当别家 lane 一丢了之
