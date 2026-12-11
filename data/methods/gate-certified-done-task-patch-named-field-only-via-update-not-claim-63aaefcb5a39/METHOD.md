---
method_id: gate-certified-done-task-patch-named-field-only-via-update-not-claim-63aaefcb5a39
name: gate-certified-done-task-patch-named-field-only-via-update-not-claim
description: 当门禁/纠偏反馈本身已证明一条受管任务记录的生命周期状态时——例如该门只对 done+verified 的任务做检查，它被触发即说明任务已是 done+verified——对其中单一展示字段与确认文本不一致（如标题非逐字相同）的修复，应直接走记录级字段修订：用更新工具只改被点名的那一个字段、照确认文本逐字恢复，显式保持其余字段与证据引用原样；不要做生命周期重入（认领/重开/重跑）——终态记录在合同上不可认领，该调用发出前即可预见被拒。改完核对回执：其余字段逐项未变、证据仍处于已验证态，再按正常流程收口。
aliases: 东西做完了名字跟派工单对不上, 已完结的活儿别再重新认领, 最后卡在字眼不一致只改那一处, 照单子原文把标题一字不差改回, 标题改掉但验收标准和证据都不碰
status: candidate
source_model: glm/glm-5.3-flash
source_episode_refs: episode:1598e0e4-1823-42dd-a1de-d019bb3e79ce:54:4ff4d6290eb944a44082
evidence_refs: learning:learn:357031ddc3db
created_at: 2026-12-01T11:34:16.210494+08:00
updated_at: 2026-12-01T11:34:16.210494+08:00
---
## Trigger
收到纠偏/门禁消息：某任务已 done+verified，仅一个字段（如 title）与已确认计划非逐字一致，要求修复后正常收口，且明示不要全库搜索、不要重跑命令、不要重开任务。

## Discriminator
两个当时已可见的事实足以消解'要不要先取执行权'的分支：(1) 门禁的检查范围即状态证明——该验收门只针对 done+verified 任务触发，纠偏文本亦明确证据已 verified，故任务必为终态；(2) 认领工具合同只接受 in_progress/pending，对终态记录的认领在发出前就注定返回 task_not_claimable。二者在手即应跳过任何状态转换调用，直奔字段级修订。

## Short path
- 从纠偏/门禁文本一次性读出三件事：已认证状态（done+verified）、唯一不一致字段（title）、修复目标值（确认文本原文）；状态未知量已被文本回答，无需探测。
- 直接用 task_update 只改该字段：值照确认文本逐字恢复（不加括号/引号/后缀），显式声明 acceptance/evidence_refs/status 不变。
- 核对更新回执：新值与原文逐字一致、其余字段逐项零变化、证据 verification 仍为 verified。
- 按正常流程 update_goal 收口即停止；下一阶段等系统自动下发，不手动创建、不补任何写操作。

## Stop conditions
- 更新回执显示：目标字段与确认文本逐字一致，acceptance/evidence_refs/status 零变化，证据 verification 仍为 verified。
- Goal 收口回执为 complete 且计数相符（如 0 open / 1 done+verified）；此后不再对该记录发起任何写调用。

## Verification
- 回执中的字段值与确认文本做逐字节比对，确认无任何附加符号。
- 回执中证据引用数量与 verification 标志与修订前一致（仍 verified）。
- 收口回执的状态汇总与预期闭环一致（无 open 项）。

## Counterexamples
- 门禁拒绝指向证据缺失/未验证或任务仍在可执行态（尚未进入终态）：应走执行→验证→正常完成路径；硬套本方法等于给未验证工作打状态补丁，掩盖缺失证据。
- 不一致在实质字段（acceptance 口径、evidence_refs 指向）而非展示性字段：终态后静默改动可能掩盖实质漂移，应复核/重验或上报，而不是只改字段。
- 没有任何门禁/纠偏文本认证状态，只凭模糊记忆认为'应该已经做完了'：先用只读 tracker 读取解析状态分支，用读而不是变异调用消解条件分支，再决定是否修订。
