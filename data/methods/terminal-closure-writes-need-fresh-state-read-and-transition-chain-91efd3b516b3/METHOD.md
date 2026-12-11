---
method_id: terminal-closure-writes-need-fresh-state-read-and-transition-chain-91efd3b516b3
name: terminal-closure-writes-need-fresh-state-read-and-transition-chain
description: 多写者共享协调账本的收口阶段，对 task/lane/goal 等非本 run 写入的实体发终态/不可逆写（done/merged/complete）前，先定点读每项的当前状态+版本，从回执显示的状态标签规划最小合法转移链（pending→in_progress→done），证据按合同格式（evidence:// ref）预生成。version_conflict 或非法转移的拒绝是『世界已被外部推进』的证据：重读而非原样重试，并预期实体可能已终态（外部已 merged），命中终态即跳过该写、记『外部收口』。本集 4 次失败全部源于拿陈旧快照直写（版本=1、假设 lane open、pending 直跳 done），而收口清单本应是一组待读证实的状态假设。
aliases: 任务状态机跳步被拒, 收口时发现已经被别人合并, 账本版本号过期写入失败, 先读当前状态再标完成, 终态不可逆提示怎么处理
status: candidate
source_model: glm/glm-5.3-flash
source_episode_refs: episode:90c63e89-f509-4036-b59a-5073aa5eb5e5:5877:dd6b474d23ba3299aee1
evidence_refs: learning:learn:d90ae3fc0e48
created_at: 2026-11-28T20:56:19.974146+08:00
updated_at: 2026-11-28T20:56:19.974146+08:00
---
## Trigger
收口/交接阶段，要对共享多写者账本中并非本 run 创建或本 run 长期未读的实体（task/lane/goal）发出终态或不可逆写（done/merged/complete），且本 run 已观察到外部推进者活跃（commit 链被外部推进、PR 被外部合并等）

## Discriminator
实体的权威状态与版本号只存在于账本读取面，不在本 run 上下文里：tracker/frontier 回执已显示状态标签（ready=1、in_progress=0）可供规划转移链；version_conflict 回执给出 expected vs current 差距（1 vs 14）说明外部写者活跃。凡终态写目标在本 run 无新鲜读回执，其当前状态就是未知量，直接写等于把写调用当状态探测用。

## Short path
- 列收口清单（task/lane/goal）；对本 run 未读过或读写间隔长的实体各做一次定点状态读，取当前状态+版本
- 从回执状态标签规划最小合法转移链：pending 先补 in_progress 再 done；evidence refs 按 evidence:// 合同格式预先备好
- 发终态写；若 version_conflict → 用重读到的 current 版本重发；若非法转移或终态不可逆 → 重读，发现已终态即跳过该写并记『外部收口』
- 全部实体达终态后做 goal complete 终局门，一次 settlement_submit 批量收尾

## Stop conditions
- 重读显示实体已处于终态（merged/done）→ 免写，记录外部收口，继续下一项
- goal complete 回执确认 → 全链收口结束
- 实体无可用读取通道 → 以首写拒绝回执作为状态学习的唯一来源，不再对同一命令做形态变形重试

## Verification
- task done 回执带 evidence_verification=verified
- lane 状态回执显示 merged 终态（无论由谁写入）
- goal complete 回执确认，理由引用机械核验（is-ancestor、合并 SHA、部署代次）

## Counterexamples
- 实体是本 run 本回合刚创建且独占写的：快照新鲜、无并发者，读前写是纯开销；version_conflict 只说明自己的调用乱序到达，直接带新版本重试即可
- 写入失败本身是判定信号的守卫/竞态探测（故意试探闸门是否会拦）：拒绝是预期产物，不适用重读-跳过逻辑
- 单写者离线环境（本地文件、无其他会话）：状态只可能被自己改变，按记忆状态直接写即可
- 延迟唤醒后要裁决的是『要不要触发某个 deferred 动作/哨兵重发』这类条件预案：应走前提探针-作废分支-归属调查的方法，而不是终态转移链规划
