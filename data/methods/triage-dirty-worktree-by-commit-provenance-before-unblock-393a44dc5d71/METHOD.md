---
method_id: triage-dirty-worktree-by-commit-provenance-before-unblock-393a44dc5d71
name: triage-dirty-worktree-by-commit-provenance-before-unblock
description: 需要干净工作区的动作被 tracked-dirty 门禁挡下、且脏集与会话记忆明显不符时，先别选提交/还原/stash：用三方内容指纹（worktree vs HEAD vs 可能认领这批改动的分支最新提交）把每个脏元素二分——与某提交逐字节相同=冗余副本，随时可取回；分支与 HEAD 一致而 worktree 不同=只存在于工作区、任何提交都不含的独特在途工作，必须整体可逆保全。分支 tip 的提交信息+时间戳可先证伪『待提交』的陈旧前提；mtime 聚类与并行会话记录只用于归属，不用于分类。保全用单个命名 stash（由回执点名的解决者执行），再原样重跑同一门禁按新回执收尾。
aliases: publish 前工作区脏了先查改动是哪来的, 未提交的活其实已经在分支上了, 一堆 staged 文件来历不明怎么收, 清场前分拣可取回的和必须保全的, 先看分支最新提交再决定怎么处理脏改动, 别的会话留下的在途改动怎么安全清掉
status: candidate
source_model: glm/glm-5.3-flash
source_episode_refs: episode:9370aa26-f1b0-426f-b1de-2e84977f4f83:797:b71fa4eba440c66adfd9
evidence_refs: learning:learn:ac68ad9d1681
created_at: 2026-11-29T05:56:24.689428+08:00
updated_at: 2026-11-29T05:56:24.689428+08:00
---
## Trigger
publish/update 等要求 clean worktree 的动作返回 dirty_worktree 类回执，且 git status 的脏集（大量 staged + 未暂存 M 混杂）规模或构成超出本会话记忆、来历不明——不能默认当作『自己的待提交工作』直接收场。

## Discriminator
三方内容身份：worktree==分支tip（逐字节）⇒ 冗余副本；tip==HEAD 且 worktree≠HEAD ⇒ 独特在途工作，任何提交都不含。辅以分支 tip 提交 log 的信息+时间戳与『应做未做』提交是否吻合（证伪陈旧前提），以及脏集 mtime 是否聚成单一批次、协调记录中该时段有哪些并行会话。

## Short path
- 读门禁回执定范围与归属：只拦 tracked 还是含 untracked、裁决权在谁——决定什么必须变干净、由谁执行。
- git status --porcelain 全量清点，把 staged / 未暂存 / untracked 分开。未知量：到底什么脏、规模多大。
- 先证伪陈旧前提：对可能认领这批改动的分支读最新一笔提交，信息+时间戳与预期交付吻合 ⇒ 该工作已落库，worktree 里的对应文件降级为候选冗余副本。
- 指纹比对分拣：worktree vs tip 逐路径等价比较；仍有差异的路径再比 tip vs HEAD。未知量：哪些改动不存在于任何提交。
- mtime 聚类 + 会话/协调记录归属写入者与时段，确认是否仍有活动写者。
- 独特在途工作用单个命名 stash 整体可逆保全（交给回执点名的解决者执行），随后原样重跑同一门禁命令，按新回执收尾。

## Stop conditions
- 重跑同一门禁返回 ok:true（附新 action_id/绑定），脏状态问题关闭。
- 每个脏元素都已归类为『某提交已含=冗余』或『仅存于工作区=已保全』，无未归类元素即动手收场。
- 取证显示脏集就是本会话自产、来历清楚的工作 ⇒ 放弃分拣，走正常提交流程。

## Verification
- 重跑同一条被拒命令并读新回执，不靠推断：预期 tracked 脏计数为 0 且出现新 binding。
- stash 前先完成冗余集的逐字节等价确认；stash 消息枚举保全集计数与代表路径；stash 后 porcelain 的 tracked 脏计数为 0。
- 若门禁范围含 untracked，注意默认 stash push 不收 untracked（需显式 -u）；范围只拦 tracked 时 untracked 原地不动即可。

## Counterexamples
- 脏改动是本会话刚刚自产的编辑，来历与内容都清楚 ⇒ 直接正常 commit/stash，三方分拣是多余开销。
- 单一可再生成的脏文件（锁文件、构建产物、编辑器残留）⇒ 删除/重生成即可，不必做指纹比对。
- 不存在可能认领这批改动的分支、且协调记录显示无并行写者 ⇒ 跳过分支 tip 比对，按所有权规则直接裁决。
- worktree 与 tip、HEAD 都不同，但 tip 提交更新且语义上取代了 worktree 旧稿 ⇒ 冗余性按提交先后与语义判断，不能把『不逐字节相同』自动当成『独特必须保全』。
