---
method_id: escalation-resume-bind-request-via-lineage-task-state-then-receiving-act-a139facf8a4c
name: escalation-resume-bind-request-via-lineage-task-state-then-receiving-action
description: 收到带 request_id 的人工批准续跑消息时，先从本 lineage 自己的事件流/持久化 task_state 恢复该 request 的权威绑定（原始动作、有效期、预设接续路径），再执行预设的接收动作；不做跨库关键词扫荡或文件系统台账搜寻。消息中的『不含执行授权/不得重放』禁令按解析出的提权类型解读：禁止的是重执行/消费令牌类动作，不禁止结果通道上的接收动作（如等待签发回执并取 verify_ref）。取得终态回执后按 CAS 版本挂账，再推进下游队列。绑定关系与下一步在本 lineage 自己写下的状态里已经存在，恢复一次即可同时闭合『这是哪个授权』和『还剩什么动作』两个未知量。
aliases: 人工批准通知来了怎么继续, 续跑消息只给了个单号不知道内容, 审批通过后取回执的下一步, 恢复会话先翻自己的任务状态, 安全警告会不会卡住正常收尾, 提权单号对不上原始申请
status: candidate
source_model: glm/glm-5.3-flash
source_episode_refs: episode:4d443578-66bf-4154-b0ef-0dd286411702:1210:5bdad10981b6f4a5a9e3
evidence_refs: learning:learn:4d81b8586bb4
created_at: 2026-12-09T16:35:10.464656+08:00
updated_at: 2026-12-09T16:35:10.464656+08:00
---
## Trigger
续跑/批准类 resume 消息携带裸 request_id，该 request 由当前会话或其直接前驱发起（事件流可按会话 scope 检索），消息附安全禁令（如不含执行授权、不得重放）但未说明 request 的原始内容与剩余事项。

## Discriminator
对事件流做一次会话内过滤查询后，首条命中即是晚近的 task_state 保存，其摘要已点名该 request 对应的已发起动作（如『已提交人工签发』）。此刻权威绑定已被定位：恢复这条状态即可拿到 request→原始授权映射、有效期窗口和批准后的唯一预设下一动作，无需再向记录库全类扫荡或做文件层台账发现。

## Short path
- 解析 resume 的 request_id 与禁令条款；未知量：该 request 对应哪个原始授权、还剩什么未做。
- 对事件流做一次 scope=当前会话、按 request_id 过滤的查询；未知量：本 lineage 内是否存在权威绑定记录。
- 直接恢复查询命中的最新 task_state；从中取 request→原始动作绑定、有效期、预设批准后路径——身份未知量就此闭合。
- 核对当前时间在有效期内，调用预设的接收动作一次，取得终态回执（已签发/拒绝/过期）。
- 按回执以 CAS 版本更新把凭证挂账，再提交下游队列/机检；不再发起新的发现动作。

## Stop conditions
- task_state 已绑定 request_id 并给出预设接续路径——停止一切再发现
- 接收动作返回终态（已签发/拒绝/过期）——停止等待
- 有效期已过仍未收到终态——切换到状态中预设的 fallback（重发签发请求），不再等待
- 恢复的状态与 resume 的 request_id 不一致或已被更新的状态取代——回到再发现，按最新权威记录裁决

## Verification
- 恢复 state 内的 request_id 与 resume 消息逐字一致，且当前时间落在其有效期窗口内
- 接收回执的 request_id 及绑定对象（lane、base、child）与 state 记录完全一致
- 全程动作可审计地不触及禁令类：无令牌消费、无命令重放，仅含状态恢复、结果接收与挂账

## Counterexamples
- request 由其他会话/工作区发起、本 lineage 无持久化状态可恢复——此时台账/文件层再发现是必要第一步，本方法不适用
- 解析出的提权类型是命令执行/一次性令牌类授权——禁令确实禁止重放与消费，不存在接收通道，应如实回报 Owner 而非自行『接收』
- resume 消息带有与预设路径冲突的新指令或新的授权范围——以新指令为准，不机械执行旧 state 里的预设动作
- 最新 task_state 显示该 request 已被重发或取代（新旧单号并存）——不得按 resume 携带的旧单号等待，须先消解单号版本再行动
