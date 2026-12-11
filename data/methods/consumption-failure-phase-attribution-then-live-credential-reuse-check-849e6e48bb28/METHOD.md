---
method_id: consumption-failure-phase-attribution-then-live-credential-reuse-check-849e6e48bb28
name: consumption-failure-phase-attribution-then-live-credential-reuse-check
description: 带强制审查闸的特权命令（如 git push）一次消费失败后，先核实两件事再决定下一步：(1) 失败相位归因——从错误回执判断 fatal 是否发生在二进制启动期（如沙盒拒绝 /dev/null），启动期即先于网络/写动作，目标操作未发生、远端无变化；(2) 资格现值——闸报『未发现资格线索』只是线索缺失不是资格缺失，须用绑定 child_id 向权威 checker 发一次有界 status，判定 PASS 是否仍有效未消费。两者合并把断点定性为『消费通道受阻』而非『审查缺失』，资格可在能执行命令的其它通道复用；不重审、不重试同通道、不绕行。与『域级写拒绝登记边界』『存档凭证 live 复核』互补。
aliases: push没发出去审查还算数吗, 闸拦了要不要重新审一遍, 命令一启动就挂远端动没动, 资格没被用掉换个地方接着推, 审查过了执行失败怎么收尾
status: candidate
source_model: glm/glm-5.3-flash
source_episode_refs: episode:5eaa8400-6cb6-450c-804d-3fade1b974d4:70:6fef97b27190b38a7463
evidence_refs: learning:learn:408d7d947c45
created_at: 2026-12-01T15:23:15.356495+08:00
updated_at: 2026-12-01T15:23:15.356495+08:00
---
## Trigger
受审查授权的特权命令（push 等）在授权消费路径执行失败且指令要求失败即停，需裁决：重审、重试、换通道复用资格，还是仅收口上报

## Discriminator
当时已有的两个事实：错误回执显示 fatal 在 git 二进制启动期（stderr 为打不开 /dev/null，先于任何连接）⇒ 无副作用；闸回执自述『none_found 不证明不存在审查回执』⇒ 资格是否被消费是独立未知量，只能用绑定 child 的权威 status 回执裁决

## Short path
- 从错误回执机械提取失败相位：启动期 fatal ⇒ 无部分状态，远端按未变处理，报告中如实标注本轮无法独立复核
- 用绑定 child_id 发一次有界 status 查询（不重启审查、不连续等墙钟），读取 qualification 与 candidate_sha256
- 把『消费通道断点 + 资格仍有效』写入 task_state/checkpoint，报告语义从『审查缺失』改为『通道受阻』
- 下一步增量 = 在可执行该命令的宿主原生通道原样复用同一 PASS 资格一次；仅当 status 显示已消费/吊销才重走审查

## Stop conditions
- status 返回非 PASS（已消费/吊销/拒绝）→ 停止复用计划，按需重审或上报
- 回执显示操作期失败且可能已触达远端（连接建立后被拒）→ 先真实核对远端再收口
- 指令要求失败即停时，完成相位归因与资格核实两次查询即停，不做第二次消费尝试、不改环境

## Verification
- status 回执 qualification=PASS 且 candidate_sha256 与审查受理回执一致
- 错误回执 stderr 明确显示失败在二进制启动期（如 fatal 打不开 /dev/null），先于任何网络动作
- 最终报告的远端状态只引用外部权威实测并标注本轮不可独立复核，不虚报推送已发生

## Counterexamples
- push 已建立连接后被远端拒绝（non-fast-forward 等）→ 操作期失败、远端状态未知，必须真实核对，『启动期即无副作用』推断不成立
- 闸明确报无有效 PASS 或资格已吊销 → 缺审查而非通道断点，下一步是补审查而非换通道
- 失败是瞬时网络错误且无类级沙盒强制 → 应原样重试一次，不该登记域级边界
- 资格绑定进程已重启、live 查询判死 → 按『存档凭证 live 复核』卡对现事实重签，不走『仍有效可复用』分支
