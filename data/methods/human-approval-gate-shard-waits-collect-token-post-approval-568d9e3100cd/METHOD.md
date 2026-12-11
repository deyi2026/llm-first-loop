---
method_id: human-approval-gate-shard-waits-collect-token-post-approval-568d9e3100cd
name: human-approval-gate-shard-waits-collect-token-post-approval
description: 人工在浏览器批准后才签发凭证的接线任务中，挂起回执已表明 release 条件是外部人工动作（时延无上界）且已登记审批接续。此时对凭证收集型阻塞工具（escalation_wait 类）发起开放式等待会撞工具管道超时上限（本集实测 60s），产生工具失败与重复调用。正确做法：先向用户报告 request_id 与冻结有效期，用不超过管道上限的分片等待（如 50s 分片或普通 wait）间歇轮询；分片回执『仍为 pending』只重置等待，不重复开放式阻塞；一旦出现已批准/接续唤醒信号，再发起凭证收集调用，此时立即返回签发令牌，随后 CAS 登记。与既有异步子代理轮询方法互补：那条管子代理结算节奏，这条管人工门禁令牌收集。
aliases: escalation_wait 60秒超时怎么办, 人工审批一直没批准怎么等, 审批挂起后分片等待, 签发令牌收集时机, 浏览器审批轮询节奏
status: candidate
source_model: glm/glm-5.3-flash
source_episode_refs: episode:1598e0e4-1823-42dd-a1de-d019bb3e79ce:612:dc677dcb23b76bd9649b
evidence_refs: learning:learn:6f49898f82b4
created_at: 2026-12-02T23:22:17.844023+08:00
updated_at: 2026-12-02T23:22:17.844023+08:00
---
## Trigger
任务合同要求在人工浏览器批准（verify_receipt_request 类挂起回执）之后，通过阻塞式等待工具取回签发凭证；回执明示审批方是已登录人工，且已登记原 Goal 的审批接续。

## Discriminator
发起阻塞等待之前挂起回执已给出的两处事实：①『请在已登录 LFL Web 审批』——release 条件是外部人工动作，时延无上界；②『已登记原 Goal 的审批接续』——批准后有接续/唤醒机制。无上界的人工时延加开放式阻塞调用，意味着该调用时长不可预估，必然可能超过工具管道的硬超时上限。

## Short path
- 读挂起回执，提取 request_id、审批冻结有效期、审批通道（人工浏览器）与『已登记审批接续』标志
- 立即向用户报告 request_id 与有效期，提醒人工在冻结窗口内批准
- 用不超过管道上限的分片等待（如 50s 分片或普通 wait）间歇等待；『仍为 pending』回执只重置分片，不重发开放式阻塞
- 回执出现已批准/审批接续唤醒信号后，发起一次凭证收集调用（escalation_wait），此时立即取得签发令牌（verify_ref）
- 以 CAS 参数把令牌登记进 lane（version 递增），停止

## Stop conditions
- 凭证收集调用返回已签发的 verify_ref，且 CAS 登记回执确认生效
- 审批冻结窗口过期、申请转终态 failed：停止等待，报告需重做 merge_review_start 后重新申请
- 用户明确改道或撤销审批请求

## Verification
- 签发令牌与挂起回执的 request_id/lane 绑定一致，且来自 Host 专用签发路径（不用 host-grant 等旁路伪造）
- lane CAS 更新回执 version 递增、status/head 符合预期
- 本 run 内同一等待调用不再触发管道超时失败

## Counterexamples
- release 条件是确定过程（异步子代理结算、定时到期）而非人工动作：契约指明一次阻塞调用到位时直接调用，无需预分片——那属既有子代理轮询方法管辖
- 系统明确提供『批准后由队列自动唤醒当前 run』且允许直接结束回合：分片等待冗余，让渡控制权即可
- 阻塞工具本身无管道超时上限（回执/文档声明可长阻塞）或签发方是自动系统而非人工：一次开放式调用即可
- 审批已在等待期间完成、下一次收集调用立即返回令牌：不再继续分片
