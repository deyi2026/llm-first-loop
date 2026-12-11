---
method_id: resume-binding-via-result-channel-receipt-on-lineage-stream-gap-ac64a99ce7ad
name: resume-binding-via-result-channel-receipt-on-lineage-stream-gap
description: 人工批准的提权续跑点名 request_id，但本 lineage 事件流存在空窗、原始提交记录不可恢复时，把绑定恢复坍缩为一次合法接收动作：约定流程卡与 trace 中已可见的同 ID 等待记录共同指明，结果通道回执（逐字点名 verify_ref 等绑定值）就是权威绑定；续跑消息的禁令（不消费令牌/不重放命令）使『还原原始命令』对安全接续零增量。lineage 侧定点检索上限 2 次（一次按窗口、一次按逐字 ID），第 3 次起换通道不换措辞；取回执后以其点名的绑定做一次下游一致性核对即收口。与 lineage-bind 卡的分界：记录在流内走那张卡，记录落在空窗走本卡。
aliases: 续跑时事件流断档找不到原始申请, 审批通过后取签发回执来恢复绑定, 事件流有空窗还能不能接续提权, 拿回执当权威依据不翻旧账, 找不到原始命令怎么安全续办
status: candidate
source_model: glm/glm-5.3-flash
source_episode_refs: episode:4d443578-66bf-4154-b0ef-0dd286411702:9006:45031dd53fc02599e6c6
evidence_refs: learning:learn:1d46be9b78de
created_at: 2026-12-11T21:08:26.807281+08:00
updated_at: 2026-12-11T21:08:26.807281+08:00
---
## Trigger
人工批准的提权续跑消息点名 request_id；按 lineage 恢复绑定时，定点检索已显示提交记录落在事件流空窗内（相邻事件跨过提交时段且窗口内无该记录），而该 request_id 的结果通道等待动作已在 trace 中可见。

## Discriminator
三个当时已知事实的合取：① 续跑消息本身禁止消费一次性令牌与重放命令；② 本 lineage 约定流程卡写明该类请求的接收动作是『结果通道等待取签发』；③ trace 中已存在与 request_id 逐字匹配的等待记录。三者共同说明：一次合法接收动作取回的签发回执（逐字点名 verify_ref 等绑定值）就是权威绑定，继续在断流里考古原始命令无增量。

## Short path
- 开局一次批量恢复：task_state 读 + 一次按窗口的 event_stream + 一次按逐字 request_id 的 search_records，同时读出约定流程卡。
- 若 lineage 记录命中 → 按既有 bind-from-lineage 卡恢复原始动作/有效期，本卡不适用。
- 未命中且空窗可见时，lineage 侧定点检索上限 2 次（一次按窗口、一次按逐字 ID）；第 3 次起换通道不换措辞。
- 一旦 trace 可见该 request_id 的等待记录（或约定卡指明接收动作），直接执行该接收动作一次，取签发回执。
- 以回执点名的绑定（如 verify_ref=lane:sha）为键做一次下游一致性核对（台账/队列/git head），随后收口汇报。

## Stop conditions
- 签发回执逐字点名绑定且自述无需重放命令/无需 host-grant → 绑定恢复完成，停止一切流内考古。
- 下游一致性核对通过与回执一致 → 任务收口，出报告。
- 结果通道仍返回 pending/未决 → 不无限等待，登记有界兜底并上报，不重放任何原命令。

## Verification
- 回执来自约定结果通道，其点名的绑定值与权威台账/队列登记逐字一致。
- 回执类型条款与续跑消息禁令相容：无令牌可消费、无命令可重放。
- 全程未重执行『原命令』、未消费任何一次性令牌（回执与审计可证）。

## Counterexamples
- 事件流完整包含该请求的提交记录（无空窗）→ 不跳过绑定恢复直接取回执：原始范围/有效期仍需先读（可能已过期或被超越），走既有 lineage-bind 卡。
- 该提权类别的接收动作是取回即执行（如一次性令牌签发、须重发受控命令）且绑定缺失 → 结果通道回执不能替代绑定恢复；应向用户/Host 请求带明确范围的重新签发。
- 只是第一次检索未命中、空窗尚未证实 → 先做一次逐字 ID 定点确认再决定换通道，不得立即跳到结果通道或开始换措辞广搜。
