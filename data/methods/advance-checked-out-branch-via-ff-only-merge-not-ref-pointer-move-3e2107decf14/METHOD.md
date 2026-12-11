---
method_id: advance-checked-out-branch-via-ff-only-merge-not-ref-pointer-move-3e2107decf14
name: advance-checked-out-branch-via-ff-only-merge-not-ref-pointer-move
description: 把正检出在主工作树、携带大量未提交状态的分支（典型：共享 main，简报/回执显示 staged/unstaged 且 working==index）推进到其上游同名头时，禁止 update-ref / branch -f / reset --soft 等只挪 ref 的原语：指针移动不更新绑定的 index 与工作树，旧树会以反向 diff 显示为『已暂存』、运行代码停在旧版，直接违背无损保留契约。先 merge-base --is-ancestor 验证可快进，再以 git merge --ff-only origin/<branch> 单命令原子推进 ref+index+工作树；对未提交同名冲突 git 自带拒绝保护，遇拒停下问人。完成后以 rev-parse 双端核对，勿信管道后的退出码。
aliases: 本地落后上游怎么同步不丢未存盘改动, 带着没提交的内容拉最新代码的正确姿势, fast-forward 追平公共主干, 守卫拒绝直改分支头后的正规命令, pull 覆盖本地改动怎么办
status: candidate
source_model: glm/glm-5.3-flash
source_episode_refs: episode:60178c68-fce2-4139-ab20-8de4cd35fa3c:8636:ded3961730239f358be9
evidence_refs: learning:learn:f2f74efe74a1
created_at: 2026-11-29T08:08:57.683984+08:00
updated_at: 2026-11-29T08:08:57.683984+08:00
---
## Trigger
需要无损推进一个当前检出在主工作树、带大量未提交状态（staged/unstaged/untracked，working==index）的分支到其上游同名分支头；契约要求保留全部本地状态且不强制 reset。

## Discriminator
该分支正被检出（行动前已知：简报给出具体 staged/unstaged 数字，检出语义决定了 ref 与 index/工作树绑定）——任何指针-only 移动必然造成新 ref 与旧 index/工作树脱钩，故应直接选用原子推进三者的原语，而非先试指针移动再被守卫纠正。

## Short path
- 只读探针：git merge-base --is-ancestor <本地头> <目标头>，先确证快进安全
- 跳过一切指针-only 原语，直接 git merge --ff-only origin/<branch>，单命令原子推进 ref+index+工作树
- 被拒（同名冲突/无法快进）即按 git 的 fail-closed 保护停下问人，不换 reset/branch -f 绕过
- 成功后 git rev-parse 双端核对一致（命令经管道时退出码只属过滤器）
- 若遇 index.lock 残留：锁清理是独立未知量（多写者仓库须先排除活持有者），按既有 multi-path-EPERM-hold 方法只读诊断并交 owner 单步动作，不在本方法内枚举 rm/提权通道

## Stop conditions
- rev-parse 确认本地 ref == 目标头，且既有 staged/unstaged/untracked 清单原样保留——同步完成
- ff-only 被拒——停下问人；禁止降级为指针移动或 reset
- 本地与目标已分叉（非快进）——本方法不适用，转真实 merge/rebase 审查

## Verification
- 事前：merge-base --is-ancestor exit 0（快进前提成立）
- 事后：rev-parse 双端一致；管道链路不得以过滤器退出码冒充 git 成败
- 同步后 status 对比：原暂存/未暂存/未跟踪集合不变，未出现反向 staged 差异

## Counterexamples
- 目标 ref 未被任何工作树检出（如 lane/元数据 ref 或远端跟踪 ref 更新）：update-ref/branch -f 是合法且更廉价的工具
- 沙盒/受保护 worktree 中连 merge 的 gitdir 写入都被拒（skip-local-absorb 场景）：本地不做任何 merge，改走文件级补丁+元数据/受管 PR 通道
- 两历史已分叉、需要真实合并决策：ff-only 必拒，本方法不适用
