---
method_id: adjudicate-gate-claims-by-running-named-checker-first-8d81f4438ac7
name: adjudicate-gate-claims-by-running-named-checker-first
description: 对回收的独立审查/子代理 finding 中断言『某确定性检查会失败』的一类（点名检查器与错误码，附建议改法），把它当单命令可证伪的假设而非已证缺陷：先在未被自己改动污染的状态下运行该检查器一次，用 exit code 对账。通过即判 finding 不成立：不改候选、不套其建议改法，把命令+exit code+关键定义位置（如接口上的索引签名）作反证留档进提交与汇报；失败才按其 evidence 行号读码修复。语义链类缺陷（行号+推理链、无直接检查器可裁决）不走此路：先核引用片段与关键符号存在性，成立才修。修复后跑命名回归测试，误报反证与修复依据一并写入提交信息供复核对账。
aliases: 审查说会红先跑一遍再说, 先跑一遍 typecheck 再动手改, 审查发现判真假再修, 别照审查给的改法直接动手, 编译过了这条审查就不成立
status: candidate
source_model: glm/glm-5.3-flash
source_episode_refs: episode:4d443578-66bf-4154-b0ef-0dd286411702:4622:a811681b52f33f18af89
evidence_refs: learning:learn:fc693f26bb95
created_at: 2026-12-10T19:56:33.649195+08:00
updated_at: 2026-12-10T19:56:33.649195+08:00
---
## Trigger
回收的独立审查/子代理 finding 断言某确定性检查会失败（点名检查器与错误码）并附建议改法，需要决定『修复还是驳回』时；该 finding 文本已在手且自身点名了可运行的裁决器。

## Discriminator
失败主张的裁决权在一个当前可运行、覆盖该面的确定性检查器的单次 exit code——即使 finding 附有源码证据链（如内容搜索零命中的否定性推断），凡断言检查器输出的，以实际运行结果为准；无直接检查器可裁决的语义链缺陷不满足此判别。

## Short path
- 按证据类型分流 findings：点名检查器会失败的标记为待裁决假设，暂停修复规划
- 在未被自己改动覆盖的状态下运行该检查器一次，取 exit code/输出
- 通过→判不成立：不改候选、不套建议改法，命令+exit code+关键定义位置作反证留档进提交/汇报
- 失败→finding 成立：按 evidence 行号读源码定位后修
- 语义链 finding：先核引用片段与关键符号存在性，成立才修，修后跑命名回归测试再提交

## Stop conditions
- 裁决检查器已产出 exit code，与 finding 断言方向对账完毕
- 成立项已修复且回归测试通过；不成立项反证回执已留档

## Verification
- 裁决运行状态与主张针对状态等价：自己尚未改动检查器覆盖面；已有改动需恢复或说明等价后再采信 exit code
- 不成立结论附可复核回执：命令、exit code、关键定义位置
- 修复项有命名回归测试的通过回执

## Counterexamples
- finding 是语义缺陷（如把调用接到恒为 None 的变量、异常被静默吞掉），无单命令检查器可裁决：先核引用行号与符号存在性再修，不能指望跑一个工具定案
- 检查器不可运行、覆盖面不含该失败点（运行时数据形态、跨服务行为）或运行成本过高：退回读定义面推理，并注明无法机械裁决
- 检查器确实失败但失败原因与 finding 的 evidence 不符：仍需读源码对齐，不按其建议改法盲改
- 自己已有未提交改动落在检查器覆盖面内：先裁决或恢复原状再跑，否则 exit code 不构成对『at head』主张的裁决
