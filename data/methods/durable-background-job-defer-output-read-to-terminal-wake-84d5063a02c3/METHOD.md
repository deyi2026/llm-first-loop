---
method_id: durable-background-job-defer-output-read-to-terminal-wake-84d5063a02c3
name: durable-background-job-defer-output-read-to-terminal-wake
description: 等待 durable 后台长作业（如完整 CI gate）终态时，每次 timeout 唤醒回执（state=running、exit=None）是零信息事件，而回执里的 state_durable=true 已机械证明终态码与完整输出会被持久保存。因此不该中途全量翻作业日志：千行级重印只换取个位数新增行。按回执建议的等待片继续阻塞，间隙只做与该作业真正独立的并行工作（如另一门禁的子代理）和一次账本落记；直到 wake_reason=job_terminal 才一次性读输出，用结论行与 exit 码互证后关闭该未知量。中途读输出仅剩两类正当理由：怀疑挂死、需要早期熔断。
aliases: 后台任务跑到一半要不要看日志, 长时间CI门禁等待策略, 定时唤醒没新信息还查吗, 避免千行日志重复打印, durable作业日志等跑完再读
status: candidate
source_model: deepseek/deepseek-v4-flash
source_episode_refs: episode:6aad9d83-5beb-41e2-873f-e148e7a1ef6b:4223:0c75f5cc563737b107d4
evidence_refs: learning:learn:3f1b8533e288
created_at: 2026-12-02T20:23:01.095137+08:00
updated_at: 2026-12-02T20:23:01.095137+08:00
---
## Trigger
阻塞等待一个 durable 后台 shell 作业的终态；wait 回执持续返回 wake_reason=timeout、state=running、exit=None，存在中途查看作业部分输出的惯例或冲动。

## Discriminator
每条 wait 回执都显式给出 state_durable=true（含 local_handle/durable 标志）：终态与完整输出确定会持久保留，任何中途输出读取都可无损推迟到 job_terminal 唤醒后一次完成；timeout 唤醒本身不携带任何可更新假设的事实。

## Short path
- 启动作业后按回执建议的等待片长做阻塞 wait；把 timeout 唤醒记为零信息事件，不据其重新推导状态
- 等待间隙只安排与该作业无依赖的并行工作（如另一条门禁的子代理审查），并按 repeat_guard 提示把已核事实一次性写入 task_state
- 仅当 wake_reason=job_terminal（exit 非 None）才调用一次输出查询，读完整输出
- 从该唯一输出解析结论行并与 exit 码互证，一致即关闭该作业未知量

## Stop conditions
- wait 回执 wake_reason=job_terminal 且 exit 非 None——此时才允许读输出
- 终态输出结论行与 exit 码互证一致，作业事实已关闭，不再回看

## Verification
- 结论行语义与 exit 码同向（如 exit=0 配 ✅ 全链路通过；若 exit=0 配红字结论则视为可疑，需复检而非直接采信）
- 复盘 run 时核对：最近一条回执仍为 exit=None 期间未发出输出查询，除非已走入挂死/熔断分支

## Counterexamples
- 无 durable 保障的作业（state_durable=false 或一次性流式输出）：不边跑边收就永久丢失，必须中途分段收割
- 疑似挂死：相邻多个等待片之间输出行数零增长或阶段计数不前进——中途读输出转为挂死诊断手段
- 需要早期熔断：作业早期阶段失败即应取消以省掉尾部长尾时间时，中途输出是熔断依据
- 任务合同要求盯关键中间里程碑（某阶段必须确认后才准继续）——里程碑检查是外部约束，不受此法限制
