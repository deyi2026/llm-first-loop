---
method_id: worker-restart-window-journal-only-status-channel-025e521a372a
name: worker-restart-window-journal-only-status-channel
description: 受管统一发布/重启的 detached worker 接管后，四服务在 worker 拥有的切换窗内被独占变更：派发回执声明的流水线（publish→服务重启→verify→通知）与 --release-id 账本轮询（status/generation/last_error）就是唯一权威状态通道。窗内用 60s 超时工具探测服务必然撞超时，重发同型探测只烧时间：窗内第一次探测/命令超时就应停手，改读账本并把已知阶段写入 task_state 检查点；若账本或 worker 语义显示重启被挂起到 requester 退出之后，立即收口 Run 让 worker 自动接手，下 Run 用其终态回执验收。
aliases: 部署切换期间探测超时正常吗, 统一发布要盯到什么时候, 发布worker进度去哪查, 切服务时该不该探活, 重启等会话退出还要不要等
status: candidate
source_model: glm/glm-5.3-flash
source_episode_refs: episode:60178c68-fce2-4139-ab20-8de4cd35fa3c:6520:e28a3eab04681fb5d5e6
evidence_refs: learning:learn:c18533c77aff
created_at: 2026-11-27T15:17:17.550009+08:00
updated_at: 2026-11-27T15:17:17.550009+08:00
---
## Trigger
刚派发受管统一发布/重启 detached worker（派发回执声明 publish→服务重启→verify 流水线并给出 release journal 路径）后，在本 Run 内想确认服务健康或部署进度时。

## Discriminator
派发回执已声明重启阶段由 worker 独占执行，且 journal 轮询已回 status=published、generation 推进、last_error 为空——此时服务处于 worker 拥有的切换窗；60s 超时的 execute_command/service_control 探测失败是窗口症状而非目标故障，worker 账本才是该窗内唯一权威状态面。

## Short path
- 派发后只以 --release-id 轮询 worker 账本，一次调用读取 status/generation/last_error
- 账本显示已 publish/进入服务重启段时，不再对服务发长超时探测，改设有限等待
- 窗内首次探测或命令超时即停止重发同型探测，把已知 worker 阶段与时间戳写入 task_state 检查点
- 若重启被 defer 到 requester 退出后，登记剩余验收项并立即收口 Run，让 worker 自动接手
- 下 Run 以 worker 终态回执（deploy id、服务 PID/SHA、健康）做验收，不采信窗内探测结果

## Stop conditions
- journal 回终态：published 且 verify 完成，或失败且 last_error 非空
- journal/回执显示 restart 处于 waiting_for_requester_exit / defer 类状态 → 立即 checkpoint 并结束 Run
- 出现与切换窗无关的新失败证据（如 last_error 指向发布本身）→ 转诊断

## Verification
- 终态核验引用 worker 账本/落账回执的 deploy id、generation、服务 PID+SHA，并与派发回执声明的流水线一致
- 窗内超时探测不得作为部署失败的证据引用，除非账本已到终态仍失败

## Counterexamples
- 无活动 worker 或账本已到终态时，service_control 超时是真实服务故障，需诊断/回滚，不能以窗口为由跳过
- 账本显示重启与 verify 均已完成而探活仍超时 → 按部署失败处理，不归因于窗口
- 任务合同明确要求本 Run 内产出实机健康证据且 worker 空闲 → 必须实测，不得以窗口说辞替代
