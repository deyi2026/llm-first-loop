---
method_id: pin-child-terminal-answer-contract-to-downstream-gate-before-termination-1abdd533790f
name: pin-child-terminal-answer-contract-to-downstream-gate-before-termination
description: 委派子代理且其终答会被下游机器校验门禁消费时，输出格式合同是派工规格的一部分，不是事后补救项。派发回执里已写明终答形态（结论为 JSON、findings 数组、需真实终态）时，就把该要求逐字写进任务书；child 已在运行且简报缺合同时，轮询回执明示可 agent_message steer，用一条纠偏消息在终态前钉死格式。成功但格式不合规的终答无法作为有效回执，会作废整轮 child 工作（全部工具调用、token、轮询），触发确定性整轮重派。一条 steer 消息的成本比整轮重审低几个数量级。
aliases: 子代理终答必须是纯JSON别夹文字, 派活时把回执格式要求写进任务书, 审查结论格式不合规被退回整轮重跑, agent_message终态前纠偏输出格式, 终答要能被下游门禁解析才算有效回执
status: candidate
source_model: minimax/DeepSeek-Flash
source_episode_refs: episode:ee36137f-821a-4f95-ade3-ac4afedc7845:151:251fc2fbf233c0f92a82
evidence_refs: learning:learn:48ca7690c852
created_at: 2026-12-21T12:20:36.017833+08:00
updated_at: 2026-12-21T12:20:36.017833+08:00
---
## Trigger
派发子代理（merge_review_start 类 child 工具）且回执明示其终答将被下游结构校验工具消费（要求单一 JSON 对象/结论 JSON/findings 数组），而派工任务书尚未写明输出形态要求时。

## Discriminator
派发与轮询回执里当时已可见的合同事实：工具回执把 child 结论描述为 JSON（'在该子代理结论 JSON 的 findings 数组里'），非终态轮询回执明示'可 agent_message steer'——即终态前仍可用一条消息钉死输出形态；下游 gate 对终答做确定性结构校验（拒绝码 review_not_structured，提示终答不是单个 JSON 对象即无效回执）。

## Short path
- 读派发回执，提取下游消费方对终答的格式要求：单一 JSON 对象、必含字段（verdict/findings/lane_id/base_sha/head_sha 等）
- 把该要求逐字写进子代理任务书：终答必须只是单个 JSON 对象，无前后文字说明
- 若 child 已在运行且简报缺合同，用一次 agent_message steer 在终态前补钉格式，而不是等结果出来再赌
- child 终态后先自查终答可解析为唯一 JSON 且含必需字段，再调用下游 gate
- 自查通过才发起 verify_receipt_request 类签发/审批调用

## Stop conditions
- child 终答为合法单一 JSON 且含门禁校验的命名字段 → 直接走下游调用
- 下游返回命名拒绝码 → 按回执的确定性指引处理（本集为重新 merge_review_start），不对同一调用盲目重试
- 回执未给出任何格式合同且无处可查 schema → 无法预钉，先定位合同来源或显式接受重派风险

## Verification
- child 终答可被 JSON 解析为唯一对象、无前导 prose，且包含下游校验的必填键（verdict、findings、lane_id、base_sha、head_sha）
- 下游门禁发出审批单/accepted 回执，证明该终答被当作有效回执接受，未触发重派

## Counterexamples
- 下游消费方接受自由文本、回执未声明任何结构合同时，不要强加 JSON（prose 终答本可合格）
- child 已终态且终答不合规、无 steer 通道时本方法失效，只能按拒绝回执的确定性补救路径走
- 终答由父代理自己解析消费（无独立 gate 校验）时，父代理可自行抽取 JSON 块，无需把严格性前置到任务书
- 所需 schema 完全未知且派发/文档回执均未给出时，钉不住未知格式，应先找合同再派工
