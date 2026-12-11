---
method_id: qualify-sha-snapshot-git-binding-via-fallthrough-probe-0cbaca40456c
name: qualify-sha-snapshot-git-binding-via-fallthrough-probe
description: 以精确 commit 建部署源时，SHA 命名的目录不等于 git 身份：先机械探测目录内 .git 存在性与 git -C rev-parse HEAD/--git-common-dir 的落点。缺 .git 时 git 命令静默落到外层仓库，clean gate 与 status 会读到顶层他人改动。确认无运行服务占用后，把坏快照整体 mv 进 evidence 目录保全（改名使其脱离 <sha> 发布源命名约定，防止被再次当源复用），再在同仓 git worktree add --detach 精确 SHA 建新源，核 HEAD/common-dir/tracked 干净/dist 摘要全绿后经正式入口发布。
aliases: 发布目录缺 .git 串到主仓库, git 命令在快照里查到别人的改动, SHA 文件夹能不能直接当部署源, 独立 clone 还是同仓 worktree 部署, 干净代码根怎么建
status: candidate
source_model: glm/glm-5.3-flash
source_episode_refs: episode:4d443578-66bf-4154-b0ef-0dd286411702:1001:2a4cf24137d4795b1f15
evidence_refs: learning:learn:e05555826be7
created_at: 2026-12-09T13:13:12.727508+08:00
updated_at: 2026-12-09T13:13:12.727508+08:00
---
## Trigger
任务要求以精确 commit 作为 code_root 发布，而候选来源是按 SHA 命名的快照/发布目录，其 git 身份未经验证，或已出现 status 显示他人改动、clean gate 异常等串仓迹象

## Discriminator
目录内 .git 是否存在，以及 git -C <dir> rev-parse HEAD 与 --git-common-dir 实际解析到哪：.git 缺失 ⇒ 一切 git 命令静默落到外层仓库的 HEAD 与顶层 .git，该目录无论内容多完整都不能当隔离部署源

## Short path
- 先读服务 status：确认当前 desired/live 与在途发布，目标 commit 是否已在线（不重复发布）
- 机械探测候选目录 git 绑定：test .git 是否存在、git -C rev-parse HEAD、--git-common-dir，看是否落到目标 SHA 与同仓顶层
- lsof +D 与服务清单确认无任何进程使用该目录后，mv 进 evidence 目录并附 NOTICE，使其脱离发布源命名约定
- git worktree add --detach 到 .releases/<精确sha>-wt，沿用仓内既有 linked worktree 惯例（非独立 clone、非普通复制）
- 五项验证：HEAD==精确 sha、common-dir==顶层 .git、tracked dirty=0 且 porcelain 空（工件为 ignored）、复制的 dist 复合摘要与已审查在跑工件逐位一致
- 经正式 service_control 单语义入口发布（CAS=当前代），核对回执 artifact sha 与上一代绑定逐字节相同

## Stop conditions
- 候选目录 .git 完好且 rev-parse 即目标 SHA：它已是合格源，直接使用/沿用，不再新建 worktree
- 五项验证全绿且发布回执绑定一致后停止；异步收敛若卡在设计内 gate（如等待 requester 退出），结束本轮 run 走自然出口，不用 override
- 发现快照正被运行服务占用：不得 mv/保全，转服务生命周期入口处理

## Verification
- 新 worktree 内 rev-parse HEAD 等于精确目标 SHA
- git-common-dir 等于同仓顶层 .git（linked worktree，而非独立 clone）
- tracked dirty 计数=0 且 porcelain 为空；新增工件均在 ignore 规则内
- dist 复合摘要与已审查/在跑工件逐位一致，发布回执 artifact sha 与先前绑定逐字节相同

## Counterexamples
- 目录 .git 完好且解析即目标 SHA（如仓内其他 .releases/<sha> linked worktree）：它本身已是合格部署源，套用本方法会重复建 worktree
- 目录是当前运行服务的 live code_root：mv 保全会破坏在跑服务，必须先走服务生命周期而非本方法
- 任务只需读取快照内文件、不涉及部署：.git 缺失无害，无需建源或保全动作
- 快照 dist 摘要与已审查工件不一致：不能声明复用，须重新构建并走审查，而非机械复制进新 worktree
