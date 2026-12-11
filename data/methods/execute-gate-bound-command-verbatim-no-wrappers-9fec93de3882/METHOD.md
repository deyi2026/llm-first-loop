---
method_id: execute-gate-bound-command-verbatim-no-wrappers-9fec93de3882
name: execute-gate-bound-command-verbatim-no-wrappers
description: 已受理并通过的独立审查资格（如 review_admission 的 PASS）绑定精确动作指纹：accepted 回执的 target 串内嵌 command:<sha256>，由 start 时提交的逐字命令串计算。执行被闸覆盖的受管动作（如 R9 ci_gate）前，先把拟执行命令与绑定命令逐字比对；仅差 tee/2>&1/管道等日志包装即必然被 target_mismatch 拒绝，正确动作是剥离包装、原样执行绑定命令，输出改经后台 job/job_output 机制获取；不要按阻断提示盲目重新 start 浪费一次审查预算。仅当语义命令/worktree/kind 真不同时才走会话内重审路径。
aliases: 闸说资格只覆盖其他命令怎么回事, 跑了ci_gate被准入拒绝说命令不匹配, 想顺便存日志把命令包一层就过不了闸, 审查通过的命令能不能加管道重定向, 门禁资格绑定的命令串怎么查
status: candidate
source_model: deepseek/deepseek-v4-flash
source_episode_refs: episode:78f05177-3f38-4bc4-9745-c152a838fa6d:25:2a1b8138a843c350e082
evidence_refs: learning:learn:cd50b73fb1f7
created_at: 2026-11-28T21:25:17.578153+08:00
updated_at: 2026-11-28T21:25:17.578153+08:00
---
## Trigger
持有本会话未消费的审查 PASS 资格、准备执行该资格覆盖的受管门禁命令；或受保护动作被准入闸以 target_mismatch 阻断、且提示『本会话有未消费 PASS 但只覆盖其他命令或工作树』。

## Discriminator
accepted 回执先于执行已在手，其 target 字段内嵌由 start 时逐字命令串算出的 command 指纹。将拟执行命令串与该绑定串比对：语义命令相同、仅差 tee/重定向/管道包装 → 包装是唯一根因，去包装即可放行；语义命令/worktree/kind 不同 → 剥包装无效，须重新受理审查。这一比对在发起执行前就能完成，不需要先吃一次阻断。

## Short path
- 从 accepted/PASS 回执读取 target 串，取出 command 指纹，并确定 start 时提交的原始命令串（未知量：资格究竟绑定了什么动作）。
- 拟执行门禁命令前做逐字比对（未知量：阻断是否仅由包装引起）。
- 仅包装差异 → 剥离 tee/2>&1 等包装，按绑定串原样执行。
- 日志与回执通过环境的后台 job 与 job_output 查询机制获取，不改命令串本身。
- 比对显示语义不同 → 才按会话内规则重新 review_admission(start)，并按回执 waiting_protocol 轮询核验。

## Stop conditions
- 原样命令已被闸放行并成功启动执行，资格按预期绑定/消费。
- 逐字比对显示语义命令/worktree/kind 确实不一致，转入重审路径，不再尝试换姿势。

## Verification
- 本次执行的命令串与回执 target 中 command 指纹可复算一致。
- 闸放行、job 正常启动，且未再出现 target_mismatch。
- 旧 PASS 资格未被无谓重置或重复消费（阻断提示明确『旧资格未被消费』时更不应重审）。

## Counterexamples
- 资格确实不覆盖目标（不同 kind、不同 worktree、语义不同的命令）：剥包装无效，必须会话内重新受理独立审查。
- 闸按语义谓词而非精确串绑定（阻断理由不含 target_mismatch，或文档明确接受参数化命令）：包装无害，直接执行即可。
- 政策要求输出落盘审计、且闸在 start 时支持显式日志参数：应在受理时声明，而不是事后用 shell 包装改命令串。
- 命令依赖 shell 特性（变量展开、管道到受管路径）才语义正确：先确认指纹对包装的敏感度，必要时以展开后的最终串重新受理，而非剥离后改变语义。
