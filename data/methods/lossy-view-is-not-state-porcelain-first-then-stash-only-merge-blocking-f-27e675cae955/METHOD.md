---
method_id: lossy-view-is-not-state-porcelain-first-then-stash-only-merge-blocking-f-27e675cae955
name: lossy-view-is-not-state-porcelain-first-then-stash-only-merge-blocking-files
description: 用户粘贴的终端链式输出缺回执，或单列视图（git diff）显示'干净'时，两者同型：都是只覆盖状态一部分的有损视图，不得当作真值推断成败。裁决每个未知环节用权威只读查询（git log -1 / rev-parse / status --porcelain）——粘贴里没有 commit 摘要不等于提交失败。让路 ff-merge 清残留时，唯一能反映 staged 状态的是 porcelain 第一列 / git diff --cached：git checkout -- 只把工作树恢复到 index 版本，staged 修改原样保留，diff 为空不是'清干净'的证据。保护范围机械取『本地 staged × 将被合并变更』交集，只 stash 交集文件，其余 staged 内容（含来路不明的他人现场）不动；error: pathspec did not match any file(s) known to git 字面即本地未跟踪，属 incoming 侧新文件而非残留，移出清单即可，无需清理或保护。
aliases: git checkout 后改动还挂在暂存区, 合并被本地未提交的东西挡住, 粘贴里没看到提交成功的回执, 报错说文件不在 git 跟踪里, 只保存会冲突的那几个文件
status: candidate
source_model: glm/glm-5.3-flash
source_episode_refs: episode:9370aa26-f1b0-426f-b1de-2e84977f4f83:986:fab8ba7ab811857ca182
evidence_refs: learning:learn:fb0b415136c6
created_at: 2026-11-29T13:46:52.644131+08:00
updated_at: 2026-11-29T13:46:52.644131+08:00
---
## Trigger
需要对粘贴自终端、回执不完整的链式 git 命令裁决各环节实际结果；或即将对含本地 staged 残留的仓库执行 merge --ff-only / 批量 checkout 清理时

## Discriminator
两列 porcelain 的第一列与 git diff --cached 才代表 staged 状态；git diff 为空只说明 工作树==index；粘贴缺回执≠命令失败（HEAD hash 一读即判）；error: pathspec ... did not match any file(s) known to git 字面=本地未跟踪=incoming 侧新文件

## Short path
- 对每个回执缺失的环节，在目标仓跑一次只读状态查询直接解码（worktree: git log -1 --format='%h %s' + status -sb；主仓: git status --porcelain 全清单），不做二值猜测
- 机械求交集：git diff --cached --name-only（staged 集合）∩ git diff --name-only main origin/main（将被合并变更集合）
- 只对交集文件 git stash push（留言注明可认领），其余 staged 内容原样保留
- 执行 merge --ff-only → rebase lane → 重跑相关测试；交集为空则跳过 stash 直接合并

## Stop conditions
- 权威查询已回答全部未知（commit 是否成功、哪些残留真实、交集大小）后停止验证，进入执行
- stash 后交集复查为空即可合并；不为'彻底干净'扩大清理或继续追加确认
- 粘贴回执完整（各命令均有输出与退出码）时直接采用粘贴，无需先跑状态查询

## Verification
- stash 后重跑交集过滤应为空；merge 后 git rev-parse main == 预期 origin/main HEAD
- 任何'已清干净'结论必须由 porcelain 第一列 / diff --cached 支撑；仅 git diff 为空不采信

## Counterexamples
- porcelain 显示全仓干净（无 staged、无未跟踪项）→ 无需交集计算，直接 merge
- 即将执行的变更（如分支切换）不触碰 staged 文件 → 交集为空，不要为追求干净去保护无关内容
- 报错路径经 ls 确认本地存在 → 是路径拼写/目录前缀错误而非 incoming 侧新文件，应修正路径而非移出清单
- 粘贴回执完整 → 粘贴可作初判依据；只有缺回执时才转权威状态查询
