---
method_id: classify-gate-denial-controllability-stop-on-identity-mismatch-f77d220abc37
name: classify-gate-denial-controllability-stop-on-identity-mismatch
description: 准入/资格闸返回终态 DENIED 且 reason 为无参数提示的符号码时，先按可控性分类再行动，不默认重试：把 reason 原串在当前工作树闸实现内精确 grep，直读判定点，提取被比较的操作数。操作数是调用方可控参数→按合同差分单次修正重发；是瞬时抖动且未被禁止→有界重试；由派单池/运行时路由/配置决定（如 reviewer 派单模型 vs provider 自报身份的 fail-closed 比对）→重试注定复现同一拒绝，用户明令不重审不改配置时立即受阻终态收口：保留已通过的只读核验，明确被闸动作未执行（job_id/exit_code/日志均不存在），附机制源码引用与运营者侧修复项（如把已验证身份一致的模型放入池首位），移交主统筹。
aliases: 审查子代理跑完的报告不作数, 模型池首位派单被路由换掉了, 资格 DENIED 之后怎么收口, 要不要重新提交一次审查申请, 审查通过但签发被拒
status: candidate
source_model: glm/glm-5.3-flash
source_episode_refs: episode:1aea9a62-4f51-4206-bd31-71698aadd93b:0:21a9789a72aed2485238
evidence_refs: learning:learn:1e2f74ba47b9
created_at: 2026-11-28T15:09:58.196399+08:00
updated_at: 2026-11-28T15:09:58.196399+08:00
---
## Trigger
受管审查/准入闸对已受理申请返回终态 DENIED，reason 为符号码（*_mismatch / *_unattested 类）且不含可修正字段；或受理回执打印的 reviewer 派单模型与任务预先认证为『真实身份一致』的可信模型不一致。

## Discriminator
deny 判定点中被比较的双方均不在调用参数控制范围内：expected=派单池首位模型（受理回执已逐字打印 deepseek-v4-flash），observed=provider 运行时自报身份；而任务文本在派单前已认证另一个模型身份一致。两条事实在进入等待期之前即可预测：该 fail-closed 比对将拒绝，且重试无法改变运行时路由。

## Short path
- 收到 DENIED：只记录 reason/child_id/candidate_sha256，不重发同一申请
- 用 reason 原串在当前工作树的闸实现内精确 grep，直读判定函数，提取被比较的操作数
- 按操作数可控性分流：调用方可改→单次合同差分重发；瞬时抖动→检查用户是否明令禁止重试；派单/路由/配置决定→运营者侧
- 用户显式禁令（不要反复重审/不改配置）压过闸回执内嵌的通用 retry 指引
- 受阻终态报告：保留已通过的只读核验，标注被闸动作的 job_id/exit_code/日志为『未执行/不存在』，附判定函数与行号引用、运营者侧修复项，移交主统筹

## Stop conditions
- 拒绝原因、机制与运营者侧修复路径均已取得，且用户指令明令禁止重试/改配置/绕过
- 闸源码已确认重试必然复现同一 fail-closed 判定

## Verification
- 报告内引用判定函数与行号（expected/observed 比较的精确位置）
- 逐字引用受理回执字段（child_id、candidate_sha256、reviewer_model）与 DENIED reason
- 报告明确区分『已核验』与『未执行』：被闸命令的 job_id/exit_code/日志路径标注为不存在，不得留空或臆造

## Counterexamples
- reason 指向调用方可控参数（如 kind 不接受 scope=patch、缺必填字段）→ 属合同差分，单次修正重发，不升级运营者
- 拒绝属瞬时抖动（429/超时；entitlement 走完列表的除外）且用户未禁止重试 → 按闸策略有界重试即可
- 审查实际完成且回执 PASS、身份核验一致 → 正常消费资格继续被闸动作，无需拒绝处理
- 沙箱对某个具体访问路径报 EPERM → 退役该路径改用替代工具，与闸的语义无关，不套用本卡
