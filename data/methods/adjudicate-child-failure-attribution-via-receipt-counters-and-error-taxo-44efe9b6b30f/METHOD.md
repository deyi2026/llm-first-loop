---
method_id: adjudicate-child-failure-attribution-via-receipt-counters-and-error-taxo-44efe9b6b30f
name: adjudicate-child-failure-attribution-via-receipt-counters-and-error-taxonomy
description: 上一轮或子代理叙述把一次已终态委派/审查的失败归因到某成因（预算耗尽、路径越域、用法错误），而下一步门禁/配置决策取决于真实根因时：不重扫目录、不换措辞重搜，直接取该 child 的终态回执——一个工件同时携带逐调用工具轨迹与错误码、rounds/tools 计数器、findings 原文。用回执错误码对照工具源码的拒绝码分类表（各码触发集互斥，参数形状码与越域码互斥）裁决成因；用计数器对照配置上界与账本机器码检验'耗尽'类自述。无机器码的叙述性归因是自述而非测量，不得作裁决输入；回执丢失实参且码表不能唯一化成因时，只报告可证边界。
aliases: 轮次耗尽是自述还是事实, 子代理失败到底怪谁, 上一轮归因翻案, 错误码语义对表, 拒绝码互斥判定
status: candidate
source_model: minimax/MiniMax-M4
source_episode_refs: episode:edb5895a-15dd-4903-bba6-4b9850b0ccd5:8408:a251c27c342f0231d3ca
evidence_refs: learning:learn:dd60fa440464
created_at: 2026-12-08T16:31:18.587525+08:00
updated_at: 2026-12-08T16:31:18.587525+08:00
---
## Trigger
存在一份对已终态委派/审查 child 失败的先前归因（来自上一轮 state 转述、账本叙述或 reviewer 自述），需要重定根因，且结论直接决定门禁是否变更、配置杠杆选哪条（提上界 vs 改提示/简报）。

## Discriminator
终态回执内已有机械可核事实：逐调用错误码+工具轨迹、rounds/tools 计数器；工具源码定义各拒绝码的精确触发集且码间互斥；最新 state/一次 grep 即含该分类表与配置上界。回执计数器与上界的矛盾（rounds=5<帽8、账本无预算耗尽机器码）当时即可否定'耗尽'自述；码的互斥性当时即可否定'越域'归因——无需等全库检索。

## Short path
- 读最新 task_state 或一次源码 grep，拿到工具拒绝码分类表与轮次/预算上界；未知量：哪个码对应哪种成因、帽是多少。
- 按工件类定向检索并水合 child 终态回执（以 subagent_result/child_state=completed 类标记查询，而非假设关键词——用错误码措辞搜会在存储里两次落空）；未知量：实际逐调用错误码、计数器、findings 原文，三问同源一次解决。
- 回执内对账：错误码互斥性裁决'参数畸形 vs 越域'；rounds 对照帽、账本查预算耗尽机器码，裁决'耗尽'是测量还是自述。
- 仅当需要精确错误文本/重试时间线时，才取审计 exception_log 对应行作最终引用。
- 按给定判据表落结论即停止；不做全目录枚举、不发宽 search_files、不换措辞重扫 evidence。

## Stop conditions
- 回执错误码+计数器已与源码互斥分类表一致地唯一裁决假设之一
- 回执缺失失败调用实参且码表无法唯一化成因 ⇒ 只报告可证成因边界（如'与越域码互斥'），不强行二选一
- child 无终态回执（运行级死亡）⇒ 改走 child 失败分类与重分段，不做归因裁决

## Verification
- 每条证实/证伪的归因逐字映射到回执、账本或日志里的机器事实（错误码字符串、rounds 数、账本 state 码），不引用叙述句
- 码语义结论给出源码抛出点级依据（抛出行/条件表达式），且代码版本与运行时部署一致（sha 对齐）
- 上界对比用同一版本代码内的配置常量，确认帽是未绑定还是已绑定

## Counterexamples
- child 中途崩溃无终态回执：没有计数器可对账，先做运行级失败分类并重分段委派，不套用本方法做归因
- 源码中多个拒绝码可由同一实参触发（码不互斥）：仅凭码无法裁决，须恢复实参或补日志后才能定论
- 失败为 infra 级（超时/取消/无错误码）：走逐轮 verdict-vs-infra 失败画像，不套用错误码对表
- 用户问题只关 findings 内容质量（是否真实缺陷）：直接按 finding 自带未核实标注分诊，无需做根因归因
