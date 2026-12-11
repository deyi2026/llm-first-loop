---
method_id: resume-verify-receipt-named-facts-not-rediscover-ce13b72f005c
name: resume-verify-receipt-named-facts-not-rediscover
description: 接续/中断恢复类任务中，交接回执（task-state）已把工作区身份（worktree 路径、branch、HEAD SHA、base）与权威文档（精确路径+blob hash）列为工具已核事实时，这些是 provenance 而非待发现目标。不要用全量枚举、glob 或文件名搜索重新推导它们；对每条命名事实在其声明位置做一次只读定向探针（rev-parse/status、hash-object），逐字节比对回执值，全部通过即直接进入实质工作；仅探针失配的那条事实升级为定向发现。
aliases: 上次跑到哪了怎么快速接上, task-state 回执里记过的路径怎么用, 交接里已写明的工作区别再全库找, 会话中断后恢复的正确姿势, 已知确切路径还要不要搜索
status: candidate
source_model: minimax/MiniMax-M4
source_episode_refs: episode:df5fc59a-8e70-4a5d-b161-72c252c3bc7f:584:50ef73bee7c6e15672b3
evidence_refs: learning:learn:9336b4c54480
created_at: 2026-12-04T19:10:15.948921+08:00
updated_at: 2026-12-04T19:10:15.948921+08:00
---
## Trigger
用户下达极简接续指令（如"继续"）且有活跃 Goal；刚读取的 checkpoint/交接回执明确列出带精确标识符的已核事实（worktree/branch/HEAD/设计文档路径+内容 hash，并标注"已核事实（工具回执）"）

## Discriminator
回执是否给这些事实精确标识符并标注为工具已核——若是，未知量从"在哪里"（需枚举发现）变成"是否仍是当前态"（一次定向探针即可裁决），任何对该事实的枚举/搜索都是重复推导

## Short path
- 读回执，把命名事实整理成待核清单（每条含声明位置+期望标识符）
- 对每条事实在声明位置做恰好一次只读探针：命名 worktree 内 rev-parse --abbrev-ref HEAD + status --porcelain；命名文档 git hash-object 比对 blob
- 探针与回执逐字节一致→跳过一切枚举/glob/文件名搜索，直接读候选 diff 与所需设计段推进未知量
- 仅当某条探针失配（HEAD 不符/路径不存在/hash 不符），才对那一条事实做定向发现并更新假设
- 所有命名事实核毕+所需段落读毕即停止发现，进入实质复核/实施

## Stop conditions
- 全部命名事实探针通过且与回执一致→发现阶段结束，开始实质工作
- 当前未知量所需的段落/事实已读齐→停止读取进入分析
- 某探针确定性失配→只针对该事实升级定向发现，其余清单继续

## Verification
- 探针输出与回执标识符逐字节一致（HEAD SHA、branch 名、blob hash）
- 回执之后不出现针对已命名事实的全集枚举（worktree list/glob/search 类）调用
- 发现类调用若发生，必须可追溯到一条已失配的探针

## Counterexamples
- 回执只有模糊描述、无精确标识符，或明确标注 stale/未核实→广度发现是正确第一步，本方法不适用
- 探针与回执矛盾且环境多写者（main 已被他人推进、worktree 已删）→该事实合法升级为发现，这正是本方法的分支出口
- 要找的事实不在回执覆盖内（本轮新增需求、新 artifact）→按常规发现流程，不强行套用
- 任务本身就是"盘点当前全部状态/对账"→枚举是任务本体而非摩擦
