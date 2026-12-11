---
method_id: declare-scope-operand-list-at-gate-submission-and-reconcile-receipt-scop-404cf627aedd
name: declare-scope-operand-list-at-gate-submission-and-reconcile-receipt-scope
description: 向准入门禁/异步审查提交带 scope 限定词（如 scope=patch、限定路径或对象子集）的请求时，scope 标签本身不约束门禁作用面——必须同时显式带上操作数清单，且清单应从已验证的冻结工件机械导出（HEAD==base 且未暂存 diff 为空而 porcelain>0 ⇒ 增量在暂存区，用 git diff --cached --name-only 直接生成，不手工重抄）。回执到手先做范围对账：requested==effective 且 paths 非空才进入等待协议；若 accepted=true 但 reason 点名缺操作数（被静默放宽），按'未实质消耗且可重发→单次带清单重发；effective⊇requested 且重发受禁/会造重复子任务→披露继续'裁决；effective⊂requested 属弱化，必须修正而非披露继续。报告与下游引用一律以 effective 为准。
aliases: patch 范围审查变成全库审查, 准入参数漏了路径列表, 审查受理范围和申请不符, 送审时怎么带上改动文件清单, 回执披露的实际审查面
status: candidate
source_model: glm/glm-5.3-flash
source_episode_refs: episode:2ba8615b-77fb-4650-b17d-704bf66e24a2:1278:7808744dd19230d6a308
evidence_refs: learning:learn:b838cb4a6c9d
created_at: 2026-12-04T08:56:06.599645+08:00
updated_at: 2026-12-04T08:56:06.599645+08:00
---
## Trigger
以 scope 限定词（patch/限定路径/对象子集）向门禁或异步审查提交请求；或回执已出现 requested≠effective 的 scope 对象且 reason 指向缺失操作数。

## Discriminator
提交时刻已在手的两个事实足以预警：①任务书逐字给出冻结增量路径清单并要求 scope=patch；②同一会话前一步 staged name-status 回执已机械复现同一清单——而调用参数只带 scope 标签、paths 为空。回执 scope 对象（requested=patch/effective=tree/reason=no_declared_paths/paths=[]）事后直接点名缺失的操作数。

## Short path
- 一次 shell 核对冻结身份：HEAD/porcelain/SERVICE_VERSION/既有凭证清单；HEAD==base 且 porcelain>0 ⇒ 增量在暂存区
- 一次 git diff --cached 同时取 patch sha256、staged tree、name-status，与任务给定的三重身份逐项比对
- 复用资格做一次 fail-closed 检索，miss 即终局，转入任务预授权的 fallback
- 构造门禁调用时把 scope 限定词与机械导出的 paths 清单一并提交（清单逐条取自 staged name-status）
- 回执先做范围对账（requested/effective/paths），通过才进等待协议；偏差按'重发或披露继续'裁决
- 终态唤醒后以 status 核验资格，报告以 effective scope 为准并如实披露任何偏差

## Stop conditions
- 回执 requested==effective 且操作数清单非空——范围对账通过，进入等待/轮询
- 偏差已裁决并记录：单次带清单重发成功，或 effective⊇requested 且重发受禁而选择披露继续
- effective⊂requested（弱化）：未修正前不得把该回执当作满足请求面，须单次修正或受阻报告
- accepted:false 硬拒绝：切换到'拒绝 reason 即合同差分单次重发'的既有处理，不适用本卡分支

## Verification
- 字段级核对回执 scope 对象：requested、effective、paths（或等价字段）；不凭 accepted=true 推定 scope 已按请求生效
- 声明的 paths 与冻结增量清单机械逐条比对（来源：staged name-status），确认非空且无手工重抄引入的漂移
- 最终报告与下游资格引用一律使用 effective scope；若有偏差显式披露，不以'更宽更保守'一笔带过

## Counterexamples
- 任务本身要求全树/全量保证（scope=tree 是目标而非降级）时，附清单会把保证面收窄到任务要求之下，不应声明
- 门禁契约的 scope 是布尔开关型、不需要操作数清单时，不存在可对账差异，勿硬套本方法
- accepted:false 的终态拒绝属另一方法域：reason 命名缺失字段直接单次重发即可，无需'接受但放宽'的裁决分支
- 回执 effective 比请求更窄（弱化）时不是'保守放宽'，不得披露继续，必须修正
- 下游门禁明确要求 patch-scoped 凭证做绑定时，即使 effective⊇requested 也不满足，须在消费前重发而非继续
