---
method_id: anchor-worktree-code-reads-to-state-receipt-workspace-root-8426b7022c5b
name: anchor-worktree-code-reads-to-state-receipt-workspace-root
description: 路径型代码读取/检查工具在 worktree 作业中会把仓库相对路径解析到主检出根而非当前 worktree。恢复任务状态的首个回执已给出绝对 workspace 根，且目标文件被具名于当前分支 HEAD 提交内容（含行数统计），此时相对路径的『路径不存在』是根错位而非文件缺失。方法：状态恢复时即记录该 workspace 根，本 Run 所有代码读取一律用它做绝对路径前缀发起；若仍失败，先与回执中的提交清单核对真伪，再做分支级检索。相比失败后再诊断重试，省一次失败调用，更关键是防止把根错位误读成『模块不存在』而触发重新实现，也避免为已知绝对位置的文件做目录枚举。
aliases: worktree 里读文件报路径不存在, 相对路径被解析到主仓库根, 分支里明明有的文件读不到, 用任务状态回执里的 workspace 路径, 代码检查工具找不到 worktree 文件
status: candidate
source_model: glm/glm-5.3-flash
source_episode_refs: episode:d1fee8e0-a62f-4807-a41f-df2e865fe8b6:551:479c46e30b9d210eb66e
evidence_refs: learning:learn:67e61a29fd62
created_at: 2026-12-06T23:57:19.697459+08:00
updated_at: 2026-12-06T23:57:19.697459+08:00
---
## Trigger
Run 的授权/写入范围是一个 worktree（任务状态等回执已给出与主检出根不同的绝对 workspace 根），需要用路径型读取/检查工具获取分支内代码文件时。

## Discriminator
报『路径不存在』的相对路径文件，已被本 Run 更早的状态回执具名为当前分支 HEAD 提交的内容（含行数/统计），且绝对 workspace 根已在同一回执给出——文件必然存在于 worktree，失败只源于相对路径按主仓根解析，而非文件缺失。

## Short path
- 恢复任务状态时即从回执记录绝对 workspace 根，并确认目标文件被具名于当前分支 HEAD 提交内容
- 本 Run 内所有代码读取/检查直接以 workspace 根前缀的绝对路径发起，不使用仓库相对路径
- 若前缀化读取仍报路径不存在，先与状态回执的提交内容清单核对真伪，再做分支级检索；不枚举目录、不重试原相对路径
- 取得与提交统计一致的内容后回到原任务，停止路径排查

## Stop conditions
- 读取成功且回执行数/内容与状态回执记录的该提交统计一致
- 前缀化读取仍失败且提交清单确认文件不在分支：按真实缺失转入存在性核验，不无限前缀重试

## Verification
- 回执内容规模与状态回执中该提交的统计一致（行数量级核对）
- 后续符号检索/读取命中该提交引入的类/函数名

## Counterexamples
- 文件未被任何提交或状态回执具名：『路径不存在』是真负例，前缀重试只是噪音，应先做分支级存在性核验
- 当前就在主检出根作业（workspace 根与主仓根相同）：相对路径本就正确，前缀规则无增益
- 失败回执是权限/沙箱拒绝（task roots、Seatbelt 等字样）而非路径不存在：属于授权面问题，不是根错位
- 工具已显式声明按当前工作目录解析、且命令已 cd 进 worktree：无需前缀
