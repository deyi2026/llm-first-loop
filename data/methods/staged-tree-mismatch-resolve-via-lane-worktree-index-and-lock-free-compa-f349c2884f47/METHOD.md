---
method_id: staged-tree-mismatch-resolve-via-lane-worktree-index-and-lock-free-compa-f349c2884f47
name: staged-tree-mismatch-resolve-via-lane-worktree-index-and-lock-free-compare
description: 在 .git（含各 worktree 的 index）位于写保护宿主面的受管多 worktree 仓库里做只读核验：任务断言一个精确的暂存树哈希/文件数时，先探共享工作区；实测指纹与断言矛盾（树哈希不同、条目数不同且内容无关）即判别事实——该状态住在 worktree/lane 清单已点名的那个 worktree 的 index 里。核对相等只用无锁只读比较器（git diff-index --cached <tree> 输出空 ⇒ 索引≡该树；ls-files -s 计数），绝不调用需创建 index.lock 的命令（write-tree/add/commit），尤其任务明令保留暂存状态时；EPERM 后也不要退化为全树对象枚举。
aliases: 暂存树哈希和主工作区对不上, 不建 index.lock 核对索引, diff-index --cached 验证索引等于指定树, lane worktree 里的暂存文件在哪, 只读核对暂存区别碰共享工作区
status: candidate
source_model: deepseek/deepseek-v4-flash
source_episode_refs: episode:6aad9d83-5beb-41e2-873f-e148e7a1ef6b:111:8d0df464b1e4b0bb6dc7
evidence_refs: learning:learn:50c848b0752d
created_at: 2026-11-29T21:44:50.184008+08:00
updated_at: 2026-11-29T21:44:50.184008+08:00
---
## Trigger
只读审计/核验任务给出精确状态指纹（暂存树 SHA+文件数）并要求保留该状态；仓库处于仅允许写工作区/缓存的沙箱（横幅已声明 .git 写保护）且存在多个 worktree/lane；首个共享工作区探测与指纹不符，或需索引派生事实又不得改动索引。

## Discriminator
当时已见：共享工作区实测暂存树是另一哈希、仅 6 条无关条目（≠断言的树+9 文件），而 worktree 清单已点名 lane worktree 且其暂存计数=9 ⇒ 断言状态位于该具名 worktree 的 index；且沙箱横幅早已声明 .git 写保护，任何要建 index.lock 的命令可预判 EPERM。

## Short path
- 探共享工作区实况（HEAD/暂存 name-status/现索引树）——解决『断言是否落在默认面』
- 指纹不符 ⇒ 读已展示的 worktree/lane 清单（名称+各 lane 暂存计数），定位持有所称状态的具名 worktree
- 在该 worktree 只跑无锁比较器：git diff-index --cached <断言树> 与 ls-files -s 计数——解决『索引是否恰等于断言树』
- 空 diff 且计数吻合 ⇒ 在真实属主处证实断言，报告位置修正（状态在 lane worktree 而非共享工作区）
- 停止；两侧索引均不动（共享工作区他方暂存条目原样保留）

## Stop conditions
- diff-index --cached 输出为空且暂存计数等于断言 ⇒ 核验完成，出报告
- 比较器自身 EPERM ⇒ 报告沙箱阻塞，不升级为全树/对象枚举
- 指纹不符且注册表中无任何 worktree 的计数/路径吻合 ⇒ 矛盾无法定位属主，此时才做宽发现

## Verification
- diff-index --cached 零行 ⇒ 索引树 ≡ 断言哈希
- ls-files -s 计数与断言文件数一致（本集 9=9）
- 复核共享工作区他方暂存条目仍在且未动（保护义务达成）

## Counterexamples
- 断言指纹与共享工作区首探一致 ⇒ 直接在共享工作区核验并停止，无需 worktree 跳转
- 任务要求向该 lane worktree 写入（续提交/加暂存）而非只读核验 ⇒ 无锁比较器不够，属『共享克隆代写』方法的领域
- 沙箱不设 .git 写保护面 ⇒ write-tree/status 可直接用，比较器路径并非更短
- 注册表无任何与断言计数/路径吻合的 worktree ⇒ 矛盾不构成定位信号，宽搜索才是正当动作
- 只读任务里尝试 commit/push 类写命令（即便为回执）被共享写闸拒绝 ⇒ 先对照任务『不提交不推送』约束，不换措辞重试
