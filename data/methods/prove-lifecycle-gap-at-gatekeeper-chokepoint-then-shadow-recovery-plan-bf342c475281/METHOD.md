---
method_id: prove-lifecycle-gap-at-gatekeeper-chokepoint-then-shadow-recovery-plan-bf342c475281
name: prove-lifecycle-gap-at-gatekeeper-chokepoint-then-shadow-recovery-plan
description: fail-closed 门禁型签发器对特定生命周期状态组合（lane 处于 verifying、task 已 done、lease 已过期）返回命名拒绝时：以『拒绝回执的 reason code + 门禁源码单一校验咽喉点』为权威证据对，用入口定义与状态字面量的闭式枚举证明『无正规恢复入口』这一负存在——不靠运行时重试；源码同时证明账本类工件归 Host-owner 所有、天然在模型读面之外，越权重读必然失败且冗余。恢复实现放影子层：恢复草约合同只出计划不签发，配独立 Host 校验纯函数（REWORK/RESUME 前置+稳定拒绝码），主签发路径字节级零改动；真实签名链生命周期测试+全量回归+棘轮+登记路径内提交收口。
aliases: lane卡在评审状态怎么正规返工, 授权过期后属主Run起不来的解法, 状态机缺一条转换路径如何举证, 门卫白名单把续期卡死了怎么办, 授权死锁统一恢复怎么落地
status: candidate
source_model: glm/glm-5.3-flash
source_episode_refs: episode:d1fee8e0-a62f-4807-a41f-df2e865fe8b6:440:d83683ce7f1823c51794
evidence_refs: learning:learn:d058c0e6a461
created_at: 2026-12-06T23:31:08.141214+08:00
updated_at: 2026-12-06T23:31:08.141214+08:00
---
## Trigger
门禁/签发器对某生命周期状态组合返回命名 HOLD/拒绝（如 verifying lane + 过期 lease 无法返工、done task 无法续），任务要求寻找现行正规恢复入口，若无则明确缺口，并在候选中实现独立 Host 校验的恢复机制；约束通常含不借他人会话绕过、不自行签发、不动冻结候选/账本。

## Discriminator
进入摩擦前已可见：① 用户报告的拒绝回执已含命名 reason code，直接点名失败谓词；② 门禁源码显示账本读自主仓库 data/audit 并强制 Host-owner 权限校验——该工件构造上就在模型授权读面之外；③ 咽喉点状态白名单逐字可引用（仅接受单一 status 字面量，其余一律 mismatch）。三者合取：运行时账本重读既越权又冗余，源码+回执已构成缺口证明的充分证据。

## Short path
- 从用户报告的拒绝 reason code 反查门禁源码：一次 grep 覆盖全部入口定义与状态字面量，形成闭式入口面清单
- 直读咽喉点函数体，把每个相关状态的判定逐一映射成死锁链（含『过期 lease 本身不阻塞、被前置状态检查拦截』这类反直觉环节），每条结论带行号
- 证据闭环即宣布缺口并停止对 Host 私有工件的探测；不因读取失败换路径形式重试（相对→绝对），那只会撞同一面授权墙
- 只侦察修复所需合同面：测试风格、既有模块接口清单、reason 码词表、claims 字段形状；注意 inspect/structure 类工具以主仓库根为基准，登记 worktree 内文件一律用 worktree 绝对路径 grep/read
- 影子层实现：classify 死锁→恢复草约（只出计划不签发不变异）+ 门禁侧追加纯校验函数（REWORK/RESUME 前置、稳定拒绝码、应放/应拦分支），main 签发路径零 diff
- 真实签名链测试给每个生命周期判定（篡改→VERIFY_FAILED、撤销→REVOKED、过期→EXPIRED）+ 应放/应拦用例 + 全量回归与棘轮 + 登记路径内受管提交后停止

## Stop conditions
- 拒绝 reason code 已被源码谓词逐行解释、死锁链完整（每个相关状态都有明确判定）→ 缺口成立，停止一切运行时状态探测
- 入口面闭式枚举证实无分支接受被卡状态组合 → 不再寻找『再试一次也许能过』的通道
- 恢复合同测试+回归+棘轮全绿且提交落在登记路径内 → 收口；不自行签发、不变异账本、不重跑冻结候选

## Verification
- 每条排除性结论可引用源码行号，且语义与观测到的拒绝码一致
- 负存在断言有闭式枚举支撑：入口定义与状态字面量的检索覆盖门禁文件全部相关分支
- 恢复函数对篡改/撤销/过期各给正确生命周期判定；应放与应拦分支均有真实签名链测试；主签发路径 diff 为零
- 提交 diff 全部落在 lane 登记路径集内；回归与 function-size 棘轮通过

## Counterexamples
- 拒绝属瞬时/环境性（超时、锁竞争、半写、并发写者）：reason 不映射稳定状态谓词，不得宣布生命周期缺口，按瞬态处理或单次重探
- 门禁入口面不闭合（动态分发、插件注册处理器、配置驱动谓词）：源码 grep 式负存在不成立，须先枚举注册表/清单再下结论
- 正规入口其实存在但属 Owner 侧（模型会话之外的 CLI/审批流）：交付物是指向 Owner 正式命令与验收的阻塞报告，不是新造机制
- 任务明确授权直接扩展门禁状态机、且一处谓词放宽即可修复：影子计划层是过度设计，应带正反例测试直接改状态机
- 回执/上游报告已包含完整目标状态事实且无授权争议：直接采信并停止，不需要源码级缺口证明
