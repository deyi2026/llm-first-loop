---
method_id: identical-gate-failure-repro-exhausts-retry-license-f303f35f27f6
name: identical-gate-failure-repro-exhausts-retry-license
description: 异步审查/准入闸出现可重试的基础设施失败（审核模型超时、材料根本未被评阅）且授权限定重启次数时：重试许可来自回执预算元数据（prior_attempts/attempts vs async_retry_max），而不是 retryable 布尔位。重试只有在一个判别参数真能改变（按次模型、通道、scope 缩窄）或失败类属真瞬时错误时才有信息量。当持证重试以完全相同签名终结（同 reason、同锁定审核模型、artifact_reviewed 再次 false）、冻结指纹复验未变、且 schema 实测不存在可改变结果的参数（预算链列出的备用模型并未接管，start 回执的 reviewer_model 才是实际运行权威）时，下一次同参重试期望信息为零：停在真实阻塞，把改不了的杠杆（模型选择/故障切换/备用通道）指名给其配置所有者。内容裁决（artifact_reviewed=true）走另一条规则。
aliases: 审核模型超时第二次还要重跑吗, 闸门重试几次该停手, 同一错误连两次就别再启动, 换模型还是停下来上报, 重试额度用完错误没变怎么处理
status: candidate
source_model: deepseek/deepseek-v4-flash
source_episode_refs: episode:6aad9d83-5beb-41e2-873f-e148e7a1ef6b:753:fb76b4bc5fadd5a6ac93
evidence_refs: learning:learn:25b01d891060
created_at: 2026-11-30T20:29:20.951135+08:00
updated_at: 2026-11-30T20:29:20.951135+08:00
---
## Trigger
异步审查/准入闸某次尝试以 UNAVAILABLE + 可重试基础设施失败终结（如 reviewer 流式超时、artifact_reviewed=false），授权书限定重启次数，需要决定是否再启动一次。

## Discriminator
决策时回执已具备：两次终态 reason 与 reviewer_model 逐字段相同、artifact_reviewed 两次均 false（材料从未被评阅）、冻结指纹前后复验一致（write-tree/SHA 相同）、且下一次尝试无可改变的判别参数——start schema 无 model/通道参数（additionalProperties=false），预算链列出的备用模型未接管，重试计数已达 async_retry_max。

## Short path
- 读上一尝试终态回执并分类：基础设施失败 vs 内容裁决（看 artifact_reviewed）；同时读 retry 位与 prior_attempts/async_retry_max 计数。
- 读闸的 start schema，确认是否存在可改变结果的参数（按次模型/通道/scope）；不存在 ⇒ 重启必然同参。
- 重启前复验冻结指纹与授权值一致，然后只执行被授权次数的重启，不伪造参数、不改全局策略。
- 按有界等待协议轮询到终态；终态到达后逐字段对比两次终态（reason/reviewer_model/artifact_reviewed/findings 全空）并复验指纹未漂移。
- 签名相同 + 许可耗尽 + 无可变参数 ⇒ 停止；账本记录真实阻塞与宿主侧杠杆（模型选择/故障切换/备用通道），向用户指名解锁条件。

## Stop conditions
- 终态 PASS 且指纹一致 → 进入下游步骤。
- artifact_reviewed=true（真实内容裁决/findings）→ 不再重试，转修复候选或接受裁决。
- 许可次数耗尽且失败签名与上次逐字段相同 → 停在真实阻塞，不发起同参重启。
- 出现可改变判别参数且获授权（按次选模、其他通道、可缩窄 scope）→ 允许一次带新参数的重试。
- qualification=REJECT 属真实拒绝，是另一类处理，不套本方法。

## Verification
- 两次终态回执逐字段对比：reason、reviewer_model、artifact_reviewed、findings 计数是否完全一致。
- 每次尝试前后各复验一次冻结指纹，证明两次失败绑定同一候选而非候选漂移。
- 预算记账：已消耗尝试数 ≤ async_retry_max；不把上一轮失败当『别人的』重新起算许可。
- 用 schema 实测确认无可变参数而非假设；预算链 models 列表不作为按次选模或自动故障切换可用的证据。

## Counterexamples
- 第二次失败签名不同（reason 变化、或首次出现真实 findings）→ 空间仍有信息量，停止规则不适用。
- 失败由候选内容导致（artifact_reviewed=true 带 P0/P1）→ 无论第几次，重试都无意义。
- 确实存在可变参数（按次模型可用，或可改 patch+paths 缩小材料——超时可能由大材料规模驱动）→ 应带新参数重试而非一刀切停。
- 真随机传输类错误（网络/5xx）而非确定性的流式不收敛 → 同参重试可能换结果，可再给一次。
- 宿主/用户明确刷新许可或开放新通道 → 外部授权覆盖本方法的重试上限。
