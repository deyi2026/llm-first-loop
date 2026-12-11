---
method_id: size-bounded-waits-from-exposed-remaining-budget-610fbcb50bbc
name: size-bounded-waits-from-exposed-remaining-budget
description: 异步审查/子代理/后台作业处于 pending 且其非终态回执自带权威计时预算（estimated_seconds/remaining_seconds/deadline_seconds）时，把下一跳等待尺寸定为该预算的大比例，而不是固定小步长反复确认'仍在运行'。支持终态唤醒绑定（job_terminal/review_terminal）时，大步长不会漏检早失败——terminal 一到即打断等待。首个 pending 回执即读预算：wait≈min(estimated−已耗时, remaining−余量, 工具上限)；返回仍 pending 则按新 remaining 重算；长等待前先把已核事实+在途句柄落 task_state 作为审计锚点。
aliases: 轮询间隔怎么定, 异步审查要等多久再查, 每次只等两分钟太碎, 回执里的剩余时间怎么利用, 长任务反复查询浪费时间
status: candidate
source_model: glm/glm-5.3-flash
source_episode_refs: episode:a01b2fac-e88d-4664-9a09-bf7e0c1c9ee1:3044:48ece5c69867f12471fa
evidence_refs: learning:learn:1389f603d94d
created_at: 2026-12-03T20:25:39.245933+08:00
updated_at: 2026-12-03T20:25:39.245933+08:00
---
## Trigger
非终态回执（pending / review_still_running / running）本身暴露权威计时预算（如 review_budget.estimated_seconds、remaining_seconds、deadline_seconds），且等待可绑定终态唤醒（job_terminal / review_terminal）。

## Discriminator
pending 回执中的计时预算字段本身就是'还需等多久'的权威答案：首个回执即给出 remaining≈1739s、预估≈1034s、deadline=1800s，足以一次性定出接近预估时长的大步长有界等待；而固定 110–120s 步长每次只是把'仍在运行'这一个可能重新确认一遍，不缩小任何未知量，直到 repeat_guard 报同一精确调用已第 3 次仍未调整策略。

## Short path
- 读到首个 pending 回执：先提取 remaining/estimated/deadline，不立即重发小步长等待；
- 把已核事实+在途 child/job 句柄+下一步写入 task_state（长等待前的落账锚点）；
- 一次 wait 取 min(estimated−已耗, remaining−余量, 工具上限)，本集≈900s；
- 返回后只查一次 status：终态→停止轮询进入下游分类；仍 pending→用新 remaining 重算下一跳等待；
- 拿到终态资格/exit 码后立即转入裁决与汇报，不再补任何轮询。

## Stop conditions
- status/wait 返回终态（qualification=PASS/REVISE 或 job_terminal+exit 码）→ 停止轮询；
- remaining_seconds≈0 或唤醒显示 deadline 到点 → 转入超时/HOLD 处理流程；
- 等待期间出现与'仍在运行'相异的信号（失败类别、漂移告警、权限拒绝）→ 中断等待转入分类。

## Verification
- 轮询调用总数≈ceil(estimated/wait_size)+2（首末 status 各一），显著低于固定步长方案；本集 3 status+2 wait+2 次 repeat_guard 可压到 2 wait+3 status 且零 repeat_guard；
- 每次 wait ≤ min(remaining, deadline, 工具上限)，且发起前已有 task_state 落账；
- 终态到手后不再出现任何同精确调用的重复执行。

## Counterexamples
- 回执不含任何计时预算（无 remaining/estimated）→ 无从定尺寸，按等待协议建议的小步长（如 wait_seconds=30）轮询，本方法不适用；
- 任务书/等待协议显式规定固定 wait_seconds 与次数上限（合规或审计硬约束）→ 从显式合同执行，预算数字不覆盖固定值；
- 无终态唤醒绑定、且必须每次返回读中间产物（流式日志、早期失败需尽快发现）→ 长单次等待会延迟失败检测，保持较短步长；
- 同类作业历史上经常远早于预估失败且无 terminal wake → 首跳取中等步长，每次返回必读输出后再定下一跳。
