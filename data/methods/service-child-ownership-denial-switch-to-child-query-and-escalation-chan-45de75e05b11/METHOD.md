---
method_id: service-child-ownership-denial-switch-to-child-query-and-escalation-chan-45de75e05b11
name: service-child-ownership-denial-switch-to-child-query-and-escalation-channel
description: 闸门服务发起的子审查/子任务，其回执被资格工具以所有权类原因码（如 *_not_owned）DENIED 时，该原因码是注册表指针：子代理登记在发起服务的名下，调用方永远无法通过这项资格检查。不要改参重试、不要重新派生、更不要自造回执；以启动回执自述的结论格式为锚，经通用子代理查询通道有界等待轮询至终态，门禁满足后改经该服务的 escalation/审批通道取得人工签发与权威 verify_ref。先对拒绝原因做四分：可补字段/策略HOLD/所有权辖属/瞬时，本卡只裁决第三类。
aliases: 合并审查子代理不归我, 回执被拒怎么走, 审查结果在子代理结论JSON, 合并闸门状态轮询, 人工批准后发起签发
status: candidate
source_model: glm/glm-5.3-flash
source_episode_refs: episode:90c63e89-f509-4036-b59a-5073aa5eb5e5:5141:eac5f60f1990c57fda27
evidence_refs: learning:learn:cc7858042477
created_at: 2026-11-27T19:01:57.431374+08:00
updated_at: 2026-11-27T19:01:57.431374+08:00
---
## Trigger
闸门/审查服务的 start 调用返回服务持有的 child 后，对该 child 调用自有子代理路径的回执/资格工具被 DENIED，且原因码属所有权辖属类（如 review_child_not_owned），而非缺字段、非瞬时错误、非策略风险分级 HOLD。

## Discriminator
拒绝原因把失败的资格维度点名为『child 归谁所有』，且启动回执当时已自述该 child 是服务代跑的独立审查、其结论以子代理结论 JSON+真实终态结算——两条当时已知事实共同说明：该 child 在发起服务的注册表里，自有回执工具不可通过，状态与签发都要走服务侧通道。

## Short path
- 先把拒绝原因码机械四分：可补字段→合同补发；策略HOLD→读守卫源码取等价动作；所有权辖属→本卡；瞬时→有界退避重试。
- 未知量：child 归谁、状态哪里可读。启动回执已自述结论格式与结算方式→判定归属发起服务，放弃让资格工具通过（不换参、不重发、不重派、不自签）。
- 未知量：真实终态。用通用 child 查询通道（subagent_result）加有界等待轮询至 completed/REVISE 等终态。
- 未知量：授权产物从哪来。终态满足门禁（PASS/P0=P1=0）→经该服务的 escalation/审批通道发起签发，取得 request_id 并等人工/浏览器批准。
- 未知量：签发是否权威。批准后收取权威 verify_ref 回执，逐项核对 child_id、base_sha、head_sha 与启动请求一致后报告全链并停止。

## Stop conditions
- child 查询返回真实终态且门禁满足→停止轮询，转入签发
- 终态为 REVISE/失败→原样停止上报 findings，不自行修复
- 拒绝原因分类为可补字段或策略类→停用本卡，改走对应方法
- 取得权威 verify_ref/签发回执且与请求一致→任务完成

## Verification
- 终态结论 JSON 的 child_id/base_sha/head_sha 与启动请求、lane 记录逐项一致
- request_id 与 verify_ref 来自 escalation/宿主的权威回执，而非自行拼装字段
- 全链无对资格工具的重试调用、无自造回执字段

## Counterexamples
- 原因点名可补的缺失字段/签名参数→属合同差分补发：用已知事实填值重发一次，不换通道
- 原因是对自己已授权动作的策略/风险分级 HOLD 且前提均已核验→按守卫策略HOLD路径：读源码确认设计、经权威机制执行等价动作
- child 是本会话自己派生的子代理，回执被拒→先怀疑 id/参数错误，不是注册表错路
- timeout/5xx 等瞬时签名→有界退避重试，不当作所有权错路
