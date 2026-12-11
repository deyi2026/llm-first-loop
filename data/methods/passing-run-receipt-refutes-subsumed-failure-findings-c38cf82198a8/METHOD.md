---
method_id: passing-run-receipt-refutes-subsumed-failure-findings-c38cf82198a8
name: passing-run-receipt-refutes-subsumed-failure-findings
description: 独立审查退修判决到达时，若同一冻结候选身份已有权威全量回执（jobs实核exit0、全量N passed），先把findings按失败模式归类：凡属『回执通过即机械反证』的指控（收集期导入错误、被点名测试实际失败），直接引用回执编号与计数驳回，零生产diff；只对其余发现（安全/信任/语义类——通过的运行不会对抗性触碰它们）做定点源码核查；核实为真才在原Lane最小修复，随后按身份契约重启义务。边界：全绿不构成对信任面发现的驳回，本集无锚缓存信任输入在全量通过下仍是真实缺陷。
aliases: CI全绿还要按审查意见改代码吗, 测试明明都过了还说跑不起来, 哪些退修发现不用修直接驳回, 用通过记录反驳审查挑的刺, exit0能否推翻审查指控
status: candidate
source_model: glm/glm-5.3-flash
source_episode_refs: episode:4d443578-66bf-4154-b0ef-0dd286411702:553:16a2a4358269ac1aef92
evidence_refs: learning:learn:e7e73dba804e
created_at: 2026-12-09T10:39:27.649020+08:00
updated_at: 2026-12-09T10:39:27.649020+08:00
---
## Trigger
独立审查返回REVISE/退修判决（含P1 findings），且手里已持有绑定同一冻结候选身份（sha/head一致）的权威全量回执（exit0+全量通过级别）。

## Discriminator
finding声称的失败模式是否落在该回执通过结果机械覆盖的类别内：收集期错误、测试失败会被exit0全量运行直接反证；安全、信任锚、语义类指控不属此类，全绿也不驳回。附加条件：回执scope确实覆盖该失败模式（全量而非过滤子集），且回执身份与被审head一致。

## Short path
- 先核对回执与被审候选的身份绑定（候选sha256/tree与head一致），不一致则回执无任何驳回力
- 对全部findings做一遍归类：回执机械反证类 vs 需源码核查类
- 反证类：引用回执编号、退出码与通过计数作证据驳回，零生产diff
- 其余类：只读finding点名的行段与具体反证位置（reviewer漏读的conftest、被指控符号的定义行），逐条裁决真伪
- 真缺陷→原Lane最小修复（信任面无锚输入按信任模型选择移除或Host锚定重引入）；head变更后按身份契约重启全部义务，不复用旧PASS、不重跑旧候选

## Stop conditions
- 每条finding都有带出处的裁决（回执编号或具名源码行），无悬空指控
- 当前head的全部义务已按新身份重启登记；未获正式签发前不声称任何合并/启用

## Verification
- 用于驳回的回执必须身份匹配（候选sha/tree=被审head）且为全量scope、exit0
- 被驳回finding至少给出回执级证据；若另有reviewer漏读的反证文件/行号，一并列出形成双重反证
- 修复后：零残留引用、compile/lint通过、旧PASS单元未复用到新head

## Counterexamples
- 安全/信任类finding：全量通过不能驳回——本集无锚缓存信任输入在全绿下仍是真实P1，须按信任模型裁决并最小修复
- 回执是过滤/子集运行或非零退出：不能机械反证『某测试失败』类指控
- 回执绑定不同head/sha：无驳回力，换身份后旧通过本身已失效
- finding指控的是运行环境/前置本身无效（如跑在过期worktree上）：回执无法自我反证
