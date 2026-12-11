---
method_id: classify-wait-latency-owner-cap-approval-probes-then-handoff-df168483f17f
name: classify-wait-latency-owner-cap-approval-probes-then-handoff
description: run 内面对非终态等待对象时，先判别延迟归属方与上界再选等待形态。审批/escalation 一直 pending（回执只说人工未处理、无 ETA、无 job_id）＝外部人拥有延迟且上界未知，本轮内最多 2~3 次短探测并把 pending 事实落账；超预算立即转回执自带的第二分支——向用户说明后改期：投递 need=block 上报＋写续跑状态（未决=该 request_id），不继续 escalation_wait 循环。后台 job（有 job_id、running、预期时长已知）＝wait 到终态是正确消耗。一次性 grant 消费前对表命令预期时长 vs 前台工具超时，超时类命令首次消费即后台模式，避免单次 grant 被 kill 后被迫再走一轮人工审批。本集 51 次重复调用中约 40 次烧在同一个 pending 审批上，正确分支回执里本来就写着。
aliases: 授权一直没人批怎么办, 等人工批准要不要一直卡在等待, 等待对象是人还是机器, 长命令先定后台模式再花授权, 没批的授权怎么上报成阻断, 别把审批当机器进度轮询
status: candidate
source_model: glm/glm-5.3-flash
source_episode_refs: episode:90c63e89-f509-4036-b59a-5073aa5eb5e5:3460:a2b3f2238c56a665f8b7
evidence_refs: learning:learn:553da2c3e471
created_at: 2026-11-27T01:08:14.410488+08:00
updated_at: 2026-11-27T01:08:14.410488+08:00
---
## Trigger
run 内出现需要决策等待形态的非终态对象：escalation/审批 request 持续 pending、一次性 host-grant 即将消费、或后台 job 等待中。

## Discriminator
回执字段即可机械二分：'人工未处理'且无 ETA/job_id＝人工审批队列（延迟归人、上界未知）；job_id+state=running+已知预期时长＝机器执行（延迟归机器、上界已知）；repeat_guard 第 3 次点名同一精确调用＝强制先落账再停的机械信号；已知命令时长超过前台工具超时＝grant 消费模式必须在花费前定死为后台。

## Short path
- 拿到非终态回执先看有无 job_id/ETA/预期时长，二分为人工审批 vs 机器 job。
- 人工审批：2~3 次短探测覆盖即时批准情形，同时把 request_id、pending 计数写入 task_state 账本；repeat_guard 点名时必须先落账。
- 超小额预算仍 pending：停止 escalation_wait 循环，走回执给出的'向用户说明后改期'分支——投递 need=block help_request＋写续跑状态，收束报告如实声明阻断与部分交付。
- 机器 job：wait(job_id) 至 job_terminal 是正确消耗；拿到 exit 码后核验落盘效果（HEAD 前进、树干净）再前进。
- grant 消费前：对表命令预期时长（账本/旧回执）与前台工具超时；长命令首次消费即 run_in_background=true——执行模式不影响 grant 绑定的命令文本/cwd。

## Stop conditions
- 审批批准回执到手：立即按绑定命令原样消费一次，不复用、不重发。
- 审批 pending 超预算（2~3 次探测或数分钟无变化）：转阻塞上报＋续跑状态，结束本 run 的等待。
- job 到 job_terminal/拿到 exit 码：停止等待，进入效果核验。
- grant 已被超时消费且目标效果未发生：禁止重试同 grant，重新申请并把教训落账。

## Verification
- task_state 账本含 request_id、pending 计数、上报 id：批准后可零上下文续办。
- grant 消费回执命令与申请逐字一致且单次；效果有独立回执（git log 新 HEAD＋树干净）。
- 收尾报告区分有回执的已落定项与无回执的阻断项，替身/未完成项不伪称完成。

## Counterexamples
- 后台 job 已有 job_id、running、预期 20~30 分钟：等待本身就是正确动作，转上报反而错（本集 job 经 8 次 120s wait 后 exit0、commit 落定即正例）。
- 审批回执显示秒级处理中或已给出 ETA：继续短探测合理，不转改期。
- 用户明确在场指示同步等待授权：按用户指令等待，不自行判阻断收束。
- 命令预期时长明显短于前台超时（如 git status/log）：前台直跑即可，无需后台化。
