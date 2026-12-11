---
method_id: reuse-passed-review-via-obligation-receipt-chain-not-rereview-or-verbal--a3975a1bdcd0
name: reuse-passed-review-via-obligation-receipt-chain-not-rereview-or-verbal-approval
description: 当门禁只读回执报告当前精确候选已有有效独立审查 PASS（state=pass、*_pass_use_trusted_reuse 类 reason_code、具名 child_id 与恢复入口文字）时，'如何把人工批准变成可签发凭证'的候选分支被一次读取缩成一条具名两跳链：先 merge_review_start(action=start) 接续原审查，再 verify_receipt_request 申请签发，随后有界等待收 verify_ref。用户口头'已批准'若无法绑定到具体 request_id，只是'人工动作可能已发生'的触发信号，本身不是凭证：不直接采信、不跳过签发链、不用本地验证替代独审、也不因求稳重派审查。PASS 证据在候选身份不变时持久有效（含重启）；身份变化或义务非 pass 时整条链作废。
aliases: 审查已经过了还要不要再审一次, 用户说批了到底算不算数, 现成的审查结论还能不能用, 免重审直接申请签发, 人工批过了怎么拿到正式凭证
status: candidate
source_model: minimax/MiniMax-M4
source_episode_refs: episode:b1b4c701-deed-4ab9-a568-4081ef5bd884:1874:c28d377c3d2448e1ab95
evidence_refs: learning:learn:282ebdc179f5
created_at: 2026-12-07T12:55:37.899056+08:00
updated_at: 2026-12-07T12:55:37.899056+08:00
---
## Trigger
用户以无凭据的一句话（如'已批准'）宣称人工批准已完成，任务是把已过独审的候选推进到需要 Host 签发凭证的下一步；本 run 工具面被 run 级门禁部分限制，历史审批绑定不可直接读取。

## Discriminator
动手前可取的只读 plan/status 回执中的 independent_review_obligation 字段：state=pass + *_pass_use_trusted_reuse 类 reason_code + 精确 child_id + 恢复文字（指明复用入口并禁止本地验证替代）。它当时就把'重审 / 本地验证替代 / 采信口头批准'三个分支缩成一个可验证下一跳；同时口头批准在 history 不可读时无法绑定 request_id，判为不可直接采信。

## Short path
- 先读 merge_review_start 的完整 Schema，再发只读 plan；未知量：当前精确候选的义务状态与恢复入口是什么。
- 回执 state=pass 且具名 child_id → merge_review_start(action=start)；核对回执为'接续原审查'而非新派。
- verify_receipt_request(lane_id, child_id) 取得 request_id；未知量：人工批准是否已发生。
- 有界等待签发结果（等待预算≤管道上限，超时按原语义重发收集而非换参数重试）；Host 签发 verify_ref。
- 凭证到手即停止凭证获取；后续动作被 run 级凭据拒绝时按拒绝码归类精确上报，不换措辞/参数盲重试。

## Stop conditions
- 签发回执给出 verify_ref（格式与下游工具文档 lane_id:base 前8 一致）→ 凭证获取结束。
- plan 回执义务非 pass（含 *_rereview_required / must_settle / unknown_after_restart / 已过期）→ 不复用，按其 recovery 另走正规路径。
- 口头批准可绑定到仍在有效期的既有 request_id → 不新建请求，只对该请求收令牌。
- 复用链入口与历史查询全部返回同一 run 级拒绝 → 判定为 run 门控声明，停止并报告。

## Verification
- merge_review_start 回执确认接续的是回执点名的原 child_id，未新派审查。
- PASS JSON 的 head_sha 与当前候选精确一致；绑定旧 head 或旧指纹的证据不混入。
- verify_ref 与签发回执逐字一致，并满足下游提交工具文档的格式要求。
- 最终报告不把口头'已批准'计为已签发凭证，并如实标注哪些门禁步骤实际未发生。

## Counterexamples
- 义务状态为 REVISE/FAIL/已过期/重启后未知：复用链不存在，须先修复或查原 child 终态后正式重审。
- 现成 PASS 绑定的是旧 head 或旧指纹（非当前精确候选）：跨身份复用无效，须对新身份重走审查链。
- 用户口头批准与账本身份不符（如给出错误的 lane/GOAL 标识）：以工具回执身份为准并明确更正前提，不按用户给的标识行动。
- 系统没有持久审查证据或义务回执字段：本方法无判别面，退回常规先审后签流程，不得凭口头批准签发。
