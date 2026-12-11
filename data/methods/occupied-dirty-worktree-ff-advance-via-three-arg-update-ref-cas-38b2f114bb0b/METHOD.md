---
method_id: occupied-dirty-worktree-ff-advance-via-three-arg-update-ref-cas-38b2f114bb0b
name: occupied-dirty-worktree-ff-advance-via-three-arg-update-ref-cas
description: 多会话共享的脏工作树（detached HEAD、大量脏项）使 checkout/merge/stash/reset 一律不可用，且这类失败常被 tail 管道吞掉上游退出码而伪装成 exit0 成功。当待并入提交已验证是当前分支头后代（快进）且 main 未被任何 worktree 检出时，正确收口是：一次捆绑探针确认前提后，用三参数 git update-ref 对 main 做『old 值』CAS 推进——零工作树/索引接触；成功与否以回读到的 ref 值为准，不以管道 exit code 为准。CAS 失败（old 不匹配）说明有并发写者推进，须重探而非强推。
aliases: 脏工作树下怎么合并分支, 不动工作树直接推分支指针, tail 管道吞掉报错假成功, 共享仓库 main 快进收口, checkout 被禁时落合并
status: candidate
source_model: glm/glm-5.3-flash
source_episode_refs: episode:83179e63-a587-4572-b471-aab9a38ce37e:7253:fa6e645a2e87cf4e9796
evidence_refs: learning:learn:f0b7496e749a
created_at: 2026-12-02T15:02:49.369948+08:00
updated_at: 2026-12-02T15:02:49.369948+08:00
---
## Trigger
工作树处于共享他人现场（root detached HEAD、porcelain 脏项计数大且与声明的现场一致），worktree 型命令（checkout/merge/stash/reset）被任务约束禁止或已因此被阻断且失败被管道掩盖；同时待并入 head 经 ancestor 检查是当前 main 的后代，快进可证。

## Discriminator
执行前的单次捆绑探针同时给出三组事实：merge-base --is-ancestor <old> <new> 成立（FF-CONFIRMED）、branch --show-current 为空（main 未被检出）、脏项计数与声明的他人现场吻合——这组当时已知事实把『如何落合并』从整个工作树操作空间缩成唯一一个纯 ref 状态转移；同时先前失败回执的 exit0 出自管道末段，本身就提示不能以管道退出码判定上游 git 成功，必须回读目标状态。

## Short path
- 单次捆绑探针解决全部前提未知量：rev-parse HEAD 与 refs/heads/main、merge-base --is-ancestor <old> <new>、branch --show-current、porcelain 计数——一次性确认快进可行、main 未检出、现场与声明一致
- 任一前提不成立（非后代 / main 被检出 / 现场与声明不符）即停：改走正规通道或 blocked 交接，不绕行、不重试 worktree 型命令
- 前提成立：执行三参数 git update-ref refs/heads/main <new> <old>，old 值即 CAS 条件，同串回读 rev-parse refs/heads/main
- 以回读到的 ref 值（== 目标 new sha）判定成功，不以命令 exit code 判定
- 登记 lane/队列终态并对账，如实记录先前被掩盖的失败；到达任务边界（不 push、不部署）即停

## Stop conditions
- 回读 refs/heads/main == 目标 new sha：状态转移已完成，登记终态并停止
- update-ref 报 old 值不匹配（CAS 失败）：存在并发推进者，重新探针并重估，不得 force
- 前提探针任一不成立：不执行 ref 推进，改走正规通道或产出 blocked 交接（逐字回执+冻结候选身份）

## Verification
- merge-base --is-ancestor 通过在先，证明 ref 推进等价于快进而非改写历史
- update-ref 后独立 rev-parse 回读 main 值等于目标 sha——成功由观测到的状态证明，与管道 exit0 解耦
- 全程命令清单审计：不出现 checkout/merge/stash/reset，即零工作树/索引触碰可复核

## Counterexamples
- 目标 head 不是当前 main 的后代（非快进）：纯 ref 推进会丢提交或造分叉，必须改走 merge plumbing（merge-tree+commit-tree 双亲合并）或正规 lane 通道，不得套用
- 工作树独占且干净：直接正常 merge 即可，ref 绕行是无谓仪式
- 任务本身要求把文件变更落进工作树/索引（如 restore lane 路径到工作区）：ref CAS 只动指针，不覆盖该需求
- 沙箱已声明会话级 git 写通道全关（EPERM 类降级）：本地 update-ref 同样会失败，应产出 blocked 交接给授权方执行，而非本地反复尝试
