---
method_id: revalidate-pending-gate-claims-before-enacting-stale-briefing-50499f05599e
name: revalidate-pending-gate-claims-before-enacting-stale-briefing
description: 对既有任务续跑时收到的简报本质是上一会话留下的状态快照：绑定 SHA/身份的回执（CI、premerge、临时仓库预检树）不可变、可直接复用；而'未完成/待签发/落后N提交/main=某哈希/CI全绿'是对可变共享闸门状态（PR merge flag、refs、审批签发）的陈述，并行写者随时可能将其翻转为已完成。若首个动作直接执行该 pending 工作（向 main 提交/合并/挪指针），既与并行完成者赛跑，也注定撞写闸。先把简报拆成'可复用回执'与'可变状态主张'两类，第一个动作改为对拟执行工作所依赖的状态主张做一次权威只读复核（PR state/mergeCommit、fetch 后 origin/main），复核仍 pending 才进入受管执行通道。
aliases: 夜间run已经把活干完了还要不要再干一遍, 交接快照过期了吗, 简报说待签发先查当前真实状态, 过时简报别照着动手, 待办被并行会话抢先完成了怎么办, 快照里的合并进度还算数吗
status: candidate
source_model: glm/glm-5.3-flash
source_episode_refs: episode:60178c68-fce2-4139-ab20-8de4cd35fa3c:8087:40f0123fed513d4f2a98
evidence_refs: learning:learn:8ea062f32ff3
created_at: 2026-11-28T23:54:24.620273+08:00
updated_at: 2026-11-28T23:54:24.620273+08:00
---
## Trigger
续跑/补充简报（上一会话快照）把受闸门或他人审批管辖的工作描述为待完成（待签发、落后N提交、待补回执），且拟执行的首个动作是写共享 refs（main 提交、合并、挪指针）；环境存在 lane/审批/受管流水线等并行写者。

## Discriminator
简报中 pending 类主张的对象是可变共享闸门状态，快照落笔即开始陈旧，当前真值只在权威源（PR 状态、origin/main SHA）；同一简报中绑定 SHA 的回执才可复用。首个拟执行动作所服务的主张若属前者且未经本轮权威源复核，即命中：先读后写。

## Short path
- 把简报逐条二分：绑定 SHA/身份的不可变回执 vs 可变状态主张（pending、落后、main 指向、CI 绿）。
- 对拟执行工作依赖的状态主张做一次权威只读复核：gh pr view <n> --json state,mergeCommit；git fetch 后 rev-parse origin/main；各一次，不宽枚举。
- 复核显示已被并行写者完成（PR MERGED、最终 main 已含双方变更）→ 取消原写动作，任务降级为核验：ff-only 对齐本地检出、读最终 main 的 check-runs。
- 复核显示仍 pending → 才走受管通道（lane/PR/守卫建议路径）执行合并，不直写 main。
- 冻结点（最终 main SHA + CI 逐项绿 + 零前进）确认后停止发现，转入下一阶段核验。

## Stop conditions
- 权威源已确认合并终态与最终 main SHA，剩余动作全为只读核验
- 最终 main 的 check-runs 已逐项读取且全绿
- 本地对齐被守卫或 index EPERM 拦截：按守卫建议移交 owner 在可信终端执行精确命令，不换姿势重试同一写面

## Verification
- 终报每条状态断言（MERGED、最终 SHA、CI 绿）引用本轮权威源回执，不引用简报原文
- 确认部署基=最终 main 且合并后零前进（部署即冻结点）

## Counterexamples
- 简报只含不可变回执、无 pending 主张（任务=基于回执继续分析/实现）→ 直接复用，无需复核
- 单写者或无闸门环境、快照刚生成 → 直接执行计划
- 权威源不可达（离线/权限受限）→ 不自行写，向 owner 请求终态确认
- 被质疑主张关于本地不可变工件（某回执文件是否存在）→ 一次本地读取即可，不属共享闸门状态
