---
method_id: verify-scope-split-state-claims-hold-dependent-steps-on-partial-truth-6eefc61113f7
name: verify-scope-split-state-claims-hold-dependent-steps-on-partial-truth
description: 交接/协调指令断言某共享对象已达成某状态（附具体标识），而后续授权的跨边界动作（快进、推送、以该值为 base 的部署/登记）依赖该断言；同一条指令或上下文又出现另一 scope 下同一对象的不同值时，把断言按 scope 拆开，对每个 scope 的权威面各做一次定点查询（远端用 ls-remote、本地用 rev-parse）。实测为部分真（仅本地或仅远端成立）时既不全盘中止也不照单全收：不依赖假半边的已排定步骤照常执行完毕并留逐字回执；依赖假半边的未来步骤冻结为待裁决项，逐字引用两侧实测值，请授权方指定正规收敛路径。绝不从本地 ref 推断远端状态，绝不擅自把本地历史推向远端。
aliases: 交接时说的进度远端查不到, origin 分头和本地对不上, push 前核对基线在不在远端, 指令里两个 sha 打架, 半真结论先干安全活再请裁
status: candidate
source_model: deepseek/deepseek-v4-flash
source_episode_refs: episode:6aad9d83-5beb-41e2-873f-e148e7a1ef6b:3739:23e21adef44d9cd988d8
evidence_refs: learning:learn:58ebf6e11d45
created_at: 2026-12-02T15:08:26.982066+08:00
updated_at: 2026-12-02T15:08:26.982066+08:00
---
## Trigger
指令断言某共享对象已达某状态并附具体标识（如 main 已快进到 <sha>），同上下文存在另一 scope 的冲突值（如 origin/main=<另一sha>），且后续授权动作将以该断言的远端/跨边界侧为前提

## Discriminator
指令文本自身已同时钉出同一对象在两个 scope 的不同值——断言至多单侧成立；本集开局即并存『main=5d1ca203…已快进』与『origin/main=58f5b4b7…』，一次针对远端权威面的定点查询（git ls-remote origin refs/heads/main）就把文本矛盾转为实测事实

## Short path
- 从指令中抽出被下游依赖的状态断言，列出它涉及的全部 scope（本地仓库/origin/账本/部署目标）
- 每个 scope 用其权威面各做一次定点查询，只查该 scope，不枚举其它 ref、不换参数重扫
- 逐 scope 比对得真值分布：全真→按序继续；部分真→拆分处理；全假→停止依赖动作并上报
- 不依赖假半边的已排定步骤照常完成（只读核验、CAS、审查、审批申请），每步留逐字回执
- 依赖假半边的未来步骤冻结为待裁决项：逐字引用两侧实测值、写明风险（推送本地私有历史/快进前提不成立），请授权方指定该提交进入远端的正规路径

## Stop conditions
- 每个 scope 都拿到权威面实测值，断言真值分布已定
- 所有不依赖假半边的排定步骤已完成并取得回执
- 依赖假半边的步骤已冻结待裁决并附两侧实测值，裁决未到不再自行动作

## Verification
- 报告中逐字引用各 scope 权威面的实测输出（本地 rev-parse、远端 ls-remote），不允许从本地 ref 或账本状态推断远端状态
- 最终答复显式区分『指令陈述』与『本 run 实测』，矛盾点单列并给出下游风险

## Counterexamples
- 上下文已有权威回执证明该 scope 断言为真（如先前 ls-remote 已显示 origin/main=目标 sha）→ 不重复查询，直接记 provenance 继续
- 后续无任何跨边界动作依赖该断言（纯汇报/记录任务）→ 无需 scope 拆分，按既有 counterparty-attestation 方法记为对方陈述即可
- 多 remote 环境下的本地 vs 远端结论 → 先按 pin-authoritative-remote 钉死权威远端再比较，不套用本法的 scope 拆分
- 断言 scope 无歧义且只涉单一权威面（明说『本地 main』）→ 无需拆分，只在不可逆动作前做一次定点核对
