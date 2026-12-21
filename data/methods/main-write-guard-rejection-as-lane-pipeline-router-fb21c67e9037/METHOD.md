---
method_id: main-write-guard-rejection-as-lane-pipeline-router-fb21c67e9037
name: main-write-guard-rejection-as-lane-pipeline-router
description: 受管多 lane 仓库中，『并 main』类收口指令落在无在途 lane、主工作树 detached 且带未提交交付载荷的会话时，对 main 侧命令的保守拦截回执就是流程说明书：回执已声明保守分类、点名触发片段、列出他人在途 lane，并给出两分支对策（纯探针拆命令替换重试；确需提交则登记 lane 在分支提交）。正确动作是按回执直接路由到 goal→登记 lane（声明载荷 paths 与当前 main base）→分支提交→独立合并闸→队列机检→快进合并→main 复跑受影响测试→发布受理即止，而不是把拦截当故障继续做分支/worktree 全景取证或在 main 上反复试写。重启生效阶段由既有受理-即止类方法接管。
aliases: 改动怎么正规进主干, 多分支仓库收尾合并流程, 上不了主干怎么办, 被拦住先读建议两行
status: candidate
source_model: minimax/DeepSeek-Flash
source_episode_refs: episode:b63978ff-d9ea-4e7f-a98d-11c3b84bf0ef:609:a2f8f899d8901c5a66e9
evidence_refs: learning:learn:c558e6d81fd8
created_at: 2026-12-19T21:34:38.487575+08:00
updated_at: 2026-12-19T21:34:38.487575+08:00
---
## Trigger
受管多 lane 仓库收到『并 main』类收口指令，会话无在途 lane/goal，主工作树 detached 且带未提交交付载荷，对 main 工作树的命令被 lane_main_write_conflict 类保守拦截拒绝。

## Discriminator
拦截回执本身即完整路由（当时已可见）：保守按 main 提交处理 + 点名触发片段（命令替换 echo 载荷）+ 列举他人在途 lane（证明 main 受管竞争）+ 两条对策——不含提交动词就拆命令替换形态重试，确需提交则先 lane_open 登记并在分支提交（lane_merge_advice 可用）。结合已知脏树载荷（M 修改集+具名新产物），合法路径唯一，无需祖先考古。

## Short path
- pwd+scoped porcelain 一次定位仓库与载荷（未知量：在哪、要并什么）；不拉全分支/全 worktree 表
- main 侧命令被拦→把回执当流程路由读：先判断本次是否真要提交；纯探针则拆命令替换单独求值重试，要交付则直接进入 lane 流程
- 需提交：create_goal（1:1 绑定必需）→ lane_open(branch、worktree、goal_id、paths=porcelain 载荷清单、base=当前 main sha)
- 分支上提交载荷；一次规则检索拿合并闸义务（审查者分离/三态回执/基于当前 main），不做 docs 兜底搜索
- 走闸：独立审查（REVISE→补证→PASS）→人工批准→队列机检→快进合并→main 复跑受影响测试
- 发布重启：受理回执到手即止（受理≠生效），下一轮核 action 终态

## Stop conditions
- 队列项 merged 且 main_sha_after 与 lane base/head 衔接
- 受影响测试在 main 上通过
- 重启/发布动作已受理并拿到 action_id；不等待物理生效

## Verification
- 合并回执与队列机检均为 merged/通过，main sha 前进到回执值
- main 上受影响测试全绿
- 下一轮用 action_id 核重启终态与 generation/git_head 收敛

## Counterexamples
- 拦截的是纯只读探针且无需提交：按回执把命令替换/引号形态拆开重试即可，不开 goal/lane
- 无哨兵治理的普通仓库：直接建分支提交合并，goal/lane 仪式不适用
- 会话已有承载该载荷的在途 lane：续用既有 lane（1:1 约束）并按 base 刷新对齐，不新开
- 指令对象是 push 远端 origin/main 而非本地受管 main：另一条发布流程
