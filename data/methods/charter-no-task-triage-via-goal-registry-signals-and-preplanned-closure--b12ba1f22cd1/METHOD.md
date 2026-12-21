---
method_id: charter-no-task-triage-via-goal-registry-signals-and-preplanned-closure--b12ba1f22cd1
name: charter-no-task-triage-via-goal-registry-signals-and-preplanned-closure-route
description: 纯授权/持续执行章程、无具名任务、本会话本地探针（活动goal/task state/自主授权/可恢复证据）全空时，以协调状态的 goal 注册表为发现面，并把每行三段信号当工作集：owner=self/other 预告簿记收口能否本会话直写（other=必被拒且委派需受管人工授权→收口结局=help_request 投 owner+用户单条动作）；last_cp 是待逐项核对的完成断言簇（用权威审计/部署面一次核对，不散查）；门禁行（如缺自报 evidence_refs 空图 fail-closed）预告 complete 本就被挡。多候选取 checkpoint 最近且最接近完成者；无法排序就如实报歧义。本会话只在自有可写面推进：权威核验、可清理冒烟、自有 task-state 存证。收口路由在读完归属/门禁行时就设计好并预先投递，而不是等跨会话写被拒后才补救。
aliases: 只给了自主授权没派具体活儿，从哪查起, 目标属于另一个会话时怎么验证和交接, 检查点自称已发布上线，怎么独立证实, 写别的会话的目标被工具拒了怎么善后, 开局先查本地状态还是协调面板
status: candidate
source_model: minimax/DeepSeek-Flash
source_episode_refs: episode:068f700c-1a64-4f60-97f2-6d84edb963dc:0:a71ec1edb6fbc3b1d53a
evidence_refs: learning:learn:25619e534297
created_at: 2026-12-19T17:08:11.252815+08:00
updated_at: 2026-12-19T17:08:11.252815+08:00
---
## Trigger
用户消息是纯授权/持续执行章程（不含具名任务、goal id 或工件路径），且本会话本地探针 get_goal/task_state/autonomy_status/list_evidence 全部返回空或无活动授权。

## Discriminator
协调注册表行在规划任何动作前就同时给出三段信号：(1) owner=other(会话id)——预告跨会话簿记写必被拒、委派需受管人工授权；(2) last_cp——含'已并入 main/已发布 generation N'式完成断言；(3) 待补证据门禁行——'缺自报 evidence_refs，空图 fail-closed，证据补齐前不得 complete'。goal 全卡再逐字写明'跨会话写将被拒绝'。三段信号全部先于任何收口写尝试可见，可直接当合同预告使用。

## Short path
- 章程要求先读本地已有 Goal/task state → 本地四探针全空后，一次协调状态调用取 goal 注册表；不再对 evidence 库/收件箱/事件流做宽枚举来找'该做什么'
- 按行内 owner/last_cp/门禁三段信号做接续分诊：选 checkpoint 最近且声称接近完成的那个 goal；多候选无法排序时如实上报歧义，不为分诊深读每个候选的全卡和任务图
- get_goal 读选定 goal 全卡，把归属警告与门禁行当合同预告，当场设计收口结局：owner=other → 实质核验做完后把证据打包 help_request 投 owner，并把用户唯一动作压缩成一句可粘贴指令
- 用权威部署/审计面一次核对 last_cp 的断言簇（verified_generation/verified_outcome/effective_lag 逐服务齐备即通过），而非逐条散查或采信检查点自述
- 章程完成标准要求用户路径时，做可清理的真实冒烟（含新错误码分支），测试产物按记录精确回收
- 收口按预设结局执行：help_request 携带全部证据投 owner；至多一次跨会话写探测以取得权威拒绝 reason_code 作边界证据；然后以核验报告+用户单条动作收束

## Stop conditions
- 注册表选定 goal 的 last_cp 断言已被权威回执逐项证实，且用户路径冒烟通过、测试产物已清理
- 收口路由已有真实投递回执（help_request id 在手），用户唯一动作已明确；本会话可写面无剩余动作
- 多候选 goal 无法按 checkpoint 新鲜度/完成度排序 → 不猜测不深挖，如实上报歧义等待裁决

## Verification
- 每条完成断言对应一条具名权威回执（审计面的 verified_generation/verified_outcome、合并回执、HTTP 冒烟回执），不得以检查点自述或文字声明代替
- 收口路由必须留投递回执；被拒的跨会话写要记录权威 reason_code 作为边界证据，不得绕行或虚构授权
- 注册表是 best-effort 快照：行动前与 get_goal 权威卡核对归属/状态一致性，冲突以权威卡为准

## Counterexamples
- 本会话本地已有活动 goal 或 task state（四探针非空）→ 直接续本地工作，注册表分诊不适用
- goal 为 self-owned 且 evidence_refs 已齐 → 走正常 checkpoint/complete 收口，无需路由到 owner
- last_cp 是纯程序性 checkpoint 且无权威审计面可核对 → 明确标注'未独立复验'，不得当作已验证继续收口
- owner 会话已死亡/长期不响应且无受管授权路径 → 不套用'投递 owner+用户单动作'结局，转既有死 owner 收口经验
- 用户消息本身带具名任务/工件（非纯章程）→ 沿具名线索直取，不需要注册表分诊
