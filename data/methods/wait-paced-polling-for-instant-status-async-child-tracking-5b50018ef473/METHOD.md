---
method_id: wait-paced-polling-for-instant-status-async-child-tracking-5b50018ef473
name: wait-paced-polling-for-instant-status-async-child-tracking
description: 跟踪未给定轮询预算的异步子代理/后台作业到真实终态时，若状态查询工具即时返回、非终态回执明确提示『尚未结算；稍后再次查询』，则立即原样重发同一查询是零信息动作：结算只依赖墙钟时间流逝，重复查询不推进任何未知量。正确节奏是每次非终态回执后插入文档化的 wait 原语，时长随预估工作时长放大（60→120s），wait 返回后再查一次，直至回执 terminal。不要用 steer 等消耗 child 轮次的通道催促终态。终态后立即按裁决走契约下一步（PASS⇒只申请一次审批并报告单号；REVISE⇒回传 findings），全部 ID 取自真实回执后停。
aliases: 子代理还在跑别连着查, 轮询后台任务要插入等待, child running 别重复查询, 独审进度跟踪节奏, 状态查询空转
status: candidate
source_model: minimax/DeepSeek-Flash
source_episode_refs: episode:ee36137f-821a-4f95-ade3-ac4afedc7845:28:2746b6e00e08e856f878
evidence_refs: learning:learn:a12bfd4e4c17
created_at: 2026-12-21T07:47:31.231564+08:00
updated_at: 2026-12-21T07:47:31.231564+08:00
---
## Trigger
需要把一个异步子代理/后台作业跟踪到真实终态：状态查询工具即时返回、不带等待参数，任务书未定义轮询预算；回执显示 child_state=running/未结算。

## Discriminator
当时已可见的两条事实：①非终态回执明文写着『尚未结算；可继续父级工作……或稍后再次查询』；②本会话更早的回执已给出 wait(seconds=…) 等待原语的用法。两者共同表明结算只依赖墙钟时间流逝，立即重发同一查询不可能产生新信息。

## Short path
- 首次状态查询，记录 child_id 与当前状态
- 回执非终态 ⇒ 不重发查询，直接调用文档化的 wait 原语（60~120s）
- wait 返回后再查询一次；仍非终态则放大 wait 时长再循环
- 回执 terminal ⇒ 停止轮询，解析 verdict/findings
- 按裁决走契约下一步（PASS⇒一次审批申请并报告单号；REVISE⇒回传 findings），报告全部真实 ID 后停

## Stop conditions
- child_state 进入终态（completed/failed 等）并带可解析 verdict/findings
- 达到任务书明确上限或用户要求中止
- 查询/等待返回错误或身份失效，转对应失败处理路径

## Verification
- 报告中的 child_id、verdict、审批单号均逐字取自真实回执，非推断
- 轮询序列中不存在相邻两次相同的即时状态查询（相邻查询之间必有 wait）
- 未使用 steer 等消耗 child 轮次的通道催促终态

## Counterexamples
- 轮询工具本身是阻塞等待型（如带 wait 参数的 subagent_result）且任务书给了等待参数＋次数上限 ⇒ 走预算计数纪律，不套本卡
- 回执显示 child 应已结算但状态读取滞后或身份失效报错 ⇒ 立即重查或走恢复路径，不空等
- 预期秒级完成的轻量 child ⇒ 一次立即重查可接受，先等待反而拖长
- 查询本身推进状态（如 steer 消息推进 rounds）⇒ 那是动作不是轮询，按其自身契约处理
