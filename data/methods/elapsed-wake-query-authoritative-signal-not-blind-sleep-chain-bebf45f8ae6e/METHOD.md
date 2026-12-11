---
method_id: elapsed-wake-query-authoritative-signal-not-blind-sleep-chain-bebf45f8ae6e
name: elapsed-wake-query-authoritative-signal-not-blind-sleep-chain
description: 阻塞等待外部异步过程（远端 CI、审查子代理、后台 job）到终态时，若先前回执已点名权威状态面（状态字段、run/job id+URL、status 查询协议）并声明『elapsed 只表示计时到点』，则每次 elapsed 唤醒都应立刻转换成对该信号的读取，或改用绑定该 run/job 的阻塞 watch。连续墙钟 sleep 不产生新信息，把本可单字段判定的『完成没』退化成无界时间问题；BLOCKED+pending 回执里点名的具体 run 链接本身就是下一跳。
aliases: 等CI别干等先查一次状态, 计时到点不等于任务跑完, 用watch盯远端进度别连着睡, pending的时候去看那个run链接, 异步job醒来先看进度再决定
status: candidate
source_model: glm/glm-5.3-flash
source_episode_refs: episode:60178c68-fce2-4139-ab20-8de4cd35fa3c:6443:71642a1896553aa50baa
evidence_refs: learning:learn:6aec07abe218
created_at: 2026-11-27T10:23:21.041446+08:00
updated_at: 2026-11-27T10:23:21.041446+08:00
---
## Trigger
动作（建 PR/提交审查/启动后台任务）完成后进入等待外部异步过程终态的阶段，且任一先前回执已给出权威终态信号：状态字段、pending 门禁附带的 run/job URL、或 status 查询入口。

## Discriminator
当时已可见的三件事：(1) 更早的受理回执明文『wake_reason=elapsed 只表示计时到点』并要求『每次返回后立即查 status，不连续只等墙钟』；(2) 门禁时长已有先验估计（~9min）；(3) 环境 repeat_guard 已对重复精确调用告警。这些事实足以把『远端跑完了吗』从时间问题缩成对单一权威字段的读取。

## Short path
- 动作完成后，从最新回执提取权威终态信号：mergeStateStatus、pending 附带的 run/job URL、或审查 status 查询
- 优先换用绑定该 run/job 的阻塞 watch，或按有界间隔轮询该字段
- 每次 elapsed 唤醒立即读一次信号并分类：pending / 终态成功 / 失败
- pending 时下一动作指向被点名的具体 run/job，而不是再来一段盲睡
- 读到权威终态 CLEAN 立即执行被闸动作（merge），终止等待循环

## Stop conditions
- 权威信号到达终态（CLEAN/failed/merged）→ 执行或放弃闸后动作，循环结束
- 状态查询通道本身持续报错 → 先修复通道，不退回盲睡
- 不存在任何可读的权威状态面 → 才允许有上限的墙钟等待（按人工审批类封顶规则另行处理）

## Verification
- merge 等闸后动作只在权威字段=CLEAN 后执行，且该字段来自签发系统的真实查询而非自写摘要文本
- 复盘 trace：任意两次状态读取之间盲 wait ≤1 次；elapsed 唤醒后的第一动作是信号读取
- 终态结论可沿『回执→run URL→状态字段』引用链独立复核

## Counterexamples
- 外部过程没有任何可观察状态面（如人工审批、无 API 的外部团队）→ 盲等+封顶重复轮询才是对的，不要制造伪信号
- 状态来源不可信（仅工具文本里的 unverified PASS 结论串）→ 先走签发系统自身 status/ownership 核验，再谈轮询节奏
- 已知时长远小于查询开销（几秒即完成的步骤）→ 一次校准 sleep + 单次检查优于轮询
- 状态查询本身被限流且连续结果完全相同 → 拉长校准间隔或改用事件订阅，而非高频轮询
