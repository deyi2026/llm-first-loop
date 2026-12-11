---
method_id: mute-buffered-output-collapse-watch-polling-into-terminal-wait-b37e384a8c2c
name: mute-buffered-output-collapse-watch-polling-into-terminal-wait
description: 后台任务的唯一输出通道被管道接进缓冲型阶段（如 2>&1 | tail -12）时，进程退出前任何中途探针结构上只能回 0 行——首次 0 行探针后，轮询已退化为纯计时。此时应把多次 120s 短等待加零信息探针收敛为 1–2 次面向 job_terminal 的长等待：wait 回执已声明等待不耗模型调用、主会话无 child 租约上限，长等待既被允许也更省轮次。系统对同一精确调用的重复提醒（repeat_guard）即视为下发的停止信号：先落账已核事实再改发长等待。终局裁决只依据进程退出后的缓冲输出与 exit 码。
aliases: 后台任务管道缓冲看不到输出就一直等到结束, watch没输出还要一直轮询吗, 重复调用提醒响了先记账再长等, CI检查跑得慢少等几轮的办法, 长任务退出前别反复探针盲等终态
status: candidate
source_model: glm/glm-5.3-flash
source_episode_refs: episode:83179e63-a587-4572-b471-aab9a38ce37e:3210:cd5df353d0128ec36ef4
evidence_refs: learning:learn:206c38e30070
created_at: 2026-12-01T10:11:37.486198+08:00
updated_at: 2026-12-01T10:11:37.486198+08:00
---
## Trigger
watch 类后台任务（如远端 CI checks --watch）长时间 running，stdout 被 | tail -N 管道缓冲；按固定短预算 wait 连续 timeout，中途 job_output 探针返回 0 行输出。

## Discriminator
当时即可判定该通道到进程退出前无增量输出：(1) 命令行含 2>&1 | tail -12，tail 在 EOF 前不产出任何字节；(2) 对 running 进程的首次中途探针已回 0 行。同时回执已给两个放大条件：『等待期间未产生模型调用』（等待近乎零成本）、『主会话无 child 租约上限』（长等待被允许）；同一精确调用第 3 次命中 repeat_guard 是外部停止信号。

## Short path
- 启动 watch 后直接发一次面向 job_terminal 的长等待（数百秒级，如 300–600s），而不是 120s 固定循环
- timeout 且 state=running 时最多再补一次长等待；禁止对 tail 管道化的进程再做中途输出探针
- repeat_guard 命中时把已核事实（job_id、state=running、通道静默）记入 task_state，改发单次长等待，不再原样重发
- job_terminal 醒来后一次性读取缓冲输出，按行逐项裁决 pass/fail/skipping，据此分支（合并或修复）
- 若长等待后仍 no checks reported，改用非 watch 的单发快照查询换一条有增量的通道，而不是继续盲等

## Stop conditions
- 拿到 job_terminal 终态输出且各检查项均有判定——裁决未知量已闭合
- 同一精确轮询/探针调用触发 repeat_guard——停止重发，落账后换长等待
- 为诊断目的做过一次 0 行探针且确认通道静默——不再二次探针

## Verification
- 终局裁决只引用进程退出后的缓冲输出加 exit 码（如 exit=0 且各检查全 pass），不得以中途 0 行探针作判定依据
- 结果存疑时用独立只读快照通道交叉核验一次（如单发 checks 查询或 PR 页状态），不重开 watch

## Counterexamples
- 任务直连 stdout 无 tail/head 管道（如原样输出的 run watch）：中途探针能看到逐检查进度、可在红项出现时提前取消——探针有价值，不适用
- 存在廉价权威快照查询（单发 checks 命令）：按宽间隔快照轮询是合法模式；本方法只禁止探测结构上静默的通道，不禁止一切轮询
- 疑似挂死需要诊断：0 行探针配合 lsof/sysctl 进程检查属于诊断动作，不是冗余轮询
- 任务书显式定义轮询预算（等待参数+次数上限）：按该合同计数执行，不套用本方法
