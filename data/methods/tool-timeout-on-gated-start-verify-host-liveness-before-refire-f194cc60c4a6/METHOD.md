---
method_id: tool-timeout-on-gated-start-verify-host-liveness-before-refire-f194cc60c4a6
name: tool-timeout-on-gated-start-verify-host-liveness-before-refire
description: 长跑闸门动作（正式准入/审查/重验证/长 job）的 start 型调用返回『工具超过N秒未完成』超时，是传输层信号而非执行裁决：操作自身预算（如 review 1800s）远超工具包装时限，Host 侧可能已受理在跑。立即重发 start 会违反一次性/去重合同，产生第二个准入/job。顺序：1) 先钉住手，不重发；2) 在权威执行登记面做一次只读活性探测——优先该动作的正式 status 查询（qualification=pending/review_still_running=在跑），会话级子进程用 child/subagent 拓扑（active child+run_started=1=已受理）；3) 在跑→改用同一 status/wait 通道等到终态回执（PASS/FAIL），全程零二次启动；4) 仅当权威通道都显示无 child 且无 pending，才允许重发一次。异类登记面（job 历史）found:false 不构成未启动证据。
aliases: 准入超时没回执是跑没跑, 超时的闸门调用别急着重发, 工具层超时不等于失败, 超时后先查在跑状态防止重复提交, 审查超60秒无回执怎么跟进, start 超时后的活性探测
status: candidate
source_model: minimax/MiniMax-M4
source_episode_refs: episode:edb5895a-15dd-4903-bba6-4b9850b0ccd5:6842:765f53b2519371334797
evidence_refs: learning:learn:e4fee639ca07
created_at: 2026-12-06T21:05:40.943448+08:00
updated_at: 2026-12-06T21:05:40.943448+08:00
---
## Trigger
对长跑闸门动作（正式准入/全量验证/长 job）的 start 型调用只返回『工具超过N秒未完成』的超时回执，未拿到终态成败回执；且任务合同通常限定该动作仅此一次、不得重复发起。

## Discriminator
超时来源是工具包装时限而非执行裁决：操作自身预算（review 预算 1800s）大于包装层 60s，未返回≠未启动。权威活性事实=Host 侧执行状态：status 回执 qualification=pending / reason=review_still_running，或会话 child 拓扑显示 active child 且 run_started=1、run_settled=0；不同 record class 的登记面（如 job 历史）返回 found:false 不是未启动的负证据。

## Short path
- 超时后先给回执定性：工具层超时≠执行失败；冻结手，禁止重发 start
- 做恰好一次只读活性探测：优先该动作的正式 status 查询；status 入口不明时查会话 child/subagent 拓扑（active child+run_started=1）
- 探测命中『在跑』→切换到同一 status/wait 通道，按预算等待直至终态回执（PASS/FAIL），期间不发起任何第二次 start
- 仅当权威通道均无活跃 child 且无 pending qualification，才允许重发一次，之后仍按一次性合同管理
- 拿到终态回执后保留 child_id/job_id/qualification 证据，再执行后续动作（如绑定复核、启动下游唯一 job）

## Stop conditions
- 正式 status 返回终态回执（qualification=PASS/FAIL 或等价）：停止探测，按裁决进入后续
- 权威通道一致确认未启动（无活跃 child 且无 pending）：允许重发恰好一次
- 禁止：活性已命中后继续换事件流/审计目录/义务清单做重复探索——它们不改变『已受理在跑』这一裁决

## Verification
- status 回执应含 qualification+reviewer/child/budget；child_id 与拓扑回执交叉核对为同一 child
- 全 run 恰好一次受理：动作轨迹/事件流中 start 类调用零重复
- 终态无论 PASS/FAIL，child_id/job_id 与真实 exit/qualification 均入证据留痕

## Counterexamples
- 超时回执本身是显式失败裁决（被拒绝/参数错误/命名错误码）：按 reason 合同处理，无需活性探测
- 通常在包装时限内完成、或幂等可重发的只读短操作：超时即真实失败/挂起，直接按重试策略处理，不套本方法
- 异类登记面本就不含目标 record class：其 found:false 不可当负证据；但若权威终态回执已在手，也不必再探测
