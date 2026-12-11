---
method_id: failure-receipt-venv-path-pins-run-cwd-then-anchored-retry-cabcb89834af
name: failure-receipt-venv-path-pins-run-cwd-then-anchored-retry
description: 续跑/恢复型 Run 的执行拓扑（cwd、task root 绑定）是本 Run 事实，不继承上一 Run 的路径习惯。当 shell 命令因路径假设失败（如 cd 找不到目录），且失败回执附带诊断载荷（[py] 解释器/venv 绝对路径、banner、env 行）时，把该载荷当权威拓扑证据：解释器路径指向假定 worktree 自己的 .venv，即证明本 Run task root 已绑定该 worktree、cwd 已在其中。一次定界后，在同一重试里内嵌 pwd&&ls 锚点并用定界后的路径执行原目标；禁止枚举 cd/路径变体式盲重试。
aliases: cd 找不到目录怎么办, 报错里藏的 venv 路径, 任务根目录绑到哪了, 先挖报错回执再重试, 运行横幅里的解释器路径
status: candidate
source_model: glm/glm-5.3-flash
source_episode_refs: episode:d1fee8e0-a62f-4807-a41f-df2e865fe8b6:1076:1cb8823a541fe4d52a81
evidence_refs: learning:learn:fd2bf08a6139
created_at: 2026-12-07T06:13:55.795163+08:00
updated_at: 2026-12-07T06:13:55.795163+08:00
---
## Trigger
续跑/恢复型 Run 中早期 shell 命令因路径假设失败（cd: No such file or directory 类），且失败回执的诊断载荷（[py] 解释器路径、banner、env 行）当时已可见

## Discriminator
失败回执载荷里的解释器/venv 绝对路径：若指向假定 worktree 内的 .venv，则本 Run 沙盒 task root 已绑定该 worktree、cwd 已在其中——把载荷路径与假设 cwd 链比对，cwd 候选空间即从多个缩到一个

## Short path
- 命令失败后禁止立即枚举 cd/路径变体重试
- 读失败回执全文，提取 [py]/banner/env 中的解释器与 venv 绝对路径
- 把该路径与假设 cwd 链比对，一次定界本 Run task root 实际绑定
- 重试命令内嵌 pwd && ls <目标文件> 作零副作用锚点，并用定界后的路径执行原目标
- 锚点与载荷推断一致且目标真实成功后停止，不追加探查

## Stop conditions
- 失败回执无任何路径类诊断载荷：停止载荷挖掘，先单独 pwd 定界
- 锚点（pwd/ls）与载荷推断一致且原目标命令真实成功：立即停止
- 载荷路径与所有假设冲突且 pwd 仍无法解释：升级为显式拓扑核查，不再盲试

## Verification
- pwd 回执与载荷推断的 task root 一致
- 目标文件在定界 cwd 下 ls 确实存在
- 原目标以真实回执成功（如 pytest 通过计数回执），不用推断替代回执

## Counterexamples
- 裸 'No such file or directory' 且无 [py]/banner 载荷：无从定界，先 pwd，不要编造拓扑
- 载荷解释器指向 repo 根 .venv 而非任何 worktree：说明是目标路径名/层级写错，应按已知绝对路径清单核对，而非直接改用相对路径
- 失败类别是权限拒绝或命令不存在：与拓扑无关，按对应错误类别处理，本方法不适用
