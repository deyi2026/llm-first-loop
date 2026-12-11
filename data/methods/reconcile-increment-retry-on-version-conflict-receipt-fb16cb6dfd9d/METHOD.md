---
method_id: reconcile-increment-retry-on-version-conflict-receipt-fb16cb6dfd9d
name: reconcile-increment-retry-on-version-conflict-receipt
description: 向带单调版本号的共享记录（goal checkpoint、共享账本、任务状态）写入被 version_conflict 拒绝时，失败回执本身已携带和解事实：current_version 与并发写者最近 checkpoint 摘要。将待写内容与之求差，只提交未被覆盖的增量，expected 对齐回执 current_version，重试一次；绝不原样重发同一载荷或盲目递增版本号。仅当对方摘要截断、增量边界不可判定时，才升级为一次显式 get_goal 全量读取后再写。
aliases: checkpoint 写撞版本号怎么补, 账本被并发写者先记了怎么重试, 按回执里的最新版本号只补增量, 失败回执自带对方进度直接重试, 共享记录落账撞号一次和解
status: candidate
source_model: glm/glm-5.3-flash
source_episode_refs: episode:2ba8615b-77fb-4650-b17d-704bf66e24a2:1434:75c32f4cc5dbf55959e7
evidence_refs: learning:learn:3b75e305cc68
created_at: 2026-12-04T10:27:46.666401+08:00
updated_at: 2026-12-04T10:27:46.666401+08:00
---
## Trigger
对带乐观锁/单调版本号的共享记录（goal checkpoint、共享账本、任务状态）发起写入，回执 status=failure 且 reason_code=version_conflict，并附 current_version、写入未生效声明与对方最近 checkpoint 摘要。

## Discriminator
冲突回执内嵌 current_version（本次应对齐的权威版本）与对方最近 checkpoint（已记录哪些里程碑、何时记录）；结合己方刚刚成功的落账回执（本集账本写入 success），即可判定剩余内容是纯增量——因此无需先执行回执建议的独立 get_goal 读取往返。knowledge-at-time：这些事实在决定重试动作前已出现在失败回执与前一成功回执中。

## Short path
- 解析冲突回执四事实：reason_code、current_version、写入是否生效（『记录未改』）、对方最近 checkpoint 的时间戳与内容摘要。
- 与己方刚成功的落账回执求差：对方已覆盖的部分改为引用/继承，不重写、不重复记账。
- 组装只含增量的载荷（本集：仅预切换证据齐备+Run 停止），expected_version 取回执给出的 current_version，重试一次。
- 重试成功即收口停止；若对方摘要被截断或增量边界不明，才升级为一次显式 get_goal 全量读取后再写。

## Stop conditions
- 重试回执 status=success（checkpoint 已记录、版本/累计次数递增）→ 停止，不再补写或复核。
- 第二次仍冲突且回执事实不足以判定增量边界 → 停止单调重试，改走一次显式 get_goal 全量对齐。
- failure 类别非版本冲突（schema/权限/校验类 reason_code）→ 本方法不适用，按失败类别另行分流。

## Verification
- 成功回执的『最新 checkpoint』应逐字包含本次增量主题且累计次数/版本号 ≥ 冲突回执给出的 current_version。
- 增量内容与对方 checkpoint 主题零重叠（对照时间戳与内容），每条增量可回指出处（己方落账回执或冲突回执内嵌摘要），无重复记账。

## Counterexamples
- 回执中对方 checkpoint 摘要被截断且待写内容可能与之重叠：增量边界不可判定，必须先做显式全量读取对齐，不能凭残缺摘要直接合并重试。
- 冲突源于载荷自身错误（使用了从未存在过的版本基线、schema 字段不符）而非并发推进：对齐版本重试无效，需先修载荷本身。
- store 无乐观锁（无版本字段、写入即覆盖）：没有可对齐的 current_version，本方法不适用。
- 要求严格串行 append、禁止与并发写者交错的全局账本：单次增量重试仍会持续撞号，应改走队列/受管串行通道提交。
