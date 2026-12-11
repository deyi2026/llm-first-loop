---
method_id: status-first-async-wait-before-gated-call-reissue-dc0fbe81c7c0
name: status-first-async-wait-before-gated-call-reissue
description: 异步依赖（独立审查子代理、长CI/后台job）是下游受管门禁调用的前置时，等待与重试节奏必须由依赖自身状态驱动：启动回执给了 waiting_protocol 就照办——先 status 查询；若用普通 wait，每次返回立即读回最新状态/输出，不连续裸等墙钟，wake_reason=elapsed 仅是计时到点；门禁被拒且 reason 点名上游依赖尚未终态时，不要睡固定时长后原样重发门禁调用，改查依赖状态或绑定其终态唤醒，repeat_guard 触发即切换为读回显；仅在观测到依赖终态 PASS 后重发门禁一次并核对回执绑定字段。
aliases: 审查没跑完就被拒该等多久再重发, 轮询审查别干睡先查状态, elapsed唤醒后先读最新回显, 按回执里的等待协议轮询, 门禁前置未终态的重试时机
status: candidate
source_model: glm/glm-5.3-flash
source_episode_refs: episode:83179e63-a587-4572-b471-aab9a38ce37e:2063:8de86258ca7e326ec85e
evidence_refs: learning:learn:59dc32b1bc4a
created_at: 2026-11-30T01:25:36.445853+08:00
updated_at: 2026-11-30T01:25:36.445853+08:00
---
## Trigger
① 异步审查/长任务的启动回执含显式 waiting_protocol 或预算估计，需在主会话等待其终态；② 下游受管门禁调用被拒，拒绝 reason 属自描述的'上游未终态'类（点名哪个依赖还在运行/未到独立终态），而非字段缺失或权限类永久失配。

## Discriminator
当时在手即可用的观察事实：回执中的 waiting_protocol 原文（先查询状态、普通 wait 返回后立即读最新结果、elapsed 只表示计时到点）；拒绝 reason 的语义已直接指明未满足的前置是'上游依赖未到终态'——即等待对象是那个依赖，而不是门禁调用本身；同一精确调用第3次重复时 repeat_guard 的提示本身就是'盲等无新信息'的信号。

## Short path
- 发起依赖后先解析回执的 waiting_protocol/预算估计，确定轮询通道与节奏：status 查询优先，终态绑定唤醒优于裸 wait
- 每次唤醒先读依赖最新状态/输出（status 查询或 job 回显）；elapsed 一律视为'仅计时到点'，不当作进展或资格信号
- 门禁调用被拒且 reason 指向上游未终态时，停止按固定间隔原样重发该调用；改为查依赖状态或等其终态，repeat_guard 触发即强制读回显
- 观测到依赖终态 PASS（或门禁成功受理）后，立即重发门禁一次，逐字核对 request_id/有效期/资源绑定
- 回执进入待人工审批即通报审批 ID 与截止窗口并挂起，停止轮询

## Stop conditions
- 依赖 status 返回终态 PASS 或门禁受理成功 → 推进下游，结束等待环
- 门禁回执为待人工审批 → 通报审批 ID 与截止时间后挂起等批准，不继续轮询
- 审查冻结窗口过期 → 按合同重做审查，不重试已失效的门禁调用
- 拒绝 reason 属永久性失配（通道不属/缺字段）→ 不进入等待重试，转合同差分/补救分类

## Verification
- 每次 elapsed 唤醒后、任何门禁重发前，存在一次依赖状态读回；同一门禁调用的重发次数 ≤ 观测到的依赖终态转变次数 + 1
- 门禁受理回执的绑定字段（request_id、有效期、child/资源绑定）逐字核对后才向人工通报或推进下游

## Counterexamples
- 任务合同要求'交付 job_id 即转交、不在主会话长轮询'的长后台任务 → 用先回执后转交模式，不套本方法
- 依赖无 status 通道也无终态绑定唤醒可用 → 只能有界墙钟轮询并递增间隔，但仍须避免同形调用刷屏
- 拒绝 reason 是永久失配（如通道不属该 child、缺绑定字段）→ 换通道/补字段，不是等待节奏问题，等待不会消除它
- 并行双门中一道已返回终局负判 → 按合同 HOLD 结束整个等待环，不再轮询另一道
