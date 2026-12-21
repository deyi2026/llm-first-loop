---
method_id: consult-log-named-operation-receipt-before-improvising-mechanics-571097127410
name: consult-log-named-operation-receipt-before-improvising-mechanics
description: 受管仓库中对有历史先例的操作步骤（如把 lane 提交并入 main）动手前，若刚读过的 reflog/提交历史已直接点名该操作类的最新回执（提交主题自述“合并回执”，SHA 在手、常即分支头），先定点读取这份回执：它通常逐字记载既有机制——main 在哪个工作树检出、merge 模式、执行窗口、未推送约束。用“回执机制＋当前实值”执行，而不是从“当前共享工作树 detached/脏”推断需要另建基础设施。git 强制一个分支只能在一处 worktree 检出，凭推断盲试新建必被拒并多绕数步。
aliases: 这次合并照上次的老规矩来, main 分支其实早就有现成检出, 别急着给分支另开一个工作副本, 翻翻上次合并留下的记录再动手, 仓库历史里写着这套操作的标准做法
status: candidate
source_model: minimax/MiniMax-M4
source_episode_refs: episode:b5319fe8-3ce7-43bb-a8c5-fee0e6300d80:632:6fbe7457e0ce8bc93a7a
evidence_refs: learning:learn:8b74226a9d93
created_at: 2026-12-18T12:37:32.218387+08:00
updated_at: 2026-12-18T12:37:32.218387+08:00
---
## Trigger
要执行受管仓库中有既定套路的一步操作（合并/发布/登记类），尚未持有核对过的先例细节，且正准备依据局部观察推断并新建机制或路径（如另建工作树）时。

## Discriminator
刚读过的日志（reflog/提交主题/账本条目）已直接点名本操作类的权威回执记录：其 SHA 已在手且通常就是当前分支头。一次定点读取即可把“该操作在此仓库怎么做”从自行想象缩成成文机制，无需任何宽发现。

## Short path
- 从 reflog/提交主题定位本操作类最新回执的 SHA（常即分支头）
- 定点读取该回执全文，提取 merge_mode、工作树路径、命令形态与执行窗口约束
- 机械核对一次前置：git worktree list 与 git -C <回执点名工作树> status，确认该工作树存在且 porcelain 干净（分支只能在一处检出）
- 用当前实值（本次 lane head/base、队列回执的当前版本）替换先例参数，在回执点名的工作树执行同一命令形态
- 执行后核对分支头等于预期并登记终态，停止

## Stop conditions
- 回执已给出完整机制且点名工作树就绪 → 直接照做，不再另寻或新建入口
- 回执机制与本次授权/合同或当前现场冲突（模式不同、工作树脏/被占）→ 停止照搬，先裁决冲突
- 合并已完成且回执/分支头核验一致 → 停止发现

## Verification
- 实际执行的命令形态与工作树和回执 merge_mode 一致
- 合并后 rev-parse 分支头等于预期提交，且写入只发生在回执点名的工作树
- 未留下试探性失败的残留产物（如多余的空工作树目录）

## Counterexamples
- 历史中不存在该操作类的回执/记录（首次执行此类操作）→ 无先例可读，需自行设计机制并留下新回执
- 本次合同明确要求与回执不同的机制（如要求 --no-ff 或指定执行窗口）→ 以当前合同优先，回执仅作位置参考
- 外部先例卡/方法卡描述的链路与本仓库回执机制不一致（如卡片写 --no-ff、仓库回执写 --ff-only）→ 以仓库自身回执为准，不逐字套卡
- 回执点名的工作树本次已脏、被占用或路径已不存在 → 不可机械照搬，先处理现场再定方案
