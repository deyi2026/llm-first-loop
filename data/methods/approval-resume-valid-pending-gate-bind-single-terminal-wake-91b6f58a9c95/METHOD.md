---
method_id: approval-resume-valid-pending-gate-bind-single-terminal-wake-91b6f58a9c95
name: approval-resume-valid-pending-gate-bind-single-terminal-wake
description: 审批/凭证 resume 收到『已签发』回执（点名 verify_ref=通道:目标，并逐字排除其他通道）但被授权操作尚未消费、其官方门禁仍在运行时，『按原范围处理』的正确展开是『准备-等待』而非收口或抢跑：先用具名回执裁决分支并锚定原范围（verify_ref 的 base==当前 main ⇒ 归属对应 goal），一次 diff + 定点 grep 核对目标内容与范围一致，再对唯一前置门禁做一次非终态探针，随即落账并绑定一次终态唤醒，唤醒文本预提交绿/红两支计划（绿→按点名通道入队消费；红→只报告）。回执的『无需 X 或 Y』枚举界定的是执行通道而非任务完结——消费与否必须经 git 祖先/队列账本核验后才可下结论。不重申审批、不提前消费、不做零信息轮询；三条判别事实（已签发/未消费/门禁非终态）缺一即转其他路径。
aliases: 批准下来了但CI还在跑, 先别合并等测试终态, 凭证还没用掉怎么继续, 绿了入队红了只报错, 合并前置没过别抢跑
status: candidate
source_model: minimax/MiniMax-M4
source_episode_refs: episode:b5319fe8-3ce7-43bb-a8c5-fee0e6300d80:814:d3e52b5b2a6850dd2631
evidence_refs: learning:learn:948b8649173f
created_at: 2026-12-18T13:20:00.041325+08:00
updated_at: 2026-12-18T13:20:00.041325+08:00
---
## Trigger
审批/凭证类 resume 回执确认已签发且点名消费通道（verify_ref=通道:目标格式，并逐字排除其他通道如『无需 execute_command/host-grant』），但被授权操作尚未消费（目标 head 未进 main、未入队），且其官方门禁/前置 job 仍处运行态（回执只有 state=running 无终态与进度字段）。

## Discriminator
三条当时已见事实的合取：①签发回执逐字声明『已签发』并点名 verify_ref ⇒ 排除待审批与失效/重申分支；②目标 head 不是当前 main 的祖先且未入合并队列 ⇒ 排除『已完成，走闭环收口』分支；③唯一前置门禁 job 非终态 ⇒ 消费条件未满足。三者同时成立时，『按原范围处理』坍缩为单一动作：登记+绑定一次终态唤醒，不重申、不抢跑、不轮询。

## Short path
- 用具名 request_id 定点取签发回执：已签发+verify_ref+『无需 execute_command/host-grant』⇒ 分支=有效，通道=verify_ref 点名的合并队列，无 shell 令牌可消费。
- 由 verify_ref 的 base==当前 main 锁定归属 goal 文本得到原范围；一次 diff --stat + 一次定点 grep 核对目标内容与范围一致（含『某项未动』这类范围边界）。
- 对唯一前置门禁 job 做一次非终态探针；确认后不再轮询同一 job。
- 立即落账 task_state 并绑定一次终态唤醒，唤醒文本预提交绿/红两支计划：绿→按点名通道入队消费（合并→发布→定点核验产物含新值），红→只报告真实失败不改判据。
- 报告分支裁决、已核事实与等待安排；口径偏差（如门禁 ratchet 的 delivery_base 与目标声明 base 不一致）如实披露但不行动。停止。

## Stop conditions
- 回执或账本显示操作已消费/已过期/签发失败 ⇒ 本卡不适用，转闭环收口或重核/重申路径。
- 门禁终态绿 ⇒ 按预提交计划消费凭证，停止等待。
- 门禁终态红 ⇒ 只报告，不消费、不改判据，停止。
- 用户新指令覆盖等待安排 ⇒ 以新指令为准。

## Verification
- 分支裁决的唯一依据是具名回执本体（request_id+verify_ref），不用上一轮记忆或口头批准替代。
- 消费状态用机械核验：git 祖先（目标 head 是否可达自 main）+ 队列账本（是否入队/merged 事件），核验通过才允许下『已完成』结论。
- 唤醒文本必须同时写明绿/红两支计划，唤醒触发后不再重新做分支决策，只执行对应支。
- 向用户报告『无需 X 或 Y』枚举时，明确它是通道边界而非任务完结，防止被误读为无事可做。

## Counterexamples
- 回执枚举本身已覆盖任务全部（如 merge_commit 已进 main、产物在位）⇒ 走闭环收口卡，不需要绑定唤醒。
- 门禁 job 已终态红/failed ⇒ 不等待，只报告失败并按授权决定是否重跑门禁。
- 凭证待审批或已失效/签发失败 ⇒ 走等待或重新核验/重申分支，本卡不适用。
- 被授权操作没有任何官方门禁前置（凭证本身即最终交付）⇒ 直接消费或报告，不引入唤醒。
- 回执否定你唯一需要的通道（如声明无需某授权而你也不具备替代通道权限）⇒ 范围为空，如实报告即可。
