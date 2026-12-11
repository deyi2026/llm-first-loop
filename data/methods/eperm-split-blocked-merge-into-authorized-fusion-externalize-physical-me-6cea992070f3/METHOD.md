---
method_id: eperm-split-blocked-merge-into-authorized-fusion-externalize-physical-me-6cea992070f3
name: eperm-split-blocked-merge-into-authorized-fusion-externalize-physical-merge
description: 写隔离沙盒或租约不含合并动词时，git 级基线对齐会被权限类写拒绝挡死（如 merge-tree 写 objects 报 Operation not permitted）。此时不要误读成全面阻塞而空等授权窗口，也不换姿势重试或绕过沙盒：把被禁的物理合并分解成语义等价且仍被授权的步骤——git show rev:path 读对侧、按 merge-base 归因冲突、在工作树手工融合、受管提交；再把唯一不可分解的物理合并动作外化为带预固化裁决的精确基线对齐请求。融合时排版向上游对齐以压低后续真实合并的文本冲突；契约编辑链每次成功写入后旧 snapshot_ref 失效，需重取再编辑。
aliases: 沙盒里git merge被拒怎么继续, merge-tree Operation not permitted, 租约不含合并动作怎么推进冲突, 合并被权限挡住先手工融合, 基线对齐外化请求固化裁决
status: candidate
source_model: glm/glm-5.3-flash
source_episode_refs: episode:d1fee8e0-a62f-4807-a41f-df2e865fe8b6:3801:7ebac64a140b65ef53ec
evidence_refs: learning:learn:00df9848eb36
created_at: 2026-12-09T08:57:08.742945+08:00
updated_at: 2026-12-09T08:57:08.742945+08:00
---
## Trigger
需要推进基线对齐/合并，首次合并探针返回权限类写拒绝（EPERM 作用于 git objects/锁/临时文件），而非内容冲突；同时冲突文件清单已知（指令点名或 diff 可枚举），且工作树编辑+受管提交通道有成功回执仍可用。

## Discriminator
错误类别是权限类写拒绝（结构性，一次探针即可确认），而合并的语义内容（双方 blob 可读、冲突面已知）可通过授权读+工作树写达成——即『物理合并被禁 ≠ 语义融合被禁』；区别于姿势错误（换姿势即可）与内容冲突（需正常解冲突）。

## Short path
- 一次探针分类失败：输出是冲突→走正常解冲突；是权限类写拒绝→走本方法；瞬态/网络→另判重试。
- 读双方：本侧用工作树 read_file 取 snapshot_ref；对侧用 git show <rev>:<path>（rev 内容不是文件系统路径，勿用 read_file 撞不存在）；用 merge-base diff 把每个 hunk 归因到侧。
- 按语义保全清单手工融合，真语义分歧按裁决定侧；排版/顺序向上游对齐、独有块放在上游未动锚点，压缩后续真实合并的文本冲突面；契约编辑链每次成功写入后旧 snapshot_ref 即失效，有界重取新 ref 再下一次编辑。
- 受管提交（显式 paths）后复跑 merge-tree，量化残余冲突 hunk，确认已降到仅剩已裁决的真分歧。
- 把唯一不可分解的物理动作（基线合并本身）外化为精确请求，附残余分歧的预固化裁决与语义保全清单，等待宿主受管动作。

## Stop conditions
- 复跑 merge-tree 的残余冲突恰好等于已枚举且已固化裁决的真语义分歧；
- 融合文件的定向回归全绿，双方需保全的语义逐项在场；
- 精确基线对齐请求已落盘，后续只等宿主受管动作，不再尝试合并或任何绕过。

## Verification
- merge-tree 冲突 hunk 计数较首次探针下降，且残余逐条能对应到已固化裁决的分歧；
- 只跑受影响面测试（融合文件及其测试）并通过；既有合格证据不重跑；
- 逐段核对融合产物同时包含对侧的严格校验/钳制语义与本侧的特性/过滤语义。

## Counterexamples
- 所有写通道均死（无受管提交、工作树也不可写）→无可分解，直接外化或阻塞上报；
- 合并失败是内容冲突而非权限类拒绝→走正常冲突解决流程，不适用本方法；
- 被挡动作不可分解（远端写/force/保护 ref 等无授权等价物）→立即外化，不要在工作树手工模拟合并结果冒充已对齐；
- 冲突文件集未知→先用探针/diff 枚举冲突面再融合；
- 写拒绝落在目标工作树文件本身的编辑上→『工作树写仍可用』前提不成立。
