---
method_id: version-conflict-reread-reconcile-then-single-retry-f5b3401e8b31
name: version-conflict-reread-reconcile-then-single-retry
description: 多 Run 并发环境下向 goal 记录等共享版本化台账写 checkpoint 被拒（version_conflict），回执给出 current_version 且常附对方最近 checkpoint 摘要：冲突不是瞬态错误，而是"状态已被他方推进"的增量通知。禁止把版本号盲目 +1 原文重发；先重读台账一次对齐权威事实，再和解待写内容（他方已完成项记 done 并引用、不重复派工；被新事实作废的条目剔除；增量并入叙述），用新版本号只提交一次，并以和解后的事实出报告。预防面：已知多写者环境写前先刷新台账，减少陈旧叙述入库。可机械化部分：冲突后未经重读不得重试；须模型判断部分：拟写叙述在新台账条目下是否仍然为真。
aliases: 两个 Run 同时抢写台账, checkpoint 写入报版本太旧, 被拒后先重读最新状态再重试, 乐观并发写入冲突, 别的 Run 先完成了怎么落账
status: candidate
source_model: glm/glm-5.3-flash
source_episode_refs: episode:60178c68-fce2-4139-ab20-8de4cd35fa3c:6506:a620a97cca75c7a42aa8
evidence_refs: learning:learn:58d3877ce7ce
created_at: 2026-11-27T12:20:46.827547+08:00
updated_at: 2026-11-27T12:20:46.827547+08:00
---
## Trigger
多 Run 并发协调环境中，向 goal 记录等共享版本化台账写 checkpoint/状态更新时，写入被拒且回执标注 expected、current_version 及对方 owner 的最近 checkpoint 摘要。

## Discriminator
回执自身两条事实即可定性行动：① current_version 与 expected 差距大，证明台账已被并发多次推进；② 对方 checkpoint 摘要显示部分工作（如某交付项）已由另一 Run 完成。二者共同把"为什么写失败"从开放问题缩成单一动作：重读并和解，而非换措辞重试或自行诊断。

## Short path
- 解析回执：取 current_version、对方 owner、外来 checkpoint 摘要——未知量：世界是否已变、变了什么
- 重读台账一次对齐权威版本与事实——未知量：当前真值状态
- 和解拟写内容：他方已完成项标记完成并引用（不重复派工/不重复做）；剔除被新事实作废的内容；把增量并入叙述——未知量：我要写的内容是否仍为真
- 用重读得到的新版本号提交一次——未知量：本次写入能否被接受
- 成功后以和解后事实出最终报告并退出；不轮询等待后续变化

## Stop conditions
- 和解后的叙述以回执 current_version 或更新版本提交且收到成功回执 → 记账退出
- 重读失败或回执无可用 current_version → 停止重试，登记真实阻断并上报，不循环重投
- 和解时发现任务本身已被他方 Run 完全收口 → 只写确认性 checkpoint，不重复任何派工

## Verification
- 成功回执中的版本号 ≥ 冲突回执中的 current_version
- checkpoint 内容与台账最新外来条目无矛盾，最终报告包含冲突期间发生的增量（他方完成项被引用而非重做）
- 从被拒到重提交之间恰好发生一次重读，无连续盲重试

## Counterexamples
- 纯追加且内容不依赖他方状态（计数器/心跳类）且 current=expected+1：直接 bump-and-retry 一次即可，全面和解属过度流程
- 写入报告成功但稍后重读却消失：这是并发覆写/静默丢失，需查还有谁在重写该存储，不是 CAS 冲突，勿套用本方法
- accepted:false 且 reason 命名缺失字段/契约差分：按命名维度补字段重发即可，无需重读整份记录
- 认证、权限、404 类失败：与版本推进无关，不适用本方法
