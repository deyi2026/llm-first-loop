---
method_id: bind-review-terminal-wakeup-once-instead-of-pre-terminal-status-repolls-c4c5cbb17458
name: bind-review-terminal-wakeup-once-instead-of-pre-terminal-status-repolls
description: 异步审查/门禁子代理受理后，start 回执已含机器可读的预计时长（review_budget.estimated_seconds/deadline），status 回执又给出 remaining_seconds；当 reason 仍为 review_still_running 且 remaining 远大于单次轮询间隔时，『终态还很远』这一事实已被权威回执核实，同参重查不缩小任何未知量。此时应按 waiting_protocol 一次性绑定 review_terminal 完成唤醒（predicate_ref=child_id），把已核事实与续跑步骤写入 task_state 后挂起；唤醒后再用 status 活体核验资格与 candidate_sha256。绑定成功后又回退继续轮询，是该方向最需防的复发模式。
aliases: 审查还要跑很久别反复查状态, 空转轮询改成挂起等完成唤醒, 预计时间没到就别重查审查, 剩余秒数还很多先挂起别刷状态, 异步子代理没跑完先绑终态事件
status: candidate
source_model: glm/glm-5.3-flash
source_episode_refs: episode:a66efebb-cdbc-41c6-8f52-6fc07254a74a:64:446bb0cd094ba5f9b8e9
evidence_refs: learning:learn:404428b404cd
created_at: 2026-12-18T07:59:46.552321+08:00
updated_at: 2026-12-18T07:59:46.552321+08:00
---
## Trigger
已受理的异步审查/门禁 child 状态仍 pending（reason=review_still_running），且 start/status 回执已暴露 estimated_seconds 与 remaining_seconds，remaining 远大于单次轮询间隔，同时 waiting_protocol 已声明可绑定完成唤醒。

## Discriminator
第 2 次 status 前，start 回执的 estimated≈920s 与首次 status 回执的 remaining≈1767s 已同时可见：二者共同给出『近期内不可能终态』的机械下界，且协议文本已明示 review_terminal 唤醒绑定可用。据此同参轮询 pending 无信息量，挂起才是缩小未知量的动作。

## Short path
- start 后按协议做首次 status：确认 child 真实运行，读取 estimated/deadline/remaining
- remaining ≫ 轮询间隔且无终态信号 ⇒ 判定立即重查无信息量
- 绑定一次完成唤醒（event_predicate=review_terminal, predicate_ref=child_id）；参数被拒时按回执自述缺字段一次补齐重发
- 把已核事实（child_id、candidate sha、estimated/remaining、续跑步骤）一次写入 task_state
- 挂起；唤醒后 review_admission(action=status, child_id) 活体核验 qualification 与候选身份，回执工具原始结论后停止

## Stop conditions
- 唤醒绑定回执确认（sched id + predicate_ref=child_id）→ 挂起，不再轮询
- status 回执出现非 pending 终态 → 直接核验并回执
- remaining_seconds 已接近估计完成时刻仍 pending → 恢复按协议的有界轮询（wait_seconds）

## Verification
- 唤醒后必须用 review_admission(action=status, child_id=...) 核验真实 qualification 与 candidate_sha256；wake_reason=elapsed 只表示计时到点，不当作终态
- 最终回执引用的候选 sha 必须与 start 回执及唤醒后 status 活体回执一致

## Counterexamples
- remaining_seconds 接近 0 或已超过 estimated 完成时刻：child 可能刚完成，有界轮询本身就是信息动作，不应挂起
- 平台未提供 review_terminal 之类终态唤醒绑定：只能按 waiting_protocol 有界轮询，本方法不适用
- status 回执开始携带新信息（attempts 递增、reviewer 切换、error 态、部分结果）：每次回执都有新事实，继续读取不是重复
- 任务书合同明确要求挂起前固定次数/固定间隔轮询：合同条款优先于本方法
