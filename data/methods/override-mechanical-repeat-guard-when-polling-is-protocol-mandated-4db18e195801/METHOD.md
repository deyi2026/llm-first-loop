---
method_id: override-mechanical-repeat-guard-when-polling-is-protocol-mandated-4db18e195801
name: override-mechanical-repeat-guard-when-polling-is-protocol-mandated
description: 机械防重告警只看见“同一调用重复成功 N 次”，看不见 start 回执里的 waiting_protocol 和任务级禁令。当被点名的重复是回执协议明文规定的、通往必需终态的唯一路径，且告警建议改写的记账 store 被任务明文禁用时，正确动作不是服从告警去记账或停手，而是在可见回复中内联一句裁决依据（协议文本＋禁令）后，原样继续有界轮询直到取得终态。终态到达后停止轮询；预算耗尽改绑唤醒；无协议授权的重复探索仍归告警管辖，不得借本方法洗白。
aliases: 防重告警说重复还能继续轮询吗, 等异步审查终态时被提示别重复, 轮询和防重提示冲突听谁的, pending 要不要继续查, guard 让记账但账本被禁了
status: candidate
source_model: glm/glm-5.3-flash
source_episode_refs: episode:2588653e-b1f6-434b-b759-7a179d213ee4:100:e68b6833fc76de8317a1
evidence_refs: learning:learn:a12ef9f85977
created_at: 2026-12-01T19:08:24.744189+08:00
updated_at: 2026-12-01T19:08:24.744189+08:00
---
## Trigger
异步闸/子任务的 status 类轮询被机械防重告警点名重复，而该轮询的 start 回执自带 waiting_protocol 明文规定“pending 才继续查询或等待”，且告警建议的记账 store 被任务明文禁用。

## Discriminator
两个当时已可见的事实：①start 回执的协议文本是否把这条重复定义为到达必需终态的授权路径（如“pending 才继续查询”）；②guard 建议的替代动作（写入某账本）是否已被任务指令明文禁止。两者均来自回执与指令本身，不依赖事后结果，满足 knowledge-at-time。

## Short path
- 重读 start 回执的 waiting_protocol 文本；未知量：这条重复是协议授权路径还是无信息重复
- 核对任务对 guard 建议替代动作的约束；未知量：记账是否为可用动作
- 若协议明文 pending→继续 且 store 被禁：在可见回复写一句裁决依据，然后原样重发同一有界轮询（参数零漂移）
- 重复上一步直到取得终态回执；终态到达后停止轮询，进入下一个授权动作

## Stop conditions
- 取得终态回执（qualification 不再是 pending），立即停止轮询
- review_budget 的 remaining_seconds 或次数耗尽仍 pending：改绑 wake/终态通知，不再原样重发
- start 回执中不存在 waiting_protocol 文本（重复无任何协议授权）：按告警处理，先重估该重复的目的再决定

## Verification
- 最终确实取得终态（如 PASS/REVISE），没有在 pending 中途弃 poll 或重启闸
- 全程未调用被禁 store，轮询参数与首次调用完全一致（wait_seconds 仍守上限）
- 终态之后不再出现同参 status 调用——override 理由不延伸到终态之后

## Counterexamples
- 结果已完整返回后的同参宽搜索/同查询重发：无终态义务也无协议授权，guard 是对的，应停止并记账
- 预算耗尽仍 pending 时继续原样轮询：协议路径已到头，应改绑唤醒/终态通知而非无限重发
- guard 建议的账本未被任务禁用：可顺手记一次账，但记账不能替代继续轮询到终态
- 没有任何回执协议支持这条重复（如纯粹想再确认一遍已核事实）：先重估目的，缺明确未知量即停
