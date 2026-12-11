---
method_id: gate-delegated-verdict-on-receipt-tool-trajectory-2ce6bd9c3205
name: gate-delegated-verdict-on-receipt-tool-trajectory
description: 异步子任务返回的门禁裁决（如审查 PASS，且消费该裁决将解锁下一道一次性动作：verify 签发/审批/合并）不可直接采信。先对回执自带的执行计数器（rounds、tools 数、工具轨迹列表）与任务书要求的工具行为做机械比对：任务书明确要求用指定工具检查工件，而回执显示 tools=0，则无论裁决正文写什么、子代理是否事后自我撤回，该票一律无效——不进入下游门禁动作、不计入用户要求的审查、也不再对旧 child 轮询。重发审查不算违反『已有同目标审查则复用等待』：该条款以既有审查有效为前提，零轨迹/自我否定的审查不满足前提。tools>0 只是必要条件，不证明审查深度充分。
aliases: 子代理审查零工具调用, 自我撤回的PASS还算数吗, 子代理到底有没有真看代码, 审查票凭空捏造, 子任务结论何时可采信
status: candidate
source_model: glm/glm-5.3-flash
source_episode_refs: episode:60178c68-fce2-4139-ab20-8de4cd35fa3c:6758:297dc782689bc65f5e6d
evidence_refs: learning:learn:2ed64c55e012
created_at: 2026-11-27T21:10:27.680330+08:00
updated_at: 2026-11-27T21:10:27.680330+08:00
---
## Trigger
异步子任务/门禁审查返回终态裁决，且消费该裁决会解锁下游一次性动作（verify_receipt_request、签发、合并）；委托任务书显式要求以命名工具执行检查。

## Discriminator
与裁决同一回执内打印的机械计数器（rounds/tools 数/工具轨迹列表）可与任务书要求当场比对：任务书强制『用 read_file/search_files 检查』而回执显示 tools=0/rounds=1，即为裁决无效的充分矛盾信号。该事实在消费裁决的时刻已可见，无需事后知识。

## Short path
- child 终态回执到达时，先读执行计数与轨迹列表、再看裁决正文；计数与任务书强制动作矛盾即当场判无效
- 无效票：不发起下游门禁调用（verify/签发/合并）、不计入账本为已完成审查；将作废理由（回执计数＋自我撤回文本）落 task_state
- 发起一次新的审查；对旧 child 停止轮询与等待
- 新回执到达时同样先核对 tools>0 且轨迹含命名工具，再按裁决分支：真实 PASS→进入签发流；REVISE/失败→按用户指令 HOLD

## Stop conditions
- 回执计数满足任务书强制动作（tools>0 且轨迹含被点名工具）→ 裁决可采信，进入正常分支
- 无效票已记录、替换审查已启动 → 对旧 child 的任何后续处理停止
- 裁决为 REVISE 或用户指令的失败分支 → 原样 HOLD，不发起 verify/签发

## Verification
- 回执轨迹列表的工具使用 vs 任务书强制工具清单逐项比对
- 下游回执链中不存在消费无效票的门禁调用（verify/request_id 回执均不指向无效 child_id）
- 替换审查的裁决在其回执显示真实轨迹（tools>0）之后才进入账本
- task_state 落账包含作废条目，source refs 指向旧 child 回执

## Counterexamples
- 委托任务是纯推理/综合，任务书不要求工具检查：rounds=1/tools=0 属预期，裁决仍然有效，不得机械作废
- 回执缺失计数器或平台不打印轨迹列表：机械判别器不成立，至多降级为弱证据，需另有矛盾证据才作废，不可仅凭怀疑作废
- tools>0 但审查深度存疑：本卡只排除零轨迹票，绝不反向认证『有工具调用=审查合格』，深度问题回到裁决内容本身
