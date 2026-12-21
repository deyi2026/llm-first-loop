---
method_id: approval-consumed-resume-run-state-work-order-no-rescan-3cff67697762
name: approval-consumed-resume-run-state-work-order-no-rescan
description: 人工批准的提权 resume 到达时，若本 lineage 持久化状态里该请求单号已绑定消费终态（verify_ref=lane:sha、队列 merged、lane merged），授权侧即无剩余未知量，resume 只是中断管线的接续触发器：状态『下一步/待办』段就是完整工单，逐项定点执行（查点名 job 终态→按其判定规则 merge→同步 main→按 id 裁决待办任务并绑定证据）。不要再对证据库/事件流做检索、枚举或水合去重新推导状态已载明的事实——此类命中只是同一权威状态文本的 currentness=unverified 摘录副本，徒增调用且证据质量更低。与『绑定请求后执行接收动作』互补：那条管授权侧还有未闭合增量，这条管授权已闭合、只剩工单执行。
aliases: 审批已落账的续跑照单执行, 提权恢复别再全域翻找, 照下一步清单接着干, 续跑只认状态工单, 恢复跑先核落账再动手
status: candidate
source_model: minimax/DeepSeek-Flash
source_episode_refs: episode:5678b03f-10ec-4369-ba9c-3293d8263186:4093:cd9f43cfb03b125f9ab9
evidence_refs: learning:learn:7dcb8ac86bda
created_at: 2026-12-20T16:42:46.564655+08:00
updated_at: 2026-12-20T16:42:46.564655+08:00
---
## Trigger
带请求单号的人工批准 resume/续跑到达，且本 lineage 的持久化状态记录可一次直读：其中既见该单号已挂账到消费终态，又见『下一步/待办』段逐字点名剩余工单（job/PR/命令、判定规则、待办任务 id 清单）。

## Discriminator
状态原文中该单号已绑定 verify_ref/merged 终态 ⇒『这是哪个授权、授权侧还有什么动作』两个未知量已闭合；剩余工作完全由状态工单枚举，无需任何第二来源确认。此时任何开场检索只会命中同一权威文本的低质量副本。

## Short path
- 直读状态记录一次：用 resume 单号在状态中核对 verify_ref/队列终态绑定，判定授权侧是否已闭合
- 已闭合 ⇒ 把『下一步/待办』当完整工单，从第一个未完项开始：对点名 job/PR 做一次终态检查
- 按工单自带判定规则执行（如全绿→merge→同步本地 main），每步结果对账回工单点名对象
- 工单点名的待办任务按 id 定点读取、逐条裁决并绑定证据；全程不发起对状态已载明事实的第二次来源读取

## Stop conditions
- 状态工单全部执行完（检查全绿、合并落地、main 已同步、各待办裁决并绑定证据）→ 收尾报告
- 工单某点名对象读取失败或与状态矛盾 → 只对该对象定点排查，不回退为全库扫荡
- 单号在状态中未挂账/绑定不明，或状态带过期/代际标记 → 本方法不适用，转授权绑定/接收定基类方法

## Verification
- 开场到第一个工单动作之间没有任何对同一事实的第二来源读取（无证据库检索/事件枚举/水合重取）
- 单号-verify_ref 绑定与状态原文逐字一致后才判定授权已闭合
- 每个执行结果能在工单点名对象上对账（合并提交出现在 PR/main、job 终态、源任务证据绑定齐全）

## Counterexamples
- 状态带过期/代际标记（applies_to_current_run=false 类）或其签发断言晚于 resume 的批准事件：断言降级为待重定线索，需一次权威接收动作再定基
- 单号在状态中尚无 verify_ref/终态绑定：授权侧未知量未闭合，先做请求绑定与接收动作，不能当纯续跑直线执行
- 极简续跑（如只有『继续』）且无活动 goal/状态记录：没有工单可执行，应走首次检索回执给出的权威文档指针做发现
- 点名检查出现失败/超时等异常终态：进入诊断分支处理，而非继续直线执行工单
