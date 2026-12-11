---
method_id: bind-review-terminal-wake-over-repeat-short-polls-68be14e1f0fc
name: bind-review-terminal-wake-over-repeat-short-polls
description: 长异步门禁（正式独审/full_test 类）启动后，status 轮询连续返回 pending 且回执携带剩余等待预算（数百秒，远大于单次 wait 间隔），同时启动回执 waiting_protocol 已提供完成唤醒绑定（如绑定终态事件）：此时不要再按同一参数机械重发相同查询，改绑终态唤醒（或一次覆盖剩余预算的有界等待），唤醒后用一次显式 status 核验终态资格。墙钟等待不变，省下的是工具往返、上下文预算与重复告警噪声；被提示重复后先记账再原样继续，等于把提示当成了许可——它实际是切换等待机制的信号。用户给定的等待参数是手段而非循环次数要求；门禁回执自带的等待协议是更具体的合同，优先沿它走，同样满足『等终态、不重启』的约束。
aliases: 审查一直pending还要继续刷吗, 长任务别傻等省点调用, 回执里的剩余等待时间怎么用, 被提示重复调用后该怎么办, 挂个完成回调代替反复查状态
status: candidate
source_model: glm/glm-5.3-flash
source_episode_refs: episode:e83f2f47-51b3-492f-900e-925484bb0da5:70:3a75d7d7e4d7b5177eaf
evidence_refs: learning:learn:a3968ccf1722
created_at: 2026-11-28T15:14:00.784171+08:00
updated_at: 2026-11-28T15:14:00.784171+08:00
---
## Trigger
已按约仅启动一次异步审查/门禁子任务并取得启动回执；status(wait_seconds=30) 连续两次以上返回 qualification=pending/review_still_running，回执带 review_budget.remaining_seconds（数百秒），且启动回执 waiting_protocol 明确提供完成唤醒绑定选项

## Discriminator
第一次 pending 回执即已暴露的两个当时已知事实：(1) remaining_seconds≈1200s，是单次等待间隔（30s）的约40倍，说明到终态前每次同参短轮询都是零信息重复；(2) 启动回执 waiting_protocol 明确写着『完成唤醒可绑定 review_terminal；唤醒后仍须 status 核验资格』，即系统本身存在调用数更少的合法等待机制

## Short path
- 启动审查一次，记录 child_id 等标识并完整读取启动回执的 waiting_protocol 字段
- 发第一次 status(wait_seconds=30) 确认 pending，读取 remaining_seconds
- 若剩余预算远大于单次间隔且协议提供终态唤醒：绑定终态唤醒（或一次覆盖剩余预算的有界等待）；需要记账则只记一次，随后停止发同参调用
- 唤醒返回后只发一次显式 status 核验终态 qualification 与资格字段（唤醒事件本身不算核验）
- 按终态分流：PASS 且候选一致才进入下一步；非 PASS 走 fail-closed——只读核实失败性质（如下游报告产物是否存在），如实上报阻塞，不重启不绕过

## Stop conditions
- 拿到任一终态回执（qualification 非 pending），完成一次显式 status 资格核验
- 回执或环境未提供任何终态唤醒/调度机制，且用户或任务书明确规定了固定轮询节奏——此时本方法不适用，按预算计数继续轮询
- pending 回执开始携带变化的有效信息（进度、部分结论），轮询恢复信息增益

## Verification
- 等待阶段同参 status 调用数从 O(剩余预算/间隔) 降为约 2 次（一次确认 pending + 一次终态核验），不再触发重复调用告警
- 终态资格必须由唤醒后的显式 status 回执确认；wake_reason 或计时到点不作为资格证据
- 轮询压缩过程中不丢失 child_id、candidate 哈希等关键标识，账本只记一次

## Counterexamples
- 用户/任务书明文规定固定轮询节奏且系统无唤醒绑定可用时，按约轮询是履约不是浪费，不要强行换机制
- remaining_seconds 与单次等待间隔同量级（不超过两三个间隔）时，直接轮询到底比绑定唤醒更简单
- pending 回执每次内容在变（进度百分比、部分 findings）时轮询本身有信息增益，应继续
- 任务要求父级在每间隔内交错执行其他动作时，长阻塞等待或终态绑定反而会饿死并行工作
