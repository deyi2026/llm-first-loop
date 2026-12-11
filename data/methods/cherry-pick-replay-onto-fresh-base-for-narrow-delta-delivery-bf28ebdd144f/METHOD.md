---
method_id: cherry-pick-replay-onto-fresh-base-for-narrow-delta-delivery-bf28ebdd144f
name: cherry-pick-replay-onto-fresh-base-for-narrow-delta-delivery
description: 交付 fork 点远旧于权威 main 的修复分支、且合同要求窄增量时，构造机制决定审查表面：把新 main merge 进旧分支只缩小树 diff；分支独有历史中的旧基 merge 提交不可从当前 main 到达，其补丁仍整体进入 base..tip 审查面，实测把 push 审查时长估算推过硬上限遭拒。正解=在可写副本中把分支自有修复提交重放到最新基尖（checkout -B 到 main + cherry-pick）：审查面=修复本身，一次受理。位置上，受管 mirror 的 .git/.worktrees 元数据写保护，worktree 内 merge/merge-tree 写临时文件与 ORIG_HEAD.lock 直接 EPERM；clone --shared 到可写 work/ 一步到位。树 diff 窄≠补丁面窄，勿用树级预检代替提交面估算。
aliases: 旧分支合main后推不上去, push审查字数超限被拒, fork点太老交付被拒, 沙箱里git写不进先clone副本, 窄增量资格怎么拿
status: candidate
source_model: glm/glm-5.3-flash
source_episode_refs: episode:60178c68-fce2-4139-ab20-8de4cd35fa3c:8924:fd214018fe544aa9ba42
evidence_refs: learning:learn:7437baa4fa5b
created_at: 2026-11-29T15:58:49.806083+08:00
updated_at: 2026-11-29T15:58:49.806083+08:00
---
## Trigger
需要把一个 fork 点远旧于权威基线的修复分支送入受审 push/合并管线，且交付合同明示『窄增量』、审查按 base..tip 的提交与补丁表面计量时长/范围时。

## Discriminator
构造前已可见三件事：(1) 任务书明示交付物=『必要窄增量』（push 前需资格审）；(2) merge-base(候选, 权威 main) 显示 fork 陈旧、候选不含最新 main；(3) 候选分支独有历史中存在对旧 main 的 merge 提交（git log 已可见）。三者合取即判定：merge 吸收后 base..tip 表面仍被旧 merge 提交的整段补丁占据，与窄增量合同冲突；只有把自有提交重放到最新基尖才使表面=修复本身。同时沙箱横幅已声明可写范围（workspace/cache），mirror 元数据区不可写。

## Short path
- 对账未知量：merge-base(候选, 权威 main) + git log 检查分支独有提交，确认 fork 陈旧且独有历史含旧基 merge 提交 → 预判任何 merge 吸收的审查面仍是基线级
- 依窄增量合同选构造机制：把分支自有修复提交重放到最新基尖（cherry-pick），而非把 main merge 进旧分支
- 解决位置未知量：按沙箱可写声明选 repo——mirror 的 .git/.worktrees 元数据受写保护，直接 clone --shared 到可写 work/ 目录，不在受管 worktree 内做改史操作
- checkout -B <delivery> <main 尖> + cherry-pick 自有修复提交；补管治 manifest（精确路径报不存在时先 ls 定位命名；若属未合并链则为本修复新建）
- 在分支上提交（避开 main 直写 lane 闸），提请 push 审查；表面=修复本身应一次受理，随后按既有链推进 CI/合并/部署

## Stop conditions
- delivery 分支的 base..tip 表面（提交枚举+补丁量）已等于自有修复集且坐在权威基尖上 → 停止构造，进入提审
- 权威回执已确认审查受理/PASS → 停止
- 合同不要求窄表面、或门禁明示只消费树 diff / 按工件身份复用既有审查 → 本方法不适用，停止套用

## Verification
- git log --oneline <main>..<delivery> 只含自有修复提交、无 merge 提交；git log -p 字符量与专项修复规模同阶（非基线规模）
- merge-base(delivery, main) == main 尖
- 修复文件在旧候选 tip 与重放结果之间 diff 为空或仅为预期基线适配
- 构造前核对所用 repo 的元数据路径在声明的可写范围内（避免临时文件/锁文件 EPERM 中途失败）

## Counterexamples
- 分支已基于最新 main（fork 未陈旧）：直接提审分支，无需重放
- 在途 R9/独审回执绑定精确 SHA、且门禁按工件身份做复用/续审参数匹配：cherry-pick 产生新提交身份会使回执失配，此时先按身份复用合同裁决，而非盲目重放
- 交付物本身要求保留合并谱系/分支拓扑（审计需要 merge 结构），或目标是长续开发分支吸收 main：merge 才是正解
- 自有提交众多且重放冲突密集，而审查确实只按树 diff 计量：重建成本超过收益，走 merge 或官方分批通道
