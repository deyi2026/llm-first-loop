---
method_id: resolve-owning-tree-anchor-before-path-ops-in-worktree-repos-0dcceefe58e4
name: resolve-owning-tree-anchor-before-path-ops-in-worktree-repos
description: 多 worktree 仓库里每个路径操作都隐含一个『锚点根』，动手前先由已记录 provenance 裁定归属树：lane paths 绑定登记 worktree（合并前这些文件不在主仓检出中）；worktree 专属 git 状态（如 r9_gate_last.log）在主仓公共目录 .git/worktrees/<name>/ 下，因为链接 worktree 的 .git 是文件不是目录；仓内源码/工具实现在主仓 src/。『No such file』『Not a directory』这类路径签名错误指认锚点错配，应重推归属树一次，而不是同根换路径重试或断言不存在。
aliases: worktree 的 .git 是文件不是目录, 在主仓找不到 lane 的测试文件, per-worktree 日志去哪找, 多工作树下命令该在哪个目录跑, git worktree 公共目录 common dir
status: candidate
source_model: minimax/MiniMax-M3.1-Flash
source_episode_refs: episode:07398327-6b66-4b42-87fe-cbd3de33685a:464:b78f008c8741c472449b
evidence_refs: learning:learn:1a0c7ae140f9
created_at: 2026-12-03T08:43:05.489058+08:00
updated_at: 2026-12-03T08:43:05.489058+08:00
---
## Trigger
在含已登记 git worktree 的多树仓库中，需要对某文件、日志或符号执行读取/grep/校验，且账本/队列回执已写明 worktree 绝对路径与 paths 绑定时。

## Discriminator
产物归属树在操作前已可判定：lane ledger 的 worktree 字段+paths 列表⇒候选内容只存在于登记 worktree；链接 worktree 的 .git 是指向主仓 .git/worktrees/<name>/ 的文件⇒worktree 专属状态要从主仓根访问；工具名前缀（lane_* vs lane_queue_*）⇒实现在 src/ 对应模块，应一次包级 grep 而非逐文件猜。失败回执中的路径类签名（No such file / Not a directory）当时即可读作锚点错配而非内容缺失。

## Short path
- 每个路径操作前先归类产物：lane 内容 / worktree git 状态 / 仓内源码，由 ledger 的 worktree 与 paths 字段直接得出锚点根
- 用该根一次性锚定命令：cd 到登记 worktree 跑 lane 文件与回归测试；从主仓根读 .git/worktrees/<name>/ 下的门禁日志；在 src/llm_loop/introspection/ 内按符号一次 grep 定位工具实现
- 若出现路径类失败签名，先把归属树当作唯一未知量重新核对 provenance，再换正确根重试一次
- 目标产物从其归属树读到即停止，不扩大到全仓枚举

## Stop conditions
- 目标产物已从 provenance 指认的归属树读到，且路径前缀与登记 worktree 或主仓 .git/worktrees/<name>/ 一致
- provenance 未绑定任何树，且已完成一次有界的全仓定位搜索

## Verification
- 命令输出中的路径前缀与 provenance 绑定的树一致（worktree 绝对路径或主仓公共 gitdir），不是碰巧在别的树里同名命中
- 对 lane 文件的操作在登记 worktree 内执行且退出码/内容与该树 HEAD 状态相符

## Counterexamples
- 单检出仓库：ENOENT 就是真实缺失，应转入正常发现流程，不该怀疑锚点
- 任务本身就是检验『main 里是否已有该文件』：主仓根是正确锚点，从主仓跑不算错，缺文件即有效结论
- 产物无任何 provenance 绑定（只在对话中被提到、位置未知）：先一次有界全仓搜索，归属树无从裁定
- 未知量恰是『合并是否已把 lane 内容带入 main』：树归属本身待决，必须先用 git merge-base/ls-tree 裁决，不能套用 ledger 的静态绑定
