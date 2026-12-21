---
method_id: verify-narrative-claims-via-identifier-probes-before-enumeration-474c01fc8924
name: verify-narrative-claims-via-identifier-probes-before-enumeration
description: 上一轮结论只存在于对话叙述、当前会话回执无对应证据时，不要因『不信任』而退回全量枚举重推状态。每个带精确标识符（commit sha／分支名／worktree 路径／记录键）的断言本身就是一次 O(1) 定点探测：按标识符查询一次即判真伪并定位容器；命中则直接沿用该对象；探测落在已消费对象（如该 id 的合并回执已进 main 历史）则判该叙述链接过期，改以已验证对象（分支/head）为键找现役继任者；任何新搜索前先过滤已在手回执（快照类回执逐条含 lane_id/branch/head_sha，按 branch 过滤即得）。『无凭证』只把叙述降级为待验假设，不把问题升级为全盘重建。
aliases: 上轮断言没回执怎么重新落地, 口头交接逐条验真别全量重推, 有提交号就别全量列worktree, lane号已合并找现役归属, 在手快照先过滤别再搜一遍
status: candidate
source_model: minimax/MiniMax-M4
source_episode_refs: episode:b5319fe8-3ce7-43bb-a8c5-fee0e6300d80:1044:4236c6542ac94b483e35
evidence_refs: learning:learn:0ed26f8bf36f
created_at: 2026-12-18T15:43:33.283531+08:00
updated_at: 2026-12-18T15:43:33.283531+08:00
---
## Trigger
用户推进/继续指令重入 owner=self 的活跃 Goal，而上一轮对候选或在途工件的关键断言（提交、lane、修补内容等）在本会话工具回执中无对应证据、仅存在于对话叙述，动手前需要重新落地。

## Discriminator
叙述断言自身携带可一次定点探测的精确标识符（commit sha／分支名／worktree 路径／记录键），当时就已使 O(1) 定点查询可判定断言真伪并定位容器；且部分登记已在手回执内可过滤得到。当时真正的未知量只是『各断言真伪与现役归属』，不是『全部状态长什么样』——这个差距在开场消息点名候选标识符的那一刻就已成立。

## Short path
- 先水合当前会话可见权威面（goal／coordination／部署回执），确定真实基线，并明确哪些断言缺证据。
- 对叙述中每个带标识符的断言做恰好一次定点探测：git log <sha>／branch --contains／按名 worktree status／按 id 查记录，解『该断言真伪』。
- 探测命中→直接沿用该对象，定点读其当前形态（status/diff），不再枚举其他候选，解『候选树现况』。
- 探测落在已消费对象（该 id 的合并回执已出现在 main 历史）→ 判该叙述链接过期，改以已验证对象（分支名/head）为键定位现役继任者，解『现役 lane 归属』。
- 需要任何登记前先过滤在手回执（快照按 branch/head 过滤即含 lane_id）；仅当在手证据确不可答才发起新搜索，且用键查询不用全目录扫描。
- 全部断言判定完毕即停止发现，按现役对象推进（提交→审查→门禁）。

## Stop conditions
- 每条带标识符的断言均已判定 verified/stale，现役继任对象已具名。
- 所需登记已能从在手回执过滤得到，无需新调用。
- 剩余断言无标识符或定点探测整体 miss——此时才切换到有界/全量发现或询问用户。

## Verification
- 每条断言的核验可指认到具体探测回执（命令+命中对象），无『叙述当事实』残留。
- 被判过期的标识符有下文：指认其真实归属（旧合并/已消费对象），并给出以验证对象为键的继任者。
- 未对在手回执已可答的问题发起新搜索；全量枚举类调用（目录树/队列快照/worktree 全列表）不先于定点探测出现。

## Counterexamples
- 叙述断言不带任何精确标识符（如只说『改了些东西未提交』）：没有探测键，此时对点名树做一次有界 status/diff 或询问用户才是正路，本方法无从套用。
- 断言是机制/数据形态定义而非工作对象：应按定义面逐条裁决（定义面裁决另有方法），不是 keyed 探测。
- 定点探测整体 miss（sha 不存在、无分支包含、记录键查无）：叙述被整体证伪，此时全量枚举恰恰是正确的下一步。
- 在手状态记录带完整签发断言且时效标记有效：按 stale-flag/凭证重落地卡处理，不应把它降级为『叙述假设』。
