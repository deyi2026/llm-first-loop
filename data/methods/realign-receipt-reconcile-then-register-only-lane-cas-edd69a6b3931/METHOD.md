---
method_id: realign-receipt-reconcile-then-register-only-lane-cas-edd69a6b3931
name: realign-receipt-reconcile-then-register-only-lane-cas
description: 受管对象的物理状态已被宿主或其他权威执行方改变（如宿主代为 merge 完成的 realign），而本会话无该对象绑定、职责仅是把变更登记进共享 CAS 账本时：先做一次捆绑式三方核对——账本当前 version 与已登记字段、外部回执的 sha256 与内容、工作树物理状态（HEAD/tree/clean、分支与 main refs、scope 集合相等、patch sha 新旧双口径、祖先关系）逐项对齐；并确认对方会话 idle。全绿才以 expected_version 做 register-only CAS，只传本次变更真正改变的字段；成功后回读全量字段确认未越权，再经现有通知机制告知绑定 owner。核对不符则 fail-closed 返回精确差异，不绕过、不代执行 owner 保留动作。
aliases: 宿主合并后代写工作树状态进共享账本, 核对哈希回执和git物理状态再推进版本, 三方对账通过才动共享账本, 帮无绑定会话登记合并后的真实状态, 最小差异字段的正式写入而非手改JSON
status: candidate
source_model: minimax/MiniMax-M4
source_episode_refs: episode:edb5895a-15dd-4903-bba6-4b9850b0ccd5:6513:e289fc8b40e99b83afd5
evidence_refs: learning:learn:2447d2e2ff2b
created_at: 2026-12-06T18:27:43.811231+08:00
updated_at: 2026-12-06T18:27:43.811231+08:00
---
## Trigger
任务以无绑定协调会话身份要求把已由宿主/其他会话物理完成的变更（realign/merge 后的新 head/base、status 流转）经正式 CAS 登记进受管账本，并给出可哈希校验的回执路径/摘要与期望旧版本；同时禁止直接编辑账本文件、禁止代对方执行保留动作（启动 Run、代审查、额外 commit/merge）。

## Discriminator
三方一致性在动手前即可机械判定：账本记录恰为期望旧版本（v3/旧 head 正是 CAS 前提而非异常）、回执 sha256 与声明逐字节一致、一条只读物理探针（HEAD/tree/clean/refs/scope 集合相等/patch sha 双口径相同/祖先关系）与回执逐项相符——任何一方不符即放弃登记。

## Short path
- 读账本当前记录：确定 expected_version 与已登记字段基线（未知量：账本此刻登记的是什么）。
- 对指定回执文件做 sha256 校验并读内容（未知量：是否存在与声明一致、未被篡改的权威回执）。
- 一条捆绑只读脚本核对物理与派生事实：worktree HEAD/tree/porcelain、分支与 main ref、scope 新旧与登记集合相等、patch sha 新旧双口径、merge-base 祖先（未知量：物理世界是否与回执一致）。
- coordination_status 确认对方会话 idle、无在途 child/job（未知量：登记会不会与对方在途工作竞争）。
- 全部一致才 lane_update CAS：expected_version=账本当前版本，只传本次变更真正改变的字段 status/head_sha/base_main_sha（未知量：正规 CAS 是否接受）。
- 回读新版本全量字段核对未传字段未动；经现有 help/session 机制定向通知 owner；停止。

## Stop conditions
- 三方核对任一项不符（回执哈希不匹配、HEAD/tree/scope/patch 任一不符、对方非 idle）→ 返回精确差异，不执行 CAS、不代为修补。
- CAS 被拒 → 原样返回精确 reason，不重试、不绕过、不直接改账本文件。
- CAS 成功且回读确认、通知已投递 → 完成，不再追加验证动作。

## Verification
- 回执 sha256 与任务声明一致，且回执各字段与物理探针结果逐项相等（decision/old-new head/base/tree/paths/clean/main_unchanged）。
- patch sha 新旧两口径（new_base..new_head 与 old_base..old_head）相同，证明 realign 是内容保持的基线刷新。
- CAS 后回读：paths_n/owner/goal/worktree/branch 等未传字段与旧版本一致；对旧版本未读出基线的字段只声明'本轮未传'，不声称逐字未变。
- 通知走现有机制并保留精确回执 id，未新增协调层、未启动对方 Run。

## Counterexamples
- 回执哈希不符或物理 HEAD≠回执 new_head：这是 fail-closed 差异而非登记时机；顺带 re-merge、直接手改账本或放宽校验都属越权，不套用本方法。
- 账本 head 已等于新物理 head（变更已被登记过）：无需再 CAS，重复登记只会制造虚假版本或被 expected_version 拒绝。
- scope 集合不相等（变更不止 head/base）：属于改变交付范围的 realign+rescope，不能套仅三字段的 register-only CAS。
- 没有可哈希校验的权威回执、只有口头转述：单靠物理探测不构成防篡改三方核对，应先索取回执再登记。
- 你自己就是绑定 owner 会话且激活规则要求 physical HEAD==lane head：登记必须由无绑定会话执行，本方法前提不成立。
