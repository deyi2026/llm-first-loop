---
method_id: receipt-then-defer-for-long-background-jobs-not-chained-short-waits-36e42a0c13ef
name: receipt-then-defer-for-long-background-jobs-not-chained-short-waits
description: 后台长任务（启动时已知预期运行时长远大于单次观察窗口，如 20-40 分钟 vs 120s）启动成功后，若任务契约是『交付 job_id+回执、不在主会话长轮询』，不要串联多次同形短 wait：每次 elapsed 返回零新信息，机械上注定重复十余次。正确动作是立即交付回执并记账，把终态领取锚定 job_id 挂到延迟机制（wakeup/下一轮按需 job_output）；仅当宿主强制会话内同步终态且无延迟机制时，才用单次最长允许窗口等待。『本 run 已第 N 次精确执行』类守卫回执是对同形调用的一票否决：记录账本≠可以继续重发。
aliases: 起了个长任务怎么等才不浪费轮次, 两分钟一醒轮到天亮, 同一条命令发了十几遍该停了, 交完单子就撤结果回头再取, 预计半小时的活儿别两分钟戳一下
status: candidate
source_model: glm/glm-5.3-flash
source_episode_refs: episode:60178c68-fce2-4139-ab20-8de4cd35fa3c:9625:e56caad2c33786297e7b
evidence_refs: learning:learn:45bb0580ddc4
created_at: 2026-11-29T23:39:24.990030+08:00
updated_at: 2026-11-29T23:39:24.990030+08:00
---
## Trigger
已按逐字契约一次性启动后台长任务并拿到 job_id+running 回执，唯一剩余未知量是终态/退出码；已知预期运行时长（如 20-40 分钟）远大于单次 wait 窗口（如 120s），且任务书要求返回回执、不在主会话长轮询。

## Discriminator
启动时点同时可观察：①任务书明文『返回 job_id 及启动/拒绝回执，不要在主层长轮询』；②自述预期时长≫wait 窗口，链式等待机械上必然产生 ≥10 次同形调用；③每次 wait 仅返回 wake_reason=elapsed、零新信息，随后系统守卫点名该精确调用已第 3 次执行、勿继续重复探索。任一成立即应停止链式等待，改为交付+延迟领取。

## Short path
- 按逐字契约启动后台任务，解决唯一未知量『闸是否放行、job 是否真实启动』，取 job_id 与回执
- 立即向用户交付 job_id+启动回执并登记已核事实（契约终点是回执交付，不是等待）
- 终态领取锚定 job_id 挂到延迟机制（wakeup/下一轮按需 job_output），不在主会话串联短 wait
- 若宿主强制会话内终态确认且无延迟机制，用单次最长允许窗口等待，而非多次 120s 串联
- 终态到达后取退出码+结论行原文，报告即停

## Stop conditions
- job_id 与启动/拒绝回执已交付，等待移交延迟机制
- 拿到 exit code 与结论行（或 Host 拒绝时原样原因），报告后停止，不追加动作
- 守卫回执点名同形调用重复后，该调用零次再发

## Verification
- 报告中的 job_id 与启动回执逐字一致，命令无 cd/重定向/管道/env 包装
- wait 类同形调用次数≤1（守卫触发后为 0），主会话 rounds 不随任务时长线性膨胀
- 终态结论引用真实 job_output 的退出码与结论行原文，而非推断

## Counterexamples
- 每次等待返回携带增量信息（阶段推进/部分输出/租约变化）时，重复等待有信息增益，不应改为延迟领取
- 预期运行时长未知或小于单次窗口：单次 wait 直接拿终态即可，无需延迟机制
- 任务契约要求会话内同步拿到终态且宿主无任何 wakeup/让出机制：链式等待是唯一选项，此时应改用单次最长允许窗口而非 120s 多连发
