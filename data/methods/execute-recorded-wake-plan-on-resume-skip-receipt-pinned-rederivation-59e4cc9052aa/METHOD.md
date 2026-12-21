---
method_id: execute-recorded-wake-plan-on-resume-skip-receipt-pinned-rederivation-59e4cc9052aa
name: execute-recorded-wake-plan-on-resume-skip-receipt-pinned-rederivation
description: 最小恢复指令（如『继续』）到达时，刚读到的 handoff（state_ref）已含编号 wake 计划（精确命令、通过判据、已钉死的基线 commit/action_id），且本轮审计/部署回执已给出关键事实的核验结果（核验代际、outcome、差距=0）。此时把 handoff 计划当作本轮唯一 checklist：已被回执钉死的事实不再用宽 git 派生命令重推导；计划外每个动作必须能指名一个回执答不了的新未知量。否则恢复点会向仓库考古面扩散，产生与交付无关的中间输出；报告只能依赖回执字段作断言。
aliases: 被中断后怎么接着干, 唤醒没触发怎么补, 照上一轮交接清单做, 恢复时别再做 git 考古, 续跑第一步做什么
status: candidate
source_model: minimax/DeepSeek-Flash
source_episode_refs: episode:5678b03f-10ec-4369-ba9c-3293d8263186:10157:36684be2e2e7b68aa682
evidence_refs: learning:learn:aecf9b80e197
created_at: 2026-12-21T20:48:35.965251+08:00
updated_at: 2026-12-21T20:48:35.965251+08:00
---
## Trigger
deferred 效应的 run 结束后，用户发最小恢复指令（如『继续』），state_ref/交接记录已含编号下一步计划（命令、通过判据、已钉死的基线 commit 与 action_id），且本轮 status/audit 回执已展示这些步骤关键事实的核验结果。

## Discriminator
读 handoff 与回执之后，对每个候选动作问：它解决计划中哪个具名未知量？handoff 已钉死的事实（基线 commit、action_id、期望版本、脚本路径、取 PID 命令）加上回执已验证的事实（核验 outcome=ok、代际差距=0）即为已结算；不指向任何计划未知量、只罗列可能性的动作（如宽范围 git status/rev-parse/reflog 考古）就是扩散信号。

## Short path
- 读 state_ref/handoff：未知量=上轮停在哪、接着做什么 → 逐条抄出编号 wake 计划作为本轮 checklist
- 用在手回执逐项勾销：已验证项直接跳过；仅对回执未覆盖的判据（如 action 终态、live 版本一致性）补一次精确查询
- 按计划点名的脚本路径 ls 确认产物存在 → 读脚本头部获取调用契约（env/参数），不做全量重读或目录枚举
- 扫描 action_trace 确认空闲窗口（窗口内只有被测负载），再按计划命令取服务 PID
- 执行探针、写 report+evidence、更新 checkpoint
- 剩余验收项被时间窗门控且哨兵已注册 → 报告并停止，不发起新的发现类动作

## Stop conditions
- checklist 各项已执行或明确被时间窗门控（哨兵已注册），evidence 已落盘
- 回执与 handoff 钉死事实矛盾（重启未生效、live 版本不符）→ 立即停止按计划执行，切换为诊断发现面
- 用户提出计划外需求 → 作为新未知量单独处理，不硬塞进本轮 checklist

## Verification
- 每个已执行动作能指到对应计划编号或一个具名未知量；计划外宽命令只在回执矛盾后出现
- 最终报告的核验断言引用回执字段（action 终态、matches_desired_generation、live git_head），本地 git 派生结论不出现在交付物中
- 与同类恢复轮对比：git/状态/reflog 类重推导动作数降为零，工具调用总数下降

## Counterexamples
- 回执与 handoff 钉死事实矛盾（重启 failed、live 版本不符期望）：计划失效，打开 git/诊断面发现才是正确下一步
- 用户问计划外问题（工作区为什么脏、哪些分支近期动过）：git status/reflog 正是直接工具，不应套用本方法拒答
- 不存在 state_ref/handoff 的冷启动恢复：定向读取乃至仓库考古都是合理发现面
- 脚本存在但调用契约未知：读脚本头部是计划路径上的最小未知量，属窄化而非扩散，不要误剪
