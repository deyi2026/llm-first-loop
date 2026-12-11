---
method_id: adjudicate-lane-file-overlap-by-hunk-disjointness-and-trial-merge-not-fi-9e8d59c00746
name: adjudicate-lane-file-overlap-by-hunk-disjointness-and-trial-merge-not-filename
description: 多 lane 受管仓库中，当前推进/审查的 lane 与其他非终态 lane 在登记路径上重叠时，是否阻断由 diff 内容裁决而非文件名：分 lane 取相对共同 base 的 hunk 行区间判相交；对“需保全的未提交内容”用 blob/sha256 核对内容同一性（两方逐字节相同即折叠为同一份他方增量）；再以三方试合并验证零冲突。三项全过⇒分类为兼容并行+后续重基，向对方属主发正式协调（语义独立确认+保全承诺）后继续当前审查，不删不覆盖、不关 lane；任一不过⇒真冲突，阻断上报。冻结等下游前置（如工作树 clean）单独实测，不以任何回执声明替代。
aliases: 两条分支都改同一个文件算不算冲突, 文件撞名了要不要互相等, 别人未提交的改动怎么保住, 行号不搭界就并行推进, 同名路径多方改动的裁决, 别因为文件名一样就卡住流程
status: candidate
source_model: minimax/MiniMax-M4
source_episode_refs: episode:edb5895a-15dd-4903-bba6-4b9850b0ccd5:7731:cbb28b2bd091c9183eb8
evidence_refs: learning:learn:64fc070a7dfc
created_at: 2026-12-08T07:34:40.265662+08:00
updated_at: 2026-12-08T07:34:40.265662+08:00
---
## Trigger
任务要求推进/审查某 lane，同时报告其与其他非终态 lane 存在文件级路径重叠，且明确要求“不因重叠阻断当前审查、不覆盖他人修改、不擅自关闭 lane”。

## Discriminator
重叠是否真实阻断，取决于当时即可实测的事实而非路径名：①各方对该文件的 hunk 行区间是否相交；②被要求保全的未提交内容与他方已提交内容是否逐字节同一；③以共同 base 做三方试合并是否零冲突；④只有非终态 lane 构成冲突面，终态 lane 含同文件仅为参考。

## Short path
- 从 lane 权威记录一次读取三方 head/base/worktree 身份字段，不猜路径
- 对重叠文件分别提取各 lane 相对共同 base 的 hunk 区间判相交，同时实测工作树路径集与登记路径集双向比对
- 对“保全未提交内容”类声明做内容同一性哈希：逐字节相同⇒他方多条 lane 折叠为同一份增量，保全一份即保全全部
- 以共同 base 跑三方试合并；零冲突⇒分类“兼容并行+后续重基”，任何一方不得删除/改写对方 hunk
- 先向对方属主投递正式协调（语义独立确认+保全承诺+接受并行），取得真实消息 id 后再同步我方 owner
- 下游冻结/独审/R9 的前置（工作树 clean 等）另行实测；不满足则整体挂起并写明唯一触发条件，不做部分执行

## Stop conditions
- 试合并报冲突或 hunk 区间相交⇒停止并行分类，转真冲突阻断与上报
- 协调已投递且回执含真实 id⇒等待对方回复，不代答、不触碰对方工作树
- 冻结前置实测不满足（如 untracked 残留）⇒挂起全部下游动作，指明“收到 clean 新 head”为唯一解除条件
- 对方属主明示放弃/回滚其改动⇒冲突面为空，无需并行协调，直接推进

## Verification
- hunk 区间、试合并结果、哈希同一性必须来自当次工具回执，不得引用任务文本中的二手断言
- 协调回执核对 message id 与投递路径真实存在后才在后续消息中引用
- 报告中把实测结论与未独立核实项分开列出；找不到权威 store 的声明（如租约）按“未核”记录，不扩大枚举硬凑

## Counterexamples
- 双方 hunk 相交或试合并冲突⇒不是兼容并行，禁止套用“不阻断”结论
- 登记路径重叠但某一方实际 diff 不含该文件（只登记未改）⇒无内容重叠，本方法不触发
- 对方 lane 已终态或属主明示放弃该文件⇒不构成冲突面，直接推进
- 重叠对象是生成物/构建产物⇒按权威生成流程裁决，不做手工 hunk 保全
