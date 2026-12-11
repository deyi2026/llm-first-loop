---
method_id: prior-run-idempotency-probe-then-immutable-field-lane-close-reopen-46cf275f4a3a
name: prior-run-idempotency-probe-then-immutable-field-lane-close-reopen
description: 派工修复一条已登记 lane 的登记缺陷（如 worktree 被记成未展开的 ~ 相对路径）并接续合并准入时：先用两条定点探针裁决复用还是重做——权威账本该 id 当前行是否仍带缺陷签名、事件/动作流是否缺修复动作签名；再由『缺陷字段是否在正式 update 工具 schema 内』定修复拓扑：不在 ⇒ 只能正式 close(保全提交、非merged)＋重登记，禁止直改账本/造伪路径/in-place 硬改。重登记逐字沿用 branch/base/goal/paths/head 等身份字段，仅把缺陷字段换成宿主上真实存在的绝对值；身份逐字一致使旧 PASS child 与独审回执按身份绑定继续有效，不重复测试/构建/独审。异步 child 非终态用有界等待，不原样连发相同查询；终态后只走正式审批申请，不自行批准或伪造终态。
aliases: worktree 登记成波浪号路径被准入拒怎么补救, 动手前先确认上一轮跑批有没有修过, 更新接口不支持的登记字段只能重开, 重开 lane 别把旧审查结论作废, 修复前翻操作记录查有没有人动过
status: candidate
source_model: glm/glm-5.3-flash
source_episode_refs: episode:1598e0e4-1823-42dd-a1de-d019bb3e79ce:942:afb0394f5bb4cdeefe3e
evidence_refs: learning:learn:349b3a47c2b6
created_at: 2026-12-03T05:19:17.652897+08:00
updated_at: 2026-12-03T05:19:17.652897+08:00
---
## Trigger
派工要求修复已登记 lane 的登记缺陷并接续 Host 合并准入，且声明『若上一 Run 已修正/发起则直接复用』；或一般地：受管注册表某记录的字段登记错误导致下游准入拒绝，需裁决复用/重做与修复拓扑。

## Discriminator
两条当时可机械核验的事实：①权威账本该 id 当前行仍带缺陷签名（worktree 首字符为 ~、version/status 未变），且事件/动作流无修复动作签名（无 lane_close/lane_open 纠偏、无在途合并 child）⇒ 上一 Run 未纠正，重做安全；②正式 update 工具的字段清单不含缺陷字段（worktree）⇒ 修复只能是 close(preserve)+重登记，而非单字段 in-place 修正。

## Short path
- 先做两条定点探针：按精确 id 直读账本当前行核缺陷签名；扫事件/动作流核有无修复动作与在途合并 child；仅当合并槽占用仍不明时才补看队列，不枚举全队列。
- 两探针共同裁决：缺陷签名已消失或已有纠偏/新 lane ⇒ 复用、零写入；仍带缺陷且无纠偏 ⇒ 进入修复。
- 缺陷字段不在 update schema：正式 close（expected_version 锁版本，reason 注明保全提交、非 merged），不改账本、不造伪路径、不动 Host。
- 重登记：branch/base_main_sha/goal/paths 逐字沿用旧值，仅缺陷字段替换为宿主上真实存在的绝对路径，不新建物理 worktree。
- 用 update 恢复原状态机位置（同一 head、同一状态），使新旧 lane 逐字等价、仅路径不同；同 base/head/paths ⇒ 旧 PASS child/独审回执按身份绑定沿用，不重跑。
- 下游合并审查只发起一次；非终态回执改用有界等待＋记账，不原样连发相同查询；PASS 后走正式审批申请并如实回报 pending/有效期。

## Stop conditions
- 账本或事件流显示上一 Run 已修复/已开新 lane/已有合并 child ⇒ 直接复用，零写操作。
- 新登记回执与旧 lane 身份字段逐字一致、仅目标字段不同 ⇒ 修复成立，停止登记类操作。
- 审批请求仍 pending ⇒ 如实回报阻塞与有效期后收尾，不伪造已批、不重试被阻断命令。

## Verification
- 新 lane 回执的 branch/base/head/paths/goal 与旧 lane 逐字一致，仅 worktree 为绝对路径。
- 审查 child 终态回执的 base_sha/head_sha 与 lane 冻结值逐字一致。
- 旧资格（full_test child、独审回执）未被作废也未被重复执行；全程无直改账本/伪路径/自行合并。

## Counterexamples
- 缺陷字段在正式 update schema 内（如 head/status）⇒ 单字段 lane_update 即可，不应 close+重开。
- 账本显示上一 Run 已修复或已有在途合并 child ⇒ 只复用接续，重复 close/open/审查属于重复破坏。
- 拒绝根因是内容问题（审查 REVISE/FAIL）⇒ 不重开 lane 洗白，如实回报 findings。
- 新 lane 身份与旧资格绑定不一致（head/paths 变了）⇒ 旧 PASS 不可沿用，必须重新资格而不是沿用。
