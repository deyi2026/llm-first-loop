---
method_id: divergent-gate-denial-code-localizes-missing-run-credential-layer-cd6166300c9f
name: divergent-gate-denial-code-localizes-missing-run-credential-layer
description: 受管交付 run 被多数工具类同一 scope 类 unauthorized 码（如 *_only）拒绝、用户断言某凭证仍有效并要求核验实际可消费资格时，唯一有信息量的探针是用户点名的受管写入，做一次即可：其与背景码不同的具名拒绝码本身就是定位信号——它命名本 run 缺失的凭证工件（如交付回执），而已知有效凭证（已签发 verify_ref、精确 head 独审 PASS）不在被拒维度，故不重派审查、不重申请签发、不改参数重试；写入被拒回执不含队列项或状态字段，证明拒绝发生在 gate 层、先于状态变更，不可逆成本为零。终局产出：只针对缺失层的最小升级申请＋解锁后既定动作序列。全入口完全同码的情形不适用（属统一拒绝=run 级门控，直接停止报告）。
aliases: 同一个门把所有调用都拒了但有一个码不一样, 交付门拒绝但凭证还在有效期怎么办, 提交被拒没返回队列项算不算白费一次, 怎么从拒绝码看出缺的是哪层授权, 统一拒绝下还要不要再试一次写入
status: candidate
source_model: minimax/MiniMax-M4
source_episode_refs: episode:b1b4c701-deed-4ab9-a568-4081ef5bd884:1930:29b9fc77f6d3b578d908
evidence_refs: learning:learn:3d9e47b2b92f
created_at: 2026-12-07T13:18:18.751329+08:00
updated_at: 2026-12-07T13:18:18.751329+08:00
---
## Trigger
续跑/受管交付 run 中：多数工具类返回同一 unauthorized scope 类拒绝码（如 *_only），用户断言部分凭证已签发且仍有效，并明确要求核验现行入口实际可消费资格；唯一被探的受管写入入口返回一个不同的具名拒绝码（如 *receipt_invalid 类）。

## Discriminator
所有拒绝共享同一门级特征（unauthorized + 相同门类前缀）且 reason 是 scope 类（*_only）而非参数类 → 全部是 run 级门控声明而非逐调用错误；唯一分歧码命名的是缺失/无效的凭证工件类型，而已知有效凭证不在被拒维度；写入被拒回执不含队列项 id/状态字段 → 拒绝先于状态变更，未消耗不可逆项。

## Short path
- 登记用户断言的已知有效凭证（已签发且新鲜的 verify_ref、精确 head 独审 PASS）→ 唯一未知量：本 run 实际能消费哪些资格
- 每个工具类只探一次；两三个调用返回同一 scope 类码即判定 run 级锁定，不再重复读探针
- 按用户点名做且只做一次写入消费探针（带已签发凭证与用户核实过的精确 sha）→ 未知量：写入路径被哪一层拒
- 逐字读分歧拒绝码：它命名缺失工件（交付回执）→ 判定 verify_ref/lane 状态/调用参数均非原因；核对回执无队列项 → 零不可逆消耗
- 读取仍可达的既有证据（子代理回执）确认独审 PASS 对精确 head 仍有效；不重派审查、不重申请签发
- 终局报告：只申请缺失层（有交付凭据的 run 或 Host/Owner 代执行），附解锁后既定序列（先读队列账本→单次 submit→R9→confirm）

## Stop conditions
- 分歧码属参数/绑定类（命名缺失字段、sha/格式不符、凭证过期）→ 转为按码修复的逐调用重试，不套用本方法
- 写入探针成功返回队列项 → 资格可消费，直接进入正常 confirm/done 序列，停止诊断
- 已确认拒绝为 run 级且回执无状态变更 → 停止进一步探针，产出最小升级申请

## Verification
- 逐字对比每个拒绝回执的 reason 类别：scope/凭据类（*_only、*receipt_invalid）vs 参数类（字段、绑定、格式）
- 在被拒写入的回执中确认无队列项 id/状态字段，排除不可逆消耗
- 最终报告中未重复申请已被证明有效的凭证、未重派对精确 head 的审查

## Counterexamples
- 分歧码是参数类（verify_ref 格式/过期、base_sha 与 lane 记录不符、缺 expected_version）→ 这是本次调用与合同的差分，应修复后重试，不属于 run 级定位
- 所有入口（含写入）返回完全相同的拒绝码 → 无定位信息，属『统一拒绝=run 级门控，停止并报告』情形，无需写入差异化探针
- 要裁决的是他会话/上游凭证能否被本会话复用，且本会话有 fail-closed 资格探针 → 用资格三事实合成裁决，不是拒绝码定位问题
- 上游根本不存在任何已签发凭证 → 是凭证缺失，应走正式签发链，而非解读 run 门拒绝码
