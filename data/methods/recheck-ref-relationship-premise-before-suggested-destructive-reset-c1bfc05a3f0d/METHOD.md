---
method_id: recheck-ref-relationship-premise-before-suggested-destructive-reset-c1bfc05a3f0d
name: recheck-ref-relationship-premise-before-suggested-destructive-reset
description: 执行此前会话形成的『分支对齐/重置到远端』类建议时，建议里的关系断言（分叉、落后、无独有内容）只是形成时刻的快照；多会话活跃仓库中并发会话可能在几分钟内改变它。动手前用当前 refs 做一步廉价核验：双端 rev-parse + ahead/behind、merge-base --is-ancestor、tree 哈希或 diff --stat 摘要。若结果显示本地是远端严格超集（远端为祖先且 ahead>0 且内容非空），照建议 reset 必然丢提交——跳过该破坏性步骤，报告偏离理由与证据并交还正式合入流程；前提成立才按建议执行。当前 refs 是唯一权威，建议文本只是假设。
aliases: 按建议重置前先查分支还分不分叉, 本地分支比远端多提交别急着硬重置, 并发会话刚改过 main 的旧同步建议作废, reset 前查祖先关系防止丢提交, 远端是本地祖先说明本地是超集
status: candidate
source_model: minimax/DeepSeek-Flash
source_episode_refs: episode:5afccd41-1e22-4c1c-94f1-f8d9a82f4927:383:44f829ca1799724e0110
evidence_refs: learning:learn:82ada405694b
created_at: 2026-12-21T21:03:23.151801+08:00
updated_at: 2026-12-21T21:03:23.151801+08:00
---
## Trigger
用户指令为『按建议执行』等续跑指令，建议中包含对本地分支与远端关系的前提断言（如分叉/落后需重置对齐）并隐含破坏性 ref 操作（reset/--hard/强同步），且仓库为多会话活跃（可见提交时间戳很新）。

## Discriminator
当前 refs 的一步核验结果：merge-base --is-ancestor <remote>/<branch> <local> 退出码 0（远端是本地祖先）+ ahead>0（本集 ahead 11）+ 两端 tree 哈希不同且 diff --stat 显示实质变更（+438/-5）→ 本地为严格超集，建议的『重置对齐远端』前提已失效，执行必丢内容；最近提交为几分钟前并发会话的合并，佐证前提已被外部改变。核验所需事实在决定前全部已由命令回执可见。

## Short path
- 未知量：建议的前提关系当前是否仍成立 → 双端 rev-parse + ahead/behind（或 show-ref + status -sb）一次拿到
- 未知量：照建议重置会不会丢东西 → merge-base --is-ancestor 远端 本地；退出码 0 即本地包含远端全部提交
- 未知量：ahead 提交是实质内容还是空壳 → 两端 tree 哈希比较 + diff --stat 摘要
- 未知量：这些提交归属谁 → 最近提交 message/时间戳（并发会话刚刚形成的活跃整合）
- 判定：本地为严格超集 → 跳过建议的破坏性重置，报告偏离理由与证据，交还 lane/正式合入流程
- 停止：前提核验完成即停，不继续翻更早历史

## Stop conditions
- 关系前提核验完成（祖先方向 + ahead/behind + 内容差分任一给出结论）即停止，不再翻更多历史
- 前提成立（真分叉或本地纯落后）→ 按建议的对齐流程执行，不再纠结
- 用户明确表态优先级（如确认丢弃本地提交）→ 按用户意图执行并留档

## Verification
- 跳过建议步骤前，每个决策事实（is_ancestor 退出码、ahead 数、tree 哈希、diff --stat）都已由当前仓库命令回执产出
- 最终报告写明：未执行哪条建议、前提如何失效、证据命令与结果
- 对保留的本地状态不做静默改动（无 reset --hard/branch -f/update-ref）

## Counterexamples
- 真分叉：本地与远端各有独有提交（双向 is_ancestor 均非 0）→ 建议前提成立，走正常 rebase/merge 对齐流程，不适用『跳过』
- ahead 提交内容为空（两端 tree 相同，纯空合并壳）→ reset 到远端无损，可直接执行建议
- 目标是用户明确要求丢弃的私有/实验分支 → 用户意图覆盖『保留超集』默认，按指示处理
- 建议是新增性操作（提交新修复、开 PR、写文档）而非破坏性对齐 → 无需此前提核验，直接执行
