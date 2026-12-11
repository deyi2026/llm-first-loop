---
method_id: cas-conflict-recheck-content-skip-if-already-written-1db8bdb0188c
name: cas-conflict-recheck-content-skip-if-already-written
description: 对共享账本/记录做带版本号的 CAS 更新遇到 version_conflict、且上下文存在活跃并发写者时，第一未知量不是『用哪个版本号重试』，而是『并发写者是否已写入我想要的终态』：定点重读该记录一次，把现有内容逐字段与拟写载荷比对（判别字段如目标 SHA、状态、路径）；一致则写入目的已由他人达成，跳过写入（零重复写、零多余版本推进），继续任务的下一个强制步骤；不一致才用 current 版本携带原载荷重试一次。跳过的合法依据是内容相等，不是版本号推进本身。
aliases: 乐观锁冲突先查是否已被他人写入, 重读发现目标状态已存在就不重写, 并发会话已完成同一步骤时不重复提交, expected版本不符先比对内容再决定, 共享记录写入被拒后还需不需要写
status: candidate
source_model: glm/glm-5.3-flash
source_episode_refs: episode:83179e63-a587-4572-b471-aab9a38ce37e:1995:e2aa8aaff0207f7da4b4
evidence_refs: learning:learn:811a7708d781
created_at: 2026-11-30T00:10:21.602809+08:00
updated_at: 2026-11-30T00:10:21.602809+08:00
---
## Trigger
对共享账本/共享记录执行带版本检查的写入返回 version_conflict（expected≠current），且任务上下文已知另一会话/进程刚执行完同一交付流程的相邻步骤（活跃并发写者）

## Discriminator
冲突回执本身已证有并发写者推进了版本；随后一次定点重读显示现有记录内容与拟写终态逐字段一致（完整目标 SHA、状态字段、路径全部相符）——即写入目的已达成

## Short path
- CAS 写入失败 version_conflict → 唯一未知量：并发写者是否已写入我的目标终态？
- 定点重读该记录一次（按 id/键取 tail，不枚举整个 store）
- 逐字段比对现有内容 vs 拟写载荷，只看判别字段（目标 SHA、状态、路径）
- 一致 → 停止写入动作，在报告中披露冲突与跳过理由及来源，进入下一步
- 不一致 → 用回执给出的 current 版本携带原载荷重试一次

## Stop conditions
- 重读内容与拟写终态一致 → 不再写入，直接进入任务的下一个强制步骤
- 重读内容不一致 → 重试一次 CAS；再次冲突则停下，向协调者披露并发写者情况，不进入重试循环

## Verification
- 比对必须覆盖全部判别字段且记录完整（完整长度 SHA 而非截断值、状态、路径），缺任一项不得判定『已写入』
- 最终报告如实披露：冲突发生、重读证据、跳过写入的来源归属（谁/何时写入）
- 不得把『版本号已推进』单独作为跳过依据

## Counterexamples
- 重读显示记录未含拟写更新（仍是旧 SHA 或状态不符）→ 不适用跳过，按 current 版本正常重试
- append-only 事件日志：本方条目无论他人是否写过都必须追加，跳过即丢数据
- 并发写者写入了不同的值（如其 SHA 与本方已核验的目标 SHA 不一致）→ 不是『已完成』，先归因分歧，不跳过也不盲目覆盖
- 独占资源上的冲突（不存在其他写者）→ 信号是陈旧读或写入 bug，与『已被他人完成』无关
