---
method_id: uniform-denial-across-tool-classes-means-run-scope-gate-stop-and-report-80bd9cd40fa0
name: uniform-denial-across-tool-classes-means-run-scope-gate-stop-and-report
description: 续跑/恢复时不同工具类全部返回同一 unauthorized 状态与相同拒绝理由：这不是逐调用失败，而是 run 级 fail-closed 门控的声明——payload 一致，且 reason 串（如『*_only』语义）直接点名本 run 的允许范围。动作：把 reason 当作用域声明解析，最多做一次跨类探针区分全门控/类级豁免；仍同拒即停止枚举工具面，升到会话延续层：按『已核实/无法核实/最可能（推断）』分层如实报告，后续只走正规机制（等门禁解除/新 run，持续则升级 Owner），零写入、不绕过、不提前 done。对照：若 reason 点名的是单个调用的缺失字段，属『reason=合同差分，补齐重发』情形，不适用本方法。
aliases: 继续被权限挡住了, 整个工具面被统一锁死, 调用什么都是unauthorized, 会话被切成只读审查, verifying阶段工具全被拒
status: candidate
source_model: glm/glm-5.3-flash
source_episode_refs: episode:d1fee8e0-a62f-4807-a41f-df2e865fe8b6:2661:121a298a85dd0ef6b2b1
evidence_refs: learning:learn:42ed05286a67
created_at: 2026-12-07T11:08:44.273635+08:00
updated_at: 2026-12-07T11:08:44.273635+08:00
---
## Trigger
续跑/续传场景中，面向不同工具类的状态恢复与查询调用全部返回相同的 unauthorized 状态和逐字相同的自描述拒绝理由字符串。

## Discriminator
异构调用返回逐字节相同的拒绝 payload（同状态码+同 reason，reason 是『*_only』类作用域语义），且这一致性在第一批回执即可见——说明拒绝针对调用者作用域而非具体调用；门控判定在第一批回执时已成立，之后每次新调用最多只是在验证是否存在类级豁免。

## Short path
- 未知量1：在途状态能否恢复→发出状态恢复调用；若异构工具回执完全一致地被拒→进入门控判定
- 未知量2：全门控还是类级豁免→解析 reason 串指出的允许类，对该名义允许类最多做一次探针
- 探针同样被拒→作用域判定完成，停止一切后续调用，不枚举剩余工具面
- 输出分层报告：已核事实（门控本身及与已知机制语义的吻合）、明确无法核实项、最可能状态一律标注『推断非核实』
- 下一步只走正规机制：等门禁解除/新 run 并预设新 run 首动作；门控跨 run 持续则交 Owner 裁决；零写入、不绕过、不提前 done

## Stop conditions
- 各类探针均收到相同拒绝→run 级门控结论成立，停止调用
- 某类探针成功→门控仅为类级，转入允许类继续状态重建与正常工作
- 门禁解除（新 run/Owner 放行）→恢复常规状态恢复流程

## Verification
- 最终报告中每条状态结论可溯源到回执，或显式标注推断/未核实，不得把推断写成事实
- 门控判定后零写入、零状态变更操作，且无伪造回执、自签、改账本等绕过动作
- 任务不因工具面被门控而提前标 done，保持 in_progress 等正规接续

## Counterexamples
- 拒绝 payload 随工具/参数不同而不同（404、timeout、参数校验错误混出）→是逐调用失败，应修复对应调用后重试，不得判 run 级门控
- reason 串名义允许的类探针成功→类级豁免，应在允许类内继续工作而非全面停手
- 错误带瞬态语义（限流、暂时不可用）且同调用间有差异→按有界重发处理，不适用作用域判定
