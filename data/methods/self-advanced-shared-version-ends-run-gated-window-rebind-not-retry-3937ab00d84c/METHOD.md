---
method_id: self-advanced-shared-version-ends-run-gated-window-rebind-not-retry-3937ab00d84c
name: self-advanced-shared-version-ends-run-gated-window-rebind-not-retry
description: CAS 版本化的 lane 体系里，Run 的受闸调用按准入时版本快照放行；Run 自己成功推进共享对象版本（close/register 回执中 version 递增，如 v4→v5）后，本 Run 后续受闸调用会收到自述性的版本冲突拒绝（如 task_lane_cas_conflict，且注明未启动子进程）。这是设计性 fail-closed：本 Run 内换参数重试不可能修复。预防面：把推进共享版本的动作当作 run 终结动作，放在仍需要的受闸读取之后，或把下一阶段细节勘察明确顺延给后继 Run；处置面：冲突一旦发生，按『拒绝码 + 自己的推进回执』判定为需新 Run 正规重绑，不重试、不放宽 scope、不 raw 写账本，先落 checkpoint 再交接。
aliases: 自己推进lane版本后工具调用被拒, 版本冲突拒绝要新会话重绑不是重试, 受管收口登记放在run最后再做, 共享账本版本一变本会话读窗口就关, 闸门报版本冲突先查是不是自己刚改的
status: candidate
source_model: glm/glm-5.3-flash
source_episode_refs: episode:d1fee8e0-a62f-4807-a41f-df2e865fe8b6:230:108e352768e156d98da9
evidence_refs: learning:learn:1ff10c626606
created_at: 2026-12-06T22:46:42.332367+08:00
updated_at: 2026-12-06T22:46:42.332367+08:00
---
## Trigger
一个 Run 在自己刚成功推进共享 CAS 对象版本之后，受闸调用收到 unauthorized，拒绝码点名版本冲突（如 task_lane_cas_conflict），并注明无副作用（未启动子进程）。

## Discriminator
拒绝码本身点名 CAS/版本冲突，且本 Run 自己的最新变更回执显示共享对象 version 已高于本 Run 准入时版本（提交回执 lane_version=4，随后的 close/register 回执已是 v5）——冲突由自己刚做的变更造成，在本 Run 内永久存在，不是瞬态、也不是参数可修复；这与他人并发写入或策略改道类拒绝可区分。

## Short path
- 把推进共享版本的变更（lane close、lane register 等）排到本 Run 最后：交接计划仍需要的受闸读取/勘察先做完，或明确写入 checkpoint 顺延给后继 Run
- 收到版本冲突拒绝时，先机械比对：拒绝码是否点名版本冲突 + 自己最新变更回执的 version 是否高于准入回执版本
- 确认为自我推进所致后，不重试、不换参数、不放宽 scope、不 raw 写账本
- 在允许的 scope 内把边界事实落 checkpoint/task_state：已完成项（带真实回执 SHA/version）、被阻塞项、阻塞的精确原因码
- 把续作交给按当前版本正规重绑的后继 Run（经 resolve_task_execution_for_run 等正式准入入口），汇报时逐项区分『有回执的已完成』与『待重绑续作』

## Stop conditions
- 后继 Run 已按当前版本正规重绑，且其首个受闸调用成功放行
- 拒绝码指向其他类别（claim 软过期续期、task_not_in_progress、带建议路径的策略类拒绝）时改用对应处置，不走重绑
- 核实版本推进来自他人并发写入而非本 Run 自身（自身回执无 version 递增）——转按新鲜观察的 CAS refresh 处置

## Verification
- 拒绝回执确认无副作用（未启动子进程）
- 自身最新变更回执的 version 高于本 Run 准入回执的版本，且回执时间顺序可核对
- 最终汇报中每个『已完成』都有对应真实回执（head SHA、version 号），被阻塞项标注为待重绑而非已完成，未夹带未回执的断言

## Counterexamples
- 版本推进来自其他并发写方、本 Run 自身回执无递增：这是可刷新的外部冲突，按新鲜观察走正规 CAS refresh，不必弃 Run 重绑
- 拒绝是传输层超时或长跑闸门 start 未回：先核宿主侧是否已在跑，不属于版本冲突，不触发重绑
- 拒绝自述缺字段或给出建议改道路径：那是合同差分/策略改道信号，按命名维度补参或改道即可，不是重绑
