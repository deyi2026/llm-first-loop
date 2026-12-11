---
method_id: receipt-time-budget-gates-repoll-ledger-verified-facts-once-18cf35e382bb
name: receipt-time-budget-gates-repoll-ledger-verified-facts-once
description: 异步审查/门禁资格查询返回非终态且回执自带机器可读时间预算（remaining_seconds/deadline）时，回执字段本身就是下一动作的确定性派发器：预算未耗尽前不重发同一查询，用分段 wait 或排程推进到预算窗口附近再复查；收到重复调用守卫（同一精确调用已多次成功）提示时，先把已核事实连同回执引用一次性写入 task_state 账本，后续需求引用账本而非重复调用。需区分两类查询：终态资格类事实（PASS+内容 sha）核一次即入账；运行中任务的输出进度查看是合法监控，不受此限。
aliases: 审查还在跑别急着再查资格, pending回执里的剩余秒数怎么用, 重复调用守卫响了之后怎么办, 查过的事实记账别再核一遍, 异步审查等预算到点再复查
status: candidate
source_model: deepseek/deepseek-v4-flash
source_episode_refs: episode:6aad9d83-5beb-41e2-873f-e148e7a1ef6b:3532:f018a6c1adafa1911126
evidence_refs: learning:learn:886f8b207adf
created_at: 2026-12-02T13:04:22.385908+08:00
updated_at: 2026-12-02T13:04:22.385908+08:00
---
## Trigger
需要确认异步审查/子代理/门禁的资格或终态；查询回执为 pending/review_still_running 等非终态且含 review_budget.remaining_seconds、deadline 或重复调用守卫计数字段；或同一只读核验调用已收到『本 run 已第 N 次成功执行』的守卫提示。

## Discriminator
回执里可机械解析的剩余时间预算与守卫计数：remaining_seconds>0 意味着预算耗尽前重发同一查询必然返回相同 pending；守卫已计同一调用≥2 次成功意味着该事实已可核。两者在当时回执中均已可见，足以把『再查一次/继续探索』缩成『等待到点』或『入账引用』两个确定性选项。

## Short path
- 首查一次资格/状态；未知量=审查是否完成、还要多久，从回执读出 pending+remaining_seconds
- 预算未耗尽→用分段 wait 或 job_terminal/定时排程推进到预算窗口附近，期间不重发同一查询
- 预算到点后复查一次；拿到终态（PASS+candidate 内容 sha）立即把已核事实+回执引用一次性写入账本
- 继续主线：冻结身份复核一次→按受管入口唯一一次启动正式执行→排程终态唤醒
- 后续凡涉及已核事实，引用账本条目或原始回执，不再重发核验调用

## Stop conditions
- 该事实的账本条目（含回执引用）已存在→不再重发核验
- remaining_seconds 未耗尽且无新信息需求→不发同一查询，转 wait/排程
- 终态资格事实（PASS+sha 绑定）已入账→该核验分支关闭，只待时变条件触发重查

## Verification
- 每类精确调用在本 run 的成功次数收敛到必要最小值，重复调用守卫不再被触发
- 账本条目含可审计回执引用；最终报告中的每个已核事实都能指回账本或原始回执

## Counterexamples
- 回执只有 pending 而无机器可读 deadline/剩余秒数→等待间隔需自行估计，不能机械套预算字段逻辑
- 时变性事实（资格绑定冻结树、签发后改动即失效）在排程唤醒后必须重查现状，不能引用账本旧值充当当前态
- 查看运行中任务的输出/阶段进度（如 job_output 看测试进行到第几阶段）是合法监控，不属于本方法要止住的重复核验
- 参数不同的相邻调用（查资格后查冻结 sha）主题相近但不构成重复，不适用本方法的止查规则
