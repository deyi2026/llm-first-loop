---
method_id: end-run-verify-next-for-requester-exit-gated-restarts-73b84fcd3957
name: end-run-verify-next-for-requester-exit-gated-restarts
description: 受管服务两阶段重启受理后，若回执显示 waiting_for_requester_exit（deferred_effect condition=requester_run_end，pending=true），物理生效要等本轮 requester run 结束、worker 接手。此时在会话内再排定时/事件唤醒或开新 run，只会让 requester 会话/目标重新活跃、闸门不释放，既往『目标仍忙』型失败正是由此复现。正确动作：受理后即停，不自排任何唤醒，如实报告『已受理、未生效』并附复核命令与判据，自然结束本轮；下一轮用 status(action_id) 核终态。即刻类目标（无此门）不适用。
aliases: 重启一直 waiting 不生效 要不要定闹钟, target still busy 又复现, 受理之后还能继续干活吗, 等宿主退出才重启的服务怎么收尾, 下条消息再查重启终态, 异步动作别在同轮追结果
status: candidate
source_model: minimax/MiniMax-M4
source_episode_refs: episode:676bf20e-173b-4c50-ba6d-c2ed05374531:2955:78f94fe78c08626a5743
evidence_refs: learning:learn:e7427cc2b4b2
created_at: 2026-12-18T07:37:24.500825+08:00
updated_at: 2026-12-18T07:37:24.500825+08:00
---
## Trigger
service_control(restart) 受理回执中 gates 含 waiting_for_requester_exit 或 deferred_effect={condition: requester_run_end, pending: true}（web/feishu/all 类两阶段等待目标），需要决定受理后是否安排自动复核/继续会话活动时。

## Discriminator
受理回执自证门类型，判定时点已可见：status=waiting_for_requester_exit、deferred_effect.pending=true、next_check 的 natural 出口=『结束本轮 requester run，worker 自动接手』。这说明任何同会话续动都会维持 requester 活跃并推迟物理重启；对照即刻类目标（wecom/learning）回执无此门、受理即执行。

## Short path
- 读受理回执的 gates/deferred_effect/next_check，判定目标属『等 requester 退出』类还是即刻执行类
- 等待类：不再安排定时/事件唤醒或新 run，把动作记为『已受理、未生效』
- 汇报已完成事实（publish 回执、旧 live 版本/pid）与未生效事实，附 run 结束后的复核命令与判据
- 自然结束本轮 run，让 worker 接手物理重启
- 下一轮以 service_control(action=status, action_id=…) 核对：action.status=succeeded 且 live.git_head==desired.git_head，convergence.lagging 不再含该服务
- 若必须本轮内出结论，仅在能证明 requester run 已不活动时走 override(gate=waiting_for_requester_exit)

## Stop conditions
- status 回执显示 action.status=succeeded 且 live.git_head==desired.git_head → 已生效，停止复核
- 发现已在同会话排了唤醒或新 run → 立即撤销计划并结束 run，否则闸门持续不释放
- publish 副作用把授权范围外的服务推入 lagging → 只报告不重启，停在本方法边界等用户决定

## Verification
- 以受理回执 next_check 指定的入口（status by action_id）核对终态，不把受理当完成
- 生效判据双验：action.status=succeeded 且 live.git_head==desired.git_head（或 convergence.lagging 不含该服务）
- 本轮 run 内不得声称目标已运行新代码，除非 override 已附 requester 不活动的证明

## Counterexamples
- wecom/learning 等即刻类重启：回执无 requester-exit 门，受理即物理执行，正常轮询或外部事件核终态即可
- 控制面明确支持不产生 requester 活动的会话外事件回调时，注册该回调不违反本方法——关键判据是『是否制造 requester 会话/目标活动』，不是『是否调度』本身
- 操作方要求本轮内拿到生效结论、且已掌握 requester run 不活动的独立证据 → 直接走 override，不必等下一条消息
