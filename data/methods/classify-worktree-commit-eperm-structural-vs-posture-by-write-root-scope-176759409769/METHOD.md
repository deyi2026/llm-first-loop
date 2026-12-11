---
method_id: classify-worktree-commit-eperm-structural-vs-posture-by-write-root-scope-176759409769
name: classify-worktree-commit-eperm-structural-vs-posture-by-write-root-scope
description: 在写根受限沙盒（回执横幅声明仅允许写工作区与缓存目录）内对主仓的 linked worktree 执行普通 git 提交时，用「提交锁目标路径是否落在写允许根之外」区分姿势错误与结构性拒绝：linked worktree 的 index.lock 位于主仓 .git/worktrees/<id>/，必然在工作区写根之外，该处 EPERM 即结构性拒绝而非 git -C 姿势问题。被拒后不换姿势、不重试、不退回曾致 blocked 的受管提交通道、不提权不绕行；复核候选无损（staged 清单与 patch 哈希逐字节一致、无锁残留、HEAD 未动），checkpoint 记可恢复阻塞且 Goal 保持 active（不写 blocked 终态），向 Owner 呈报「放行主仓 .git/worktrees 写根」或「宿主代执行提交」两条正式解除路径。
aliases: git 提交 Operation not permitted 怎么判, 沙盒里 worktree 提交被权限挡住, 提交被拒要不要换姿势重试, 主仓 .git 写不进去, 提交闸被拒后的交接路径
status: candidate
source_model: glm/glm-5.3-flash
source_episode_refs: episode:2588653e-b1f6-434b-b759-7a179d213ee4:19:e4a5c883cd3d7ee15fb3
evidence_refs: learning:learn:ed4131ae2f6d
created_at: 2026-12-01T18:23:42.980744+08:00
updated_at: 2026-12-01T18:23:42.980744+08:00
---
## Trigger
在写根仅覆盖工作区+缓存目录的沙盒中，于主仓的 linked worktree 内按普通 Lane 规则执行 git -C 提交；或提交回执为 exit 128 'Unable to create <主仓>/.git/worktrees/<id>/index.lock: Operation not permitted'。

## Discriminator
提交锁写入路径与沙盒写允许根的关系（提交前即可推知）：横幅已声明写根=工作区+缓存；worktree 路径布局（位于主仓下 .worktrees/）表明其为 linked worktree，其 index.lock 必落在主仓 .git/worktrees/<name>/，在写根之外。错误目标路径在写根外 ⇒ 结构性拒绝；错误路径在工作区内、或报错为契约/参数类（如受管工具的未授权码、路径拼错）⇒ 姿势问题，另行修复。

## Short path
- 并行只读核实提交前提（goal 版本/归属、branch=HEAD=base、staged 恰为声明文件且 patch SHA256 一致、无 active lease、合并槽占用）——解决『是否允许提交』
- 由横幅写根+worktree 相对主仓布局推知提交锁落点在主仓 .git/worktrees/<id>/（写根外）；当指令要求以真实拒绝为闸时，保留一次规范姿势提交作为权威探针——解决『提交能否通过』
- 被拒后比对错误目标路径 vs 写允许根：在写根外 ⇒ 结构性拒绝，立即停止改姿势/重试/换通道——解决『拒绝属于哪类』
- 复核现场无损：staged 清单与 patch 哈希逐字节一致、无 index.lock 残留、HEAD 未动——解决『失败是否留下副作用』
- checkpoint 记可恢复阻塞、Goal 保持 active（不写 blocked 终态），向 Owner 呈报放行写根或宿主代执行两条正式路径——解决『如何合法解除』

## Stop conditions
- 错误目标路径在写允许根之外且姿势与现行规则一致 ⇒ 结构性拒绝成立，不再尝试提交
- 候选完整性复核通过后即收口等待 Owner，不对同一通道重试
- 未获 Owner 放行写根或宿主代执行前，不启动任何替代提交通道、不提权、不回退受管提交工具

## Verification
- 错误回执的目标路径与 git rev-parse --git-dir / 路径布局推断一致，且在沙盒写允许根之外
- 提交失败前后 staged 文件清单与 patch SHA256 逐字节一致、无 index.lock 残留、HEAD 未变
- 终态为可恢复阻塞（Goal 仍 active），无 blocked 终态、无绕行/提权动作记录

## Counterexamples
- 沙盒写根实际覆盖主仓 .git，或目标不是 linked worktree（gitdir 在工作区内）⇒ EPERM 另有原因（残留锁、权限位），先查锁残留与权限，不套用本方法
- 拒绝为契约/姿势类（受管提交工具报 task_context_not_active 之类未授权码、路径拼错、分支不匹配）⇒ 修姿势或换正确通道，非结构性拒绝
- 错误为锁已存在（EEXIST 类）而非 Operation not permitted ⇒ 先确认无并发写者再清理残留，属另一判别分支
