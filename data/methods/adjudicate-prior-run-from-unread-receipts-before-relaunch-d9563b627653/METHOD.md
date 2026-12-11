---
method_id: adjudicate-prior-run-from-unread-receipts-before-relaunch-d9563b627653
name: adjudicate-prior-run-from-unread-receipts-before-relaunch
description: 会话中断/重启后要决定是否启动重型、一次性授权的验证操作（如 full_test 门禁）时，两类命题不能混：新鲜探针只回答『此刻有没有在跑』；『之前是否已跑过、结果如何、授权是否已消耗』只能从上一会话持久化的回执链读取。当证据库已列出与待决动作同型的未读回执（review_admission、execute_command 等），先水合再动手；若旧证据显示进程曾在跑而新鲜探针已无该进程，说明该次运行已在两观测点之间结束，其终态必在未读回执中。发现的进程用 lsof -d cwd 归因到候选树或无关缓存目录，判定是否占同候选槽。既防重复启动烧掉一次性授权，也防把『此刻无进程』误读成『从未跑过』。
aliases: 继续上次任务先看跑没跑过, 进程没了不代表没跑过, 重启会话怎么接续验证, 一次性审批额度是否已用掉, 上一轮检查跑到哪儿了
status: candidate
source_model: glm/glm-5.3-flash
source_episode_refs: episode:41a0117e-c600-4521-a077-8401a94d2ad9:16:cd7ae47314d710dfcb6f
evidence_refs: learning:learn:c16d9b25ce81
created_at: 2026-11-28T20:42:26.868612+08:00
updated_at: 2026-11-28T20:42:26.868612+08:00
---
## Trigger
会话中断/重启后带着『是否启动同候选重型验证/CI 门禁』的待决动作恢复，且证据库已列出上一会话遗留、尚未水合的回执（review_admission / execute_command 等与待决动作同型）；新鲜探针仅确认此刻无同型进程在跑。

## Discriminator
同一进程存在性的时间差：旧证据（pgrep/sysctl 输出）显示目标门禁进程在某时刻在跑，而此刻新鲜 pgrep 已无匹配——该次运行已在两观测点之间终止，其启动与终态必然已落在上一会话已持久化、但尚未读取的回执里（list_evidence 可见其 source 标签与时间戳，在启动决策前就已可见）。

## Short path
- 先 list_evidence 枚举上一会话未读回执，优先水合与待决动作同型的（review_admission、execute_command、lsof）。
- 对历史发现的进程做 lsof -d cwd 归因：cwd 在候选树=占用同候选槽；cwd 在无关缓存/探针目录=不占槽。
- 从回执重构上次运行的终态（是否已受理、exit code、失败类别、一次性授权是否已消耗），据此裁决：复用结果 / 不再启动 / 需新授权或换通道。
- 再做只读指纹束（HEAD、tree、status、门禁脚本 sha）确认树未漂移，与回执身份逐字一致。
- 形成结论后停止；不重发同型启动命令，不把无 SHA 归因的外部运行冒充回执。

## Stop conditions
- 未读回执已给出上次运行终态与授权消耗状态，能机械裁决是否再启动。
- 只读指纹与回执身份逐字一致，两个未知量（在不在跑、跑没跑成）均已闭合。
- 回执证明同型重试必然复现同一拒绝（授权已消耗+通道级 EPERM），停止并上报裁决选项。

## Verification
- 进程归因必须基于 cwd/命令行等直接证据，不得靠时间与名称猜测。
- 『无运行』结论须区分两个命题：此刻无进程（新鲜探针）与从未跑过/已结束（回执链）；探针的 no-match-or-blocked 回退输出要区分被拦截与确实无进程。
- 外部观察到的 PASS 若无 SHA 绑定回执，只能记为线索，不得计入验收。

## Counterexamples
- 证据库无上一会话任何未读回执、任务确属从零开始：直接按当前探针与准入流程执行，不空耗检索。
- 新鲜探针显示同候选进程仍在跑：不读旧回执也不启动，转入有界轮询/等待。
- 待决动作是廉价幂等的只读检查：无需先审回执，直接执行即可。
