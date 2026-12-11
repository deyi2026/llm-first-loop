---
method_id: adjudicate-ledger-path-overlap-via-lineage-and-overlap-diff-before-cas-542f3802f7b0
name: adjudicate-ledger-path-overlap-via-lineage-and-overlap-diff-before-cas
description: 共享账本中另一条未终态记录登记的路径与候选实际暂存集相交时，路径重叠只是冲突假设，不是冲突本身。裁决依据对方记录的内容身份与活性：head_sha 是否为空、创建后有无活动、worktree 是否干净、其头提交是否为当前基线的祖先且在重叠文件上零差异。全部指向已并入/空壳 → 留下探测证据后继续（如仅 CAS 更新被点名字段）；任一探测显示未合并分歧 → 在任何变更前停下上报。交集必须按实际暂存集算，不按登记全集算。
aliases: lane 路径重叠算不算冲突, 别的 lane 也改了同一批文件还能继续吗, 空壳 lane 残留注册怎么判, worktree 干净但 lane 还没关, 头提交已并入主干的旧 lane 记录
status: candidate
source_model: deepseek/deepseek-v4-flash
source_episode_refs: episode:6aad9d83-5beb-41e2-873f-e148e7a1ef6b:183:4a54e53403d22c4a93f6
evidence_refs: learning:learn:19b4a3a22bb8
created_at: 2026-11-29T22:36:00.759036+08:00
updated_at: 2026-11-29T22:36:00.759036+08:00
---
## Trigger
恢复/推进受管候选（账本 CAS、审查准入等）前，账本显示另一条未终态记录的登记路径与候选实际暂存文件集相交，形成『真实冲突 / 陈旧空壳注册 / 可忽略』三向不确定。

## Discriminator
对方记录的四组当时即可探测的事实：head_sha 是否为空；created_at 与 last_activity 是否相同（创建后零活动）；其 worktree 是否干净且无未提交 diff；其头提交是否为当前基线的祖先且仅在重叠文件上与基线零差异。相交集合按候选实际暂存集计算，而非登记路径全集（登记多余路径不在风险面上）。

## Short path
- 对账本做一次集合交集：候选实际暂存文件集 × 各未终态记录登记路径；只对有交集的记录裁决，忽略其余（哪怕几十条非终态记录）
- 完整读取每条相交记录：role、head_sha、version、created_at 与 last_activity、worktree 路径
- 探测活性与内容：worktree 脏文件数/未提交 diff；其头提交对当前基线做祖先测试，diff 限定在重叠文件集
- 四项全部指向陈旧/已并入 → 把探测输出（祖先结果、零差异、脏文件计数、时间戳）写成『非真实冲突』证据，再执行被授权的下一步（如仅更新被点名字段的 CAS）
- 任一项失败（头提交未并入、重叠文件有实际分歧、创建后有活动）→ 在任何变更前停下，携带重叠证据上报，不做 CAS、不发起审查
- CAS 后核对回执：expected_version 匹配、version 递增、只有被点名字段变化；回读确认其余字段原样

## Stop conditions
- 相交记录的头提交不是当前基线的祖先，或重叠文件上 diff 非空 → 真实冲突，不做任何变更，上报证据
- 候选暂存文件不是本记录登记路径的子集 → 越界，停
- 基线漂移或 HEAD/tree 指纹与候选声明不符 → 按任务约束停下返回证据，不擅改候选
- CAS 前置不满足（version 不符）→ 不盲目重发同一调用

## Verification
- missing_from_lane_paths 为空（暂存 ⊆ 登记）
- 冲突裁决引用具体探测输出（祖先测试结果、重叠文件零差异、脏文件计数、活动时间戳），而非『应该是陈旧的』式断言
- CAS 回执只含被点名字段变化且 version 递增，其余字段回读一致
- 对外报告携带真实回执要素（child_id/模型/候选指纹/终态），审查动作恰好一次

## Counterexamples
- 相交记录头提交含未并入基线的提交且触及重叠文件（祖先测试失败/diff 非空）→ 这是真实冲突，『零差异即陈旧』捷径会错误放行，必须停下升级
- 相交记录刚创建或最近仍有活动（last_activity 晚于 created_at），即使 worktree 干净 → 可能有在途写者，活性探测失败，不得判陈旧
- 账本路径字段缺失或不可信 → 无重叠面可裁决，本方法不适用，需换冲突合同
- 交集只落在登记但未暂存的路径上（第三方仅与本记录声明的多余路径重叠）→ 无真实材料重叠，无需裁决也不应阻塞
