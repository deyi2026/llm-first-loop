---
method_id: temp-worktree-merge-when-target-branch-unchecked-out-and-root-dirty-79e3f1c7b79b
name: temp-worktree-merge-when-target-branch-unchecked-out-and-root-dirty
description: 多工作树仓库中执行已过队列预检的分支真实合并时，把『合并是否安全』与『在哪里合并』拆开：前者由预检回执（base 未漂移、merge-tree 干净）机械关闭，不从仓库重新推导；后者用一次拓扑探针（当前分支 + worktree list）裁决。目标分支无任何工作树检出、根工作树 detached 且带大量脏项时，git worktree add 新建临时工作树检出目标分支，在其中 --no-ff 合并 lane head；绝不切换脏根工作树、不占用其他 lane 的工作树。合并后机械核验提交双亲与变更文件集，队列登记 merged 后立即移除临时工作树。
aliases: 目标分支没检出在哪合并, 脏工作树别切分支, 临时工作树执行合并, 合并提交双亲核验, 多工作树仓库合并姿势
status: candidate
source_model: glm/glm-5.3-flash
source_episode_refs: episode:1598e0e4-1823-42dd-a1de-d019bb3e79ce:1010:0f2c05a680841d02deef
evidence_refs: learning:learn:0ba30ff702c9
created_at: 2026-12-03T07:42:30.712376+08:00
updated_at: 2026-12-03T07:42:30.712376+08:00
---
## Trigger
需要对已通过合并队列预检的 lane 分支执行真实 --no-ff 合并，而宿主仓库是多工作树布局、目标分支没有任何工作树检出、现有检出 detached 或带大量脏项时。

## Discriminator
两张当时已在手的证据共同把候选空间缩到一条窄路径：(1) 预检 pass 回执已机械证明 base==main_head 且 merge_tree_clean，合并安全性无需再从仓库推导；(2) branch/worktree 探针显示目标分支无任何检出、根工作树 detached 且脏项数百——不存在可安全承载合并的现成检出，唯一剩余动作就是新建临时检出。

## Short path
- 读预检回执：base_main_current 与 merge_tree_clean 通过即关闭『base 是否漂移/合并是否冲突』未知量，禁止再用仓库检查重新推导安全性
- 一次拓扑探针（branch --show-current + worktree list）只解决『在哪里执行合并』这唯一剩余未知量
- 目标分支无检出且现有检出均不可安全复用 → git worktree add 新建临时工作树检出目标分支
- 在临时工作树内 --no-ff 合并队列登记的 lane head
- 机械核验合并提交：双亲==[预检确认的 base_main_sha, lane head_sha]，变更文件集==lane 登记路径集
- 队列登记 merged、槽位释放后立即 worktree remove 临时工作树，不触碰脏根与其他 lane 工作树

## Stop conditions
- 合并提交双亲与变更文件集核验通过、队列状态 merged、槽位释放、临时工作树已移除 → 收口进入账本登记
- 拓扑探针发现目标分支已在干净专用工作树检出 → 直接在该检出合并，不新建临时工作树
- 合并冲突，或双亲/文件集与队列记录不符 → 停止推进，不强行覆盖，按冲突/差异流程处置
- 预检未执行或未通过 → 不进入合并执行，先回队列刷新预检

## Verification
- rev-parse 合并提交并列出 parents，逐位比对 == [预检确认的 base_main_sha, lane head_sha]
- merge diff stat 的变更文件集合逐项等于队列登记的 lane paths
- 队列回执状态 merged、槽位释放；worktree remove 成功且 lane 原工作树未被改动

## Counterexamples
- 目标分支已在某个干净工作树检出：直接在该检出合并即可，新建临时工作树是冗余动作
- 队列预检缺失或未通过（base 可能漂移、合并树未知）：『安全性已关闭』前提不成立，不得凭本地 git 观察直接合并
- 现有工作树里有必须保全的未提交工作：先走清单驱动的收编/保护流程，而不是把它切到目标分支或绕开合并
- 允许快进的引用更新（无需产生合并节点）：用 ref 更新即可，不需要建工作树
