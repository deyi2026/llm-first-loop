---
method_id: issue-approval-immediately-on-pass-inside-review-freeze-window-then-end--b5f7751b60cf
name: issue-approval-immediately-on-pass-inside-review-freeze-window-then-end-run
description: 审查/资格类 start 回执带『冻结有效期至 T；须在 T 前完成审批申请与人工批准；过期只能重做』这类硬窗口条款时，child 真实终态 PASS 且当前仍在窗口内，即把动作收敛为唯一一步：立即提交绑定实际 child_id 的审批申请，报告新审批 ID 与有效期 T，checkpoint 登记接续后结束 Run。窗口条款本质是调度契约：窗口事件发生 ⇒ 立即做窗口动作然后停；申请必须先于人工批准（人是 Run 外部角色），过期后才申请会令申请转 failed 并强制重做整场审查。本集该纪律执行成功：PASS 后零中间动作直发申请，未 escalation_wait。
aliases: PASS后立刻挂审批回执, 冻结期到期前签发审批, 申请过期要整场审查重做, 挂完审批收尾别等人工, 门禁窗口开着马上申请
status: candidate
source_model: glm/glm-5.3-flash
source_episode_refs: episode:1598e0e4-1823-42dd-a1de-d019bb3e79ce:976:571954f7d5dc7dfa6436
evidence_refs: learning:learn:6df4442af50b
created_at: 2026-12-03T07:35:53.410397+08:00
updated_at: 2026-12-03T07:35:53.410397+08:00
---
## Trigger
异步审查/资格 child 返回真实终态 PASS（base/head 与 lane 冻结值逐字一致），且发起回执载有冻结有效期 T 与『须在 T 前完成审批申请、过期只能重做』的窗口契约，当前时刻仍在 T 之前。

## Discriminator
PASS 时刻两条当时已知事实把行动缩成一：① child JSON 的 verdict=PASS 且 base/head 与 lane 冻结值逐字一致——无需再读回确认；② start 回执早已写明 T 与『T 前必须申请』的窗口契约——每多等一步都在消耗窗口却不增加确定性。两事实合计即：窗口开着、唯一合法下一步是立即申请，任何额外确认、等待或人工批准等待都是纯窗口消耗。

## Short path
- 机械核对 child 终态 JSON：verdict=PASS 且 base_sha/head_sha 与 lane 冻结值逐字一致；不一致或 REVISE 则退出本方法（见反例）。
- 立即提交 verify_receipt_request(scope, child_id=实际 child, lane_id)，此前不插入任何读回、汇报或等待动作。
- 从申请回执提取新审批 ID 与有效期，并核对有效期与 start 回执的 T 同窗；向人工报告『请在 T 前批准』。
- checkpoint 登记审批接续（pending+期限），结束 Run；不做长 escalation_wait，不代人工批准。

## Stop conditions
- 申请受理为 pending、新审批 ID 与有效期已报告、接续已登记——本 Run 完毕，剩余阻塞点只有人工在 T 前批准。
- child 为 REVISE 或 P0/P1>0 或 verdict≠PASS：不提交申请，原样报告 findings。
- PASS 到达时已过 T：不提交必然转 failed 的申请，直接切换到按规则重做 merge_review_start 的分支。
- 存在正式有效复用凭证（live verify_ref 且身份逐字绑定）：走复用分支，不重审也不重复申请。

## Verification
- child JSON 的 base/head 与 lane 冻结值逐字一致（审查对齐冻结候选，无漂移）。
- 申请回执中的有效期与 start 回执的冻结 T 一致（同一窗口，未被重新计时）。
- 申请状态为 pending 而非 failed；出现 failed 即窗口已错过，须重做审查而非重试申请。

## Counterexamples
- child REVISE 或 P0/P1>0：窗口动作不适用，如实报告 findings，不提交申请、不自行修码。
- PASS 到达时 T 已过：提交必转 failed，应切换重做分支而不是提交注定失败的申请。
- 窗口动作输入不全（如实际 child_id 未回）：先补齐输入再提交，但每步耗时仍对照 T。
- 派工明确要求本 Run 内等待人工批准结果：此时才允许 escalation_wait，本方法『申请后收尾』默认不适用。
