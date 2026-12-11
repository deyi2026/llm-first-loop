---
method_id: eperm-lock-denial-structural-across-exec-channels-relocate-commit-to-wri-783147077b34
name: eperm-lock-denial-structural-across-exec-channels-relocate-commit-to-writable-clone
description: 沙箱/受限写环境中 git 变更操作报 `Unable to create .../index.lock: Operation not permitted`（EPERM）而非 `File exists`（EEXIST），且同一错误在前台 shell 与后台 job 两条执行通道逐字复现：这是对该目标路径+操作的结构性拒绝，不是偶发锁竞争。方法：按 stderr 错误类别分流——EEXIST 走清理/等待后单次重试；EPERM 先立结构性假设，最多一次跨通道探针确认后立即停止对同一目标重试，把变更迁移到回执已声明且已证实可写的位置（workspace 内 git clone --shared 新克隆），沿用已知 base SHA 与既有内容身份完成提交，并把原位置拒绝作为环境约束写进交接报告。把本集 4 次同目标重试+2 次等待压成 1 次类别判读+1 次探针+1 次迁移。
aliases: 沙箱里 git 提交一直被拒绝怎么办, 权限被拒是偶发还是必然, 前台后台都报同样的错还要重试吗, 换个克隆目录把提交做完, worktree 提交失败但工作区可写
status: candidate
source_model: glm/glm-5.3-flash
source_episode_refs: episode:60178c68-fce2-4139-ab20-8de4cd35fa3c:9780:2817bc4c0247c3ce511e
evidence_refs: learning:learn:38040229ec8e
created_at: 2026-12-04T13:10:36.325862+08:00
updated_at: 2026-12-04T13:10:36.325862+08:00
---
## Trigger
受限写环境（回执横幅声明仅部分目录可写/写保护已启用）中，git add/commit 等变更动作失败，stderr 为 `Unable to create <git-dir>/index.lock: Operation not permitted`，而不是 `File exists`；且同一失败在第二种执行通道（如后台 job）逐字复现，或对同一目标已出现两次相同 EPERM。

## Discriminator
stderr 错误类别本身即可分流：git 锁竞争永远是 EEXIST（'File exists'，清锁可解）；EPERM（'Operation not permitted'）是沙箱/ACL 层的结构性拒绝——再叠加'前台与后台两条通道对同一目标逐字同错'，即确认确定性拒绝，继续重试该目标零信息增益；而环境横幅从首条回执起就已声明受限写 regime，与该拒绝类别一致。

## Short path
- 首次失败先读 stderr 类别：`File exists`→锁竞争，清理/等待后单次重试；`Operation not permitted`→建立结构性拒绝假设
- EPERM 情形只做一次跨通道探针（如改用后台 job 重发一次）作为假设检验；两条通道逐字同错即确认结构性，不再对原目标重试
- 在回执已声明且先前回执已证实可写的范围内选新位置：workspace 下 `git clone --shared <主仓库> work/<scratch>`
- 在克隆中从已知 base SHA 建分支，套用同一内容变更（已核验的 edit/patch）并提交，身份字段照抄、不重新推导
- 校验新提交 hash/parent/tree 与克隆工作区干净后停止；把原位置 EPERM 证据作为环境约束写入交接报告

## Stop conditions
- 变更已在替代位置落盘，且 hash/parent/tree/工作区干净全部校验通过
- 跨通道探针结果与首次不同（如成功或错误文本不同）→ 判为偶发，回到原路径按普通重试预算继续，不做迁移
- 声明范围内无可写替代位置，或任务合同要求变更必须落在原注册 worktree/lane（迁移会断审计/覆盖链）→ 直接报告结构性阻断，不循环重试

## Verification
- 新提交 parent == 已知 base SHA；`git status --porcelain` 干净；变更行数与内容与已核验的编辑一致
- 交接材料包含：原目标的 EPERM 证据（精确路径+错误文本）、两条通道的复现记录、替代克隆的最终 hash

## Counterexamples
- stderr 是 `File exists`（EEXIST）：这是锁竞争/stale lock，正确动作是查持有者或清理后重试一次，绕道克隆是错误升级
- 两个通道错误不一致（前台 EPERM、后台超时或成功）：真偶发/资源竞争，适用普通重试预算，不判结构性
- 任务合同要求提交必须落在原注册 worktree（lane 审计/覆盖链绑定该 git-dir）：迁移会破坏合同，应上报或走正式豁免而非换位置
- EPERM 的目标路径本就是回执横幅声明只读/受保护的区域：属预期拒绝，开局就该用指定可写通道，无需任何探针
